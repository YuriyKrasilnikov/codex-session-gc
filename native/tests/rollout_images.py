"""Isolated rollout-image ownership checks through the closed-work dispatch protocol."""

from __future__ import annotations

import fcntl
import importlib.util
import json
import os
import tempfile
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing, contextmanager
from multiprocessing import get_context
from pathlib import Path

import pysqlite3 as sqlite3

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location(
    "closed_work_batch", ROOT / "native/helper/tests/closed_work_batch.py"
)
batch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(batch)
semantic = batch.s

# Independent fixture values for migration 1 and BLAKE3("abc").
CHECKSUM = bytes.fromhex(
    "f30dc4653d0c9459860a6180a3baf4609db27066e64bc85faf2e83357ecbbc0d"
    "a3175a8c92693ec052453b2a124544a5"
)
DIGEST = "6437b3ac38465133ffb63b75273a8db548c558465d79db03fd359c6cd5bd9d85"
SCHEMA = """
CREATE TABLE images (
    digest TEXT PRIMARY KEY NOT NULL,
    bytes BLOB NOT NULL
);
CREATE TABLE image_owners (
    thread_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    digest TEXT NOT NULL REFERENCES images(digest),
    PRIMARY KEY (thread_id, session_id, digest)
) WITHOUT ROWID;
CREATE INDEX image_owners_by_digest ON image_owners(digest);
CREATE TRIGGER delete_unowned_image AFTER DELETE ON image_owners
WHEN NOT EXISTS (SELECT 1 FROM image_owners WHERE digest = OLD.digest)
BEGIN
    DELETE FROM images WHERE digest = OLD.digest;
END;
"""

WAL_DAMAGE = (
    "wal-short",
    "wal-surplus",
    "wal-torn-shm",
    "wal-bad-page-size",
    "wal-bad-salt",
    "wal-bad-commit",
    "wal-zero-page",
    "wal-zero-count",
    "wal-bad-final-checksum",
)
WAL_CASES = (
    "wal-idle",
    "wal-wide-pages",
    "wal-selected",
    "wal-busy",
    "wal-empty",
    "wal-truncate",
    "wal-rotated",
    "wal-orphan",
    "wal-orphan-damaged",
    "wal-recovered-tail",
    *WAL_DAMAGE,
    "wal-shm-alias",
    "wal-permissions",
)
WAL_BARRIERS = (
    "wal-handoff",
    "wal-handoff-damaged",
    "wal-closed-held",
    "wal-scan",
    "wal-publisher",
    "wal-held",
    "wal-peer-exit",
    "wal-peer-early",
    "wal-replaced",
    "wal-shm-replaced",
    "wal-db-replaced",
    "wal-error",
    "wal-cancel",
)


def create_store(path, migrations, owners, case):
    path.parent.mkdir(mode=0o700)
    path.touch(mode=0o600)
    with semantic.sqlite_context(path) as db:
        if case == "wal-wide-pages":
            db.execute("PRAGMA page_size=65536")
        if case in {
            "unrelated-wal",
            "last-wal",
            "wal-handoff",
            "wal-handoff-damaged",
            "wal-closed-held",
        }:
            assert db.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
        db.execute(migrations)
        db.executescript(SCHEMA)
        db.execute(
            "INSERT INTO _sqlx_migrations(version,description,success,checksum,execution_time) "
            "VALUES(1,'images',1,?,1)",
            [b"wrong" if case == "checksum" else CHECKSUM],
        )
        if owners and case != "missing-image":
            db.execute("INSERT INTO images VALUES (?,?)", (DIGEST, b"abc"))
        db.executemany(
            "INSERT INTO image_owners VALUES(?,?,?)",
            [(thread, session, DIGEST) for thread, session in owners],
        )
        if case == "schema":
            db.execute("DROP TRIGGER delete_unowned_image")
        if case == "wal-scan":
            db.execute(
                """WITH RECURSIVE n(i) AS (VALUES(1) UNION ALL SELECT i+1 FROM n WHERE i<120000)
                   INSERT INTO image_owners
                   SELECT printf('%08x-0000-4000-8000-%012x',i,i), ?, ? FROM n""",
                (owners[0][1], DIGEST),
            )
            assert db.execute("SELECT COUNT(*) FROM image_owners").fetchone() == (120001,)


