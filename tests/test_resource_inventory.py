# Copyright (c) 2026

"""Scoped observations, immutable reviews and reductions to prior candidates."""

from __future__ import annotations

import os
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

import pytest

from codex_session_gc.resources.access import (
    AccessContext,
    AccessDeniedError,
    AccessPolicy,
    Grant,
    Right,
)
from codex_session_gc.resources.inventory import (
    Binding,
    Claim,
    Decision,
    Inventory,
    Manifest,
    Planner,
    Protection,
    Report,
    Status,
)


@dataclass
class Source:
    """Mutable, trusted grant source."""

    grant: Grant

    def current(self, actor: str) -> Grant | None:
        """Look up the current operator grant."""
        return self.grant if self.grant.actor == actor else None

    def inventory(self, *service: Path) -> Inventory:
        """Bind the grant to explicitly configured service locations."""
        return Inventory(AccessPolicy(self, service), AccessContext.from_grant(self.grant))


def _source(*roots: Path) -> Source:
    return Source(Grant("a", "p", "1", frozenset(Right), roots))


def _names(report: Report) -> set[Path]:
    return {item.path for item in report.items}


def test_aliases_external_empty_and_unmatched(tmp_path: Path) -> None:
    """Measure unique objects and reveal only admitted names."""
    work = tmp_path / "work"
    work.mkdir()
    external = tmp_path / "external"
    external.mkdir()
    original = work / "primary"
    original.write_bytes(b"result")
    other = external / "second"
    os.link(original, other)
    empty = work / "empty"
    empty.touch()
    log = work / "log"
    log.write_bytes(b"log")
    foreign = tmp_path / "foreign"
    foreign.write_bytes(b"private")
    inventory = _source(work, external).inventory()
    report = inventory.observe((original, log, empty, other, other, foreign))
    if _names(report) != {original, log, empty, other} or report.gaps != {Status.RESTRICTED}:
        raise AssertionError(report)
    if report.items[0].links != original.stat().st_nlink or report.observed_ns <= 0:
        raise AssertionError(report)
    versions = len({path.stat().st_ino for path in (original, log, empty, other)})
    measured = sum(path.stat().st_blocks * 512 for path in (original, log, empty))
    if (report.totals.versions, report.totals.logical_bytes, report.totals.allocated_bytes) != (
        versions,
        len(b"resultlog"),
        measured,
    ):
        raise AssertionError(report.totals)
    if report.totals.recoverable_bytes is not None or report.totals.unknown_allocation:
        raise AssertionError(report.totals)
    if report.items[2].logical_bytes != 0 or inventory.observe((original,)).items:
        raise AssertionError(report.items)


def test_service_aliases_and_bounded_directory(tmp_path: Path) -> None:
    """Exclude proven and unresolved aliases without a home or service walk."""
    db = tmp_path / "image.db"
    db.touch()
    service = tmp_path / "service"
    service.mkdir()
    journal = service / "journal"
    journal.touch()
    os.link(db, tmp_path / "alias")
    os.link(journal, tmp_path / "uncertain")
    (tmp_path / "shortcut").symlink_to(service)
    (tmp_path / "linked").symlink_to(db)
    log = tmp_path / "log"
    log.touch()
    inventory = _source(tmp_path).inventory(db, service)
    report = inventory.directory(tmp_path, limit=20)
    if _names(report) != {log} or report.gaps != {
        Status.UNOBSERVED,
        Status.DISPUTED,
        Status.RESTRICTED,
    }:
        raise AssertionError(report)
    if inventory.observe((tmp_path / "shortcut" / "journal", journal, db)).items:
        raise AssertionError
    if Status.UNOBSERVED not in inventory.directory(tmp_path, limit=1).gaps:
        raise AssertionError
    with pytest.raises(ValueError, match="positive"):
        inventory.directory(tmp_path, limit=0)


