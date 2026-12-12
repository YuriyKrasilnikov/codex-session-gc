# Copyright (c) 2026

"""Assemble one complete static compatibility generation in owned storage."""

from __future__ import annotations

import hashlib
import json
from typing import TYPE_CHECKING

from codex_session_gc.compatibility.catalog import parse_catalog
from codex_session_gc.installation.provenance import VERIFIER_OUTPUT_LIMIT
from tools.compatibility.publication_documents import prepare_guides, unpack_guides
from tools.compatibility.publication_views import render_views

if TYPE_CHECKING:
    from pathlib import Path

    from codex_session_gc.compatibility.catalog import Catalog
    from tools.compatibility.publication_views import ProvenAssembly, ReleasedAssembly


def write_generation(  # noqa: PLR0913, PLR0917
    destination: Path,
    catalog: Catalog,
    records: dict[str, bytes],
    bundle: bytes,
    run_id: int,
    run_attempt: int,
    publisher_source: str,
    assemblies: tuple[ProvenAssembly, ...],
    latest: ReleasedAssembly,
    *,
    root: Path,
) -> dict[str, object]:
    """Write an exclusive generation; signing and remote publication are separate steps."""
    parsed = parse_catalog(catalog.raw)
    if parsed != catalog:
        msg = "Catalog object differs from its exact source bytes."
        raise ValueError(msg)
    badge, page, home = render_views(parsed, records, assemblies, latest, publisher_source)
    return write_prepared_generation(
        destination,
        parsed.raw,
        badge,
        page,
        home,
        bundle,
        run_id,
        run_attempt,
        root=root,
        guides=prepare_guides(root, publisher_source),
    )


def write_prepared_generation(  # noqa: PLR0913, PLR0917
    destination: Path,
    catalog_raw: bytes,
    badge: bytes,
    page: bytes,
    home: bytes,
    bundle: bytes,
    run_id: int,
    run_attempt: int,
    *,
    root: Path,
    guides: bytes,
) -> dict[str, object]:
    """Write exact same-run staged views; the caller must authenticate the stage and bundle."""
    if not destination.is_absolute() or destination.exists() or destination.is_symlink():
        msg = "Publication destination must be an absent absolute path."
        raise ValueError(msg)
    if type(run_id) is not int or run_id <= 0 or type(run_attempt) is not int or run_attempt <= 0:
        msg = "Publication run and attempt must be positive integers."
        raise ValueError(msg)
    if type(bundle) is not bytes or not 0 < len(bundle) <= VERIFIER_OUTPUT_LIMIT:
        msg = "Attestation bundle is absent or exceeds its bound."
        raise ValueError(msg)
    try:
        bundle_object = json.loads(bundle)
    except (ValueError, UnicodeError, RecursionError) as error:
        msg = "Attestation bundle is not a single JSON object."
        raise ValueError(msg) from error
    if not isinstance(bundle_object, dict):
        msg = "Attestation bundle is not a single JSON object."
        raise TypeError(msg)
    parsed = parse_catalog(catalog_raw)
    locator: dict[str, object] = {
        "locator_version": 1,
        "catalog": {"sha256": parsed.sha256, "size": parsed.size},
        "publication": {"run_id": run_id, "run_attempt": run_attempt},
        "bundle": {"sha256": hashlib.sha256(bundle).hexdigest(), "size": len(bundle)},
    }
    documents = unpack_guides(root, guides)
    destination.mkdir(mode=0o700)
    compatibility = destination / "compatibility"
    snapshot = compatibility / "snapshots" / parsed.sha256
    publication = compatibility / "publications" / str(run_id) / str(run_attempt)
    snapshot.mkdir(parents=True, mode=0o700)
    publication.mkdir(parents=True, mode=0o700)
    (snapshot / "catalog.json").write_bytes(parsed.raw)
    (publication / "catalog.sigstore.json").write_bytes(bundle)
    (compatibility / "badge.json").write_bytes(badge)
    (compatibility / "index.html").write_bytes(page)
    (destination / "index.html").write_bytes(home)
    (compatibility / "current.json").write_text(
        json.dumps(locator, sort_keys=True, separators=(",", ":")) + "\n", encoding="utf-8"
    )
    for relative, data in documents.items():
        target = destination / relative
        target.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        target.write_bytes(data)
    return locator
