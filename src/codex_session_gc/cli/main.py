# Copyright (c) 2026

"""Browse storage, preview explicit work and run one qualified cleanup protocol."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import UUID

from codex_session_gc import diagnostics
from codex_session_gc import sqlite_engine as sqlite3
from codex_session_gc._version import __version__
from codex_session_gc.artifacts import ArtifactIdentity, SourceIdentity
from codex_session_gc.cli import closed_work_execution, resource_commands, timing_display
from codex_session_gc.cli.console_display import attachment_plan_lines, clean, preview_lines
from codex_session_gc.cli.console_tasks import preview_selection
from codex_session_gc.cli.mcp_capability import McpCapability
from codex_session_gc.cli.storage_display import run_storage, run_storage_diagnostics
from codex_session_gc.cli.support import add_support_commands, run_support
from codex_session_gc.compatibility.intake import SupportIntakeRequest, intake_support
from codex_session_gc.compatibility.observation import (
    BundledSupport,
    ImportedSupport,
    observe_record,
)
from codex_session_gc.compatibility.record import ProducerObservation
from codex_session_gc.compatibility.store import (
    SupportStoreError,
    read_support,
    recorded_origin,
)
from codex_session_gc.domain import ExactIds, RolloutId, ThreadId, UtcCutoff
from codex_session_gc.execution.keep_command import KeepAction, change_keep
from codex_session_gc.execution.keep_store import read_kept_threads
from codex_session_gc.execution.resource_policy import READ_BYTES, TIMEOUT_SECONDS
from codex_session_gc.execution.timing import TimingObserver, observe
from codex_session_gc.installation.__main__ import InstallerError
from codex_session_gc.installation.__main__ import main as installer_main
from codex_session_gc.installation.activation import ActivationError, resolve_support_context
from codex_session_gc.installation.discovery import DiscoveryError
from codex_session_gc.installation.download import DownloadError, HttpsTransport
from codex_session_gc.installation.model import InstallLayout
from codex_session_gc.installation.process import OwnedProcessError
from codex_session_gc.installation.provenance import ProvenanceRefusalError, VerifierPreflightError
from codex_session_gc.installation.read_budget import ReadBudget
from codex_session_gc.installation.transaction import InstallationError

if TYPE_CHECKING:
    from collections.abc import Sequence

INVALID_INPUT_EXIT = 2
UNAVAILABLE_GRAPH_EXIT = 3


def _parse_cutoff(value: str) -> UtcCutoff:
    """Require a caller-selected UTC instant rather than an implicit age rule."""
    try:
        return UtcCutoff(datetime.fromisoformat(value))
    except ValueError as error:
        message = "must be an explicit UTC timestamp"
        raise argparse.ArgumentTypeError(message) from error


def _parse_thread(value: str) -> ThreadId:
    """Validate an explicitly selected logical thread UUID."""
    try:
        return ThreadId.parse(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError(str(error)) from error


def _selection_arguments(parser: argparse.ArgumentParser, *, rule_allowed: bool = False) -> None:
    """Declare the explicit work roots, age and optional exact subset."""
    parser.add_argument("--home", type=Path, required=True)
    parser.add_argument("--cutoff", type=_parse_cutoff)
    parser.add_argument(
        "--closed-work", type=_parse_thread, action="append", required=not rule_allowed
    )
    parser.add_argument("--select-thread", type=_parse_thread, action="append")


def _execution_arguments(parser: argparse.ArgumentParser) -> None:
    """Declare receipt identity and bounded current-protocol execution."""
    parser.add_argument("--receipt", type=Path, required=True)
    parser.add_argument("--max-read-bytes", type=int)
    parser.add_argument("--timeout-seconds", type=float)


def _support_arguments(parser: argparse.ArgumentParser) -> None:
    """Require explicit installation and content identities for support records."""
    commands = parser.add_subparsers(dest="support_action", required=True)
    add_support_commands(commands)
    for name in ("import", "show"):
        command = commands.add_parser(name)
        command.add_argument("--installation-id", type=UUID, required=True)
        command.add_argument(
            "--install-dir", type=Path, default=Path("~/.local/share/codex-session-gc")
        )
        command.add_argument("--sha256", required=True)
        if name == "import":
            command.add_argument("--asset-id", type=int, required=True)
            command.add_argument("--size", type=int, required=True)
            command.add_argument("--gc-commit", required=True)
            command.add_argument("--gh", type=Path, required=True)
            command.add_argument("--network-seconds", type=float, default=120.0)
        else:
            command.add_argument("--context-sha256", required=True)


def _support(arguments: argparse.Namespace) -> int:
    """Import explicitly or inspect a previously recorded verification offline."""
    if arguments.support_action not in ("import", "show"):
        return run_support(arguments)
    try:
        layout = InstallLayout(arguments.install_dir.expanduser().absolute())
        if arguments.support_action == "import":
            request = SupportIntakeRequest(
                layout,
                arguments.installation_id,
                arguments.asset_id,
                ArtifactIdentity(arguments.sha256, arguments.size),
                SourceIdentity(arguments.gc_commit, "refs/heads/main"),
                arguments.gh,
                arguments.network_seconds,
            )
            receipt = asyncio.run(intake_support(request, HttpsTransport()))
            result: dict[str, object] = {"recorded_verification": recorded_origin(receipt)}
        else:
            stored = read_support(
                layout, arguments.installation_id, arguments.sha256, arguments.context_sha256
            )
            observation = observe_record(stored.raw, profile_raw=None, helper_sha256=None)
            result = {
                "source_support": asdict(observation),
                "recorded_verification": recorded_origin(stored.receipt),
            }
    except (
        SupportStoreError,
        InstallerError,
        DiscoveryError,
        DownloadError,
        OwnedProcessError,
        ProvenanceRefusalError,
        VerifierPreflightError,
        ActivationError,
        InstallationError,
        OSError,
        ValueError,
        TimeoutError,
        KeyboardInterrupt,
    ) as error:
        sys.stderr.write(f"Support record refused: {error}\n")
        return 1
    sys.stdout.write(json.dumps(result, sort_keys=True) + "\n")
    return 0


def _storage_diagnostic_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--home", type=Path, required=True)
    parser.add_argument("--json", action="store_true")
    lookup = parser.add_mutually_exclusive_group()
    lookup.add_argument("--thread", type=ThreadId.parse)
    lookup.add_argument("--rollout", type=RolloutId.parse)
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--limit", type=int, default=100)
    parser.add_argument(
        "--providers", action="store_true", help="Inspect verified history headers for providers"
    )


def _parser() -> argparse.ArgumentParser:  # noqa: PLR0915
    """Expose one supported cleanup route and its browsing adapters."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command", required=True)
    resource_commands.add_commands(
        commands.add_parser("resources", help="Manage project records independently of sessions")
    )
    explain = commands.add_parser(
        "explain",
        help="List topics or read guidance offline",
        allow_abbrev=False,
        exit_on_error=False,
    )
    explain.add_argument("topic", nargs="?", metavar="TOPIC", help="Exact key from the topic list")
    explain.add_argument("--json", action="store_true")
    commands.add_parser("install", help="Verify, stage and optionally activate a release")
    commands.add_parser("update", help="Verify, stage and optionally activate a release")
    _support_arguments(
        commands.add_parser("support", help="Import or inspect explicit support evidence")
    )
    doctor = commands.add_parser("doctor", help="Observe helper and exact storage compatibility")
    doctor.add_argument("--home", type=Path, required=True)
    doctor.add_argument("--helper", type=Path)
    doctor.add_argument("--max-read-bytes", type=int, default=READ_BYTES)
    doctor.add_argument("--timeout-seconds", type=float, default=TIMEOUT_SECONDS)
    doctor.add_argument("--producer-repository", help="Caller-observed producer repository.")
    doctor.add_argument("--producer-commit", help="Caller-observed full producer commit ID.")
    doctor.add_argument("--producer-ref", help="Caller-observed fully qualified producer ref.")
    doctor.add_argument("--producer-binary-sha256", help="Caller-observed producer binary digest.")
    doctor.add_argument("--support-install-dir", type=Path)
    doctor.add_argument("--support-installation-id", type=UUID)
    doctor.add_argument("--support-record-sha256")
    doctor.add_argument("--support-context-sha256")
    doctor.add_argument("--codex", type=Path)
    doctor.add_argument("--mcp-name")
    doctor.add_argument("--support-source", choices=("configured", "bundled"), default="configured")
    doctor.add_argument("--json", action="store_true")
    catalogue = commands.add_parser("catalogue", help="Summarize matching histories")
    catalogue_commands = catalogue.add_subparsers(dest="catalogue_action", required=True)
    summary = catalogue_commands.add_parser("summary", help="Rank stored cwd values")
    summary.add_argument("--home", type=Path, required=True)
    summary.add_argument(
        "--rank", choices=("stored_bytes", "closed_agent_bytes"), default="stored_bytes"
    )
    summary.add_argument("--text", default="")
    summary.add_argument("--before")
    summary.add_argument("--min-bytes", type=int)
    summary.add_argument("--max-bytes", type=int)
    summary.add_argument(
        "--scope", choices=("all", "main", "agents", "ordinary_agents", "guardians"), default="all"
    )
    summary.add_argument("--cwd")
    summary.add_argument("--archive-state", choices=("not_archived", "archived", "unknown"))
    summary.add_argument("--root", action="append", default=[])
    summary.add_argument("--offset", type=int, default=0)
    summary.add_argument("--limit", type=int, default=50)
    summary.add_argument("--json", action="store_true")
    storage = commands.add_parser("storage", help="Observe storage usage")
    storage.add_argument("--home", type=Path, required=True)
    storage.add_argument("--json", action="store_true")
    storage.add_argument(
        "--objects", choices=("all", "matched", "missing", "ambiguous", "unknown", "unparsed")
    )
    storage.add_argument("--offset", type=int)
    storage.add_argument("--limit", type=int)
    _storage_diagnostic_arguments(
        commands.add_parser(
            "storage-diagnostics", help="Explain observed history names and SQL relationships"
        )
    )
    ui = commands.add_parser("ui", help="Browse and select histories with Textual")
    ui.add_argument("--home", type=Path)
    ui.add_argument("--helper", type=Path)
    ui.add_argument("--codex", type=Path)
    ui.add_argument("--mcp-name")
    ui.add_argument("--support-install-dir", type=Path)
    ui.add_argument("--support-installation-id", type=UUID)
    ui_selection = ui.add_mutually_exclusive_group()
    ui_selection.add_argument("--cutoff", type=_parse_cutoff)
    ui_selection.add_argument("--rule", type=Path)
    ui.add_argument("--receipt-dir", type=Path)
    keep = commands.add_parser("keep", help="Inspect or change protection for exact histories")
    keep_actions = keep.add_subparsers(dest="keep_action", required=True)
    for action in ("status", "set", "clear"):
        command = keep_actions.add_parser(action)
        command.add_argument("--home", type=Path, required=True)
        command.add_argument("--json", action="store_true")
        if action != "status":
            command.add_argument("--helper", type=Path, required=True)
            command.add_argument("thread_id", type=_parse_thread)
    mcp = commands.add_parser("mcp", help="Serve catalogue and confirmed cleanup tools")
    mcp.add_argument("--home", type=Path, required=True)
    mcp.add_argument("--helper", type=Path)
    mcp.add_argument("--receipt-dir", type=Path)
    mcp.add_argument("--support-install-dir", type=Path)
    mcp.add_argument("--support-installation-id", type=UUID)
    mcp.add_argument("--codex", type=Path)
    mcp.add_argument("--mcp-name")
    mcp.add_argument(
        "--read-only",
        action="store_const",
        const=McpCapability.READ_ONLY,
        default=McpCapability.CLEANUP,
        dest="capability",
        help="Expose browsing, preview and saved status without cleanup or receipt updates",
    )
    plan = commands.add_parser("plan", help="Preview selected closed work without deletion")
    _selection_arguments(plan, rule_allowed=True)
    plan.add_argument("--rule", type=Path)
    apply = commands.add_parser("apply", help="Delete an explicit selection once")
    _selection_arguments(apply)
    _execution_arguments(apply)
    apply.add_argument("--helper", type=Path, required=True)
    apply.add_argument("--default-provider")
    reconcile = commands.add_parser("reconcile", help="Observe the saved attempt without replay")
    _execution_arguments(reconcile)
    for command in (plan, apply):
        command.add_argument("--timings", action="store_true")
    for command in (plan, apply, reconcile):
        command.add_argument("--online", action="store_true", required=True)
        command.add_argument("--json", action="store_true")
    return parser