def test_missing_restricted_and_unknown(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An unreadable parent cannot establish absence."""
    inventory = _source(tmp_path).inventory()
    missing = tmp_path / "missing"
    report = inventory.observe((missing, missing / "other", tmp_path / ".." / "bad"))
    if _names(report) != {missing} or report.items[0].status != Status.ABSENT:
        raise AssertionError(report)
    if report.gaps != {Status.RESTRICTED, Status.UNOBSERVED}:
        raise AssertionError(report)

    def denied(_reader: int) -> None:
        raise PermissionError

    monkeypatch.setattr(os, "scandir", denied)
    restricted = inventory.directory(tmp_path, limit=1)
    if restricted.items or restricted.gaps != {Status.RESTRICTED}:
        raise AssertionError(restricted)


def test_no_actions_without_registration_and_complete_input(tmp_path: Path) -> None:
    """Direct manifests support observation, with no implicit execution right."""
    path = tmp_path / "file"
    path.touch()
    planner = Planner(_source(tmp_path).inventory())
    claim = Claim(path, history_gap=True)
    for entries in ((claim,), (claim, claim)):
        with pytest.raises(ValueError, match="complete"):
            Manifest(entries, 2, complete=True)
    with pytest.raises(ValueError, match="complete"):
        Manifest((claim,), 1, complete=False)
    review = planner.review(Manifest((claim,), 1, complete=True), evaluated_ns=1)
    item = review.items[0]
    if review.execution_enabled or item.decision != Decision.UNAVAILABLE:
        raise AssertionError(review)
    if not {"execution_disabled", "history_gap"} <= set(item.reasons):
        raise AssertionError(item)


def test_membership_pages_and_holds(tmp_path: Path) -> None:
    """Review order and checksums are stable while rechecks can only reduce."""
    paths = [tmp_path / name for name in ("a", "b", "c", "d")]
    for path in paths:
        path.touch()
    source = _source(tmp_path)
    holds = {paths[1]: Protection("1", ("keep", "other_dependency"))}

    def check(binding: Binding) -> Protection:
        return holds.get(binding.path, Protection("1", ()))

    planner = Planner(source.inventory(), check)
    manifest = Manifest(tuple(map(Claim, reversed(paths))), len(paths), complete=True)
    review = planner.review(manifest, evaluated_ns=1)
    second = planner.review(manifest, evaluated_ns=1)
    if review.digest != second.digest or review.membership != second.membership:
        raise AssertionError
    first, retained = planner.page(review, offset=0, limit=2)
    if retained.reasons != ("keep", "other_dependency") or retained.binding is None:
        raise AssertionError(retained)
    with pytest.raises(AccessDeniedError):
        planner.recheck(review, (retained.binding,))
    (tmp_path / "aa").touch()
    page = planner.page(review, offset=2, limit=3)
    if tuple(item.claim.path for item in page) != tuple(paths[2:]):
        raise AssertionError(page)
    if first.binding is None or first.decision != Decision.CANDIDATE:
        raise AssertionError(first)
    holds[paths[0]] = Protection("2", ("keep",))
    (checked,) = planner.recheck(review, (first.binding,))
    if checked.decision != Decision.RETAINED or "keep" not in checked.reasons:
        raise AssertionError(checked)
    holds[paths[0]] = Protection("3", ())
    if planner.recheck(review, (first.binding,))[0].decision != Decision.RETAINED:
        raise AssertionError
    source.grant = replace(source.grant, revision="2")
    with pytest.raises(AccessDeniedError):
        planner.page(review, offset=2, limit=1)


def test_parent_and_version_changes(tmp_path: Path) -> None:
    """Even the same file under a substituted parent requires fresh review."""
    root = tmp_path / "root"
    root.mkdir()
    path = root / "output"
    path.touch()
    inventory = _source(root).inventory()
    planner = Planner(inventory, lambda _: Protection("1", ()))
    claim = Claim(path)
    review = planner.review(Manifest((claim,), 1, complete=True), evaluated_ns=1)
    binding = review.items[0].binding
    if binding is None or not inventory.matches(binding):
        raise AssertionError
    prior = root.rename(tmp_path / "prior")
    root.mkdir()
    (prior / path.name).rename(path)
    if inventory.matches(binding):
        raise AssertionError
    (checked,) = planner.recheck(review, (binding,))
    if checked.decision != Decision.INSUFFICIENT:
        raise AssertionError(checked)
    path.write_bytes(b"now changed")
    for request, expected in (
        (Claim(path, binding.version_id), Status.CHANGED),
        (Claim(path, disputed=True), Status.DISPUTED),
    ):
        result = planner.review(Manifest((request,), 1, complete=True), evaluated_ns=2)
        item = result.items[0]
        if item.observation.status != expected or item.revision is not None:
            raise AssertionError(item)


def test_many_manifest_items(tmp_path: Path) -> None:
    """Paginate a complete input beyond individual registration batch sizes."""
    count = 1024
    claims = tuple(Claim(tmp_path / f"{index:04d}") for index in range(count))
    for claim in claims:
        claim.path.touch()
    planner = Planner(_source(tmp_path).inventory(), lambda _: Protection("r", ()))
    review = planner.review(Manifest(claims, count, complete=True), evaluated_ns=1)
    page_size = 31
    observed = tuple(
        item.claim
        for offset in range(0, count, page_size)
        for item in planner.page(review, offset=offset, limit=page_size)
    )
    if observed != claims or review.totals.versions != count or review.gaps:
        raise AssertionError


def test_unknown_allocation_and_tampered_review(tmp_path: Path) -> None:
    """Measurement gaps must not masquerade as known zero or accepted changes."""
    path = tmp_path / "empty"
    path.touch()
    source = _source(tmp_path)
    inventory = source.inventory()
    observed = inventory.observe((path,))
    item = observed.items[0]
    info = path.stat()
    if item.identity != (info.st_dev, info.st_ino) or item.allocated_blocks != info.st_blocks:
        raise AssertionError(item)
    partial = replace(observed, items=(replace(item, allocated_bytes=None),))
    if partial.totals.unknown_allocation != 1 or partial.totals.unknown_logical:
        raise AssertionError(partial)
    planner = Planner(inventory, lambda _: Protection("revision", ()))
    manifest = Manifest((Claim(path),), 1, complete=True)
    review = planner.review(manifest, evaluated_ns=7)
    if item.binding is None:
        raise AssertionError(item)
    with pytest.raises(AccessDeniedError):
        planner.recheck(replace(review, membership="bad"), (item.binding,))
    with pytest.raises(AccessDeniedError):
        planner.recheck(replace(review, evaluated_ns=8), (item.binding,))
    different_policy = Planner(source.inventory(path), planner.protections)
    with pytest.raises(AccessDeniedError):
        different_policy.page(review, offset=0, limit=1)
    with pytest.raises(AccessDeniedError):
        different_policy.recheck(review, (item.binding,))


def test_observe_only_review_with_surviving_links(tmp_path: Path) -> None:
    """A retention explanation and known aliases cannot enable an action."""
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.touch()
    os.link(first, second)
    source = _source(tmp_path)
    source.grant = replace(source.grant, rights=frozenset({Right.OBSERVE}))
    planner = Planner(source.inventory(), lambda _: Protection("rev", ("keep",)))
    manifest = Manifest((Claim(first), Claim(second)), 2, complete=True)
    review = planner.review(manifest, evaluated_ns=2)
    if review.execution_enabled or review.totals.versions != 1:
        raise AssertionError(review)
    for item in review.items:
        if set(item.reasons) != {"execution_disabled", "keep", "surviving_links"}:
            raise AssertionError(item)
