# Copyright (c) 2026

"""Freeze visible consequences and reduce an exact selection at revalidation."""

from __future__ import annotations

import hashlib
import json
from dataclasses import astuple, dataclass, replace
from enum import StrEnum
from typing import TYPE_CHECKING

from codex_session_gc.resources.access import AccessDeniedError, Right

from .observation import Binding, Observation, Status, Totals

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable
    from pathlib import Path

    from .scan import Inventory


@dataclass(frozen=True, slots=True)
class Claim:
    """A supplied name, optionally associated with one prior generation."""

    path: Path
    version_id: str | None = None
    disputed: bool = False
    history_gap: bool = False
    registered_versions: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Manifest:
    """Complete finite selection before project visibility checks."""

    entries: tuple[Claim, ...]
    expected_count: int
    complete: bool

    def __post_init__(self) -> None:
        """Require one unambiguous claim per supplied name."""
        if (
            self.complete is not True
            or type(self.expected_count) is not int
            or self.expected_count != len(self.entries)
            or len({entry.path for entry in self.entries}) != self.expected_count
        ):
            message = "Expected a complete manifest with distinct names"
            raise ValueError(message)


@dataclass(frozen=True, slots=True)
class Protection:
    """Current decision revision and all visible reasons that retain a version."""

    revision: str | None
    reasons: tuple[str, ...]


class Decision(StrEnum):
    """A planning disposition never grants execution authority."""

    CANDIDATE = "candidate"
    RETAINED = "retained"
    INSUFFICIENT = "insufficient"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True, slots=True)
class ReviewItem:
    """Consequences tied to the exact observation and decision revision."""

    observation: Observation
    claim: Claim
    revision: str | None
    decision: Decision
    reasons: tuple[str, ...]

    @property
    def binding(self) -> Binding | None:
        """Return the observed binding even when a hold prevents selection."""
        return self.observation.binding


@dataclass(frozen=True, slots=True)
class Review:
    """Immutable snapshot. Request fresh authorization before each page."""

    items: tuple[ReviewItem, ...]
    digest: str
    membership: str
    totals: Totals
    evaluated_ns: int
    observed_ns: int
    gaps: frozenset[Status]
    execution_enabled: bool
    scope: str

    def verify(self) -> None:
        """Reject inconsistent evidence before revalidating a selection.

        This integrity check cannot authorize a snapshot supplied by a client.
        Callers must retain the trusted object or rebuild and match its digest.
        """
        if self.digest != _digest(
            self.scope, self.evaluated_ns, self.gaps, self.items, enabled=self.execution_enabled
        ) or self.membership != _membership(self.items):
            raise AccessDeniedError


def _membership(items: tuple[ReviewItem, ...]) -> str:
    return membership_checksum(
        (str(item.claim.path), item.binding.version_id if item.binding is not None else None)
        for item in items
    )


def membership_checksum(entries: Iterable[tuple[str, str | None]]) -> str:
    """Identify ordered names and observed versions, independently of decisions."""
    return _checksum(list(entries))


def _digest(
    scope: str,
    evaluated_ns: int,
    gaps: frozenset[Status],
    items: tuple[ReviewItem, ...],
    *,
    enabled: bool,
) -> str:
    return _checksum(
        (scope, evaluated_ns, enabled, sorted(gaps), [astuple(item) for item in items])
    )


