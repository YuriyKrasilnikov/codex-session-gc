# Copyright (c) 2026
# ruff: noqa: EM101, TRY003, S608, SLF001

"""Observe selected work metadata without reading history bodies.

These finite facts do not establish global incoming-reference completeness. The
native operation must walk bounded namespace headers under ownership before it
can approve deletion. Selection here remains conditional on that validation.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from codex_session_gc import sqlite_engine as sqlite3

if TYPE_CHECKING:
    from pathlib import Path

from codex_session_gc.domain import (
    ActivityState,
    ArchiveState,
    Attachment,
    ExactIds,
    GraphSnapshot,
    GuardianAssociation,
    LastActivity,
    RolloutMetadata,
    RolloutRecord,
    SpawnEdge,
    SpawnEdgeStatus,
    ThreadId,
    ThreadOrigin,
    ThreadRecord,
    UtcCutoff,
)
from codex_session_gc.execution import closed_work_request as collector
from codex_session_gc.execution.keep_store import KeepStoreError, read_kept_threads
from codex_session_gc.execution.physical_inventory import observe_inventory
from codex_session_gc.execution.timing import Count, Phase, count, interval
from codex_session_gc.inventory.observation import RolloutObservation
from codex_session_gc.planning.attachment_cleanup import ADVISORY_PROJECTION_LIMIT, AdvisoryAncestry


def _source_facts(value: object) -> tuple[ThreadOrigin, ThreadId | None]:
    """Validate an explicit spawn variant before classifying its parent relation."""
    if value in ("cli", "vscode", "exec"):
        return ThreadOrigin.MAIN, None
    if isinstance(value, dict):
        subagent = value.get("subagent")
        if isinstance(subagent, dict) and subagent.get("other") == "guardian":
            if value != {"subagent": {"other": "guardian"}}:
                raise collector.PreparationRefused("The Guardian source variant is ambiguous.")
            return ThreadOrigin.GUARDIAN, None
        if isinstance(subagent, dict) and "thread_spawn" in subagent:
            if set(value) != {"subagent"} or set(subagent) != {"thread_spawn"}:
                raise collector.PreparationRefused("The session spawn source variant is ambiguous.")
            spawn = subagent["thread_spawn"]
            if not isinstance(spawn, dict):
                raise collector.PreparationRefused("The session spawn source is malformed.")
            try:
                parent = ThreadId.parse(spawn.get("parent_thread_id"))
            except (TypeError, ValueError) as error:
                raise collector.PreparationRefused(
                    "The session spawn source requires a valid parent_thread_id."
                ) from error
            return ThreadOrigin.SUBAGENT, parent
    return ThreadOrigin.UNKNOWN, None


def _requested_scope(
    roots: frozenset[ThreadId], edges: tuple[SpawnEdge, ...], records: dict[ThreadId, ThreadRecord]
) -> frozenset[ThreadId]:
    """Follow actual spawn ownership without importing Guardian associations."""
    children: dict[ThreadId, list[ThreadId]] = {}
    for edge in edges:
        if records[edge.child_thread_id].origin is not ThreadOrigin.GUARDIAN:
            children.setdefault(edge.parent_thread_id, []).append(edge.child_thread_id)
    scope = set()
    pending = list(roots)
    while pending:
        current = pending.pop()
        if current not in scope:
            scope.add(current)
            pending.extend(children.get(current, []))
    return frozenset(scope)


def _guardian_association(identifier: ThreadId, metadata: dict[str, object]) -> GuardianAssociation:
    """Read a historical header association without looking up or closing its parent."""
    try:
        return GuardianAssociation(identifier, ThreadId.parse(metadata.get("parent_thread_id")))
    except (TypeError, ValueError) as error:
        raise collector.PreparationRefused(
            "Selected Guardian requires a valid, distinct historical parent association."
        ) from error


def _selected_provenance(
    identifier: ThreadId, metadata: dict[str, object], sql_source: object, origin: ThreadOrigin
) -> tuple[object, ThreadId | None, GuardianAssociation | None]:
    source = metadata.get("source")
    header_origin, parent = _source_facts(source)
    if ThreadOrigin.GUARDIAN not in (origin, header_origin):
        return source, parent, None
    if collector._session_source(sql_source) != source:
        raise collector.PreparationRefused("Selected Guardian SQL/header source disagrees.")
    return source, parent, _guardian_association(identifier, metadata)


def _sql_attachment(identifier: ThreadId, value: object) -> Attachment | None:
    if value is None:
        return None
    try:
        return Attachment(identifier, ThreadId.parse(value))
    except (TypeError, ValueError) as error:
        raise collector.PreparationRefused("The SQL attachment source is invalid.") from error


def read_closed_work_facts(  # noqa: C901, PLR0912, PLR0913, PLR0915
    home: Path,
    cutoff: UtcCutoff | ExactIds,
    roots: frozenset[ThreadId],
    selected: frozenset[ThreadId] | None,
    limits: collector.CollectionLimits,
    *,
    advisory_ancestry: AdvisoryAncestry | None = None,
) -> collector.ClosedWorkFacts:
    """Read scoped SQL and selected headers once; leave global proof to native."""
    count(Count.ROOTS_REQUESTED, len(roots))
    if selected is not None:
        count(Count.SELECTED_REQUESTED, len(selected))
        count(Count.EXPLICIT_SELECTION)
    if not roots:
        raise collector.PreparationRefused("Closed-work roots are required.")
    collector._absolute(home)
    try:
        kept_threads = read_kept_threads(home)
    except KeepStoreError as error:
        raise collector.PreparationRefused(str(error)) from error
    budget = collector.CollectionBudget(limits, time.monotonic() + limits.deadline_seconds)
    values = tuple(str(item.value) for item in sorted(roots))
    marks = ",".join("(?)" for _ in values)
    with (
        interval(Phase.SQL_PROJECTION),
        collector._read_transaction(home / collector.DatabaseKind.STATE, budget) as connection,
    ):
        scope = tuple(
            row[0]
            for row in connection.execute(
                f"WITH RECURSIVE seeds(id) AS (VALUES {marks}), "
                "scope(id) AS (SELECT id FROM seeds UNION "
                "SELECT child_thread_id FROM thread_spawn_edges "
                "JOIN scope ON parent_thread_id=scope.id) "
                "SELECT id FROM scope",
                values,
            )
        )
        marks = ",".join("?" for _ in scope)
        edges = tuple(
            connection.execute(
                f"SELECT parent_thread_id,child_thread_id,status FROM thread_spawn_edges "
                f"WHERE parent_thread_id IN ({marks}) OR child_thread_id IN ({marks})",
                scope + scope,
            )
        )
        connection.row_factory = sqlite3.Row
        rows = {
            row["id"]: row
            for row in connection.execute(
                "SELECT id,source,updated_at_ms,archived,rollout_path,attached_thread_parent_id "
                f"FROM threads WHERE id IN ({marks})",
                scope,
            )
        }
        sql_attachments = {
            _sql_attachment(ThreadId.parse(row[0]), row[1])
            for row in connection.execute(
                "SELECT id,attached_thread_parent_id FROM threads "
                f"WHERE attached_thread_parent_id IN ({marks})",
                scope,
            )
        }
        if advisory_ancestry is not None and selected is not None:
            # Seed only actual incoming SQL blockers for explicit source IDs.
            related = sorted(
                (
                    item
                    for item in sql_attachments
                    if item is not None and item.source_thread_id in selected
                ),
                key=lambda item: (item.source_thread_id, item.child_thread_id),
            )
            if len(related) > ADVISORY_PROJECTION_LIMIT:
                advisory_ancestry.truncated = True
            seeds = sorted(
                {
                    str(identifier.value)
                    for item in related[:ADVISORY_PROJECTION_LIMIT]
                    for identifier in (item.source_thread_id, item.child_thread_id)
                }
            )
            if seeds:
                seed_marks = ",".join("(?)" for _ in seeds)
                limit = ADVISORY_PROJECTION_LIMIT + 1
                ancestry = tuple(
                    connection.execute(
                        f"WITH RECURSIVE seeds(id) AS (VALUES {seed_marks}), "
                        "ancestry(id) AS (SELECT id FROM seeds UNION "
                        "SELECT e.parent_thread_id FROM thread_spawn_edges e "
                        "JOIN ancestry a ON e.child_thread_id=a.id LIMIT ?) "
                        "SELECT id,source FROM threads "
                        "WHERE id IN (SELECT id FROM ancestry) LIMIT ?",
                        (*seeds, limit, limit),
                    )
                )
                ids = tuple(row[0] for row in ancestry[:ADVISORY_PROJECTION_LIMIT])
                if ids:
                    ancestry_marks = ",".join("?" for _ in ids)
                    ancestry_edges = tuple(
                        connection.execute(
                            "SELECT parent_thread_id,child_thread_id FROM thread_spawn_edges "
                            f"WHERE child_thread_id IN ({ancestry_marks}) LIMIT ?",
                            (*ids, limit),
                        )
                    )
                else:
                    ancestry_edges = ()
                advisory_ancestry.truncated |= (
                    len(ancestry) > ADVISORY_PROJECTION_LIMIT
                    or len(ancestry_edges) > ADVISORY_PROJECTION_LIMIT
                )
                projected = []
                for identifier, source in ancestry[:ADVISORY_PROJECTION_LIMIT]:
                    try:
                        origin, parent = _source_facts(collector._session_source(source))
                    except TypeError, ValueError:
                        continue
                    projected.append((identifier, origin, parent))
                advisory_ancestry.rows = tuple(projected)
                advisory_ancestry.edges = tuple(
                    (row[0], row[1]) for row in ancestry_edges[:ADVISORY_PROJECTION_LIMIT]
                )
        current_rows = {
            row[0]: {"rollout_path": row[1]}
            for row in connection.execute("SELECT id,rollout_path FROM threads")
        }
    count(Count.SQL_SCOPE_ROWS, len(scope))
    count(Count.SQL_CURRENT_ROWS, len(current_rows))
    if any(value not in rows for value in values):
        raise collector.PreparationRefused("A required closed-work root state record is absent.")
    records = {}
    for value in set(scope) | {item for edge in edges for item in edge[:2]}:
        identifier = ThreadId.parse(value)
        row = rows.get(value)
        origin = ThreadOrigin.UNKNOWN
        archive = ArchiveState.UNKNOWN
        timestamp = None
        if row is not None:
            origin, _ = _source_facts(collector._session_source(row["source"]))
            archive = {0: ArchiveState.NOT_ARCHIVED, 1: ArchiveState.ARCHIVED}.get(
                row["archived"], ArchiveState.UNKNOWN
            )
            updated = row["updated_at_ms"]
            if type(updated) is int:
                timestamp = datetime.fromtimestamp(updated // 1000, UTC) + timedelta(
                    milliseconds=updated % 1000
                )
        records[identifier] = ThreadRecord(
            identifier, origin, ActivityState.UNKNOWN, archive, LastActivity(timestamp)
        )
    if any(status not in (SpawnEdgeStatus.OPEN, SpawnEdgeStatus.CLOSED) for _, _, status in edges):
        raise collector.PreparationRefused("Unsupported spawn edge status.")
    spawn_edges = tuple(
        SpawnEdge(ThreadId.parse(p), ThreadId.parse(c), SpawnEdgeStatus(status))
        for p, c, status in edges
    )
    ownership_scope = _requested_scope(roots, spawn_edges, records)
    # The planner reports foreign requested IDs. Observe provenance only for
    # members of this work, whose scoped SQL records can supply that provenance.
    requested = ownership_scope if selected is None else selected & ownership_scope
    with interval(Phase.HEADER_INVENTORY):
        inventory, current_headers = observe_inventory(
            home, current_rows, frozenset(requested), budget
        )
    observations = []
    associations = []
    pointers = {pointer.ownership.thread_id: pointer for pointer in inventory.current_pointers}
    physicals = {}
    owned: dict[ThreadId, list[RolloutMetadata]] = {}
    for item in inventory.rollouts:
        physicals[item.ownership.rollout_id] = item
        owned.setdefault(item.ownership.thread_id, []).append(item)
    incoming: dict[ThreadId, list[ThreadId]] = {}
    for edge in spawn_edges:
        incoming.setdefault(edge.child_thread_id, []).append(edge.parent_thread_id)
    for identifier in sorted(requested):
        pointer = pointers.get(identifier)
        if pointer is None:
            continue
        current = physicals.get(pointer.ownership.rollout_id)
        if current is None or current.physical is None:
            continue
        header = current_headers[current.physical.path]
        metadata = header.metadata
        header_attachment = current.attachment
        if advisory_ancestry is not None:
            sql_source = collector._session_source(rows[str(identifier.value)]["source"])
            _, sql_parent = _source_facts(sql_source)
            header_parent = metadata.get("parent_thread_id")
            if metadata.get("source") != sql_source or (
                header_parent is not None and header_parent != str(sql_parent.value)
                if sql_parent is not None
                else header_parent is not None
            ):
                advisory_ancestry.conflicts.add(str(identifier.value))
        sql_attachment = _sql_attachment(
            identifier, rows[str(identifier.value)]["attached_thread_parent_id"]
        )
        if header_attachment != sql_attachment:
            raise collector.PreparationRefused("Selected attachment SQL/header disagree.")
        if (
            advisory_ancestry is not None
            and selected is not None
            and identifier in selected
            and header_attachment is not None
        ):
            advisory_ancestry.selected_attachments[identifier] = header_attachment.source_thread_id
        src, parent, association = _selected_provenance(
            identifier, metadata, rows[str(identifier.value)]["source"], records[identifier].origin
        )
        guardian_parent = None if association is None else association.associated_parent_thread_id
        if association is not None:
            associations.append(association)
        if parent is None and guardian_parent is None:
            parents = incoming.get(identifier, [])
            if len(parents) == 1:
                parent = parents[0]
        for item in owned.get(identifier, []):
            if item.physical is None:
                continue
            physical = item.physical
            observations.append(
                RolloutObservation(
                    physical.path,
                    item.ownership.rollout_id,
                    identifier,
                    ArchiveState.ARCHIVED
                    if physical.path.is_relative_to(home / "archived_sessions")
                    else ArchiveState.NOT_ARCHIVED,
                    physical.stat.stored_bytes,
                    None,
                    "guardian"
                    if guardian_parent
                    else "subagent"
                    if parent
                    else src
                    if isinstance(src, str)
                    else None,
                    parent,
                    None
                    if item.history_prefix is None
                    else item.history_prefix.provider_rollout_id,
                    guardian_parent,
                    item.attachment,
                )
            )
    known = tuple(item for item in inventory.rollouts if item.ownership.thread_id in records)
    snapshot = GraphSnapshot(
        threads=tuple(records.values()),
        rollouts=tuple(
            RolloutRecord(
                item.ownership.rollout_id,
                ArchiveState.ARCHIVED
                if item.physical is not None
                and item.physical.path.is_relative_to(home / "archived_sessions")
                else ArchiveState.NOT_ARCHIVED,
            )
            for item in known
        ),
        spawn_edges=spawn_edges,
        ownership_edges=tuple(item.ownership for item in known),
        guardian_associations=tuple(associations),
        kept_threads=kept_threads,
        attachments=tuple(
            sorted(
                {item for item in sql_attachments if item is not None}
                | {item.attachment for item in inventory.rollouts if item.attachment is not None},
                key=lambda item: (item.source_thread_id, item.child_thread_id),
            )
        ),
    )
    return collector.ClosedWorkFacts(
        snapshot,
        tuple(observations),
        cutoff,
        inventory,
        tuple(current_headers.values()),
        incoming_references_complete=True,
    )
