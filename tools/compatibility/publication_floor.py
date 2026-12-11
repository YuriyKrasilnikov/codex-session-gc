# Copyright (c) 2026

"""Compare a candidate with authenticated publication observations."""

from __future__ import annotations

from typing import TYPE_CHECKING

from codex_session_gc.compatibility.catalog import (
    validate_observed_transition,
    validate_publication_transition,
)
from codex_session_gc.compatibility.discovery import AuthenticatedCatalogAttempt

if TYPE_CHECKING:
    from codex_session_gc.compatibility.catalog import Catalog

GENESIS_SHA256 = "5c1d0f36865ab33180f5f5cf1e3137414db7262b0ac6cadc4b0f15e71a99a96b"


class PublicationFloorError(ValueError):
    """The preceding publication or visible attempt is unavailable or inconsistent."""


def validate_floors(
    candidate: Catalog,
    latest_success: Catalog,
    visible_attempt: AuthenticatedCatalogAttempt,
) -> Catalog:
    """Apply both floors without admitting a failed attempt as a publication.

    The caller must independently resolve `latest_success` from a successful
    publisher job and its exact source. Missing observations do not prove genesis.
    """
    if type(visible_attempt) is not AuthenticatedCatalogAttempt:
        msg = "Visible publication is not an authenticated attempt."
        raise PublicationFloorError(msg)
    visible = visible_attempt.catalog
    if visible.revision >= latest_success.revision:
        validate_publication_transition(latest_success, visible)
        floor = visible
    else:
        validate_observed_transition(visible, latest_success)
        floor = latest_success
    validate_publication_transition(floor, candidate)
    return floor


def validate_genesis_recovery(
    candidate: Catalog, visible_attempt: AuthenticatedCatalogAttempt
) -> Catalog:
    """Recover an authenticated visible genesis attempt without inventing success.

    Caller must independently establish there is no successful publication and
    validate the exact source/run/attempt; this check is not owner authorization.
    """
    if type(visible_attempt) is not AuthenticatedCatalogAttempt:
        msg = "Visible genesis is not an authenticated attempt."
        raise PublicationFloorError(msg)
    visible = visible_attempt.catalog
    if visible.sha256 != GENESIS_SHA256 or visible.revision != 1:
        msg = "Visible attempt does not identify the exact genesis catalog."
        raise PublicationFloorError(msg)
    validate_publication_transition(None, visible)
    validate_publication_transition(visible, candidate)
    return visible
