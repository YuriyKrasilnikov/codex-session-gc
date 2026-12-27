# Copyright (c) 2026
"""Local registry administration and shared resource requests."""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from codex_session_gc import sqlite_engine
from codex_session_gc.cli import resource_ui
from codex_session_gc.resources import cleanup, ingestion, maintenance, query
from codex_session_gc.resources.access import AccessDeniedError, Grant, Right
from codex_session_gc.resources.inventory import interface as inventory
from codex_session_gc.resources.registry import MAX_REQUEST, Registry, RegistryError, authorize
from codex_session_gc.resources.registry._validation import digest

if TYPE_CHECKING:
    import argparse
    from collections.abc import Callable

    from codex_session_gc.resources.access import AccessContext


@dataclass(frozen=True)
class Action:
    """One command and its corresponding MCP tool."""

    description: str
    read_only: bool = False
    requires: tuple[Right, ...] = ()
    handler: (
        Callable[[Registry, AccessContext, str, dict[str, object]], dict[str, object]] | None
    ) = None
    destructive: bool = False


_OBSERVE = (Right.OBSERVE,)
_MANAGE = (Right.OBSERVE, Right.ADMINISTER)
_IMPORT = (Right.READ_HISTORY, Right.REGISTER)
ACTIONS = {
    "scan": Action(
        "Observe up to 100 paths or a single directory with optional limit. "
        "Use paths (an array of absolute filenames) or directory. This is a current "
        "observation, not proof of a historical version or creator. No registration or cleanup.",
        read_only=True,
        requires=_OBSERVE,
        handler=inventory.request,
    ),
    "query": Action(
        "Filter, order and group visible versions. Supply filters, group_by, sort, direction, "
        "fields and limit as needed. Reuse the same parameters with the returned cursor. "
        "Results describe recorded evidence and may be stale. Use scan for current observations.",
        read_only=True,
        requires=_OBSERVE,
        handler=query.request,
    ),
    "history_import": Action(
        "Index one authorized session and absolute path. Repeat to continue a bounded batch.",
        requires=_IMPORT,
        handler=ingestion.request,
    ),
    "history_snapshot": Action(
        "Read committed evidence for session, paging with after or ranges_after and limit. "
        "Check coverage and attribution. A matching path alone does not identify a file version.",
        read_only=True,
        requires=(Right.READ_HISTORY, Right.OBSERVE),
        handler=ingestion.request,
    ),
    "history_cancel": Action(
        "Cancel the current import for session and retain its last committed boundary.",
        requires=_IMPORT,
        handler=ingestion.request,
    ),
    "maintenance_usage": Action(
        "Inspect registry storage cost. Optionally include one visible version_id.",
        read_only=True,
        requires=_MANAGE,
        handler=maintenance.request,
    ),
    "maintenance_preview": Action(
        "Review purpose metadata erasure for version_id under optional budget_bytes.",
        read_only=True,
        requires=_MANAGE,
        handler=maintenance.request,
    ),
    "maintenance_apply": Action(
        "Erase reviewed purpose metadata. Supply version_id, the same budget, confirmation "
        "and decision erase_purpose. This leaves the files and protections in place.",
        requires=_MANAGE,
        handler=maintenance.request,
        destructive=True,
    ),
    "plan": Action(
        "Review group_id with optional read_budget_bytes or page plan_id with offset and limit. "
        "Review all eligible items before confirming.",
        requires=_OBSERVE,
        handler=cleanup.request,
    ),
    "confirm": Action(
        "Remove the reviewed eligible files of a finished job. Requires the operator's "
        "stable output guarantee. Supply plan_id, digest, a unique operation_id and "
        "confirm=true. After a lost reply use status with that operation_id.",
        requires=(*_OBSERVE, Right.REMOVE, Right.FINISHED_OUTPUTS),
        handler=cleanup.request,
        destructive=True,
    ),
    "status": Action(
        "Read saved outcomes by operation_id with optional offset and limit. No retries.",
        read_only=True,
        requires=_OBSERVE,
        handler=cleanup.request,
    ),
    "reconcile": Action(
        "Check one uncertain result under operator coordination. Supply operation_id, "
        "index and version_id. Missing files do not establish successful removal.",
        requires=(*_MANAGE, Right.FINISHED_OUTPUTS),
        handler=cleanup.request,
    ),
    "discover": Action(
        "List granted rights, actions, decisions, fields and source quality.", read_only=True
    ),
    "lookup": Action(
        "Find records by one group_id, resource_id or version_id. Optional limit and cursor.",
        read_only=True,
    ),
    "events": Action("Read version_id history with optional limit and cursor.", read_only=True),
    "due": Action(
        "List reviews due before an explicit timestamp (before). Optional limit and cursor.",
        read_only=True,
    ),
    "register": Action(
        "Submit request_key, group, task, producer, purpose and items (each with path). "
        "Optional tags, review_at, chunked, group_id and unchecked."
    ),
    "complete": Action("Finish a chunked group with group_id and a fresh request_key."),
    "decide": Action(
        "Supply request_key, version_id or group_id, decision and its fields. "
        "Use discover to check decisions. For annotate supply purpose or tags. "
        "For use or release supply task."
    ),
}