def snapshot(path):
    if not path.parent.exists():
        return None
    files = {p.name: p.read_bytes() for p in path.parent.iterdir()}
    rows = None
    if path.exists() and files[path.name].startswith(b"SQLite format 3"):
        with semantic.sqlite_context(f"{path.as_uri()}?immutable=1&mode=ro", uri=True) as db:
            rows = image_owners(db)
    return files, rows


def writer_excluded(home):
    with (home / "thread-writer-locks/.coordination.lock").open("rb") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        raise AssertionError("connected writer could enter during effects")


@contextmanager
def paused(directory, dispatch, point):
    control = directory / "control"
    control.mkdir()
    dispatch[0]["fixture_control"] = {
        "point": point,
        "action": "wait",
        "directory": str(control),
    }
    with ThreadPoolExecutor(max_workers=1) as executor:
        pending = executor.submit(semantic.dispatch, *dispatch)
        deadline = time.monotonic() + 25
        try:
            ready = control / "ready"
            while not ready.exists() or ready.read_text() != point:
                if pending.done():
                    raise AssertionError(pending.result())
                assert time.monotonic() < deadline
                time.sleep(0.01)
            yield pending
        finally:
            (control / "continue").touch()


def image_owners(db):
    return db.execute(
        "SELECT thread_id, session_id, digest FROM image_owners ORDER BY 1,2,3"
    ).fetchall()


def wal_peer(path):
    db = sqlite3.connect(path, timeout=0.1, isolation_level=None)
    assert db.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
    db.execute("PRAGMA wal_autocheckpoint=0")
    return db


def abandon_owner(path, child, earlier_commit):
    """Exit without close after publishing a real owner only to the WAL."""
    db = wal_peer(path)
    if earlier_commit:
        db.execute("UPDATE _sqlx_migrations SET execution_time=2")
    db.execute("INSERT INTO image_owners VALUES(?,?,?)", (child, child, DIGEST))
    assert (child, child, DIGEST) in image_owners(db)
    os._exit(0)


def abandoned_wal(path, child, case):
    process = get_context("spawn").Process(
        target=abandon_owner, args=(path, child, case == "wal-recovered-tail")
    )
    with closing(process) as writer:
        writer.start()
        writer.join(timeout=15)
        if writer.is_alive():
            writer.kill()
            writer.join(timeout=5)
        assert writer.exitcode == 0
    wal = path.with_name(path.name + "-wal")
    assert wal.stat().st_size > 32
    assert path.with_name(path.name + "-shm").exists()
    if case in {"wal-orphan-damaged", "wal-handoff-damaged", "wal-recovered-tail"}:
        with wal.open("r+b") as stream:
            # Change a checksum byte in the first frame or final owner commit.
            if case == "wal-recovered-tail":
                stream.seek(-int.from_bytes(os.pread(stream.fileno(), 4, 8)) - 8, os.SEEK_END)
            else:
                stream.seek(32 + 16)
            original = stream.read(1)
            stream.seek(-1, os.SEEK_CUR)
            stream.write(bytes([original[0] ^ 1]))


def orphan_case(directory, path, dispatch, child, case):
    if case in {"wal-handoff", "wal-handoff-damaged"}:
        assert list(path.parent.iterdir()) == [path] and path.read_bytes()[18:20] == bytes([2, 2])
        with paused(directory, dispatch, "image_handoff") as pending:
            abandoned_wal(path, child, case)
            before = snapshot(path)
        outcome = pending.result(timeout=30)
    else:
        abandoned_wal(path, child, case)
        before = snapshot(path)
        outcome = semantic.dispatch(*dispatch)
    assert snapshot(path) == before
    assert (child, child, DIGEST) not in before[1]
    with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro&readonly_shm=1", uri=True)) as db:
        assert ((child, child, DIGEST) in image_owners(db)) == (not case.endswith("-damaged"))
    return outcome


def cancel_at_snapshot(directory, dispatch):
    control = directory / "control"
    control.mkdir()
    request, aid, uid, payload = dispatch
    request["fixture_control"] = {
        "point": "image_snapshot",
        "action": "wait",
        "directory": str(control),
    }
    journal = semantic.j
    receipt = Path(request["journal"])
    binding = semantic.launch.LaunchBinding(
        receipt, aid, journal.LaunchId(uuid.uuid4()), 1, journal.LaunchPurpose.APPLY
    )
    result = semantic.one_shot.dispatch_once(
        binding,
        semantic.transport.ChildCommand(semantic.BIN, (), os.environ),
        uid,
        journal.Payload(
            "application/vnd.codex-session-gc.legacy-native-request+json",
            1,
            json.dumps(request, separators=(",", ":")).encode(),
        ),
        payload,
        deadline_seconds=5,
    )
    assert (control / "ready").read_text() == "image_snapshot"
    assert result.status == journal.TerminalKind.UNKNOWN and result.reply is None, result
    assert result.reaped and result.terminal_recorded and result.closure_recorded, result
    assert "deadline" in result.detail, result
    (attempt,) = journal.inspect(receipt)
    assert attempt.units[0].terminal_kind == journal.TerminalKind.UNKNOWN
    assert attempt.launches[-1].status == journal.LaunchStatus.CLOSED
    return {"status": result.status.value, "detail": result.detail}


