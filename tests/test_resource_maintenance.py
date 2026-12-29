# Copyright (c) 2026
"""Transactional purpose erasure against a real, shared SQLite registry."""

from __future__ import annotations

from contextlib import closing
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, cast
from unittest import TestCase

import pytest

from codex_session_gc.cli.resource_commands import ResourceClient
from codex_session_gc.resources.access import AccessDeniedError, Grant, Right
from codex_session_gc.resources.attempts import Intent, Journal, Outcome, State, Target
from codex_session_gc.resources.maintenance import request
from codex_session_gc.resources.registry import Registry, RegistryError, guard, version_id
from codex_session_gc.sqlite_engine import DatabaseError, connect

if TYPE_CHECKING:
    from codex_session_gc.sqlite_engine import Connection

type Object = dict[str, object]
_MARKER = "disposable-🟠-value"
_OLD = "disposable-ascii-value"


def _check(actual: object, expected: object) -> None:
    if actual != expected:
        pytest.fail(f"Expected {expected!r}, got {actual!r}")


def _absent[T: (bytes, str)](marker: T, data: T) -> None:
    if marker in data:
        pytest.fail("Unexpected retained marker")


def _positive(value: object) -> None:
    if not isinstance(value, int) or value <= 0:
        pytest.fail("Expected a positive measurement")


