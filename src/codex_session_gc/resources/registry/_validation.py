# Copyright (c) 2026
"""Bounded public data and stable encodings used by the registry."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from secrets import token_hex

type Object = dict[str, object]
MAX_TEXT = 512
MAX_REQUEST = 2_000_000
MAX_TAGS = 32


class RegistryError(ValueError):
    """Reject invalid requests and inconsistent registry state."""


def require(*, condition: bool) -> None:
    """Avoid echoing caller-controlled or restricted data in errors."""
    if not condition:
        message = "Invalid registry request or state"
        raise RegistryError(message)


def uid() -> str:
    """Allocate an opaque identifier."""
    return token_hex(16)


def encode(value: object) -> str:
    """Normalize objects for durable storage and request replay."""
    try:
        return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except TypeError, ValueError, RecursionError:
        message = "Invalid registry data"
        raise RegistryError(message) from None


def digest(value: object) -> str:
    """Bind the entire bounded request including list order."""
    encoded = encode(value)
    require(condition=len(encoded) <= MAX_REQUEST)
    return hashlib.sha256(encoded.encode("ascii")).hexdigest()


def fields(value: object, *names: str) -> Object:
    """Only allow declared metadata, never arbitrary nested records."""
    if isinstance(value, dict) and value.keys() <= set(names):
        return value
    message = "Unexpected registry fields"
    raise RegistryError(message)


def text(value: object, maximum: int = MAX_TEXT) -> str:
    """Check labels and identifiers before storage."""
    if (
        isinstance(value, str)
        and 0 < len(value) <= maximum
        and value.isprintable()
        and value == value.strip()
    ):
        return value
    message = "Invalid registry string"
    raise RegistryError(message)


def number(value: object, maximum: int) -> int:
    """Validate a bounded non-negative integer, excluding booleans."""
    if type(value) is int and 0 <= value <= maximum:
        return value
    message = "Invalid registry number"
    raise RegistryError(message)


def tags(value: object) -> list[str]:
    """Check tag cardinality and values."""
    if isinstance(value, list) and len(value) <= MAX_TAGS:
        return [text(tag) for tag in value]
    message = "Invalid tags"
    raise RegistryError(message)


def instant(value: object) -> str:
    """Require an explicit timezone and canonicalize for chronological ordering."""
    try:
        parsed = datetime.fromisoformat(text(value))
        require(condition=parsed.tzinfo is not None)
        return parsed.astimezone(UTC).isoformat(timespec="microseconds")
    except ValueError, OverflowError:
        message = "Invalid timestamp"
        raise RegistryError(message) from None
