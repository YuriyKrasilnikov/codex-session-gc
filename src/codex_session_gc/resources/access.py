# Copyright (c) 2026

"""Trusted launch context and fail-closed resource access decisions.

The caller must supply an authoritative grant source; identifiers and paths in
requests are selectors, never credentials. This module does not isolate other
processes running as the same operating-system user.
"""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable


class Right(StrEnum):
    """Independent capabilities granted by the local operator."""

    OBSERVE = "observe"
    READ_HISTORY = "read_history"
    REGISTER = "register"
    PROTECT = "protect"
    ADMINISTER = "administer"
    REMOVE = "remove"
    FINISHED_OUTPUTS = "finished_outputs"


class AccessDeniedError(Exception):
    """A request is unavailable in the caller's current context."""

    def __init__(self) -> None:
        """Create an intentionally uniform denial."""
        super().__init__("Resource unavailable")


@dataclass(frozen=True, slots=True)
class Grant:
    """A trusted operator's current grant, independent of checkout identity."""

    actor: str
    project: str
    revision: str
    rights: frozenset[Right]
    roots: tuple[Path, ...]
    sessions: frozenset[str] = frozenset()
    current_session: str | None = None
    current_actor: str | None = None


class GrantSource(Protocol):
    """Read current trusted state; revocations must be visible to all clients."""

    def current(self, actor: str) -> Grant | None:
        """Return the actor's current grant or None after revocation."""
        ...


@dataclass(frozen=True, slots=True)
class AccessContext:
    """Identity established at trusted launch, not supplied in a request."""

    actor: str
    project: str
    revision: str

    @classmethod
    def from_grant(cls, grant: Grant) -> AccessContext:
        """Bind a context to one revision of a trusted launch grant."""
        return cls(grant.actor, grant.project, grant.revision)


@dataclass(frozen=True, slots=True)
class Selectors:
    """Optional request selectors, which never add authority."""

    project: str | None = None
    session: str | None = None
    current_session: bool = False
    current_actor: bool = False


@dataclass(frozen=True, slots=True)
class _Page:
    context: AccessContext
    offset: int
    query: object


@dataclass(frozen=True, slots=True)
class Query[T]:
    """Trusted normalized query and visibility rules for a result page."""

    identity: str
    visible: Callable[[Grant, T], bool]
    key: Callable[[T], str]
    limit: int
    matches: Callable[[T], bool] | None = None


class ReferenceKind(StrEnum):
    """Distinct namespaces for context-bound identifiers."""

    OPERATION = "operation"
    SNAPSHOT = "snapshot"


@dataclass(frozen=True, slots=True)
class _Reference:
    context: AccessContext
    kind: ReferenceKind
    right: Right
    value: str


