# Copyright (c) 2026
"""Bounded top-k ranking over a repeatable version or group stream."""

from __future__ import annotations

import hashlib
import heapq
import hmac
import json
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime
from itertools import groupby
from operator import itemgetter
from typing import TYPE_CHECKING

from codex_session_gc.resources.access import AccessDeniedError
from codex_session_gc.resources.registry._validation import encode, require

from ._rows import project

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from codex_session_gc.resources.registry._model import Session
    from codex_session_gc.resources.registry._validation import Object


type Rank = tuple[bool, str | int, str]
type Stream = Iterator[tuple[bool, str | None, Object]]


@dataclass(slots=True)
class Totals:
    count: int = 0
    logical: int = 0
    allocated: int = 0
    shared: int = 0
    unknown_logical: int = 0
    unknown_allocation: int = 0
    unknown_last_use: int = 0
    reasons: Counter[str] = field(default_factory=Counter)

    def include(self, item: Object) -> None:
        self.count += 1
        if isinstance(size := item["logical_bytes"], int):
            self.logical += size
            if item["shared"]:
                self.shared += size
        else:
            self.unknown_logical += 1
        if isinstance(allocation := item["allocated_bytes"], int):
            self.allocated += allocation
        else:
            self.unknown_allocation += 1
        self.unknown_last_use += item["last_use"] is None
        if isinstance(reasons := item["reasons"], list):
            self.reasons.update(reasons)

    def result(self) -> Object:
        return {
            "count": self.count,
            "logical_bytes": self.logical,
            "allocated_bytes": self.allocated,
            "shared_bytes": self.shared,
            "unknown_logical": self.unknown_logical,
            "unknown_allocation": self.unknown_allocation,
            "unknown_last_use": self.unknown_last_use,
            "recoverable_bytes": None,
            "verified_bytes": None,
            "reasons": dict(self.reasons),
        }


@dataclass(frozen=True, slots=True)
class Page:
    sort: str
    descending: bool
    grouping: str | None
    projection: tuple[str, ...]
    limit: int
    binding: str

    def _token(self, when: str, rank: Rank) -> str:
        payload = encode([when, rank])
        signature = hmac.digest(self.binding.encode(), payload.encode(), "sha256").hex()
        return signature + payload

    def _resume(self, cursor: object) -> tuple[str, Rank | None]:
        if cursor is None:
            return datetime.now(UTC).isoformat(), None
        if not isinstance(cursor, str) or not cursor.isascii():
            raise AccessDeniedError
        signature, payload = cursor[:64], cursor[64:]
        expected = hmac.digest(self.binding.encode(), payload.encode(), "sha256").hex()
        if not hmac.compare_digest(signature, expected):
            raise AccessDeniedError
        when, (unknown, value, tie) = json.loads(payload)
        return when, (unknown, value, tie)

    def _rank(self, value: object, tie: str) -> Rank:
        if not isinstance(value, (str, int)):
            require(condition=value is None)
            return not self.descending, "", tie
        return self.descending, value, tie

    def _candidates(
        self, stream: Stream, totals: Totals, update: Callable[[str], None]
    ) -> Iterator[tuple[Rank, Object]]:
        for (grouped, key), members in groupby(stream, itemgetter(0, 1)):
            subtotal = Totals()
            for _, _, item in members:
                if grouped:
                    subtotal.include(item)
                    continue
                totals.include(item)
                version = str(item["version_id"])
                update(version)
                if self.grouping is None:
                    value = item["logical_bytes" if self.sort == "size" else self.sort]
                    yield self._rank(value, version), item
            if grouped:
                value = {"size": subtotal.logical, "count": subtotal.count, "key": key}[self.sort]
                yield (
                    self._rank(value, encode(key)),
                    {
                        "key": key,
                        "group": item["bucket_label"] if self.grouping == "group_id" else None,
                        "totals": subtotal.result(),
                    },
                )

    def collect(
        self,
        session: Session,
        stream: Stream,
        cursor: object,
        check_versions: frozenset[str] | None,
    ) -> Object:
        when, after = self._resume(cursor)
        totals = Totals()
        membership = hashlib.sha256()
        matched: list[str] = []

        def include(version: str) -> None:
            # The ungrouped stream is unique and ordered by authorized version ID.
            membership.update(version.encode("ascii"))
            if check_versions is not None and version in check_versions:
                matched.append(version)

        candidates = self._candidates(stream, totals, include)
        if after is not None:
            candidates = (
                (rank, item)
                for rank, item in candidates
                if (rank > after if not self.descending else rank < after)
            )
        ranker = heapq.nlargest if self.descending else heapq.nsmallest
        selected = ranker(self.limit + 1, candidates, key=itemgetter(0))
        more = len(selected) > self.limit
        items = [item for _, item in selected[: self.limit]]
        if self.grouping is None:
            items = project(session, items, self.projection)
        return {
            **({"matched_versions": matched} if check_versions is not None else {}),
            "items": items,
            "cursor": self._token(when, selected[self.limit - 1][0]) if more else None,
            "evaluated_at": when,
            "membership_digest": membership.hexdigest(),
            "totals": totals.result(),
        }