def _parse_arguments(
    parser: argparse.ArgumentParser, values: Sequence[str]
) -> argparse.Namespace | None:
    """Keep malformed topic arguments out of both parser diagnostics."""
    if values and values[0] == "explain":
        # The parent parser handles extra arguments left over by the subparser.
        parser.exit_on_error = False
        try:
            return parser.parse_args(values)
        except argparse.ArgumentError:
            sys.stderr.write("Usage: codex-session-gc explain [TOPIC] [--json]\n")
            return None
    arguments = parser.parse_args(values)
    if arguments.command == "plan" and arguments.rule is None and not arguments.closed_work:
        parser.error("manual plan requires --closed-work")
    return arguments


def _explain(arguments: argparse.Namespace) -> int:
    """Answer from packaged guidance without opening any storage or receipt."""
    from codex_session_gc.guidance import all_topics, lookup  # noqa: PLC0415

    if arguments.topic is None:
        topics = all_topics()
        if arguments.json:
            output = json.dumps(
                {"topics": [{"topic": item.key, "title": item.title} for item in topics]},
                sort_keys=True,
            )
        else:
            output = "\n".join(
                [
                    "Run codex-session-gc explain TOPIC to read offline guidance.",
                    *(f"  {item.key}  {item.title}" for item in topics),
                ]
            )
    else:
        try:
            topic = lookup(arguments.topic)
        except ValueError as error:
            sys.stderr.write(f"{error}\n")
            return INVALID_INPUT_EXIT
        output = json.dumps(topic.as_dict(), sort_keys=True) if arguments.json else topic.render()
    sys.stdout.write(output + "\n")
    return 0


