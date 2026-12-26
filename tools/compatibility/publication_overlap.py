# Copyright (c) 2026

"""Keep exact signed snapshots for clients holding earlier v1 locators."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from codex_session_gc.artifacts import ArtifactIdentity, SourceIdentity
from codex_session_gc.artifacts.bundle import MANIFEST_MAX_BYTES
from codex_session_gc.compatibility.catalog import parse_catalog, validate_observed_transition
from codex_session_gc.compatibility.discovery import PAGES_BASE, _unique, fetch_channel_bytes
from codex_session_gc.installation.process import ProcessLimits, StorageBudget, run_owned
from codex_session_gc.installation.provenance import (
    REPOSITORY,
    VERIFIER_OUTPUT_LIMIT,
    CatalogVerification,
    verify_catalog_artifact,
)
from tools.compatibility.publication_candidate import _read

if TYPE_CHECKING:
    from pathlib import Path

    from codex_session_gc.compatibility.discovery import CatalogLimits
    from codex_session_gc.installation.download import Transport
    from tools.compatibility.publication_history import SuccessfulPublication

_WINDOW = timedelta(minutes=30)
_MAX_PRIORS = 12


@dataclass(frozen=True, slots=True)
class Generation:
    """A successful publisher, retained until its successor has converged and aged."""

    run_id: int
    attempt: int
    source: str
    catalog: str
    bundle: str
    retired: str | None
    badge: str | None = None
    page: str | None = None

    def __post_init__(self) -> None:
        """Only exact bounded identities can contribute path components."""
        if (
            type(self.run_id) is not int
            or self.run_id <= 0
            or type(self.attempt) is not int
            or self.attempt <= 0
            or re.fullmatch(r"[a-f0-9]{40}", self.source) is None
            or any(re.fullmatch(r"[a-f0-9]{64}", v) is None for v in (self.catalog, self.bundle))
            or (self.retired is not None and datetime.fromisoformat(self.retired).tzinfo is None)
            or any(
                value is not None and re.fullmatch(r"[a-f0-9]{64}", value) is None
                for value in (self.badge, self.page)
            )
        ):
            msg = "Invalid prior publication identity."
            raise ValueError(msg)

    @property
    def snapshot(self) -> str:
        """Return the immutable catalog path."""
        return f"snapshots/{self.catalog}/catalog.json"

    @property
    def signature(self) -> str:
        """Return the original invocation-specific signature path."""
        return f"publications/{self.run_id}/{self.attempt}/catalog.sigstore.json"


def generations(observations: dict[str, object]) -> list[Generation]:
    """Read the ordered list of successful generations in a trusted workflow stage."""
    values = observations["overlap"]
    if not isinstance(values, list) or len(values) > _MAX_PRIORS:
        msg = "Publication overlap is malformed or full. Wait for older locators to expire."
        raise ValueError(msg)
    entries = [Generation(**item) for item in values]
    previous = observations["previous"]
    visible = observations.get("visible")
    if isinstance(visible, dict) and visible.get("job_outcome") == "success":
        bundle = visible.get("bundle")
        if (
            not entries
            or not isinstance(bundle, dict)
            or visible.get("run_id") != entries[0].run_id
            or visible.get("run_attempt") != entries[0].attempt
            or visible.get("catalog_sha256") != entries[0].catalog
            or bundle.get("sha256") != entries[0].bundle
        ):
            msg = "Retained files differ from the exact authenticated pointer."
            raise ValueError(msg)
    if entries and (
        not isinstance(previous, dict)
        or previous.get("run_id") != entries[0].run_id
        or previous.get("run_attempt") != entries[0].attempt
        or previous.get("source_commit") != entries[0].source
        or previous.get("catalog_sha256") != entries[0].catalog
    ):
        msg = "The retained predecessor differs from successful history."
        raise ValueError(msg)
    if (
        len({(item.run_id, item.attempt) for item in entries}) != len(entries)
        or any((item.retired is None) != (i == 0) for i, item in enumerate(entries))
        or bool(entries) != (observations["previous"] is not None)
    ):
        msg = "Prior publication chain is incomplete or ambiguous."
        raise ValueError(msg)
    return entries


@dataclass(frozen=True, slots=True)
class OverlapReader:
    """Acquire prior evidence only from the successful workflow and public channel."""

    gh: Path
    scratch: Path
    environment: dict[str, str]
    channel: Transport
    limits: CatalogLimits

    async def _recent(
        self, previous: SuccessfulPublication
    ) -> tuple[list[Generation], str | None, str | None]:
        now = datetime.now(UTC)
        if now - previous.completed >= _WINDOW:
            return [], None, None
        destination = self.scratch / "prior-stage"
        destination.mkdir(mode=0o700)
        await run_owned(
            [
                str(self.gh),
                "run",
                "download",
                str(previous.run_id),
                "--repo",
                REPOSITORY,
                "--name",
                f"compatibility-stage-{previous.run_attempt}",
                "--dir",
                str(destination),
            ],
            cwd=destination,
            environment=self.environment,
            limits=ProcessLimits(
                self.limits.remaining(),
                VERIFIER_OUTPUT_LIMIT,
                StorageBudget.capture(destination, 8 * MANIFEST_MAX_BYTES, 0),
            ),
        )
        observed = json.loads(
            _read(destination / "observations.json", MANIFEST_MAX_BYTES), object_pairs_hook=_unique
        )
        if (
            observed["publication_run_id"] != previous.run_id
            or observed["publication_run_attempt"] != previous.run_attempt
            or observed["publisher_source"] != previous.source_commit
            or observed["catalog_sha256"] != previous.catalog.sha256
        ):
            msg = "Earlier stage differs from its successful publication."
            raise ValueError(msg)
        recent = []
        for entry in generations(observed):
            retired = entry.retired or previous.completed.isoformat()
            if now - datetime.fromisoformat(retired) < _WINDOW:
                recent.append(replace(entry, retired=retired))
        if len(recent) >= _MAX_PRIORS:
            msg = "All overlap slots are in use. Wait for prior locators to expire."
            raise ValueError(msg)
        badge = hashlib.sha256(_read(destination / "badge.json", MANIFEST_MAX_BYTES)).hexdigest()
        page = hashlib.sha256(_read(destination / "index.html", MANIFEST_MAX_BYTES)).hexdigest()
        return recent, badge, page

    async def acquire(self, previous: SuccessfulPublication) -> list[Generation]:
        """Verify each retained catalog against its own exact signer before staging."""
        recent, badge, page = await self._recent(previous)
        path = f"publications/{previous.run_id}/{previous.run_attempt}/catalog.sigstore.json"
        bundle = await fetch_channel_bytes(
            self.channel, PAGES_BASE + path, VERIFIER_OUTPUT_LIMIT, self.limits
        )
        head = Generation(
            previous.run_id,
            previous.run_attempt,
            previous.source_commit,
            previous.catalog.sha256,
            hashlib.sha256(bundle).hexdigest(),
            None,
            badge,
            page,
        )
        newer = previous.catalog
        for entry in [head, *recent]:
            directory = self.scratch / f"prior-{entry.run_id}-{entry.attempt}"
            directory.mkdir(mode=0o700)
            await restore(directory, [entry], self.channel, self.limits)
            catalog_path = directory / entry.snapshot
            bundle_path = directory / entry.signature
            raw = _read(catalog_path, MANIFEST_MAX_BYTES)
            verification = CatalogVerification(
                ArtifactIdentity(entry.catalog, len(raw)),
                ArtifactIdentity(entry.bundle, len(_read(bundle_path, VERIFIER_OUTPUT_LIMIT))),
                SourceIdentity(entry.source, "refs/heads/main"),
                entry.run_id,
                entry.attempt,
            )
            with await verify_catalog_artifact(
                catalog_path,
                bundle_path,
                verification,
                trusted_gh=self.gh,
                seconds=self.limits.remaining(),
            ) as lease:
                older = parse_catalog(lease.read(len(raw) + 1))
                validate_observed_transition(older, newer)
                newer = older
        return [head, *recent]


def inventory(entries: list[Generation]) -> dict[str, str]:
    """Deduplicate equal snapshots without collapsing distinct signing attempts."""
    return {
        path: digest
        for entry in entries
        for path, digest in ((entry.snapshot, entry.catalog), (entry.signature, entry.bundle))
    }


async def restore(
    root: Path, entries: list[Generation], channel: Transport, limits: CatalogLimits
) -> None:
    """Only materialize files matching the independently verified stage identities."""
    for path, digest in inventory(entries).items():
        maximum = VERIFIER_OUTPUT_LIMIT if path.endswith("sigstore.json") else MANIFEST_MAX_BYTES
        raw = await fetch_channel_bytes(channel, PAGES_BASE + path, maximum, limits)
        if hashlib.sha256(raw).hexdigest() != digest:
            msg = "A retained publication object differs from its signed generation."
            raise ValueError(msg)
        target = root / path
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if target.exists():
            if _read(target, maximum) != raw:
                msg = "A retained publication conflicts with the prepared site."
                raise ValueError(msg)
        else:
            target.write_bytes(raw)