def check_writer_exclusion(peer):
    try:
        peer.execute("BEGIN IMMEDIATE")
    except sqlite3.OperationalError as error:
        assert "locked" in str(error), error
    else:
        raise AssertionError("image writer entered before cleanup released the snapshot")


def bytes_at(stream):
    return os.pread(stream.fileno(), os.fstat(stream.fileno()).st_size, 0)


@contextmanager
def wal_damage(case, streams, page):
    damaged = streams["-shm" if case == "wal-torn-shm" else "-wal"]
    original = bytes_at(damaged)
    size = len(original)
    try:
        if case == "wal-short":
            damaged.truncate(size - 1)
        elif case == "wal-surplus":
            os.pwrite(damaged.fileno(), b"x", size)
        elif case in {"wal-zero-page", "wal-zero-count"}:
            final_frame = size - (page + 24)
            index = bytes_at(streams["-shm"])
            assert index[:48] == index[48:96]
            frames = int.from_bytes(index[16:20], "little")
            assert frames > 0 and size == 32 + frames * (page + 24)
            assert int.from_bytes(original[final_frame : final_frame + 4], "big") > 0
            committed = int.from_bytes(original[final_frame + 4 : final_frame + 8], "big")
            assert committed == int.from_bytes(index[20:24], "little") > 0
            offset = final_frame if case == "wal-zero-page" else final_frame + 4
            assert os.pwrite(damaged.fileno(), bytes(4), offset) == 4
        else:
            # Disturb one stored field. SQLite produces the original checksums.
            final_frame = size - (page + 24)
            offset = {
                "wal-torn-shm": 0,
                "wal-bad-page-size": 8,
                "wal-bad-salt": 16,
                "wal-bad-commit": final_frame + 4,
                "wal-bad-final-checksum": final_frame + 16,
            }[case]
            os.pwrite(damaged.fileno(), bytes([original[offset] ^ 1]), offset)
        assert bytes_at(damaged) != original
        yield
    finally:
        os.pwrite(damaged.fileno(), original, 0)
        damaged.truncate(size)


def wal_barrier(directory, dispatch, case, peer, streams):
    point = {"wal-held": "after_physical", "wal-scan": "image_scan_deadline"}.get(
        case, "image_snapshot"
    )
    replacement = None
    with paused(directory, dispatch, point) as pending:
        if case == "wal-peer-exit":
            peer.close()
        elif case in {"wal-held", "wal-publisher", "wal-scan"}:
            assert peer.execute("PRAGMA wal_checkpoint(PASSIVE)").fetchone()[0] == 1
            check_writer_exclusion(peer)
            if case == "wal-publisher":
                writer_excluded(Path(dispatch[0]["codex_home"]))
        else:
            key = {"wal-db-replaced": "", "wal-replaced": "-wal", "wal-shm-replaced": "-shm"}[case]
            stream = streams[key]
            replacement = Path(stream.name)
            original = replacement.rename(directory / "original")
            data = bytes_at(stream)
            replacement.write_bytes(data)
            replacement.chmod(0o600)
            identity = replacement.stat().st_ino
            assert identity != original.stat().st_ino
        released = time.monotonic()
    try:
        outcome = pending.result(timeout=30)
        if case == "wal-scan":
            assert "interrupted" in outcome["detail"], outcome
            assert time.monotonic() - released < 5, "SQLite scan failed to stop promptly"
        if replacement:
            assert replacement.stat().st_ino == identity and replacement.read_bytes() == data
        return outcome
    finally:
        if replacement:
            original.replace(replacement)