def _preview(arguments: argparse.Namespace) -> tuple[dict[str, Any], int]:
    """Use the same scoped preview as the terminal and MCP interfaces."""
    try:
        if arguments.rule is not None:
            if arguments.cutoff is not None or arguments.select_thread or arguments.closed_work:
                message = "--rule cannot be combined with manual selection options."
                raise ValueError(message)  # noqa: TRY301
            from codex_session_gc.cli.policy_preview import preview_policy  # noqa: PLC0415
            from codex_session_gc.inventory.selection_rule import parse_rule_json  # noqa: PLC0415

            home = arguments.home.expanduser().resolve(strict=True)
            rule_path = arguments.rule.expanduser().resolve(strict=True)
            if rule_path == home or home in rule_path.parents:
                message = "Rule file must be outside the selected home."
                raise ValueError(message)  # noqa: TRY301
            report = preview_policy(home, parse_rule_json(rule_path.read_text(encoding="utf-8")))
            return report, UNAVAILABLE_GRAPH_EXIT if report["errors"] else 0
        if arguments.cutoff is None and not arguments.select_thread:
            message = "Without --cutoff, explicit --select-thread IDs are required."
            raise ValueError(message)  # noqa: TRY301
        report = preview_selection(
            arguments.home.expanduser().resolve(),
            arguments.cutoff or ExactIds(frozenset(arguments.select_thread)),
            frozenset(arguments.closed_work),
            frozenset(arguments.select_thread) if arguments.select_thread is not None else None,
        )
    except (OSError, ValueError, sqlite3.Error) as error:
        return {
            "kind": "closed_work_selection",
            "errors": [str(error)],
            "conditional": True,
            "executable": False,
        }, UNAVAILABLE_GRAPH_EXIT
    return report, UNAVAILABLE_GRAPH_EXIT if report["errors"] else 0