class AccessPolicy:
    """Authorize requests against current grants and local service exclusions.

    Cursor tokens are process-local and intentionally cannot be transferred to
    another policy instance. Service roots must include every configured service
    location, including separate databases, logs, receipts and temporary state.
    """

    def __init__(self, source: GrantSource, service_roots: Iterable[Path]) -> None:
        """Bind the current grant source and explicitly configured exclusions."""
        self._source = source
        configured_roots = tuple(service_roots)
        if any(".." in root.parts for root in configured_roots):
            message = "Service roots must not contain parent traversal"
            raise ValueError(message)
        self._service_roots = tuple(root.absolute() for root in configured_roots)
        self._pages: dict[str, _Page] = {}
        self._references: dict[str, _Reference] = {}

    @property
    def service_roots(self) -> tuple[Path, ...]:
        """Return all locations excluded by the trusted launch configuration."""
        return self._service_roots

    def authorize(
        self,
        context: AccessContext | None,
        right: Right,
        selectors: Selectors | None = None,
    ) -> Grant:
        """Revalidate identity and capability before resolving selectors."""
        if context is None:
            raise AccessDeniedError
        selectors = selectors or Selectors()
        grant = self._source.current(context.actor)
        if (
            grant is None
            or grant.actor != context.actor
            or grant.project != context.project
            or grant.revision != context.revision
            or right not in grant.rights
            or (selectors.project is not None and selectors.project != grant.project)
        ):
            raise AccessDeniedError
        if selectors.current_actor and grant.current_actor != grant.actor:
            raise AccessDeniedError
        session = selectors.session
        if selectors.current_session:
            if grant.current_session is None or (
                session is not None and session != grant.current_session
            ):
                raise AccessDeniedError
            session = grant.current_session
        if session is not None and session not in grant.sessions:
            raise AccessDeniedError
        return grant

    def permits_paths(
        self, context: AccessContext | None, right: Right, paths: Iterable[Path]
    ) -> list[bool]:
        """Check candidates without traversing or reading protected service roots.

        Multiple hard links create an unresolved alias, so removal is denied.
        Results observe filesystem state and are not an operation boundary.
        """
        grant = self.authorize(context, right)
        try:
            roots = tuple(root.resolve(strict=True) for root in grant.roots)
            service_roots = tuple(root.resolve(strict=False) for root in self._service_roots)
        except OSError, RuntimeError:
            return [False for _ in paths]
        results = []
        for path in paths:
            try:
                resolved = path.resolve(strict=True)
                allowed = any(resolved.is_relative_to(root) for root in roots)
                if right == Right.REMOVE:
                    allowed = (
                        allowed
                        and not any(resolved.is_relative_to(root) for root in service_roots)
                        and not any(
                            Path(os.path.normpath(path.absolute())).is_relative_to(root)
                            for root in self._service_roots
                        )
                        and resolved.stat().st_nlink == 1
                    )
                results.append(allowed)
            except OSError, RuntimeError:
                results.append(False)
        return results

    def permits_path(self, context: AccessContext | None, right: Right, path: Path) -> bool:
        """Check one candidate using the same rules as a batch."""
        return self.permits_paths(context, right, (path,))[0]

    def issue_reference(
        self, context: AccessContext | None, kind: ReferenceKind, right: Right, value: str
    ) -> str:
        """Bind an already-authorized internal object to this context and right.

        The caller must establish object visibility before issuing a reference.
        The returned token is process-local, not a durable operation receipt.
        """
        self.authorize(context, right)
        if context is None:
            raise AccessDeniedError
        token = secrets.token_urlsafe(32)
        self._references[token] = _Reference(context, kind, right, value)
        return token

    def resolve_reference(
        self,
        context: AccessContext | None,
        kind: ReferenceKind,
        token: str,
        visible: Callable[[Grant, str], bool],
    ) -> str:
        """Resolve a reference only for the original, still-authorized context."""
        reference = self._references.get(token)
        if reference is None or reference.context != context or reference.kind != kind:
            raise AccessDeniedError
        grant = self.authorize(context, reference.right)
        if not visible(grant, reference.value):
            raise AccessDeniedError
        return reference.value

    def page[T](
        self,
        context: AccessContext | None,
        records: Iterable[T],
        query: Query[T],
        *,
        cursor: str | None = None,
    ) -> tuple[list[T], int, str | None]:
        """Filter before sorting and pagination; bind cursors to the query."""
        grant = self.authorize(context, Right.OBSERVE)
        if context is None or query.limit <= 0 or not query.identity:
            raise AccessDeniedError
        offset = 0
        if cursor is not None:
            page = self._pages.get(cursor)
            if page is None or page.context != context or page.query is not query:
                raise AccessDeniedError
            offset = page.offset
        visible = (record for record in records if query.visible(grant, record))
        matching = (record for record in visible if query.matches is None or query.matches(record))
        selected = sorted(matching, key=query.key)
        result = selected[offset : offset + query.limit]
        next_offset = offset + len(result)
        next_cursor = None
        if next_offset < len(selected):
            next_cursor = secrets.token_urlsafe(32)
            self._pages[next_cursor] = _Page(context, next_offset, query)
        return result, len(selected), next_cursor


def removal_blocked(*, protected: bool, has_consumers: bool) -> bool:
    """Return a generic block without disclosing a consumer's identity."""
    return protected or has_consumers
