# Copyright (c) 2026
"""Exercise durable registry transactions with counted, synthetic executor outcomes."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, replace
from threading import Barrier
from typing import TYPE_CHECKING

import pytest

from codex_session_gc.resources.access import AccessDeniedError, Grant, Right
from codex_session_gc.resources.attempts import (
    Intent,
    Journal,
    JournalError,
    Outcome,
    State,
    Target,
)
from codex_session_gc.resources.registry import Registry, guard, mark_removed, version_id
from codex_session_gc.sqlite_engine import OperationalError

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from codex_session_gc.resources.access import AccessContext
    from codex_session_gc.sqlite_engine import Connection

_CONFIRMED = Outcome(State.CONFIRMED, "executor-receipt")
_LOST = Outcome(State.UNCERTAIN, "reply-lost")
_REFUSED = Outcome(State.REFUSED, "no-effect")


@dataclass
class Trial:
    """An isolated on-disk registry and independently recorded calls."""

    registry: Registry
    context: AccessContext
    intent: Intent
    calls: list[Target]

    def worker(self, _db: Connection, target: Target) -> Outcome:
        """Count requests independently of the journal."""
        self.calls.append(target)
        return _CONFIRMED

    def reopen(self) -> Journal:
        """Drop all client state."""
        return Journal(Registry(self.registry.path))


@pytest.fixture
def trial(tmp_path: Path) -> Trial:
    """Register three controlled files outside the registry service directory."""
    service = tmp_path / "service"
    service.mkdir()
    work = tmp_path / "project"
    work.mkdir()
    registry = Registry.create(service / "registry", ())
    context = registry.provision(Grant("actor", "project", "", frozenset(Right), (work,)))
    files = [work / name for name in ("one", "two", "three")]
    for path in files:
        path.touch()
    registry.request(
        context,
        "register",
        {
            "request_key": "input",
            "group": "example",
            "task": "job",
            "producer": "tool",
            "purpose": "temporary",
            "items": [{"path": str(path)} for path in files],
        },
    )
    parents = tuple((p.stat().st_dev, p.stat().st_ino) for p in reversed(files[0].parents))
    with registry.read() as db:
        versions = ((path, version_id(path.stat())) for path in files)
        targets = tuple(
            Target(path, key, parents, guard(db, context, key, path).revision)
            for path, key in versions
        )
    return Trial(registry, context, Intent("operation", "executor", "group", "review", targets), [])


def test_disconnect_and_reconcile(trial: Trial) -> None:
    """A new occupant or a lost reply cannot resolve the original reservation."""
    context, intent = trial.context, trial.intent
    first, second, third = intent.targets

    def interrupt(db: Connection, target: Target) -> Outcome:
        result = trial.worker(db, target)
        if target == second:
            raise ConnectionError
        return result

    with pytest.raises(ConnectionError):
        trial.reopen().submit(context, intent, interrupt)
    second.path.rename(second.path.with_suffix(".old"))
    second.path.write_text("replacement")
    journal = trial.reopen()
    page = journal.status(context, "operation")
    if page.result != "partial" or [item.state for item in page.items] != [
        State.CONFIRMED,
        State.UNCERTAIN,
        State.UNATTEMPTED,
    ]:
        raise AssertionError(page)
    if journal.submit(context, intent, trial.worker) != page:
        raise AssertionError
    other = replace(intent, operation_id="other", targets=(second,))
    if journal.submit(context, other, trial.worker).result != "refused":
        raise AssertionError
    for _ in range(2):
        with pytest.raises(AccessDeniedError):
            journal.reconcile(context, "operation", 1, third.version_id, _CONFIRMED)
        result = journal.reconcile(context, "operation", 1, second.version_id, _CONFIRMED)
        if result.items[0].state != State.CONFIRMED:
            raise AssertionError
    if trial.calls != [first, second] or second.path.read_text() != "replacement":
        raise AssertionError


def test_binding_and_rights(trial: Trial) -> None:
    """Changes in review, authority or membership cannot reuse a submission."""
    context, intent = trial.context, trial.intent
    journal = trial.reopen()
    journal.submit(context, intent, trial.worker)
    first, *rest = intent.targets
    for changed in (
        replace(intent, executor="other"),
        replace(intent, membership="other"),
        replace(intent, revision="other"),
        replace(intent, targets=tuple(rest)),
        replace(intent, targets=(replace(first, path=first.path.with_suffix(".new")), *rest)),
        replace(intent, targets=tuple(reversed(intent.targets))),
    ):
        with pytest.raises(JournalError):
            journal.submit(context, changed, trial.worker)
    grant = Grant("actor", "project", "", frozenset(Right), (first.path.parent,))
    new = trial.registry.provision(grant)
    with pytest.raises(JournalError):
        journal.submit(new, intent, trial.worker)
    foreign = trial.registry.provision(replace(grant, actor="foreign", project="foreign"))
    observer = trial.registry.provision(
        replace(grant, actor="reader", rights=frozenset({Right.OBSERVE}))
    )
    page = journal.status(observer, "operation", limit=1)
    if page.next_offset != 1 or len(page.items) != 1:
        raise AssertionError
    with pytest.raises(AccessDeniedError):
        journal.reconcile(observer, "operation", 0, first.version_id, _CONFIRMED)
    with pytest.raises(JournalError):
        journal.status(new, "operation", limit=101)
    trial.registry.revoke("reader")
    for denied in (context, foreign, observer):
        with pytest.raises(AccessDeniedError):
            journal.status(denied, "operation", offset=1)
        with pytest.raises(AccessDeniedError):
            journal.reconcile(denied, "operation", 0, first.version_id, _CONFIRMED)
    if trial.calls != list(intent.targets):
        raise AssertionError


@pytest.mark.parametrize("same_id", [True, False])
def test_concurrent_submissions(trial: Trial, *, same_id: bool) -> None:
    """Identical submissions and competing operation IDs request one effect."""
    start = Barrier(2)

    def submit(key: str) -> None:
        journal = trial.reopen()
        start.wait(timeout=10)
        journal.submit(trial.context, replace(trial.intent, operation_id=key), trial.worker)

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(submit, ("operation", "operation" if same_id else "other")))
    if sorted(trial.calls, key=lambda t: t.path) != sorted(
        trial.intent.targets, key=lambda t: t.path
    ):
        raise AssertionError


def test_reservation_survives_maintenance(trial: Trial) -> None:
    """An incompatible writer cannot release an unresolved entry."""
    context, intent = trial.context, trial.intent
    first = intent.targets[0]

    def lost(db: Connection, target: Target) -> Outcome:
        trial.worker(db, target)
        return _LOST

    trial.reopen().submit(context, intent, lost)
    other = replace(intent, operation_id="other", targets=(first,))
    with trial.registry.transaction() as db:
        db.execute("ALTER TABLE attempt_operation ADD COLUMN observed_at TEXT")
        db.execute("UPDATE attempt_format SET version=2")
    with pytest.raises(JournalError):
        trial.reopen().submit(context, other, trial.worker)
    with trial.registry.transaction() as db:
        db.execute("ALTER TABLE attempt_operation DROP COLUMN observed_at")
        db.execute("UPDATE attempt_format SET version=1")
        db.execute("REINDEX")
    journal = trial.reopen()
    if journal.submit(context, other, trial.worker).result != "refused":
        raise AssertionError
    journal.reconcile(context, "operation", 0, first.version_id, _REFUSED)
    journal.submit(context, replace(other, operation_id="fresh"), trial.worker)
    if trial.calls != [first, first]:
        raise AssertionError
    with trial.registry.read() as db:
        row = db.execute("SELECT actor,prior_evidence FROM attempt_reconciliation").fetchone()
        if row != ("actor", "reply-lost"):
            raise AssertionError


def test_busy_and_exhausted(trial: Trial, monkeypatch: pytest.MonkeyPatch) -> None:
    """Neither a competing writer nor a full database permits dispatch."""
    registry = trial.registry
    journal = Journal(registry)
    transaction = registry.transaction
    with transaction(), pytest.raises(OperationalError, match="locked"):
        journal.submit(trial.context, trial.intent, trial.worker)

    @contextmanager
    def full() -> Iterator[Connection]:
        with transaction() as db:
            db.execute("PRAGMA max_page_count=1").fetchone()
            yield db

    monkeypatch.setattr(registry, "transaction", full)
    with pytest.raises(OperationalError, match="full"):
        journal.submit(trial.context, trial.intent, trial.worker)
    with pytest.raises(AccessDeniedError):
        trial.reopen().status(trial.context, "operation")
    if trial.calls:
        raise AssertionError


@pytest.mark.parametrize(
    ("commit", "after", "expected"),
    [
        (1, False, None),
        (1, True, State.UNATTEMPTED),
        (2, False, State.UNATTEMPTED),
        (2, True, State.UNCERTAIN),
        (3, False, State.UNCERTAIN),
        (3, True, State.CONFIRMED),
    ],
)
def test_lost_commit(
    trial: Trial,
    monkeypatch: pytest.MonkeyPatch,
    commit: int,
    expected: State | None,
    *,
    after: bool,
) -> None:
    """Interrupt both sides of the intent, reservation and result commits."""
    registry = trial.registry
    transaction = registry.transaction
    number = 0

    @contextmanager
    def interrupted() -> Iterator[Connection]:
        nonlocal number
        number += 1
        with transaction() as db:
            yield db
            if number == commit and not after:
                raise ConnectionError
        if number == commit:
            raise ConnectionError

    monkeypatch.setattr(registry, "transaction", interrupted)
    with pytest.raises(ConnectionError):
        Journal(registry).submit(trial.context, trial.intent, trial.worker)
    journal = trial.reopen()
    if expected is None:
        with pytest.raises(AccessDeniedError):
            journal.status(trial.context, "operation")
    else:
        page = journal.submit(trial.context, trial.intent, trial.worker)
        if [item.state for item in page.items] != [expected, State.UNATTEMPTED, State.UNATTEMPTED]:
            raise AssertionError(page)
    receipt_commit = 3
    if len(trial.calls) != int(commit == receipt_commit):
        raise AssertionError


def test_stale_decision(trial: Trial) -> None:
    """A later decision refuses only that version before the worker runs."""
    first, second, third = trial.intent.targets
    trial.registry.request(
        trial.context,
        "decide",
        {"request_key": "keep", "decision": "keep", "version_id": second.version_id},
    )
    page = trial.reopen().submit(trial.context, trial.intent, trial.worker)
    if trial.calls != [first, third] or page.items[1].state != State.REFUSED:
        raise AssertionError(page)


def test_reconciliation_before_dispatch(trial: Trial, monkeypatch: pytest.MonkeyPatch) -> None:
    """A settled reservation cannot race the original caller into invoking its worker."""
    registry = trial.registry
    transaction = registry.transaction
    number = 0
    reservation = 2
    first = trial.intent.targets[0]

    @contextmanager
    def race() -> Iterator[Connection]:
        nonlocal number
        number += 1
        with transaction() as db:
            yield db
        if number == reservation:
            trial.reopen().reconcile(trial.context, "operation", 0, first.version_id, _REFUSED)

    monkeypatch.setattr(registry, "transaction", race)
    page = Journal(registry).submit(trial.context, trial.intent, trial.worker)
    if page.items[0].state != State.REFUSED or trial.calls:
        raise AssertionError


def test_rollback_and_missing_evidence(trial: Trial) -> None:
    """A rollback cannot turn an uncertain item into proof of an effect."""
    journal = trial.reopen()
    context, intent = trial.context, trial.intent
    first = intent.targets[0]

    def interrupt(_db: Connection, _target: Target) -> Outcome:
        raise ConnectionError

    with pytest.raises(ConnectionError):
        journal.submit(context, intent, interrupt)
    with trial.registry.transaction() as db:
        db.execute("UPDATE attempt_item SET state='confirmed',evidence='temporary' WHERE ordinal=0")
        db.rollback()
    if trial.reopen().status(context, "operation").result != "uncertain":
        raise AssertionError
    with pytest.raises(JournalError):
        journal.reconcile(context, "operation", 0, first.version_id, Outcome(State.CONFIRMED, ""))
    if (
        journal.submit(
            context, replace(intent, operation_id="other", targets=(first,)), trial.worker
        ).result
        != "refused"
        or trial.calls
    ):
        raise AssertionError


def test_unregistered_address(trial: Trial) -> None:
    """Reject a spliced name before reserving or dispatching even the first item."""
    first, second, third = trial.intent.targets
    invalid = replace(trial.intent, targets=(first, replace(second, path=third.path)))
    with pytest.raises(AccessDeniedError):
        trial.reopen().submit(trial.context, invalid, trial.worker)
    with pytest.raises(AccessDeniedError):
        trial.reopen().status(trial.context, invalid.operation_id)
    if trial.calls:
        raise AssertionError
    if trial.reopen().submit(trial.context, trial.intent, trial.worker).result != "confirmed":
        raise AssertionError


def test_rolled_back_removal(trial: Trial) -> None:
    """Retain the acquisition block through worker rollback and reconciliation."""
    first = trial.intent.targets[0]
    intent = replace(trial.intent, targets=(first,))
    context = trial.context

    def interrupted(db: Connection, target: Target) -> Outcome:
        trial.worker(db, target)
        target.path.rename(target.path.with_suffix(".retired"))
        mark_removed(db, context, target.version_id, target.path)
        raise ConnectionError

    with pytest.raises(ConnectionError):
        trial.reopen().submit(context, intent, interrupted)
    ledger = trial.reopen()
    for state in (State.UNCERTAIN, State.CONFIRMED):
        if ledger.status(context, intent.operation_id).items[0].state != state:
            raise AssertionError
        with trial.registry.read() as db:
            retired = "removed" in guard(db, context, first.version_id, first.path).reasons
            if retired != (state is State.CONFIRMED):
                raise AssertionError
        with pytest.raises(AccessDeniedError):
            trial.registry.request(
                context,
                "decide",
                {
                    "request_key": f"use-{state}",
                    "decision": "use",
                    "version_id": first.version_id,
                    "task": "new-job",
                },
            )
        if state is State.UNCERTAIN:
            ledger.reconcile(context, intent.operation_id, 0, first.version_id, _CONFIRMED)
    if trial.calls != [first]:
        raise AssertionError


def test_dispatch_scope(trial: Trial) -> None:
    """Only the current worker's exact removal sees its own reservation as clear."""
    context = trial.context
    first, second, _ = trial.intent.targets

    def pending(db: Connection, target: Target) -> Outcome:
        trial.worker(db, target)
        return _LOST

    trial.reopen().submit(context, trial.intent, pending)

    def run(db: Connection, target: Target) -> Outcome:
        if guard(db, context, target.version_id, target.path).blocked:
            raise AssertionError
        if not guard(db, context, target.version_id, target.path, right=Right.OBSERVE).blocked:
            raise AssertionError
        if not guard(db, context, first.version_id, first.path).blocked:
            raise AssertionError
        mark_removed(db, context, target.version_id, target.path)
        return trial.worker(db, target)

    narrow = replace(trial.intent, operation_id="next", targets=(second,))
    page = trial.reopen().submit(context, narrow, run)
    if trial.calls != [first, second] or page.result != "confirmed":
        raise AssertionError