def _print_preview(report: dict[str, Any]) -> str:
    """Display preparation errors or the exact conditional declaration."""
    if report.get("kind") == "policy_preview":
        lines = [
            "Rule: " + json.dumps(report["rule"], ensure_ascii=True, sort_keys=True),
            f"Rule evaluated at {report['evaluated_at']}; cutoff: {report['cutoff'] or 'none'}.",
            "Rule matches: " + (", ".join(report["rule_matches"]) or "none"),
            "Work roots: " + (", ".join(report["roots"]) or "none"),
        ]
        if report["errors"]:
            return "\n".join([*lines, *(str(error) for error in report["errors"])])
        if not report["rule_matches"]:
            return "\n".join(lines)
        return "\n".join([*lines, *preview_lines(report), *attachment_plan_lines(report)])
    if report["errors"]:
        return "\n".join(str(error) for error in report["errors"])
    return "\n".join([*preview_lines(report), *attachment_plan_lines(report)])


def _doctor(arguments: argparse.Namespace) -> int:
    """Observe the selected support record and local compatibility."""
    try:
        observed = (
            arguments.producer_repository,
            arguments.producer_commit,
            arguments.producer_ref,
            arguments.producer_binary_sha256,
        )
        producer = (
            ProducerObservation(*observed) if any(value is not None for value in observed) else None
        )
        context_pair = (arguments.support_install_dir, arguments.support_installation_id)
        digests = (arguments.support_record_sha256, arguments.support_context_sha256)
        if (context_pair[0] is None) != (context_pair[1] is None):
            _parser().error("Both support installation options are required together.")
        if (digests[0] is None) != (digests[1] is None):
            _parser().error("Both exact support digests are required together.")
        if digests[0] is not None and context_pair[0] is None:
            _parser().error("Exact support digests require an installation scope.")
        if arguments.support_source == "bundled" and digests[0] is not None:
            _parser().error("--support-source bundled conflicts with exact support identities.")
        home = arguments.home.expanduser().absolute()
        helper = arguments.helper.expanduser().absolute() if arguments.helper is not None else None
        explicit = (
            None
            if context_pair[0] is None
            else (InstallLayout(context_pair[0].expanduser().absolute()), context_pair[1])
        )
        context = resolve_support_context(
            explicit,
            ReadBudget(arguments.max_read_bytes, time.monotonic() + arguments.timeout_seconds),
        )
        selection = (
            BundledSupport()
            if arguments.support_source == "bundled"
            else ImportedSupport(explicit[0], explicit[1], digests[0], digests[1])
            if digests[0] is not None and explicit is not None
            else None
        )
        request = diagnostics.StatusRequest(
            home,
            helper,
            selection,
            diagnostics.DiagnosticOptions(
                arguments.max_read_bytes, arguments.timeout_seconds, producer
            ),
            codex=arguments.codex,
            mcp_name=arguments.mcp_name,
            selection_source="explicit_bundled"
            if isinstance(selection, BundledSupport)
            else ("imported" if isinstance(selection, ImportedSupport) else "absent_bundled"),
            support_context=context.context,
            context_state=context.status,
        )
        doctor_report = asyncio.run(
            diagnostics.observe_runtime_status(
                request, diagnostics.RuntimeContext("cli"), lambda: False
            )
        )
    except ValueError as error:
        _parser().error(str(error))
    output = (
        json.dumps(asdict(doctor_report), sort_keys=True)
        if arguments.json
        else diagnostics.terminal(doctor_report)
    )
    sys.stdout.write(output + "\n")
    return doctor_report.exit_code


