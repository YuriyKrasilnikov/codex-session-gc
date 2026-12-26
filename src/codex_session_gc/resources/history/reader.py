# Copyright (c) 2026
"""Bounded reads of an authorized file or experimental metadata result stream."""

from __future__ import annotations

import os
import stat
from compression import zstd
from dataclasses import dataclass
from typing import TYPE_CHECKING

from . import decode
from .model import Coverage, Limits, Report

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping
    from pathlib import Path

_CHUNK = 65536


@dataclass(frozen=True, slots=True)
class Selection:
    """One caller-approved regular file under a trusted directory and its observed version."""

    path: Path
    generation: str
    providers: Mapping[str, str]

    @classmethod
    def observe(cls, path: Path, providers: Mapping[str, str]) -> Selection:
        """Capture attributes after authorization. Providers must independently own each turn."""
        return cls(path, _generation(path.lstat()), dict(providers))


def _generation(info: os.stat_result) -> str:
    if not stat.S_ISREG(info.st_mode):
        raise ValueError
    return f"{info.st_dev}:{info.st_ino}:{info.st_size}:{info.st_mtime_ns}:{info.st_ctime_ns}"


class _StopError(Exception):
    def __init__(self, coverage: Coverage) -> None:
        self.coverage = coverage


@dataclass(slots=True)
class _Stream:
    report: Report
    limits: Limits
    cancelled: Callable[[], bool]

    consume_record: Callable[[bytes, Report], None] | None = None
    offset: int = 0

    def check(self) -> None:
        if self.cancelled():
            raise _StopError(Coverage.CANCELLED)

    def chunks(self, fd: int, size: int, *, plain: bool) -> Iterator[bytes]:
        while self.report.physical < size:
            self.check()
            count = min(
                _CHUNK, self.limits.physical - self.report.physical, size - self.report.physical
            )
            if not count:
                raise _StopError(Coverage.PHYSICAL_LIMIT)
            if plain:
                count = min(count, self.remaining())
            self.report.failed_allowance = count
            block = os.read(fd, count)
            self.report.failed_allowance = 0
            self.report.physical += len(block)
            if not block:
                raise _StopError(Coverage.TRUNCATED)
            yield block

    def remaining(self) -> int:
        count = self.limits.decoded - self.report.decoded
        if count <= 0:
            raise _StopError(Coverage.DECODED_LIMIT)
        return min(_CHUNK, count)

    def inflate(self, chunks: Iterator[bytes]) -> Iterator[bytes]:
        decoder = None
        for chunk in chunks:
            block = chunk
            while block or (decoder and not decoder.needs_input):
                self.check()
                if decoder is None:
                    decoder = zstd.ZstdDecompressor(
                        options={zstd.DecompressionParameter.window_log_max: 26}
                    )
                yield decoder.decompress(block, self.remaining())
                block = b""
                if decoder.eof:
                    block = decoder.unused_data
                    decoder = None
        if decoder is not None or not self.report.physical:
            raise _StopError(Coverage.TRUNCATED)

    def consume(self, fd: int, size: int, source: Selection) -> None:
        plain = source.path.suffix == ".jsonl"
        chunks = self.chunks(fd, size, plain=plain)
        pending = bytearray()
        for block in chunks if plain else self.inflate(chunks):
            self.report.decoded += len(block)
            for part in block.splitlines(keepends=True):
                self.check()
                if len(pending) + len(part) > self.limits.record:
                    raise _StopError(Coverage.RECORD_LIMIT)
                pending.extend(part)
                if part.endswith(b"\n"):
                    if self.consume_record is None:
                        decode.line(bytes(pending), self.report, source.providers)
                    else:
                        self.consume_record(bytes(pending), self.report)
                    pending.clear()
        if pending or not self.report.boundary:
            raise _StopError(Coverage.TRUNCATED)

    def read(self, source: Selection) -> None:
        self.check()
        if not source.path.name.endswith((".jsonl", ".jsonl.zst")):
            raise _StopError(Coverage.UNSUPPORTED)
        fd = os.open(source.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            info = os.fstat(fd)
            if source.generation != _generation(info):
                raise _StopError(Coverage.CHANGED)
            if self.offset:
                if self.offset > info.st_size or source.path.suffix != ".jsonl":
                    raise _StopError(Coverage.CHANGED)
                os.lseek(fd, self.offset, os.SEEK_SET)
            self.consume(fd, info.st_size - self.offset, source)
        finally:
            os.close(fd)
            if source.generation != _generation(source.path.lstat()):
                raise _StopError(Coverage.CHANGED)


def read_rollout(source: Selection | None, limits: Limits, cancelled: Callable[[], bool]) -> Report:
    """Read only the explicit selection. Withholding it never triggers discovery."""
    if source is None:
        return Report("", Coverage.DENIED)
    return read_records(source, limits, cancelled)


def read_records(
    source: Selection,
    limits: Limits,
    cancelled: Callable[[], bool],
    *,
    consume: Callable[[bytes, Report], None] | None = None,
    resume: tuple[int, int] = (0, 0),
) -> Report:
    """Resume a verified plain prefix or stream complete records to a bounded consumer."""
    offset, boundary = resume
    report = Report(source.generation, boundary=boundary)
    try:
        _Stream(report, limits, cancelled, consume, offset).read(source)
    except _StopError as stop:
        report.coverage = stop.coverage
    except OSError:
        report.coverage = Coverage.UNAVAILABLE
    except ValueError, TypeError, KeyError, RecursionError, zstd.ZstdError:
        report.coverage = Coverage.MALFORMED
    return report


@dataclass(frozen=True, slots=True)
class Metadata:
    """Separate authority for one query and revision, scoped to the same query on every page.

    Supply only independently established turn owners, omitting ambiguous turns.
    Fetch returns the observed revision and bounded UTF-8 result bytes. The transport
    must enforce the supplied byte allowance before buffering and raise OSError
    if unavailable. No history or other query is implied.
    """

    generation: str
    providers: Mapping[str, str]
    fetch: Callable[[str | None, int], tuple[str, bytes]]


def read_metadata(source: Metadata | None, limits: Limits, cancelled: Callable[[], bool]) -> Report:
    """Follow opaque continuations through empty pages, retaining explicit coverage gaps."""
    if source is None:
        return Report("", Coverage.DENIED)
    report = Report(source.generation)
    stream = _Stream(report, limits, cancelled)
    try:
        _pages(stream, source)
    except _StopError as stop:
        report.coverage = stop.coverage
    except OSError:
        report.coverage = Coverage.UNAVAILABLE
    except ValueError, TypeError, KeyError, RecursionError:
        report.coverage = Coverage.MALFORMED
    return report


def _pages(stream: _Stream, source: Metadata) -> None:
    report = stream.report
    limits = stream.limits
    cursor = None
    seen = set()
    for _ in range(limits.pages):
        stream.check()
        allowance = min(
            limits.record, limits.physical - report.physical, limits.decoded - report.decoded
        )
        if not allowance:
            raise _StopError(
                Coverage.PHYSICAL_LIMIT
                if report.physical == limits.physical
                else Coverage.DECODED_LIMIT
            )
        report.failed_allowance = allowance
        generation, data = source.fetch(cursor, allowance)
        report.failed_allowance = 0
        report.physical += len(data)
        if len(data) > allowance:
            raise _StopError(Coverage.RECORD_LIMIT)
        if generation != source.generation:
            raise _StopError(Coverage.CHANGED)
        stream.check()
        report.decoded += len(data)
        cursor = decode.page(data, report, source.providers)
        if cursor is None:
            return
        if cursor in seen:
            raise _StopError(Coverage.REPEATED_CURSOR)
        seen.add(cursor)
    raise _StopError(Coverage.PAGE_LIMIT)