class MaintenanceTest(TestCase):
    """Independent project authorities and a shared file."""

    def setUp(self) -> None:
        """Use fresh data without any implicit filesystem discovery."""
        root = Path(self.enterContext(TemporaryDirectory()))
        work = root / "work"
        work.mkdir()
        service = root / "service"
        service.mkdir()
        self.file = work / "shared"
        self.file.write_bytes(b"shared")
        self.version = version_id(self.file.stat())
        self.registry = Registry.create(service / "registry", ())
        self.grant = Grant("operator", "one", "", frozenset(Right), (work,))
        self.actor = self.registry.provision(self.grant)
        self.other = self.registry.provision(replace(self.grant, actor="hidden", project="two"))
        self.manifest: Object = {
            "request_key": "first",
            "task": "build",
            "group": "outputs",
            "producer": "builder",
            "purpose": _OLD,
            "items": [{"path": str(self.file)}],
        }
        self.annotation: Object = {
            "request_key": "second",
            "version_id": self.version,
            "decision": "annotate",
            "purpose": _MARKER,
        }
        self.receipt = self.registry.request(self.actor, "register", self.manifest)
        self.registry.request(self.actor, "decide", self.annotation)
        self.registry.request(self.other, "register", {**self.manifest, "purpose": "independent"})

    def preview(self, **options: object) -> Object:
        """Reopen between all calls."""
        return request(
            Registry(self.registry.path),
            self.actor,
            "maintenance_preview",
            {"version_id": self.version, **options},
        )

    def apply(self, preview: Object, **options: object) -> Object:
        """Confirm the version and decision explicitly."""
        return request(
            Registry(self.registry.path),
            self.actor,
            "maintenance_apply",
            {
                "version_id": self.version,
                "confirmation": preview["confirmation"],
                "decision": "erase_purpose",
                **options,
            },
        )

    def test_shared(self) -> None:
        """Retain hidden protection and prevent replay across restart and reindex."""
        old = self.preview()
        self.registry.request(
            self.other,
            "decide",
            {"request_key": "keep", "decision": "keep", "version_id": self.version},
        )
        with pytest.raises(RegistryError):
            self.apply(old)
        preview = self.preview()
        _absent("hidden", str(preview))
        _absent(_OLD, str(preview))
        _absent(_MARKER, str(preview))
        result = self.apply(preview)
        _check(result["removed"], 3)
        _check(result["anonymized"], 0)
        _check(result["unknown"], 0)
        _check(result["exclusion_keys"], None)
        _positive(result["sampled_sidecar_growth_bytes"])
        _positive(result["retained_text_bytes"])
        _positive(result["index_text_bytes"])
        _check(result["exclusion_key_bytes"], None)
        with self.registry.transaction() as db:
            db.execute("REINDEX")
        registry = Registry(self.registry.path)
        _check(registry.request(self.actor, "register", self.manifest), self.receipt)
        registry.request(self.actor, "decide", self.annotation)
        _check(self.preview()["stopped"], "nothing_eligible")
        with registry.read() as db:
            _check(
                db.execute("SELECT project,purpose FROM claims ORDER BY project").fetchall(),
                [("one", ""), ("two", "independent")],
            )
            _check(guard(db, self.actor, self.version, self.file).blocked, expected=True)
            _check(db.execute("PRAGMA integrity_check").fetchall(), [("ok",)])
        for path in registry.path.parent.iterdir():
            contents = path.read_bytes()
            _absent(_OLD.encode(), contents)
            _absent(_MARKER.encode(), contents)
            _absent(b"disposable-\\ud83d", contents)
        _check(self.file.read_bytes(), b"shared")
        registry.request(self.actor, "decide", {**self.annotation, "request_key": "third"})
        _check(self.preview()["stopped"], None)

    def test_rights(self) -> None:
        """Refuse an unknown decision, a changed budget and revoked authority."""
        preview = self.preview()
        with pytest.raises(RegistryError):
            self.apply(preview, decision="erase_keep")
        with pytest.raises(RegistryError):
            self.apply(preview, budget_bytes=8 << 20)
        self.registry.revoke(self.actor.actor)
        with pytest.raises(AccessDeniedError):
            self.apply(preview)
        self.actor = self.registry.provision(
            replace(self.grant, rights=frozenset(Right) - {Right.ADMINISTER})
        )
        with pytest.raises(AccessDeniedError):
            self.preview()

    def test_rollback(self) -> None:
        """A late transaction interruption leaves all three marked fields intact."""
        _check(self.preview(budget_bytes=1)["stopped"], "temporary_limit")
        preview = self.preview()
        with self.registry.transaction() as db:
            db.execute("""CREATE TRIGGER stop BEFORE INSERT ON facts BEGIN
                       SELECT RAISE(ABORT,'interrupted'); END""")
        with pytest.raises(DatabaseError, match="interrupted"):
            self.apply(preview)
        with self.registry.transaction() as db:
            db.execute("DROP TRIGGER stop")
            db.execute("REINDEX")
        _check(self.preview()["confirmation"], preview["confirmation"])
        _check(self.apply(preview)["removed"], 3)

    def test_incompatible(self) -> None:
        """A newer registry format refuses the current writer."""
        preview = self.preview()
        with self.registry.transaction() as db:
            db.execute("UPDATE registry_config SET schema_version=schema_version+1")
        with pytest.raises(RegistryError):
            self.apply(preview)
        with closing(connect(self.registry.path)) as db:
            _check(
                db.execute("SELECT purpose FROM claims WHERE project='one'").fetchall(),
                [(_MARKER,)],
            )

    def test_uncertain(self) -> None:
        """A missing receipt blocks dispatch after compaction."""
        parents = tuple((p.stat().st_dev, p.stat().st_ino) for p in reversed(self.file.parents))
        with self.registry.read() as db:
            revision = guard(db, self.actor, self.version, self.file).revision
        target = Target(self.file, self.version, parents, revision)
        intent = Intent("attempt", "worker", "membership", "review", (target,))
        calls: list[Target] = []

        def lost(_db: Connection, item: Target) -> Outcome:
            calls.append(item)
            return Outcome(State.UNCERTAIN, "no receipt")

        journal = Journal(self.registry)
        before = self.preview()
        _check(journal.submit(self.actor, intent, lost).result, "uncertain")
        with pytest.raises(RegistryError):
            self.apply(before)
        self.apply(self.preview())
        with self.registry.transaction() as db:
            db.execute("REINDEX")
        restarted = Journal(Registry(self.registry.path))
        _check(restarted.status(self.actor, "attempt").result, "uncertain")
        retry = replace(intent, operation_id="another")
        _check(restarted.submit(self.actor, retry, lost).result, "refused")
        _check(calls, [target])

    def test_disk_full(self) -> None:
        """Force real page exhaustion after changes, before commit of the receipt."""
        with self.registry.transaction() as db:
            db.execute("CREATE TABLE pressure(data BLOB)")
            db.execute("""CREATE TRIGGER pressure BEFORE INSERT ON facts BEGIN
                         INSERT INTO pressure VALUES(zeroblob(2097152)); END""")
        preview = self.preview()
        with pytest.raises(DatabaseError, match="full"):
            self.apply(preview)
        with self.registry.transaction() as db:
            db.execute("DROP TRIGGER pressure")
            db.execute("DROP TABLE pressure")
        _check(self.preview()["confirmation"], preview["confirmation"])
        _check(self.apply(preview)["removed"], 3)

    def test_wal(self) -> None:
        """An old reader retains purpose and WAL pages after logical erasure."""
        path = self.registry.path
        with closing(connect(path)) as reader:
            _check(reader.execute("PRAGMA journal_mode=WAL").fetchall(), [("wal",)])
            reader.execute("BEGIN")
            reader.execute("SELECT count(*) FROM claims").fetchall()
            self.registry.request(
                self.actor,
                "decide",
                {**self.annotation, "request_key": "wal", "purpose": "wal-retained"},
            )
            reader.rollback()
            reader.execute("BEGIN")
            query = "SELECT purpose FROM claims WHERE project='one'"
            _check(reader.execute(query).fetchall(), [("wal-retained",)])
            usage = request(self.registry, self.actor, "maintenance_usage", {})
            _positive(usage["wal_bytes"])
            _check(usage["journal_mode"], "wal")
            self.apply(self.preview())
            _check(reader.execute(query).fetchall(), [("wal-retained",)])
            _check(
                b"wal-retained" in path.with_name(path.name + "-wal").read_bytes(), expected=True
            )
            _check(self.preview()["stopped"], "nothing_eligible")

    def test_limit(self) -> None:
        """Oversized scope stops before any write, even with a previous approval."""
        preview = self.preview()
        data = {**self.manifest, "request_key": "many", "items": [{"path": str(self.file)}] * 100}
        self.registry.request(self.actor, "register", data)
        result = self.apply(preview)
        _check(result["stopped"], "selection_limit")
        _check(result["removed"], 0)
        _check(result["unknown"], 1)
        _check(result["confirmation"], None)

    def test_sql_limit(self) -> None:
        """Avoid unbounded additional work from a trigger, with no partial erasure."""
        with self.registry.transaction() as db:
            db.execute("""CREATE TRIGGER expensive BEFORE INSERT ON facts BEGIN
                        SELECT sum(n) FROM (WITH RECURSIVE tally(n) AS (
                          VALUES(0) UNION ALL SELECT n+1 FROM tally WHERE n<1000000
                        ) SELECT n FROM tally); END""")
        preview = self.preview()
        with pytest.raises(RegistryError, match="SQL work limit"):
            self.apply(preview)
        _check(self.preview()["confirmation"], preview["confirmation"])

    def test_scope(self) -> None:
        """Neither a foreign version nor a narrower root grants preview or erasure."""
        preview = self.preview()
        subroot = self.file.parent / "narrow"
        subroot.mkdir()
        self.actor = self.registry.provision(replace(self.grant, roots=(subroot,)))
        with pytest.raises(AccessDeniedError):
            self.preview()
        with pytest.raises(AccessDeniedError):
            self.apply(preview)
        self.actor = self.registry.provision(replace(self.grant, project="third"))
        with pytest.raises(AccessDeniedError):
            self.preview()

    def test_private_session_receipts(self) -> None:
        """A same-project actor cannot infer private work from usage or scoped replies."""
        private = self.registry.provision(
            replace(self.grant, actor="restricted", sessions=frozenset({"private"}))
        )
        secret = self.file.with_name("private")
        secret.touch()
        before = request(self.registry, self.actor, "maintenance_usage", {})
        approved = self.preview()
        data = {
            **self.manifest,
            "request_key": "private-registration",
            "items": [{"path": str(secret), "session": "private"}],
        }
        self.registry.request(private, "register", data)
        self.registry.request(private, "register", data)
        with pytest.raises(RegistryError):
            self.registry.request(private, "register", {**data, "purpose": "changed"})
        with pytest.raises(AccessDeniedError):
            self.preview(version_id=version_id(secret.stat()))
        scoped = request(
            self.registry, self.actor, "maintenance_usage", {"version_id": self.version}
        )
        after = request(self.registry, self.actor, "maintenance_usage", {})
        _check(scoped["primary_text_bytes"], approved["primary_text_bytes"])
        _check(scoped["index_text_bytes"], approved["index_text_bytes"])
        for report in (before, after, approved, scoped, self.preview(), self.apply(approved)):
            _check(report["storage_scope"], "registry")
            _check(report["exclusion_reason"], "unscoped_receipts")
            _check(report["exclusion_keys"], None)
            _check(report["exclusion_key_bytes"], None)
            _check(report["exclusions_complete"], expected=False)
            _check(report["fingerprint_bytes_per_receipt"], 64)
            _absent("private", str(report))

    def test_large_registry(self) -> None:
        """A small erasure in a large registry fails before changing any field."""
        preview = self.preview()
        tiny = self.file.with_name("tiny")
        tiny.write_bytes(b"1")
        client = ResourceClient(self.registry, self.actor)
        manifest = {
            **self.manifest,
            "request_key": "tiny",
            "purpose": "short",
            "items": [{"path": str(tiny)}],
        }
        receipt = client.request("register", manifest)
        tiny_version = version_id(tiny.stat())
        tiny_preview = client.request("maintenance_preview", {"version_id": tiny_version})
        _check(tiny_preview["disposable_text_bytes"], 23)
        _check(tiny_preview["stopped"], None)
        with self.registry.read() as db:
            before_facts = db.execute(
                "SELECT event_key,detail FROM facts WHERE project=? AND version_id=? ORDER BY seq",
                (self.actor.project, tiny_version),
            ).fetchall()
        with self.registry.transaction() as db:
            db.execute("CREATE TABLE ballast(data BLOB)")
            db.execute("INSERT INTO ballast VALUES(zeroblob(?))", (64 << 20,))
        result = self.apply(preview)
        _check(result["stopped"], "journal_limit")
        _check(result["removed"], 0)
        _check(result["journal_page_limit"], 15844)
        _check(result["page_size"], 4096)
        _check(self.preview()["stopped"], "journal_limit")
        limited = client.request("maintenance_preview", {"version_id": tiny_version})
        _check(limited["disposable_text_bytes"], 23)
        _check(limited["stopped"], "journal_limit")
        _check(limited["confirmation"], None)
        _check(limited["journal_reserve_limit_bytes"], 64 << 20)
        if cast("int", limited["journal_reserve_bytes"]) <= cast(
            "int", limited["journal_reserve_limit_bytes"]
        ):
            pytest.fail("Expected the calculated reserve to exceed its limit")
        _check(limited["temporary_peak_bytes"], None)
        refused = client.request(
            "maintenance_apply",
            {
                "version_id": tiny_version,
                "decision": "erase_purpose",
                "confirmation": tiny_preview["confirmation"],
            },
        )
        _check(refused["stopped"], "journal_limit")
        _check(refused["removed"], 0)
        _check(client.request("register", manifest), receipt)
        _check(tiny.read_bytes(), b"1")
        with self.registry.read() as db:
            _check(
                db.execute(
                    "SELECT event_key,detail FROM facts WHERE project=? AND version_id=? "
                    "ORDER BY seq",
                    (self.actor.project, tiny_version),
                ).fetchall(),
                before_facts,
            )
            _check(
                db.execute(
                    "SELECT purpose FROM claims WHERE version_id=?", (tiny_version,)
                ).fetchone(),
                ("short",),
            )
            _check(
                db.execute(
                    "SELECT purpose FROM claims WHERE project='one' AND version_id=?",
                    (self.version,),
                ).fetchall(),
                [(_MARKER,)],
            )