def _resources(arguments: argparse.Namespace) -> int:
    if arguments.resource_action == "mcp":
        return _mcp(arguments)
    return resource_commands.run(arguments)


def _mcp(arguments: argparse.Namespace) -> int:
    """Start one MCP server with locally fixed storage authority."""
    from codex_session_gc.cli import mcp_server, resource_mcp  # noqa: PLC0415

    if arguments.command == "resources":
        return resource_commands.run(arguments, resource_mcp.serve)
    home = arguments.home.expanduser().resolve()
    if not home.is_dir():
        _parser().error("--home must name an existing directory")
    if (arguments.support_install_dir is None) != (arguments.support_installation_id is None):
        _parser().error(
            "--support-install-dir and --support-installation-id must be supplied together"
        )
    scope = (
        mcp_server.SupportScope(
            InstallLayout(arguments.support_install_dir.expanduser().absolute()),
            arguments.support_installation_id,
        )
        if arguments.support_install_dir is not None
        else None
    )
    if scope is None:
        return mcp_server.run(
            home,
            arguments.helper,
            arguments.receipt_dir,
            capability=arguments.capability,
            codex=arguments.codex,
            mcp_name=arguments.mcp_name,
        )
    return mcp_server.run(
        home,
        arguments.helper,
        arguments.receipt_dir,
        capability=arguments.capability,
        support_scope=scope,
        codex=arguments.codex,
        mcp_name=arguments.mcp_name,
    )