def open_wal_case(directory, path, dispatch, child, case):
    if case in {"wal-orphan", "wal-orphan-damaged", "wal-handoff", "wal-handoff-damaged"}:
        return orphan_case(directory, path, dispatch, child, case)
    if case == "wal-recovered-tail":
        abandoned_wal(path, child, case)
    if case == "wal-closed-held":
        before = snapshot(path)
        assert list(path.parent.iterdir()) == [path]
        with paused(directory, dispatch, "image_snapshot") as pending:
            with closing(sqlite3.connect(path, timeout=0.1)) as writer:
                check_writer_exclusion(writer)
        outcome = pending.result(timeout=30)
        assert snapshot(path) == before
        return outcome

    # Closing another descriptor in this process can drop the peer's SQLite locks.
    with ExitStack() as files, closing(wal_peer(path)) as peer:
        if case == "wal-selected":
            peer.execute("INSERT INTO image_owners VALUES(?,?,?)", (child, child, DIGEST))
        elif case == "wal-rotated":
            for value in (2, 3):
                peer.execute("UPDATE _sqlx_migrations SET execution_time=?", [value])
            assert peer.execute("PRAGMA wal_checkpoint(RESTART)").fetchone()[0] == 0
            peer.execute("UPDATE _sqlx_migrations SET execution_time=4")
        elif case not in {"wal-recovered-tail", "wal-empty"}:
            peer.execute("UPDATE _sqlx_migrations SET execution_time=2")
        if case == "wal-truncate":
            assert peer.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone() == (0, 0, 0)
        if case == "wal-busy":
            peer.execute("BEGIN IMMEDIATE")

        owners = image_owners(peer)
        assert ((child, child, DIGEST) in owners) == (case == "wal-selected")
        if case == "wal-peer-early":
            with paused(directory, dispatch, "before_effects") as pending:
                peer.close()
                before = snapshot(path)
            outcome = pending.result(timeout=30)
            assert snapshot(path) == before
            return outcome
        streams = {
            suffix: files.enter_context(path.with_name(path.name + suffix).open("r+b", buffering=0))
            for suffix in ("", "-wal", "-shm")
        }
        wal, shm = streams["-wal"], streams["-shm"]
        page = peer.execute("PRAGMA page_size").fetchone()[0]
        if case == "wal-wide-pages":
            assert page == 65536
        size = os.fstat(wal.fileno()).st_size
        if case in {"wal-empty", "wal-truncate"}:
            assert size == 0
        elif case in {"wal-rotated", "wal-recovered-tail"}:
            _, count, _ = peer.execute("PRAGMA wal_checkpoint(NOOP)").fetchone()
            assert count > 0 and size > 32 + count * (24 + page)
        else:
            assert size > 32

        if case == "wal-shm-alias":
            (directory / "shm-alias").hardlink_to(shm.name)
        elif case == "wal-permissions":
            Path(wal.name).chmod(0o644)

        def observed():
            entries = {}
            for file in path.parent.iterdir():
                info = file.lstat()
                entries[file.name] = (
                    info.st_dev,
                    info.st_ino,
                    info.st_mode,
                    info.st_nlink,
                    info.st_size,
                )
            index = bytes_at(shm)
            # The peer may advance SQLite's five volatile read marks.
            return entries, bytes_at(streams[""]), bytes_at(wal), index[:100], index[120:]

        with ExitStack() as changes:
            if case in WAL_DAMAGE:
                changes.enter_context(wal_damage(case, streams, page))
            before = observed()
            if case == "wal-cancel":
                outcome = cancel_at_snapshot(directory, dispatch)
            elif case == "wal-error":
                control = directory / "control"
                control.mkdir()
                dispatch[0]["fixture_control"] = {
                    "point": "image_snapshot",
                    "action": "fail",
                    "directory": str(control),
                }
                outcome = semantic.dispatch(*dispatch)
                assert (control / "ready").read_text() == "image_snapshot"
            elif case in WAL_BARRIERS:
                outcome = wal_barrier(directory, dispatch, case, peer, streams)
            else:
                outcome = semantic.dispatch(*dispatch)
            assert observed() == before, (case, outcome)
        if case == "wal-busy":
            assert peer.in_transaction
            peer.rollback()
        if case == "wal-peer-exit":
            peer = files.enter_context(closing(sqlite3.connect(path, timeout=0.1)))
        assert image_owners(peer) == owners
        peer.execute("BEGIN IMMEDIATE")
        peer.rollback()
        assert peer.execute("PRAGMA wal_checkpoint(PASSIVE)").fetchone()[0] == 0
        return outcome


