# Copyright (c) 2026

"""Project the distribution's explicit Markdown inventory into the guides namespace."""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import PurePosixPath
from typing import TYPE_CHECKING

from codex_session_gc.artifacts.bundle import MANIFEST_MAX_BYTES
from tools.compatibility.publication_candidate import _read

if TYPE_CHECKING:
    from pathlib import Path


def guide_paths(root: Path) -> dict[str, str]:
    """Return exact source-to-output paths, independently of any downloaded artifact."""
    config = tomllib.loads(_read(root / "pyproject.toml", MANIFEST_MAX_BYTES).decode())
    members = config["tool"]["hatch"]["build"]["targets"]["sdist"]["only-include"]
    outputs: dict[str, str] = {}
    for name in members:
        if name == "native/README.md":
            directory = "native/"
        elif re.fullmatch(r"docs/[a-z0-9][a-z0-9-]*\.md", name):
            directory = "" if name == "docs/index.md" else f"{PurePosixPath(name).stem}/"
        elif name == "docs" or name.startswith("docs/"):
            msg = "Only individual public Markdown files may be distributed under docs/."
            raise ValueError(msg)
        else:
            continue
        target = f"guides/{directory}index.html"
        if target in outputs.values():
            msg = f"Guide path collision at {target}."
            raise ValueError(msg)
        outputs[name] = target
    if "docs/index.md" not in outputs or "README.md" not in members:
        msg = "The public guide index and repository README are required."
        raise ValueError(msg)
    return outputs


def prepare_guides(root: Path, revision: str) -> bytes:
    """Load Markdown dependencies only in the read-only preparation environment."""
    from tools.compatibility.publication_guides import render_guides  # noqa: PLC0415

    return render_guides(root, revision)


def pack_guides(pages: dict[str, str]) -> bytes:
    """Serialize the checked HTML deterministically for the same-run stage."""
    return json.dumps(pages, sort_keys=True, separators=(",", ":")).encode()


def unpack_guides(root: Path, raw: bytes) -> dict[str, bytes]:
    """Project authenticated same-run pages only to destinations from the checkout."""
    paths = guide_paths(root)
    pages = json.loads(raw)
    if (
        not isinstance(pages, dict)
        or pages.keys() != paths.keys()
        or not all(isinstance(page, str) and page for page in pages.values())
        or pack_guides(pages) != raw
    ):
        msg = "Staged guide pages differ from the public document inventory."
        raise ValueError(msg)
    return {path: pages[name].encode() for name, path in paths.items()}