def _catalogue_summary(arguments: argparse.Namespace) -> int:
    """Observe and summarize one catalogue generation."""
    from codex_session_gc.cli.mcp_server import CatalogueObservation  # noqa: PLC0415

    try:
        report = asyncio.run(
            CatalogueObservation(arguments.home).catalogue_summary(
                rank=arguments.rank,
                text=arguments.text,
                before=arguments.before,
                min_bytes=arguments.min_bytes,
                max_bytes=arguments.max_bytes,
                scope=arguments.scope,
                cwd=arguments.cwd,
                archive_state=arguments.archive_state,
                roots=arguments.root,
                offset=arguments.offset,
                limit=arguments.limit,
            )
        )
    except (OSError, ValueError, sqlite3.Error) as error:
        sys.stderr.write(f"Catalogue summary refused: {error}\n")
        return INVALID_INPUT_EXIT
    if arguments.json:
        sys.stdout.write(json.dumps(report, sort_keys=True) + "\n")
    else:

        def metric(value: dict[str, Any]) -> str:
            exact = value["stored_bytes"]
            size = str(exact) if exact is not None else f">={value['known_stored_bytes']}"
            return (
                f"{value['history_count']} histories, {size} B, "
                f"{value['incomplete_history_count']} incomplete"
            )

        def breakdown_line(breakdown: dict[str, Any]) -> str:
            return " | ".join(f"{name}: {metric(value)}" for name, value in breakdown.items())

        sys.stdout.write("Project (stored cwd) — matching history storage\n")
        display_limit = 50
        for row in report["projects"]:
            display = row["cwd_display"]
            suffix = "…" if row["cwd_truncated"] or len(display) > display_limit else ""
            sys.stdout.write(
                f"{display[:display_limit]}{suffix} [{row['project_key']}]: "
                f"{breakdown_line(row['breakdown'])}\n"
            )
        sys.stdout.write(f"Overall: {breakdown_line(report['overall'])}\n")
        sys.stdout.write(
            f"Catalogue: physical_complete={report['physical_complete']}, "
            f"source_changed={report['source_changed']}\n"
        )
        if report["diagnostics"]:
            sys.stdout.write("Diagnostics: " + ", ".join(report["diagnostics"]) + "\n")
        if report["diagnostics_truncated"]:
            sys.stdout.write("Further diagnostics omitted.\n")
        sys.stdout.write("Help: codex-session-gc explain project_summary\n")
    return 0