def test_revoked_after_reservation(trial: Trial, monkeypatch: pytest.MonkeyPatch) -> None:
    """Recheck the grant after committing the reservation and on later recovery."""
    registry = trial.registry
    context = trial.context
    first = trial.intent.targets[0]
    transaction = registry.transaction
    number = 0
    reservation = 2

    @contextmanager
    def revoke() -> Iterator[Connection]:
        nonlocal number
        number += 1
        with transaction() as db:
            yield db
        if number == reservation:
            Registry(registry.path).revoke(context.actor)

    monkeypatch.setattr(registry, "transaction", revoke)
    with pytest.raises(AccessDeniedError):
        Journal(registry).submit(context, trial.intent, trial.worker)
    if trial.calls:
        raise AssertionError
    journal = trial.reopen()
    hidden = registry.provision(
        Grant("hidden", context.project, "", frozenset(Right), (registry.path.parent,))
    )
    for denied in (context, hidden):
        with pytest.raises(AccessDeniedError):
            journal.status(denied, "operation")
        with pytest.raises(AccessDeniedError):
            journal.reconcile(denied, "operation", 0, first.version_id, _REFUSED)
    admin = registry.provision(
        Grant("admin", context.project, "", frozenset(Right), (first.path.parent,))
    )
    if journal.status(admin, "operation").result != "uncertain":
        raise AssertionError
    journal.reconcile(admin, "operation", 0, first.version_id, _REFUSED)
    with registry.read() as db:
        if guard(db, admin, first.version_id, first.path).blocked:
            raise AssertionError