def add_commands(parser: argparse.ArgumentParser) -> None:
    """Expose authority changes only through trusted local launch arguments."""
    commands = parser.add_subparsers(dest="resource_action", required=True)
    operations = {
        "init": "Create a new registry in an existing private directory.",
        "grant": "Replace one actor's entire grant and invalidate old connections.",
        "revoke": "Remove the actor's grant and invalidate old connections.",
        "ui": "Browse and review records for this project in the terminal.",
        "mcp": "Serve only this actor's resource tools over stdio.",
        **{name: action.description for name, action in ACTIONS.items()},
    }
    for name, summary in operations.items():
        description = summary
        if name in ACTIONS and name != "discover":
            description += f" Read one UTF-8 JSON object from stdin (up to {MAX_REQUEST} bytes)."
        command = commands.add_parser(
            name, help=summary, description=description, allow_abbrev=False
        )
        command.add_argument(
            "--registry", type=Path, required=True, help="Absolute registry file path"
        )
        if name == "init":
            command.add_argument(
                "--service-root",
                type=Path,
                action="append",
                default=[],
                help="Additional absolute service directory to exclude (repeatable)",
            )
        else:
            command.add_argument(
                "--actor", required=True, help="Actor selected by the trusted launcher"
            )
        if name == "grant":
            command.add_argument(
                "--project", required=True, help="Project for all requests by this actor"
            )
            command.add_argument(
                "--root",
                type=Path,
                required=True,
                action="append",
                help="Absolute project directory (repeatable)",
            )
            command.add_argument(
                "--right",
                type=Right,
                choices=list(Right),
                required=True,
                action="append",
                help="Grant one right (repeatable)",
            )
            command.add_argument(
                "--session",
                action="append",
                default=[],
                help="Permitted session identifier (repeatable)",
            )


def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    data = dict(pairs)
    if len(data) != len(pairs):
        message = "Duplicate JSON fields"
        raise RegistryError(message)
    return data


def _read() -> dict[str, object]:
    raw = sys.stdin.buffer.read(MAX_REQUEST + 1)
    if len(raw) > MAX_REQUEST:
        message = f"Request exceeds {MAX_REQUEST} bytes"
        raise RegistryError(message)
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    except ValueError, RecursionError:
        value = None
    if not isinstance(value, dict):
        message = "Supply one UTF-8 JSON object with unique fields on stdin"
        raise RegistryError(message)
    return value


@dataclass(frozen=True)
class ResourceClient:
    """Keep authority outside request data throughout the connection."""

    registry: Registry
    context: AccessContext

    def request(
        self,
        action: str,
        data: dict[str, object],
        *,
        cancelled: Callable[[], bool] | None = None,
    ) -> dict[str, object]:
        """Use the same permission-aware entry points for local and connected clients."""
        spec = ACTIONS.get(action)
        if spec is None:
            raise AccessDeniedError
        if spec.handler is None:
            result = self.registry.request(self.context, action, data)
            if action == "discover":
                _include_actions(result)
            return result
        digest(data)
        # The adapter rechecks authorization in its own transaction.
        with self.registry.read() as db:
            for right in spec.requires:
                authorize(db, self.context, right)
        if action == "query":
            return query.request(self.registry, self.context, action, data, cancelled=cancelled)
        return spec.handler(self.registry, self.context, action, data)


def _include_actions(result: dict[str, object]) -> None:
    """Describe only the operations available to this connection."""
    actions, rights = result["actions"], result["rights"]
    if not isinstance(actions, list) or not isinstance(rights, list):
        raise AccessDeniedError
    if Right.OBSERVE in rights:
        result["query_fields"] = query.query_fields()
        result["query_options"] = query.query_options()
    actions.extend(
        name
        for name, spec in ACTIONS.items()
        if spec.requires and all(right in rights for right in spec.requires)
    )


def _local(
    arguments: argparse.Namespace, serve: Callable[[ResourceClient], None] | None
) -> dict[str, object] | None:
    action = arguments.resource_action
    if action == "init":
        Registry.create(arguments.registry, tuple(arguments.service_root))
        return {"initialized": True}
    registry = Registry(arguments.registry)
    if action == "grant":
        grant = Grant(
            actor=arguments.actor,
            project=arguments.project,
            revision="",
            rights=frozenset(arguments.right),
            roots=tuple(arguments.root),
            sessions=frozenset(arguments.session),
        )
        context = registry.provision(grant)
        return {"actor": context.actor, "project": context.project, "rights": sorted(grant.rights)}
    if action == "revoke":
        registry.revoke(arguments.actor)
        return {"revoked": True}
    client = ResourceClient(registry, registry.launch(arguments.actor))
    if action == "ui":
        resource_ui.run(client)
        return None
    if serve is not None:
        serve(client)
        return None
    return client.request(action, {} if action == "discover" else _read())


FAILURES = (AccessDeniedError, ValueError, OSError, sqlite_engine.Error, RecursionError)


def refusal(error: Exception) -> str:
    """Withhold paths, identifiers and database details from clients."""
    if isinstance(error, (AccessDeniedError, RegistryError)):
        return str(error)
    return "Resource request failed. Check registry configuration and access."


def run(
    arguments: argparse.Namespace, serve: Callable[[ResourceClient], None] | None = None
) -> int:
    """Write JSON for one command or reserve stdout for the SDK."""
    try:
        response = _local(arguments, serve)
    except FAILURES as error:
        sys.stderr.write(refusal(error) + "\n")
        return 1
    if response is not None:
        sys.stdout.write(json.dumps(response, sort_keys=True) + "\n")
    return 0