def run_case(directory, case):
    manifest, unrelated, request, aid, uid, payload = batch.prepare(directory, history_version=11)
    home = Path(manifest["home"])
    root, child, other = manifest["main"], manifest["target"], unrelated["id"]
    request["deletion_scope"] = [child]
    path = home / "rollout-images/images_1.sqlite"
    if case in {"attached", "attached-busy"}:
        batch.edit_header(
            Path(unrelated["path"]),
            lambda meta: meta.update(attached_thread=True, forked_from_id=root),
        )
        with semantic.sqlite_context(home / "state_5.sqlite") as db:
            db.execute("UPDATE threads SET attached_thread_parent_id=? WHERE id=?", (root, other))
    if case in {"provider", "provider-busy", "provider-idle", "provider-cut", "wal-publisher"}:
        batch.edit_header(
            Path(manifest["target_path"]),
            lambda meta: meta.update(
                history_mode="paginated",
                history_base={
                    "thread_id": other,
                    "end_ordinal_exclusive": 2,
                    "end_byte_offset": Path(unrelated["path"]).stat().st_size,
                },
            ),
        )
        with semantic.sqlite_context(home / "state_5.sqlite") as db:
            db.execute("UPDATE threads SET history_mode='paginated' WHERE id=?", [child])
    with semantic.connection(home / "state_5.sqlite") as db:
        migrations = db.execute(
            "SELECT sql FROM sqlite_schema WHERE name='_sqlx_migrations'"
        ).fetchone()[0]
    batch.refresh(request)
    if case.startswith("split-"):
        sqlite_home = directory / "sqlite"
        sqlite_home.mkdir()
        request["sqlite_home"] = str(sqlite_home)
        for bound in request["databases"]:
            original = Path(bound["path"])
            destination = sqlite_home / original.name
            for entry in home.glob(original.name + "*"):
                entry.rename(sqlite_home / entry.name)
            bound["path"] = str(destination)
        if case == "split-unrelated":
            create_store(sqlite_home / path.relative_to(home), migrations, [(child, child)], case)
    if case in {"damaged", "uninitialized"}:
        path.parent.mkdir(mode=0o700)
        path.write_bytes(b"damaged database" if case == "damaged" else b"")
        path.chmod(0o600)
    elif case == "orphan-journal":
        path.parent.mkdir(mode=0o700)
        path.with_name(path.name + "-journal").touch()
    elif case not in {
        "absent",
        "late",
        "provider-busy",
        "attached-busy",
        "provider-idle",
        "provider-cut",
    }:
        owners = {
            "empty": [],
            "wal-empty": [],
            "wal-publisher": [],
            "shared": [(child, root), (other, other)],
            "last": [(child, root)],
            "last-wal": [(child, root)],
            "split-last": [(child, child)],
            "interrupted": [(child, other)],
            "parent": [(root, root)],
            "session": [(other, root)],
            "malformed": [("unparseable", other)],
        }.get(case, [(other, other)])
        create_store(path, migrations, owners, case)
        if case == "aliased":
            (directory / "alias").hardlink_to(path)
        if case in {"hot", "wal-pending"}:
            suffix = "-journal" if case == "hot" else "-wal"
            path.with_name(path.name + suffix).write_bytes(b"pending")
        if case == "mixed-sidecars":
            path.with_name(path.name + "-shm").touch(mode=0o600)
            path.with_name(path.name + "-shm").write_bytes(bytes(32768))
            path.with_name(path.name + "-wal").touch(mode=0o600)
        if case == "directory-link":
            outside = path.parent.rename(directory / "other-images")
            path.parent.symlink_to(outside)
        if case == "file-link":
            outside = path.rename(directory / "image-store")
            path.symlink_to(outside)
    sql = semantic.sql_snapshot(request)
    files = semantic.history_snapshot(home)
    dispatch = request, aid, uid, payload
    live_case = case in WAL_CASES or case in WAL_BARRIERS
    if case in {"late", "provider-cut"}:
        point = "before_effects" if case == "late" else "after_physical"
        with paused(directory, dispatch, point) as pending:
            if case == "late":
                create_store(path, migrations, [(child, child)], "late")
            else:
                writer_excluded(home)
            before = snapshot(path)
        outcome = pending.result(timeout=30)
    elif live_case:
        outcome = open_wal_case(directory, path, dispatch, child, case)
    elif case in {"provider-busy", "attached-busy", "unrelated-busy"}:
        before = snapshot(path)
        writer = batch.peer("hold-guard", home, other)
        try:
            outcome = semantic.dispatch(*dispatch)
            assert writer.poll() is None
        finally:
            batch.stop(writer)
        if case != "unrelated-busy":
            assert "connected rollout image writer is active" in outcome["detail"], outcome
    else:
        before = snapshot(path)
        if case == "busy":
            with closing(sqlite3.connect(path)) as writer:
                writer.execute("BEGIN IMMEDIATE")
                outcome = semantic.dispatch(*dispatch)
                assert writer.in_transaction
        else:
            outcome = semantic.dispatch(*dispatch)
    if not live_case:
        assert before == snapshot(path), (case, outcome)
    if case in {"provider-cut", "provider-idle", "attached-busy", "provider-busy", "wal-publisher"}:
        assert not (home / "thread-writer-locks" / f"{other}.lock").exists()
        assert batch.native("try-guard", home, other).returncode == 0
    if case == "wal-cancel":
        assert outcome["status"] == "unknown", outcome
        assert sql == semantic.sql_snapshot(request)
        assert batch.native("try-guard", home, child).returncode == 0
    elif case in {
        "absent",
        "empty",
        "unrelated",
        "unrelated-wal",
        "split-unrelated",
        "wal-idle",
        "wal-wide-pages",
        "wal-closed-held",
        "wal-empty",
        "wal-truncate",
        "wal-publisher",
        "wal-held",
        "wal-peer-exit",
        "wal-peer-early",
        "provider-idle",
        "provider-cut",
        "unrelated-busy",
    }:
        assert outcome["status"] == "confirmed", (case, outcome)
        assert outcome["removed_rollouts"] == [manifest["target_path"]]
        assert not any(semantic.owner_snapshot(request, child).values())
        del files[manifest["target_path"]]
    else:
        assert outcome["status"] == "refused", (case, outcome)
        assert outcome["committed_databases"] == outcome["removed_rollouts"] == []
        assert sql == semantic.sql_snapshot(request)
        if case in {"wal-rotated", "wal-recovered-tail", "wal-surplus"}:
            assert "unaccounted rollout image WAL frames" in outcome["detail"], outcome
        if case in {"wal-orphan", "wal-orphan-damaged"}:
            assert "no live read-only mapping" in outcome["detail"], outcome
        if case in {"wal-handoff", "wal-handoff-damaged"}:
            assert "sidecar appeared" in outcome["detail"], outcome
        if case in {"wal-replaced", "wal-shm-replaced", "wal-db-replaced"}:
            assert "member changed" in outcome["detail"], outcome
        if case in {"wal-zero-page", "wal-zero-count"}:
            assert "WAL publication differs from snapshot" in outcome["detail"], outcome
        if case == "wal-bad-final-checksum":
            assert "final frame differs" in outcome["detail"], outcome
        if case == "wal-busy":
            assert "image writer busy" in outcome["detail"], outcome
        if case in {"wal-error", "wal-scan"}:
            assert batch.native("try-guard", home, child).returncode == 0
        if case in {
            "late",
            "wal-selected",
            "shared",
            "last",
            "last-wal",
            "split-last",
            "interrupted",
            "parent",
            "session",
            "attached",
            "provider",
        }:
            assert "owns rollout images" in outcome["detail"], (case, outcome)
    assert files == semantic.history_snapshot(home)
    for retained in (manifest["main_path"], unrelated["path"]):
        sample = batch.native("sample-history", home, retained)
        assert sample.returncode == 0, sample.stderr
    return {"case": case, "status": outcome["status"], "detail": outcome["detail"]}


if __name__ == "__main__":
    cases = [
        *WAL_CASES,
        "provider-busy",
        "provider-idle",
        "attached-busy",
        "unrelated-busy",
        "absent",
        "empty",
        "unrelated",
        "unrelated-wal",
        "split-unrelated",
        "split-last",
        "shared",
        "last",
        "last-wal",
        "parent",
        "session",
        "interrupted",
        "attached",
        "provider",
        "busy",
        "damaged",
        "uninitialized",
        "wal-pending",
        "mixed-sidecars",
        "file-link",
        "directory-link",
        "schema",
        "checksum",
        "aliased",
        "hot",
        "orphan-journal",
        "malformed",
        "missing-image",
    ]
    if os.environ.get("GC_NATIVE_IMAGE_BARRIER") == "1":
        cases.extend(["late", "provider-cut", *WAL_BARRIERS])
    for name in cases:
        with tempfile.TemporaryDirectory(prefix="gc-image-") as temporary:
            print(json.dumps(run_case(Path(temporary), name)), flush=True)