def test_verify_in_transaction(trial: Trial) -> None:
    """Consult receipts only after visibility checks and fail closed on verification errors."""
    first, second, _ = trial.intent.targets
    context = trial.context
    journal = trial.reopen()
    journal.submit(context, trial.intent, lambda _db, _target: _LOST)
    checked = []

    def verify(db: Connection) -> Outcome:
        checked.append(first)
        if not guard(db, context, first.version_id, first.path).blocked:
            raise AssertionError
        return _CONFIRMED

    with pytest.raises(AccessDeniedError):
        journal.reconcile_verified(context, "operation", 0, second.version_id, verify)
    with pytest.raises(JournalError):
        journal.reconcile_verified(context, "operation", 0, first.version_id, lambda _db: _LOST)
    if journal.status(context, "operation").result != "uncertain" or checked:
        raise AssertionError
    result = journal.reconcile_verified(context, "operation", 0, first.version_id, verify)
    if checked != [first] or result.items[0].state != State.CONFIRMED:
        raise AssertionError


def test_fresh_precheck(trial: Trial) -> None:
    """Preparation sees committed intent with no write lock and never runs on replay."""
    checked: list[Target] = []

    def prepare(target: Target) -> None:
        with trial.registry.transaction() as db:
            if guard(db, trial.context, target.version_id, target.path).blocked:
                raise AssertionError
        page = trial.reopen().status(trial.context, trial.intent.operation_id)
        if page.items[len(checked)].state != State.UNATTEMPTED:
            raise AssertionError
        checked.append(target)

    for _ in range(2):
        trial.reopen().submit(trial.context, trial.intent, trial.worker, precheck=prepare)
    if checked != list(trial.intent.targets) or trial.calls != checked:
        raise AssertionError


def test_failed_precheck(trial: Trial) -> None:
    """Leave failed and later targets untouched without retrying a disconnected attempt."""
    first, second, _ = trial.intent.targets
    checked: list[Target] = []

    def prepare(target: Target) -> None:
        checked.append(target)
        if target == second:
            raise FileNotFoundError

    with pytest.raises(FileNotFoundError):
        trial.reopen().submit(trial.context, trial.intent, trial.worker, precheck=prepare)
    page = trial.reopen().submit(trial.context, trial.intent, trial.worker, precheck=prepare)
    if (
        trial.calls != [first]
        or checked != [first, second]
        or any(item.state != State.UNATTEMPTED for item in page.items[1:])
    ):
        raise AssertionError


def test_precheck_revocation(trial: Trial) -> None:
    """An initial or intervening loss of authority prevents the worker from running."""
    checked: list[Target] = []

    def prepare(target: Target) -> None:
        checked.append(target)
        trial.registry.revoke(trial.context.actor)

    for _ in range(2):
        with pytest.raises(AccessDeniedError):
            trial.reopen().submit(trial.context, trial.intent, trial.worker, precheck=prepare)
    if checked != [trial.intent.targets[0]] or trial.calls:
        raise AssertionError
