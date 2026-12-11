# Copyright (c) 2026

"""Check the narrowly identified initial Pages bootstrap observation."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from codex_session_gc.artifacts.bundle import MANIFEST_MAX_BYTES
from codex_session_gc.compatibility.catalog import validate_publication_transition
from codex_session_gc.compatibility.discovery import API_BASE, PAGES_BASE, fetch_channel_bytes
from codex_session_gc.installation.download import HttpNotFoundError
from codex_session_gc.installation.process import ProcessLimits, run_owned
from tools.compatibility.publication_floor import GENESIS_SHA256

if TYPE_CHECKING:
    from pathlib import Path

    from codex_session_gc.compatibility.catalog import Catalog
    from codex_session_gc.compatibility.discovery import CatalogLimits
    from codex_session_gc.installation.download import Transport
    from tools.compatibility.publication_history import SuccessfulPublication


_NOT_FOUND = 404


class GenesisUnavailableError(ValueError):
    """The exact first-publication conditions cannot be established."""


@dataclass(frozen=True, slots=True)
class GenesisObservation:
    """Exact bounded evidence observed before the environment job starts."""

    site_url: str
    build_type: str
    deployment_count: int
    locator_status: int


def validate_genesis_observation(value: object) -> GenesisObservation:
    """Validate the preserved genesis observation without repeating the history check."""
    if not isinstance(value, dict) or set(value) != {
        "site_url",
        "build_type",
        "deployment_count",
        "locator_status",
    }:
        msg = "The preserved genesis observation is malformed."
        raise GenesisUnavailableError(msg)
    try:
        url = urlsplit(value["site_url"])
        valid = (
            isinstance(value["site_url"], str)
            and value["build_type"] == "workflow"
            and type(value["deployment_count"]) is int
            and value["deployment_count"] == 0
            and type(value["locator_status"]) is int
            and value["locator_status"] == _NOT_FOUND
            and url.scheme == "https"
            and url.hostname == "yuriykrasilnikov.github.io"
            and url.path.rstrip("/") == "/codex-session-gc"
            and not url.query
            and not url.fragment
            and url.username is None
            and url.password is None
            and url.port in (None, 443)
        )
    except (TypeError, ValueError) as error:
        msg = "The preserved genesis observation is malformed."
        raise GenesisUnavailableError(msg) from error
    if not valid:
        msg = "The preserved genesis observation is invalid."
        raise GenesisUnavailableError(msg)
    return GenesisObservation(value["site_url"], value["build_type"], 0, _NOT_FOUND)


async def observe_genesis(  # noqa: PLR0913
    transport: Transport,
    limits: CatalogLimits,
    catalog: Catalog,
    *,
    event: str,
    latest_success: SuccessfulPublication | None,
    trusted_gh: Path,
    token: str,
    scratch: Path,
) -> GenesisObservation:
    """Observe the one approved genesis case; this is not publication authority."""
    if (
        event != "workflow_dispatch"
        or catalog.sha256 != GENESIS_SHA256
        or catalog.revision != 1
        or latest_success is not None
    ):
        msg = "The candidate is not the exact manually initiated genesis."
        raise GenesisUnavailableError(msg)
    validate_publication_transition(None, catalog)
    if (
        not trusted_gh.is_absolute()
        or not scratch.is_absolute()
        or not token
        or "\n" in token
        or "\r" in token
    ):
        msg = "Authenticated Pages settings observation is unavailable."
        raise GenesisUnavailableError(msg)
    environment = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(scratch),
        "GH_TOKEN": token,
        "GH_PROMPT_DISABLED": "1",
    }
    for key in ("SSL_CERT_FILE", "SSL_CERT_DIR"):
        if key in os.environ:
            environment[key] = os.environ[key]
    site_raw = await run_owned(
        [
            str(trusted_gh),
            "api",
            "--hostname",
            "github.com",
            "repos/YuriyKrasilnikov/codex-session-gc/pages",
        ],
        cwd=scratch,
        environment=environment,
        limits=ProcessLimits(limits.remaining(), MANIFEST_MAX_BYTES),
    )
    try:
        site = json.loads(site_raw)
        url = urlsplit(site["html_url"])
        if (
            not isinstance(site, dict)
            or site.get("build_type") != "workflow"
            or url.scheme != "https"
            or url.hostname != "yuriykrasilnikov.github.io"
            or url.path.rstrip("/") != "/codex-session-gc"
            or url.query
            or url.fragment
            or url.username is not None
            or url.password is not None
            or url.port not in (None, 443)
        ):
            msg = "Pages is not the expected fixed Actions site."
            raise GenesisUnavailableError(msg)
    except (KeyError, TypeError, ValueError, UnicodeError, RecursionError) as error:
        msg = "Pages configuration is unavailable or malformed."
        raise GenesisUnavailableError(msg) from error
    raw = await fetch_channel_bytes(
        transport,
        f"{API_BASE}/deployments?environment=github-pages&per_page=3",
        MANIFEST_MAX_BYTES,
        limits,
    )
    try:
        deployments = json.loads(raw)
    except (ValueError, UnicodeError, RecursionError) as error:
        msg = "Pages deployment history is malformed."
        raise GenesisUnavailableError(msg) from error
    if deployments != []:
        msg = "Pages has prior or unrecognized deployment history."
        raise GenesisUnavailableError(msg)
    try:
        await fetch_channel_bytes(
            transport, f"{PAGES_BASE}current.json", MANIFEST_MAX_BYTES, limits
        )
    except HttpNotFoundError:
        return validate_genesis_observation(
            {
                "site_url": site["html_url"],
                "build_type": site["build_type"],
                "deployment_count": 0,
                "locator_status": _NOT_FOUND,
            }
        )
    msg = "A visible compatibility publication already exists."
    raise GenesisUnavailableError(msg)
