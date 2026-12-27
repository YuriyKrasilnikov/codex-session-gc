# Copyright (c) 2026
"""Retain a trusted, actor-bound snapshot of a complete registered group."""

from __future__ import annotations

import hashlib
import json
import secrets
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from codex_session_gc.resources.access import AccessDeniedError, Right
from codex_session_gc.resources.attempts import Target
from codex_session_gc.resources.inventory import Decision
from codex_session_gc.resources.inventory.planning import membership_checksum
from codex_session_gc.resources.inventory.registered import registered_planner
from codex_session_gc.resources.registry import authorize, no_hidden_claims, visible_versions

from .effect import inspect

if TYPE_CHECKING:
    from codex_session_gc.resources.access import AccessContext
    from codex_session_gc.resources.inventory import ReviewItem
    from codex_session_gc.resources.registry import Registry
    from codex_session_gc.sqlite_engine import Connection


# Four full registration chunks. Default to 64 KiB per claim at full capacity.
_MAX_CLAIMS = 1024
DEFAULT_BUDGET = _MAX_CLAIMS * 64 * 1024


@dataclass(frozen=True, slots=True)
class Entry:
    """Only a checked single-name candidate carries an executable seal."""

    path: str
    registered: tuple[str, ...]
    observed: str | None
    revision: str | None
    parents: tuple[tuple[int, int], ...]
    decision: str
    reasons: tuple[str, ...]
    logical_bytes: int | None
    allocated_blocks: int | None
    links: int | None
    seal: str | None
    content: str | None

    def target(self) -> Target:
        """Recover the exact candidate, retaining all reviewed ancestors."""
        if not self.seal or not self.revision or list(self.registered) != [self.observed]:
            raise AccessDeniedError
        parents = tuple((dev, ino) for dev, ino in self.parents)
        return Target(Path(self.path), self.registered[0], parents, self.revision)

    def public(self) -> dict[str, object]:
        """Keep file fingerprints and directory identities in trusted storage."""
        return {
            "path": self.path,
            "version_id": self.observed,
            "registered_versions": self.registered,
            "decision": self.decision,
            "reasons": self.reasons,
            "logical_bytes": self.logical_bytes,
            "allocated_blocks": self.allocated_blocks,
            "links": self.links,
        }


@dataclass(slots=True)
class _Budget:
    registry: Registry
    context: AccessContext
    remaining: int

    def check(self, item: ReviewItem) -> tuple[str | None, str | None, tuple[str, ...]]:
        binding = item.binding
        size = item.observation.logical_bytes
        if not binding or not item.revision or size is None or size < 0:
            return None, None, ("unknown_size",)
        if size > self.remaining:
            return None, None, ("read_budget_exceeded",)
        self.remaining -= size
        target = Target(binding.path, binding.version_id, binding.parents, item.revision)
        return inspect(self.registry, self.context, target)


def _entry(item: ReviewItem, budget: _Budget | None) -> Entry:
    binding = item.binding
    seal = content = None
    decision = item.decision
    reasons = item.reasons
    if decision == Decision.CANDIDATE:
        reasons = ("finished_outputs_required",)
        if budget:
            seal, content, reasons = budget.check(item)
        if not seal:
            decision = Decision.UNAVAILABLE
    return Entry(
        str(item.claim.path),
        item.claim.registered_versions,
        binding.version_id if binding else None,
        item.revision,
        binding.parents if binding else (),
        decision,
        reasons,
        item.observation.logical_bytes,
        item.observation.allocated_blocks,
        item.observation.links,
        seal,
        content,
    )