def _checksum(value: object) -> str:
    raw = json.dumps(value, default=str, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(raw.encode("ascii")).hexdigest()


def _association(observation: Observation, claim: Claim) -> Observation:
    binding = observation.binding
    if claim.disputed:
        observation = replace(observation, status=Status.DISPUTED)
    elif binding and claim.version_id is not None and claim.version_id != binding.version_id:
        observation = replace(observation, status=Status.CHANGED)
    return observation


def _assess(
    observation: Observation,
    claim: Claim,
    protections: Callable[[Binding], Protection] | None,
    *,
    enabled: bool,
) -> ReviewItem:
    reasons = []
    if claim.history_gap:
        reasons.append("history_gap")
    if not enabled:
        reasons.append("execution_disabled")
    observation = _association(observation, claim)
    binding = observation.binding
    revision = None
    if observation.status != Status.PRESENT or binding is None:
        decision = Decision.INSUFFICIENT
        reasons.append(observation.status.value)
    else:
        protection = protections(binding) if protections else None
        if observation.links != 1:
            reasons.append("surviving_links")
        if protection:
            revision = protection.revision
            reasons.extend(sorted(set(protection.reasons)))
        if not enabled or not revision:
            decision = Decision.UNAVAILABLE
            if not revision:
                reasons.append("registration_unavailable")
        elif observation.links != 1 or (protection and protection.reasons):
            decision = Decision.RETAINED
        else:
            decision = Decision.CANDIDATE
    return ReviewItem(observation, claim, revision, decision, tuple(reasons))


@dataclass(frozen=True, slots=True)
class Planner:
    """Review current names with a trusted, authorized protection lookup."""

    inventory: Inventory
    protections: Callable[[Binding], Protection] | None = None
    versions_visible: Callable[[tuple[str, ...], tuple[str, ...]], bool] | None = None

    def _require_visibility(
        self, claims: Iterable[Claim], items: tuple[ReviewItem, ...] = ()
    ) -> None:
        required = {version for claim in claims for version in claim.registered_versions}
        if self.versions_visible is None:
            if required:
                raise AccessDeniedError
            return
        observed = set()
        for item in items:
            if item.binding is None:
                continue
            if item.revision is not None:
                required.add(item.binding.version_id)
            else:
                observed.add(item.binding.version_id)
        if not self.versions_visible(tuple(required), tuple(observed - required)):
            raise AccessDeniedError

    def _scope(self) -> str:
        grant = self.inventory.grant()
        return _checksum(
            (
                grant.actor,
                grant.project,
                grant.revision,
                sorted(grant.rights),
                sorted(grant.roots),
                sorted(self.inventory.policy.service_roots),
                self.versions_visible is not None,
            )
        )

    def review(self, manifest: Manifest, *, evaluated_ns: int) -> Review:
        """Assess only submitted names and freeze visible membership in path order."""
        self._require_visibility(manifest.entries)
        claims = {entry.path: entry for entry in manifest.entries}
        report = self.inventory.observe(claims)
        enabled = self.protections is not None and Right.REMOVE in self.inventory.grant().rights
        items = tuple(
            _assess(item, claims[item.path], self.protections, enabled=enabled)
            for item in sorted(report.items, key=lambda item: item.path)
        )
        self._require_visibility((), items)
        scope = self._scope()
        return Review(
            items,
            _digest(scope, evaluated_ns, report.gaps, items, enabled=enabled),
            _membership(items),
            report.totals,
            evaluated_ns,
            report.observed_ns,
            report.gaps,
            enabled,
            scope,
        )

    def _validate(self, review: Review) -> None:
        if review.scope != self._scope():
            raise AccessDeniedError

        # A new claim can restrict the version without changing the grant.
        # Check every page's inputs before disclosing even a partial result.
        self._require_visibility((item.claim for item in review.items), review.items)

    def summary(self, review: Review) -> Totals:
        """Return cached totals only if the whole snapshot is still visible."""
        self._validate(review)
        return review.totals

    def page(self, review: Review, *, offset: int, limit: int) -> tuple[ReviewItem, ...]:
        """Recheck access and return a slice without rediscovering membership."""
        self._validate(review)
        if offset < 0 or limit <= 0:
            message = "Expected a nonnegative offset and positive limit"
            raise ValueError(message)
        return review.items[offset : offset + limit]

    def recheck(self, review: Review, selected: Iterable[Binding]) -> tuple[ReviewItem, ...]:
        """Revalidate each selected candidate without admitting replacements."""
        self._validate(review)
        self.inventory.policy.authorize(self.inventory.context, Right.REMOVE)
        review.verify()
        wanted = tuple(selected)
        candidates = {
            item.binding: item for item in review.items if item.decision == Decision.CANDIDATE
        }
        if len(set(wanted)) != len(wanted) or any(key not in candidates for key in wanted):
            raise AccessDeniedError
        manifest = Manifest(
            tuple(replace(candidates[key].claim, version_id=key.version_id) for key in wanted),
            len(wanted),
            complete=True,
        )
        fresh = self.review(manifest, evaluated_ns=review.evaluated_ns)
        if len(fresh.items) != len(wanted):
            raise AccessDeniedError
        return tuple(_reconcile(candidates, item) for item in fresh.items)


def _reconcile(candidates: dict[Binding | None, ReviewItem], item: ReviewItem) -> ReviewItem:
    old = candidates.get(item.binding)
    if old is None:
        return replace(
            item, decision=Decision.INSUFFICIENT, reasons=(*item.reasons, "binding_changed")
        )
    if old.revision != item.revision:
        return replace(
            item, decision=Decision.RETAINED, reasons=(*item.reasons, "revision_changed")
        )
    return item