def _keep(arguments: argparse.Namespace) -> int:
    try:
        storage = arguments.home.expanduser().resolve(strict=True)
        if arguments.keep_action == "status":
            result: dict[str, object] = {
                "status": "observed",
                "thread_ids": [str(item.value) for item in sorted(read_kept_threads(storage))],
            }
        else:
            result = change_keep(
                storage,
                arguments.helper.expanduser().absolute(),
                arguments.thread_id,
                KeepAction.MARK if arguments.keep_action == "set" else KeepAction.CLEAR,
            )
    except (OSError, ValueError) as error:
        result = {"status": "refused", "detail": str(error)}
    if arguments.json:
        sys.stdout.write(json.dumps(result) + "\n")
    else:
        status = clean(result["status"])
        item_ids = result.get("thread_ids")
        message = (
            "\n".join(["Kept histories", *(str(item) for item in item_ids)])
            if isinstance(item_ids, list)
            else f"{status} — {clean(result['detail'])}"
        )
        if result["status"] == "unknown":
            observed = result.get("observed_marked")
            label = "set" if observed is True else "clear" if observed is False else "unavailable"
            message += f"\nObserved Keep status: {label}"
        sys.stdout.write(message + "\n")
    return {"observed": 0, "confirmed": 0, "refused": 3, "unknown": 4}[str(result["status"])]


def main(argv: Sequence[str] | None = None) -> int:
    """Run one current command; unsupported commands fail during argument parsing."""
    values = list(sys.argv[1:] if argv is None else argv)
    if values and values[0] in ("install", "update"):
        return installer_main(values[1:])
    parser = _parser()
    arguments = _parse_arguments(parser, values)
    if arguments is None:
        return INVALID_INPUT_EXIT
    handlers = {
        "resources": _resources,
        "explain": _explain,
        "support": _support,
        "doctor": _doctor,
        "storage": run_storage,
        "storage-diagnostics": run_storage_diagnostics,
        "mcp": _mcp,
        "catalogue": _catalogue_summary,
        "keep": _keep,
    }
    if arguments.command in handlers:
        return handlers[arguments.command](arguments)
    if arguments.command == "ui":
        if (arguments.support_install_dir is None) != (arguments.support_installation_id is None):
            parser.error("Both support installation options are required together.")
        from codex_session_gc.cli import textual_console  # noqa: PLC0415

        return textual_console.run(arguments)
    observer = (
        TimingObserver("preview" if arguments.command == "plan" else "apply")
        if getattr(arguments, "timings", False)
        else None
    )
    if observer is None:
        report, status = _run_cleanup(arguments)
    else:
        try:
            with observe(observer), timing_display.live(observer):
                report, status = _run_cleanup(arguments)
        except KeyboardInterrupt:
            observer.finish(interrupted=True)
            timing_display.interrupted(observer.snapshot())
            raise
        observer.finish()
    summary = observer.snapshot() if observer is not None else None
    if arguments.json:
        presented = {**report, "timings": summary} if summary is not None else report
        output = json.dumps(presented, sort_keys=True)
    else:
        output = (
            _print_preview(report)
            if arguments.command == "plan"
            else closed_work_execution.terminal(report)
        )
        if summary is not None:
            output += "\n" + timing_display.terminal(summary)
    sys.stdout.write(output + "\n")
    return status


def _run_cleanup(arguments: argparse.Namespace) -> tuple[dict[str, Any], int]:
    if arguments.command == "plan":
        return _preview(arguments)
    try:
        closed_work_execution.validate_arguments(arguments)
    except ValueError as error:
        _parser().error(str(error))
    return closed_work_execution.execute(arguments)