@dataclass(frozen=True, slots=True)
class Plan:
    """Immutable consequences for one operation, including retained items."""

    key: str
    group: str
    review: str
    read_budget_bytes: int
    entries: tuple[Entry, ...]

    def encode(self) -> str:
        """Canonical representation includes the version of the effect contract."""
        return json.dumps(
            [
                "unlink_one_name_v1",
                self.key,
                self.group,
                self.review,
                self.read_budget_bytes,
                [asdict(entry) for entry in self.entries],
            ],
            separators=(",", ":"),
        )

    def digest(self) -> str:
        """Commit to the decision and metadata of every item."""
        return hashlib.sha256(self.encode().encode()).hexdigest()

    def check(self, db: Connection, context: AccessContext) -> None:
        """Recheck visibility of retained and executable items before any response."""
        required = tuple(v for item in self.entries for v in item.registered)
        observed = tuple(item.observed for item in self.entries if item.observed)
        if not visible_versions(db, context, required) or not no_hidden_claims(
            db, context, observed
        ):
            raise AccessDeniedError

    def candidates(self) -> dict[Target, tuple[str, str]]:
        """Preserve the exact approved order."""
        return {e.target(): (e.seal, e.content) for e in self.entries if e.seal and e.content}

    def page(self, offset: int, limit: int) -> dict[str, object]:
        """Report the entire effect scope alongside the requested page."""
        end = offset + limit
        return {
            "plan_id": self.key,
            "group_id": self.group,
            "digest": self.digest(),
            "membership_checksum": membership_checksum(
                (entry.path, entry.observed) for entry in self.entries
            ),
            "action": "unlink_one_name",
            "max_claims": _MAX_CLAIMS,
            "read_budget_bytes": self.read_budget_bytes,
            "total": len(self.entries),
            "eligible": sum(bool(e.seal) for e in self.entries),
            "items": [e.public() for e in self.entries[offset:end]],
            "recovered_bytes": None,
            "next_offset": end if end < len(self.entries) else None,
        }


def _schema(db: Connection, *, install: bool = False) -> None:
    if not db.execute("SELECT 1 FROM sqlite_schema WHERE name='cleanup_plan'").fetchone():
        if not install:
            raise AccessDeniedError
        db.execute("""CREATE TABLE cleanup_plan(id TEXT PRIMARY KEY,actor TEXT NOT NULL,
        project TEXT NOT NULL,authority TEXT NOT NULL,format INTEGER NOT NULL,
        digest TEXT NOT NULL,payload TEXT NOT NULL) STRICT""")
        db.execute("CREATE INDEX cleanup_format ON cleanup_plan(format) WHERE format<>1")
    if db.execute("SELECT 1 FROM cleanup_plan WHERE format<>1 LIMIT 1").fetchone():
        raise AccessDeniedError


def load(db: Connection, context: AccessContext, key: str) -> Plan:
    """Read only a current actor's own authorized snapshot."""
    authorize(db, context, Right.OBSERVE)
    _schema(db)
    row = db.execute(
        """SELECT digest,payload FROM cleanup_plan
    WHERE id=? AND actor=? AND project=? AND authority=? AND format=1""",
        (key, context.actor, context.project, context.revision),
    ).fetchone()
    if not row:
        raise AccessDeniedError
    return decode(key, row[0], row[1], context, db)


def decode(key: str, digest: str, payload: str, context: AccessContext, db: Connection) -> Plan:
    """Validate a stored plan for its submitter or an authorized recovery."""
    _, stored, group, review, budget, entries = json.loads(payload)
    if len(entries) > _MAX_CLAIMS:
        raise AccessDeniedError
    plan = Plan(stored, group, review, budget, tuple(Entry(**e) for e in entries))
    if stored != key or plan.digest() != digest:
        raise AccessDeniedError
    plan.check(db, context)
    return plan


def create(registry: Registry, context: AccessContext, group: str, read_budget_bytes: int) -> Plan:
    """Review one complete group, withholding groups with undisclosed names."""
    with registered_planner(registry, context) as planner:
        grant = authorize(planner.db, context, Right.OBSERVE)
        # Bound even duplicate declarations before the planner groups them by path.
        if planner.db.execute(
            "SELECT 1 FROM claims WHERE group_id=? LIMIT 1 OFFSET ?", (group, _MAX_CLAIMS)
        ).fetchone():
            raise AccessDeniedError
        manifest = planner.group(group)
        review = planner.review(manifest, evaluated_ns=time.time_ns())
        if review.gaps or len(review.items) != manifest.expected_count:
            raise AccessDeniedError
    budget = (
        _Budget(registry, context, read_budget_bytes)
        if Right.FINISHED_OUTPUTS in grant.rights
        else None
    )
    entries = tuple(_entry(item, budget) for item in review.items)
    plan = Plan(secrets.token_hex(16), group, review.digest, read_budget_bytes, entries)
    with registry.transaction() as db:
        authorize(db, context, Right.OBSERVE)
        plan.check(db, context)
        _schema(db, install=True)
        db.execute(
            "INSERT INTO cleanup_plan VALUES(?,?,?,?,1,?,?)",
            (
                plan.key,
                context.actor,
                context.project,
                context.revision,
                plan.digest(),
                plan.encode(),
            ),
        )
    return plan
