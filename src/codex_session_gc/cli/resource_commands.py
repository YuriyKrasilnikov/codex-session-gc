# Copyright (c) 2026
"""Local registry administration and shared resource requests."""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from codex_session_gc import sqlite_engine
from codex_session_gc.resources.access import AccessDeniedError, Grant, Right
from codex_session_gc.resources.registry import MAX_REQUEST, Registry, RegistryError

if TYPE_CHECKING:
    import argparse
    from collections.abc import Callable

    from codex_session_gc.resources.access import AccessContext


@dataclass(frozen=True)
class Action:
    """One command and its corresponding MCP tool."""

    description: str
    read_only: bool = False


ACTIONS = {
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

    def request(self, action: str, data: dict[str, object]) -> dict[str, object]:
        """Route a known operation and recheck its grant inside the registry."""
        if action not in ACTIONS:
            raise AccessDeniedError
        return self.registry.request(self.context, action, data)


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
