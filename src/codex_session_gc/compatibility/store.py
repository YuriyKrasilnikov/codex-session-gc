# Copyright (c) 2026

"""Content-addressed support records and non-reauthenticated local receipts."""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import stat
import time
import zipfile
from contextlib import suppress
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Literal, NoReturn
from uuid import UUID

from codex_session_gc.artifacts import ArtifactIdentity, SourceIdentity
from codex_session_gc.artifacts.bundle import MANIFEST_MAX_BYTES
from codex_session_gc.compatibility.catalog import (
    CatalogError,
    CatalogTarget,
    DecisionState,
    parse_catalog,
    resolve_decision,
    validate_assessment,
    validate_observed_transition,
)
from codex_session_gc.compatibility.discovery import CatalogAssessment, VerifiedCatalog
from codex_session_gc.compatibility.installed_record import (
    InstalledSupportResources,
    read_installed_support_resources,
)
from codex_session_gc.compatibility.observation import (
    BundledSupport,
    ImportedSupport,
    _profile_native_inputs,
)
from codex_session_gc.compatibility.record import MAX_RECORD_BYTES, parse_record
from codex_session_gc.installation.activation import (
    ActivationError,
    SupportContext,
    completed_installation,
)
from codex_session_gc.installation.model import InstallBinding, InstallLayout
from codex_session_gc.installation.provenance import (
    CATALOG_SIGNER_WORKFLOW,
    REPOSITORY,
    SIGNER_WORKFLOW,
    SOURCE_OWNER_ID,
    SOURCE_REPOSITORY_ID,
    VerifiedArtifact,
)
from codex_session_gc.installation.read_budget import ReadBudget
from codex_session_gc.installation.transaction import (
    InstallationError,
    _owned_directory,
    installation_lock,
)

if TYPE_CHECKING:
    from collections.abc import Callable
    from threading import Event

    from codex_session_gc.compatibility.catalog import Catalog, CatalogDecision
    from codex_session_gc.compatibility.record import SupportRecord
    from codex_session_gc.installation.helper_observation import HelperObservation

_RECEIPT_FORMAT = "codex-session-gc-support-intake-v1"
_RECEIPT_MAX_BYTES = 16384


class SupportStoreError(Exception):
    """A support record or its saved local verification context is unavailable."""


class SupportConflictError(SupportStoreError):
    """The saved choice changed after the caller observed it."""


class RecordedOrigin(StrEnum):
    """A saved receipt is not a current cryptographic re-verification."""

    RECORDED_NOT_REAUTHENTICATED = "verification_recorded_not_reauthenticated"


@dataclass(frozen=True, slots=True)
class SupportIntakeReceipt:
    """One local verification context bound to exact bytes and one installation."""

    installation_id: UUID
    artifact: ArtifactIdentity
    asset_id: int
    gc_source: SourceIdentity
    context_sha256: str
    installation_binding: InstallBinding

    @property
    def origin(self) -> RecordedOrigin:
        """A local receipt never proves fresh cryptographic verification."""
        return RecordedOrigin.RECORDED_NOT_REAUTHENTICATED

    @property
    def claim_verified(self) -> Literal[False]:
        """A signed publisher statement does not verify its support claim."""
        return False

    @property
    def authorizes_operation(self) -> Literal[False]:
        """A support receipt is not cleanup authority."""
        return False


@dataclass(frozen=True, slots=True)
class StoredSupport:
    """Exact support record bytes and their saved verification context."""

    raw: bytes
    receipt: SupportIntakeReceipt | CatalogRecordReceipt


def recorded_origin(receipt: SupportIntakeReceipt | CatalogRecordReceipt) -> dict[str, object]:
    """Project the saved context without claiming fresh authentication."""
    if isinstance(receipt, CatalogRecordReceipt):
        return {
            "origin": receipt.origin,
            "installation_id": str(receipt.installation_id),
            "record_sha256": receipt.artifact.sha256,
            "record_size": receipt.artifact.size,
            "context_sha256": receipt.context_sha256,
            "catalog_sha256": receipt.catalog_sha256,
            "catalog_context_sha256": receipt.catalog_context_sha256,
            "revision": receipt.revision,
            "consumer_manifest_sha256": receipt.consumer_manifest_sha256,
            "target": asdict(receipt.target),
            "catalog_verification": asdict(receipt.publication),
            "installation_binding": asdict(receipt.installation_binding),
            "claim_verified": False,
            "authorizes_operation": False,
        }
    return {
        "origin": receipt.origin.value,
        "installation_id": str(receipt.installation_id),
        "record_sha256": receipt.artifact.sha256,
        "record_size": receipt.artifact.size,
        "asset_id": receipt.asset_id,
        "gc_source": asdict(receipt.gc_source),
        "context_sha256": receipt.context_sha256,
        "installation_binding": asdict(receipt.installation_binding),
        "claim_verified": receipt.claim_verified,
        "authorizes_operation": receipt.authorizes_operation,
    }


def _fail(message: str) -> NoReturn:
    raise SupportStoreError(message)


def _encoded(value: dict[str, object]) -> bytes:
    return (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode()


def _context(
    installation_id: UUID,
    artifact: ArtifactIdentity,
    asset_id: int,
    source: SourceIdentity,
    binding: InstallBinding,
) -> dict[str, object]:
    return {
        "format": _RECEIPT_FORMAT,
        "installation_id": str(installation_id),
        "artifact": {"sha256": artifact.sha256, "size": artifact.size},
        "asset_id": asset_id,
        "gc_source": {"commit": source.commit, "ref": source.ref},
        "repository": REPOSITORY,
        "workflow": SIGNER_WORKFLOW,
        "installation_binding": asdict(binding),
    }


def _receipt(
    installation_id: UUID,
    artifact: ArtifactIdentity,
    asset_id: int,
    source: SourceIdentity,
    binding: InstallBinding,
) -> SupportIntakeReceipt:
    if (
        type(installation_id) is not UUID
        or type(artifact) is not ArtifactIdentity
        or not 0 < artifact.size <= MAX_RECORD_BYTES
        or type(asset_id) is not int
        or asset_id <= 0
        or type(source) is not SourceIdentity
        or source.ref != "refs/heads/main"
        or type(binding) is not InstallBinding
    ):
        _fail("Support verification context is invalid.")
    digest = hashlib.sha256(
        _encoded(_context(installation_id, artifact, asset_id, source, binding))
    ).hexdigest()
    return SupportIntakeReceipt(installation_id, artifact, asset_id, source, digest, binding)


def _open_store(layout: InstallLayout, installation_id: UUID, *, create: bool) -> int:
    parent = os.open(layout.base, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        for name in ("support", str(installation_id)):
            if create:
                with suppress(FileExistsError):
                    os.mkdir(name, 0o700, dir_fd=parent)
            child = os.open(
                name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=parent
            )
            info = os.fstat(child)
            if info.st_uid != os.geteuid() or info.st_mode & 0o077:
                os.close(child)
                _fail("Support directory is not privately owner-controlled.")
            if create:
                try:
                    os.fsync(parent)
                except BaseException:
                    os.close(child)
                    raise
            os.close(parent)
            parent = child
    except BaseException:
        os.close(parent)
        raise
    return parent


def _read_owned(directory: int, name: str, limit: int, budget: ReadBudget | None = None) -> bytes:
    fd = os.open(name, os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    try:
        before = os.fstat(fd)
        if budget is not None:
            budget.check(before.st_size)
        if (
            not stat.S_ISREG(before.st_mode)
            or before.st_uid != os.geteuid()
            or before.st_mode & 0o077
            or before.st_size > limit
        ):
            _fail("Stored support file is not a bounded private regular file.")
        chunks = bytearray()
        while len(chunks) < before.st_size:
            if budget is not None:
                budget.check()
            block = os.read(fd, min(65536, before.st_size - len(chunks)))
            if not block:
                _fail("Stored support file is truncated.")
            chunks.extend(block)
        after = os.fstat(fd)
        current = os.stat(name, dir_fd=directory, follow_symlinks=False)

        def identity(value: os.stat_result) -> tuple[int, int, int, int, int]:
            return (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, value.st_ctime_ns)

        if identity(before) != identity(after) or identity(before) != identity(current):
            _fail("Stored support file changed during observation.")
        if budget is not None:
            budget.check()
        return bytes(chunks)
    finally:
        os.close(fd)


def _publish(directory: int, name: str, data: bytes) -> None:
    """Publish exact bytes once, preserving any conflicting existing object."""
    temporary = f".support-{secrets.token_hex(16)}.tmp"
    fd = os.open(
        temporary,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
        0o600,
        dir_fd=directory,
    )
    identity = os.fstat(fd)
    try:
        with os.fdopen(fd, "wb") as output:
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        try:
            os.link(
                temporary, name, src_dir_fd=directory, dst_dir_fd=directory, follow_symlinks=False
            )
        except FileExistsError:
            if _read_owned(directory, name, max(len(data), 1)) != data:
                _fail("Support content identity conflicts with an existing file.")
        os.fsync(directory)
    finally:
        try:
            current = os.stat(temporary, dir_fd=directory, follow_symlinks=False)
            if (current.st_dev, current.st_ino) == (identity.st_dev, identity.st_ino):
                os.unlink(temporary, dir_fd=directory)
        except FileNotFoundError:
            pass


def promote_support(
    layout: InstallLayout,
    installation_id: UUID,
    lease: VerifiedArtifact,
    asset_id: int,
    validator: Callable[[bytes], None] | None = None,
) -> SupportIntakeReceipt:
    """Promote exact leased bytes after verifier success, without replacing any record."""
    if type(lease) is not VerifiedArtifact:
        _fail("A verified artifact lease is required.")
    artifact, source = lease.artifact_identity, lease.source_identity
    if artifact.size <= 0 or artifact.size > MAX_RECORD_BYTES:
        _fail("Support record exceeds its byte bound.")
    raw = lease.read(artifact.size + 1)
    if len(raw) != artifact.size or hashlib.sha256(raw).hexdigest() != artifact.sha256:
        _fail("Verified support bytes differ from the leased identity.")
    parse_record(raw)
    if validator is not None:
        validator(raw)
    with installation_lock(layout), completed_installation(layout, installation_id) as installation:
        receipt = _receipt(installation_id, artifact, asset_id, source, installation.binding)
        encoded = _encoded(
            _context(installation_id, artifact, asset_id, source, installation.binding)
        )
        directory = _open_store(layout, installation_id, create=True)
        try:
            lease.validate()
            _publish(directory, f"{artifact.sha256}.json", raw)
            lease.validate()
            _publish(directory, f"{artifact.sha256}.{receipt.context_sha256}.receipt.json", encoded)
            lease.validate()
        finally:
            os.close(directory)
    return receipt


@dataclass(frozen=True, slots=True)
class _SupportRead:
    budget: ReadBudget | None
    helper: HelperObservation | None = None


def read_support(
    layout: InstallLayout,
    installation_id: UUID,
    record_sha256: str,
    context_sha256: str,
    *,
    budget: ReadBudget | None = None,
) -> StoredSupport:
    """Read one explicitly selected local record and receipt without network access."""
    return _read_support(
        layout, installation_id, record_sha256, context_sha256, _SupportRead(budget)
    )


def read_selected_support(
    selection: ImportedSupport, budget: ReadBudget, helper: HelperObservation | None
) -> StoredSupport:
    """Read a selected record while retaining the caller's helper observation."""
    return _read_support(
        selection.layout,
        selection.installation_id,
        selection.record_sha256,
        selection.context_sha256,
        _SupportRead(budget, helper),
    )


def _read_support(
    layout: InstallLayout,
    installation_id: UUID,
    record_sha256: str,
    context_sha256: str,
    options: _SupportRead,
) -> StoredSupport:
    budget = options.budget
    if type(installation_id) is not UUID or any(
        not isinstance(value, str) or re.fullmatch(r"[a-f0-9]{64}", value) is None
        for value in (record_sha256, context_sha256)
    ):
        _fail("Support selection requires exact SHA-256 identities.")
    with completed_installation(
        layout, installation_id, budget=budget, helper_observation=options.helper
    ) as installation:
        directory = _open_store(layout, installation_id, create=False)
        try:
            raw = _read_owned(directory, f"{record_sha256}.json", MAX_RECORD_BYTES, budget)
            receipt_bytes = _read_owned(
                directory,
                f"{record_sha256}.{context_sha256}.receipt.json",
                _RECEIPT_MAX_BYTES,
                budget,
            )
            try:
                receipt_value = json.loads(receipt_bytes)
            except (ValueError, UnicodeError) as error:
                msg = "Support receipt is invalid."
                raise SupportStoreError(msg) from error
            if (
                isinstance(receipt_value, dict)
                and receipt_value.get("format") == _CATALOG_RECORD_FORMAT
            ):
                context = SupportContext(
                    layout,
                    installation_id,
                    installation.binding,
                    installation.release,
                    installation.release.name,
                )
                return StoredSupport(
                    raw,
                    _read_catalog_record(
                        context,
                        directory,
                        (raw, record_sha256),
                        (receipt_bytes, context_sha256),
                        budget,
                    ),
                )
        finally:
            os.close(directory)
        try:
            value: object = json.loads(receipt_bytes)
        except (ValueError, UnicodeError) as error:
            message = "Support receipt is invalid."
            raise SupportStoreError(message) from error
        if not isinstance(value, dict) or set(value) != {
            "format",
            "installation_id",
            "artifact",
            "asset_id",
            "gc_source",
            "repository",
            "workflow",
            "installation_binding",
        }:
            _fail("Support receipt is invalid.")
        artifact_data, source_data = value["artifact"], value["gc_source"]
        if (
            not isinstance(artifact_data, dict)
            or set(artifact_data) != {"sha256", "size"}
            or not isinstance(source_data, dict)
            or set(source_data) != {"commit", "ref"}
        ):
            _fail("Support receipt identities are invalid.")
        try:
            artifact = ArtifactIdentity(artifact_data["sha256"], artifact_data["size"])
            source = SourceIdentity(source_data["commit"], source_data["ref"])
            receipt = _receipt(
                installation_id, artifact, value["asset_id"], source, installation.binding
            )
        except (TypeError, ValueError) as error:
            message = "Support receipt identities are invalid."
            raise SupportStoreError(message) from error
        if (
            receipt.artifact.sha256 != record_sha256
            or receipt.context_sha256 != context_sha256
            or receipt_bytes != _encoded(value)
            or value
            != _context(installation_id, artifact, receipt.asset_id, source, installation.binding)
            or len(raw) != artifact.size
            or hashlib.sha256(raw).hexdigest() != record_sha256
        ):
            _fail("Stored support context or bytes do not match the selection.")
        parse_record(raw)
        return StoredSupport(raw, receipt)


_SELECTION_FORMAT = "codex-session-gc-support-selection-v1"
_SELECTION_MAX_BYTES = 16384


@dataclass(frozen=True, slots=True)
class SelectionToken:
    """Opaque observation of the previous pin used as a race precondition."""

    identity: tuple[int, int, int, int, int] | None
    raw: bytes | None


@dataclass(frozen=True, slots=True)
class SelectionObservation:
    """Saved selection and a token, including malformed but safely read pins."""

    status: str
    selection: object | None
    token: SelectionToken | None
    detail: str


def _pin_token(directory: int, budget: ReadBudget | None) -> SelectionToken:
    try:
        before = os.stat("selection.json", dir_fd=directory, follow_symlinks=False)
    except FileNotFoundError:
        return SelectionToken(None, None)
    raw = _read_owned(directory, "selection.json", _SELECTION_MAX_BYTES, budget)
    after = os.stat("selection.json", dir_fd=directory, follow_symlinks=False)

    def identity(x: os.stat_result) -> tuple[int, int, int, int, int]:
        return x.st_dev, x.st_ino, x.st_size, x.st_mtime_ns, x.st_ctime_ns

    if identity(before) != identity(after):
        _fail("Support selection changed during observation.")
    return SelectionToken(identity(after), raw)


def _parse_selection(
    context: SupportContext, raw: bytes | None
) -> BundledSupport | ImportedSupport:

    if raw is None:
        return BundledSupport()

    def unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
        result: dict[str, object] = {}
        for key, value in pairs:
            if key in result:
                msg = "Duplicate selection key."
                raise ValueError(msg)
            result[key] = value
        return result

    data = json.loads(raw, object_pairs_hook=unique)
    binding = data.get("installation_binding") if isinstance(data, dict) else None
    if (
        not isinstance(data, dict)
        or set(data) != {"format", "installation_id", "installation_binding", "selection"}
        or not isinstance(binding, dict)
        or set(binding) != {"manifest_sha256", "launcher_sha256", "launcher_size"}
        or type(binding["manifest_sha256"]) is not str
        or type(binding["launcher_sha256"]) is not str
        or type(binding["launcher_size"]) is not int
        or data["format"] != _SELECTION_FORMAT
        or data["installation_id"] != str(context.installation_id)
        or data["installation_binding"] != asdict(context.binding)
    ):
        msg = "Support selection does not match the installation."
        raise ValueError(msg)
    choice = data["selection"]
    if choice == {"kind": "bundled"}:
        return BundledSupport()
    if (
        isinstance(choice, dict)
        and set(choice) == {"kind", "record_sha256", "context_sha256"}
        and choice["kind"] == "imported"
    ):
        return ImportedSupport(
            context.layout,
            context.installation_id,
            choice["record_sha256"],
            choice["context_sha256"],
        )
    msg = "Support selection is malformed."
    raise ValueError(msg)


def read_selection(
    context: SupportContext, budget: ReadBudget | None = None
) -> SelectionObservation:
    """Read the pin without substituting bundled data for unsafe or malformed state."""
    try:
        with completed_installation(
            context.layout, context.installation_id, budget=budget
        ) as installed:
            if installed.binding != context.binding or installed.release != context.release:
                _fail("Installation changed since context resolution.")
            try:
                directory = _open_store(context.layout, context.installation_id, create=False)
            except FileNotFoundError:
                # Check any existing parent before treating a missing child as absence.
                parent = context.layout.base / "support"
                if parent.exists() or parent.is_symlink():
                    _owned_directory(parent)
                    info = parent.lstat()
                    if info.st_mode & 0o077:
                        _fail("Support directory is not private.")
                token = SelectionToken(None, None)
            else:
                try:
                    token = _pin_token(directory, budget)
                finally:
                    os.close(directory)
        try:
            selection = _parse_selection(context, token.raw)
        except (ValueError, TypeError, UnicodeError, RecursionError) as error:
            return SelectionObservation("unavailable", None, token, str(error))
        return SelectionObservation(
            "bundled" if token.raw is None else "configured", selection, token, ""
        )
    except (OSError, ValueError, SupportStoreError, ActivationError, InstallationError) as error:
        return SelectionObservation("unavailable", None, None, str(error))


def resolve_support_selection(
    context: SupportContext, override: object | None, budget: ReadBudget | None = None
) -> SelectionObservation:
    """Resolve explicit or saved support; missing selected evidence remains unavailable."""
    observed = (
        read_selection(context, budget)
        if override is None
        else SelectionObservation("override", override, None, "")
    )
    if isinstance(observed.selection, ImportedSupport):
        try:
            read_support(
                observed.selection.layout,
                observed.selection.installation_id,
                observed.selection.record_sha256,
                observed.selection.context_sha256,
                budget=budget,
            )
        except (
            OSError,
            ValueError,
            SupportStoreError,
            ActivationError,
            InstallationError,
        ) as error:
            return SelectionObservation(
                "unavailable", observed.selection, observed.token, str(error)
            )
    elif observed.selection is not None and not isinstance(observed.selection, BundledSupport):
        return SelectionObservation(
            "unavailable", None, observed.token, "Invalid selection override."
        )
    return observed


def reset_selection(
    context: SupportContext, expected_selection: SelectionToken, cancellation: Event | None = None
) -> str:
    """Atomically replace the observed pin with an explicit bundled choice."""
    return save_selection(context, BundledSupport(), expected_selection, cancellation)


def _replace_pin(
    directory: int, encoded: bytes, cancellation: Event | None, name: str = "selection.json"
) -> str:
    """Write and sync one complete pin, observing cancellation before replacement."""
    temporary = f".support-{secrets.token_hex(16)}.tmp"
    fd = os.open(
        temporary,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
        0o600,
        dir_fd=directory,
    )
    identity = os.fstat(fd)
    replaced = False
    try:
        with os.fdopen(fd, "wb") as output:
            output.write(encoded)
            output.flush()
            os.fsync(output.fileno())
        if cancellation is not None and cancellation.is_set():
            return "cancelled"
        os.replace(temporary, name, src_dir_fd=directory, dst_dir_fd=directory)
        replaced = True
        os.fsync(directory)
    except OSError:
        if replaced:
            return "unknown"
        raise
    finally:
        try:
            current = os.stat(temporary, dir_fd=directory, follow_symlinks=False)
            if (current.st_dev, current.st_ino) == (identity.st_dev, identity.st_ino):
                os.unlink(temporary, dir_fd=directory)
        except FileNotFoundError:
            pass
    return "saved"


def _validate_expected_import(context: SupportContext, expected: SelectionToken) -> None:
    try:
        _parse_selection(context, expected.raw)
    except (ValueError, TypeError, UnicodeError, RecursionError) as error:
        msg = "A malformed saved selection requires an explicit reset."
        raise SupportStoreError(msg) from error


def _compare_selection(directory: int, expected: SelectionToken) -> None:
    if _pin_token(directory, None) != expected:
        msg = "Support selection changed since observation."
        raise SupportConflictError(msg)


def _selection_encoded(context: SupportContext, selection: object) -> bytes:
    if isinstance(selection, ImportedSupport):
        if (
            selection.layout != context.layout
            or selection.installation_id != context.installation_id
        ):
            _fail("Selection belongs to a different installation.")
        choice = {
            "kind": "imported",
            "record_sha256": selection.record_sha256,
            "context_sha256": selection.context_sha256,
        }
    elif isinstance(selection, BundledSupport):
        choice = {"kind": "bundled"}
    else:
        _fail("Invalid support selection.")
    return _encoded(
        {
            "format": _SELECTION_FORMAT,
            "installation_id": str(context.installation_id),
            "installation_binding": asdict(context.binding),
            "selection": choice,
        }
    )


def _check_catalog_selection(
    context: SupportContext, directory: int, stored: StoredSupport, expected: ChannelToken | None
) -> None:
    if not isinstance(stored.receipt, CatalogRecordReceipt):
        return
    if type(expected) is not ChannelToken:
        _fail("Catalog-origin selection requires an observed channel token.")
    channel = _read_channel_directory(context, directory, None)
    if channel.token != expected:
        msg = "Catalog observation changed since selection."
        raise SupportConflictError(msg)
    if (
        channel.catalog is None
        or channel.catalog.sha256 != stored.receipt.catalog_sha256
        or channel.catalog_context_sha256 != stored.receipt.catalog_context_sha256
    ):
        msg = "Selected assessment is not from the observed catalog."
        raise SupportConflictError(msg)


@dataclass(frozen=True, slots=True)
class CatalogSelectionGuard:
    """Expected catalog head and a held current helper for catalog selection."""

    head: ChannelToken
    helper: HelperObservation
    budget: ReadBudget


def _prepare_selection(
    context: SupportContext,
    selection: object,
    expected: SelectionToken,
    helper: HelperObservation | None,
    budget: ReadBudget | None,
) -> StoredSupport | None:
    if not isinstance(selection, ImportedSupport):
        return None
    _validate_expected_import(context, expected)
    stored = read_support(
        context.layout,
        context.installation_id,
        selection.record_sha256,
        selection.context_sha256,
        budget=budget,
    )
    _check_execution_agreement(context, stored.raw, budget)
    if (
        helper is not None
        and helper.digest.hex() != parse_record(stored.raw).execution.helper_sha256
    ):
        msg = "Current helper differs from the selected assessment."
        raise ExecutionMismatchError(msg)
    return stored


def save_selection(
    context: SupportContext,
    selection: object,
    expected_selection: SelectionToken,
    cancellation: Event | None = None,
    *,
    catalog_guard: CatalogSelectionGuard | None = None,
) -> str:
    """Compare and replace the saved choice under the installation lock."""
    if type(expected_selection) is not SelectionToken:
        _fail("An observed selection token is required.")
    encoded = _selection_encoded(context, selection)
    helper_observation = catalog_guard.helper if catalog_guard is not None else None
    budget = catalog_guard.budget if catalog_guard is not None else None
    effect_started = False
    try:
        with (
            installation_lock(context.layout),
            completed_installation(
                context.layout,
                context.installation_id,
                budget=budget,
                helper_observation=helper_observation,
            ) as installed,
        ):
            if installed.binding != context.binding or installed.release != context.release:
                _fail("Installation changed since context resolution.")
            stored = _prepare_selection(
                context, selection, expected_selection, helper_observation, budget
            )
            directory = _open_store(context.layout, context.installation_id, create=True)
            try:
                _compare_selection(directory, expected_selection)
                if stored is not None:
                    _check_catalog_selection(
                        context, directory, stored, catalog_guard.head if catalog_guard else None
                    )
                if cancellation is not None and cancellation.is_set():
                    return "cancelled"
                if helper_observation is not None and budget is not None:
                    helper_observation.validate(budget)
                if expected_selection.raw == encoded:
                    return "unchanged"
                outcome = _replace_pin(directory, encoded, cancellation)
                effect_started = outcome in ("saved", "unknown")
                if outcome != "saved":
                    return outcome
                return "selected" if isinstance(selection, ImportedSupport) else "bundled"
            finally:
                os.close(directory)
    except OSError, ValueError, SupportStoreError, ActivationError, InstallationError:
        if effect_started:
            return "unknown"
        raise


class ExecutionAgreement(StrEnum):
    """Agreement of a record with a selected installation's execution."""

    MATCH = "match"
    MISMATCH = "mismatch"
    UNKNOWN = "unknown"


def compare_installed_execution(
    record: SupportRecord, resources: InstalledSupportResources
) -> ExecutionAgreement:
    """Compare identities; the native-input value remains a profile declaration."""
    native_inputs = _profile_native_inputs(resources.profile)
    if native_inputs is None:
        return ExecutionAgreement.UNKNOWN
    execution = record.execution
    if (
        execution.helper_sha256 != resources.helper_sha256
        or execution.profile_sha256 != hashlib.sha256(resources.profile).hexdigest()
        or execution.native_inputs_sha256 != native_inputs
    ):
        return ExecutionAgreement.MISMATCH
    return ExecutionAgreement.MATCH


def _check_execution_agreement(
    context: SupportContext, raw: bytes, budget: ReadBudget | None = None
) -> None:
    """Match the installed helper and wheel profile to a parsed advisory record."""
    if budget is None:
        budget = ReadBudget(512 * 1024 * 1024, time.monotonic() + 120)
    try:
        resources = read_installed_support_resources(context, budget)
    except (KeyError, zipfile.BadZipFile) as error:
        msg = "Installed execution identity is unavailable."
        raise SupportStoreError(msg) from error
    agreement = compare_installed_execution(parse_record(raw), resources)
    if agreement is ExecutionAgreement.UNKNOWN:
        _fail("Installed profile declaration is unavailable.")
    if agreement is ExecutionAgreement.MISMATCH:
        msg = "Support execution identity differs; update the full installation."
        raise ExecutionMismatchError(msg)


class ExecutionMismatchError(SupportStoreError):
    """The installed execution identity differs from the support record."""


_CHANNEL_FORMAT = "codex-session-gc-catalog-observation-v1"
_CATALOG_RECEIPT_FORMAT = "codex-session-gc-catalog-intake-v1"
_CATALOG_RECORD_FORMAT = "codex-session-gc-catalog-record-intake-v1"
_CHANNEL_MAX_BYTES = 16384
_TIME_MAX_CHARS = 64


@dataclass(frozen=True, slots=True)
class ChannelToken:
    """Exact observed channel head for compare-and-swap."""

    identity: tuple[int, int, int, int, int] | None
    raw: bytes | None


@dataclass(frozen=True, slots=True)
class ChannelObservation:
    """Last durable local catalog observation, independently of the support pin."""

    status: str
    catalog: Catalog | None
    token: ChannelToken | None
    catalog_context_sha256: str | None
    last_checked_at: str | None
    detail: str


@dataclass(frozen=True, slots=True)
class ChannelMutation:
    """Outcome of a channel head replacement and its local observation."""

    outcome: str
    observation: ChannelObservation


@dataclass(frozen=True, slots=True)
class CatalogRecordedPublication:
    """Saved catalog verification origin; no fresh authentication is implied."""

    source: SourceIdentity
    run_id: int
    run_attempt: int
    publication_job_id: int
    bundle: ArtifactIdentity
    observed_at: str


@dataclass(frozen=True, slots=True)
class CatalogRecordReceipt:
    """Catalog-authenticated membership, not an individual record attestation."""

    installation_id: UUID
    installation_binding: InstallBinding
    artifact: ArtifactIdentity
    context_sha256: str
    catalog_sha256: str
    catalog_context_sha256: str
    revision: int
    consumer_manifest_sha256: str
    target: CatalogTarget
    publication: CatalogRecordedPublication

    @property
    def origin(self) -> str:
        """Identify membership evidence without claiming fresh verification."""
        return "catalog_authenticated_membership"

    @property
    def claim_verified(self) -> Literal[False]:
        """A published claim is not proof of its conclusion."""
        return False

    @property
    def authorizes_operation(self) -> Literal[False]:
        """Catalog membership does not authorize cleanup."""
        return False


@dataclass(frozen=True, slots=True)
class ChannelDisposition:
    """A historical selected claim compared with the last locally admitted catalog."""

    status: str
    catalog_sha256: str | None
    revision: int | None
    last_checked_at: str | None
    decision: CatalogDecision | None
    detail: str


def _channel_token(directory: int, budget: ReadBudget | None) -> ChannelToken:
    try:
        before = os.stat("channel.json", dir_fd=directory, follow_symlinks=False)
    except FileNotFoundError:
        return ChannelToken(None, None)
    raw = _read_owned(directory, "channel.json", _CHANNEL_MAX_BYTES, budget)
    after = os.stat("channel.json", dir_fd=directory, follow_symlinks=False)

    def identity(value: os.stat_result) -> tuple[int, int, int, int, int]:
        return value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, value.st_ctime_ns

    if identity(before) != identity(after):
        _fail("Catalog observation changed during reading.")
    return ChannelToken(identity(after), raw)


def _json_object(raw: bytes) -> dict[str, object]:
    def unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
        value: dict[str, object] = {}
        for key, item in pairs:
            if key in value:
                _fail("Duplicate catalog receipt field.")
            value[key] = item
        return value

    result = json.loads(raw, object_pairs_hook=unique)
    if not isinstance(result, dict) or _encoded(result) != raw:
        _fail("Catalog receipt is not canonical.")
    return result


def _valid_time(value: object) -> bool:
    if not isinstance(value, str) or len(value) > _TIME_MAX_CHARS:
        return False
    try:
        return datetime.fromisoformat(value).utcoffset() is not None
    except ValueError:
        return False


def _same_object(value: object, expected: dict[str, object]) -> bool:
    return isinstance(value, dict) and _encoded(value) == _encoded(expected)


def _catalog_context(context: SupportContext, verified: VerifiedCatalog) -> dict[str, object]:
    publication = verified.publication
    return {
        "format": _CATALOG_RECEIPT_FORMAT,
        "installation_id": str(context.installation_id),
        "installation_binding": asdict(context.binding),
        "catalog": {
            "sha256": verified.catalog.sha256,
            "size": len(verified.raw),
            "revision": verified.catalog.revision,
        },
        "publisher": {
            "repository": REPOSITORY,
            "workflow": CATALOG_SIGNER_WORKFLOW,
            "source": asdict(publication.source),
            "run_id": publication.run_id,
            "run_attempt": publication.run_attempt,
            "publication_job_id": publication.job_id,
            "source_repository_id": int(SOURCE_REPOSITORY_ID),
            "source_owner_id": int(SOURCE_OWNER_ID),
        },
        "attestation_bundle": asdict(publication.bundle),
        "observed_at": publication.observed_at,
    }


def _read_catalog_context(
    directory: int,
    context: SupportContext,
    identity: tuple[str, str, int],
    budget: ReadBudget | None,
) -> tuple[Catalog, CatalogRecordedPublication]:
    catalog_sha, context_sha, revision = identity
    if any(re.fullmatch(r"[a-f0-9]{64}", value) is None for value in (catalog_sha, context_sha)):
        _fail("Catalog identities are invalid.")
    raw = _read_owned(directory, f"catalog-{catalog_sha}.json", MANIFEST_MAX_BYTES, budget)
    receipt_raw = _read_owned(
        directory, f"catalog-{catalog_sha}.{context_sha}.receipt.json", _RECEIPT_MAX_BYTES, budget
    )
    receipt = _json_object(receipt_raw)
    if hashlib.sha256(receipt_raw).hexdigest() != context_sha:
        _fail("Catalog receipt identity differs.")
    expected_keys = {
        "format",
        "installation_id",
        "installation_binding",
        "catalog",
        "publisher",
        "attestation_bundle",
        "observed_at",
    }
    publisher = receipt.get("publisher")
    bundle = receipt.get("attestation_bundle")
    if (
        set(receipt) != expected_keys
        or receipt["format"] != _CATALOG_RECEIPT_FORMAT
        or receipt["installation_id"] != str(context.installation_id)
        or not _same_object(receipt["installation_binding"], asdict(context.binding))
        or not _same_object(
            receipt["catalog"], {"sha256": catalog_sha, "size": len(raw), "revision": revision}
        )
        or not isinstance(publisher, dict)
        or set(publisher)
        != {
            "repository",
            "workflow",
            "source",
            "run_id",
            "run_attempt",
            "publication_job_id",
            "source_repository_id",
            "source_owner_id",
        }
        or publisher["repository"] != REPOSITORY
        or publisher["workflow"] != CATALOG_SIGNER_WORKFLOW
        or publisher["source_repository_id"] != int(SOURCE_REPOSITORY_ID)
        or publisher["source_owner_id"] != int(SOURCE_OWNER_ID)
        or any(
            type(publisher[key]) is not int or publisher[key] <= 0
            for key in ("run_id", "run_attempt", "publication_job_id")
        )
        or not isinstance(bundle, dict)
        or set(bundle) != {"sha256", "size"}
        or not isinstance(bundle["sha256"], str)
        or re.fullmatch(r"[a-f0-9]{64}", bundle["sha256"]) is None
        or type(bundle["size"]) is not int
        or not 0 < bundle["size"] <= MANIFEST_MAX_BYTES
        or not isinstance(receipt["observed_at"], str)
        or not _valid_time(receipt["observed_at"])
    ):
        _fail("Catalog receipt context is invalid.")
    source = publisher["source"]
    if (
        not isinstance(source, dict)
        or set(source) != {"commit", "ref"}
        or source["ref"] != "refs/heads/main"
        or not isinstance(source["commit"], str)
        or re.fullmatch(r"[a-f0-9]{40}", source["commit"]) is None
    ):
        _fail("Catalog publisher source is invalid.")
    catalog = parse_catalog(raw)
    if catalog.sha256 != catalog_sha or catalog.revision != revision:
        _fail("Catalog bytes do not match their observation.")
    publication = CatalogRecordedPublication(
        SourceIdentity(source["commit"], source["ref"]),
        publisher["run_id"],
        publisher["run_attempt"],
        publisher["publication_job_id"],
        ArtifactIdentity(bundle["sha256"], bundle["size"]),
        receipt["observed_at"],
    )
    return catalog, publication


def _require_no_saved_catalog_pin(
    context: SupportContext, directory: int, budget: ReadBudget | None
) -> None:
    """A valid membership pin proves a channel existed; missing head cannot be virgin."""
    pin = _pin_token(directory, budget)
    selection = _parse_selection(context, pin.raw)
    if not isinstance(selection, ImportedSupport):
        return
    receipt_raw = _read_owned(
        directory,
        f"{selection.record_sha256}.{selection.context_sha256}.receipt.json",
        _RECEIPT_MAX_BYTES,
        budget,
    )
    receipt = _json_object(receipt_raw)
    if receipt.get("format") != _CATALOG_RECORD_FORMAT:
        return
    raw = _read_owned(directory, f"{selection.record_sha256}.json", MAX_RECORD_BYTES, budget)
    _read_catalog_record(
        context,
        directory,
        (raw, selection.record_sha256),
        (receipt_raw, selection.context_sha256),
        budget,
    )
    _fail("Catalog observation is missing despite a saved catalog membership.")


def _read_channel_directory(
    context: SupportContext, directory: int, budget: ReadBudget | None
) -> ChannelObservation:
    token = _channel_token(directory, budget)
    if token.raw is None:
        _require_no_saved_catalog_pin(context, directory, budget)
        return ChannelObservation(
            "not_observed", None, token, None, None, "No catalog has been admitted."
        )
    value = _json_object(token.raw)
    if (
        set(value)
        != {
            "format",
            "installation_id",
            "installation_binding",
            "catalog_sha256",
            "catalog_context_sha256",
            "revision",
            "last_checked_at",
        }
        or value["format"] != _CHANNEL_FORMAT
        or value["installation_id"] != str(context.installation_id)
        or not _same_object(value["installation_binding"], asdict(context.binding))
        or not isinstance(value["catalog_sha256"], str)
        or not isinstance(value["catalog_context_sha256"], str)
        or type(value["revision"]) is not int
        or value["revision"] <= 0
        or not isinstance(value["last_checked_at"], str)
        or not _valid_time(value["last_checked_at"])
    ):
        _fail("Catalog observation is malformed or belongs to another installation.")
    catalog, _publication = _read_catalog_context(
        directory,
        context,
        (value["catalog_sha256"], value["catalog_context_sha256"], value["revision"]),
        budget,
    )
    return ChannelObservation(
        "observed",
        catalog,
        token,
        value["catalog_context_sha256"],
        value["last_checked_at"],
        "Recorded verification; remote freshness not checked.",
    )


def read_channel(context: SupportContext, budget: ReadBudget | None = None) -> ChannelObservation:
    """Read the last admitted catalog without network access or selection mutation."""
    try:
        with completed_installation(
            context.layout, context.installation_id, budget=budget
        ) as installed:
            if installed.binding != context.binding or installed.release != context.release:
                _fail("Installation changed since context resolution.")
            try:
                directory = _open_store(context.layout, context.installation_id, create=False)
            except FileNotFoundError:
                parent = context.layout.base / "support"
                if parent.exists() or parent.is_symlink():
                    _owned_directory(parent)
                    if parent.lstat().st_mode & 0o077:
                        _fail("Support directory is not private.")
                return ChannelObservation(
                    "not_observed",
                    None,
                    ChannelToken(None, None),
                    None,
                    None,
                    "No catalog has been admitted.",
                )
            try:
                return _read_channel_directory(context, directory, budget)
            finally:
                os.close(directory)
    except (OSError, ValueError, SupportStoreError, ActivationError, InstallationError) as error:
        return ChannelObservation("unavailable", None, None, None, None, str(error))


def _validate_channel_transition(before: ChannelObservation, parsed: Catalog) -> None:
    if before.catalog is None:
        return
    try:
        validate_observed_transition(before.catalog, parsed)
    except CatalogError as error:
        msg = "Catalog revision or retained decisions conflict with the observed head."
        raise SupportConflictError(msg) from error


def observe_catalog(
    context: SupportContext,
    verified: VerifiedCatalog,
    expected_head: ChannelToken,
    cancellation: Event | None = None,
) -> ChannelMutation:
    """Admit an authenticated snapshot and advance its installation-bound high-water."""
    if type(verified) is not VerifiedCatalog or type(expected_head) is not ChannelToken:
        _fail("A verified catalog and observed channel token are required.")
    parsed = parse_catalog(verified.raw)
    if (
        parsed != verified.catalog
        or verified.publication.catalog.sha256 != parsed.sha256
        or verified.publication.catalog.size != len(verified.raw)
    ):
        _fail("Verified catalog bytes disagree with publication identity.")
    effect_started = False
    try:
        with (
            installation_lock(context.layout),
            completed_installation(context.layout, context.installation_id) as installed,
        ):
            if installed.binding != context.binding or installed.release != context.release:
                _fail("Installation changed since context resolution.")
            directory = _open_store(context.layout, context.installation_id, create=True)
            try:
                before = _read_channel_directory(context, directory, None)
                if before.token != expected_head:
                    msg = "Catalog observation changed since reading."
                    raise SupportConflictError(msg)
                _validate_channel_transition(before, parsed)
                receipt_data = _catalog_context(context, verified)
                if (
                    before.catalog is not None
                    and before.catalog.sha256 == parsed.sha256
                    and before.catalog_context_sha256
                ):
                    previous_raw = _read_owned(
                        directory,
                        f"catalog-{parsed.sha256}.{before.catalog_context_sha256}.receipt.json",
                        _RECEIPT_MAX_BYTES,
                    )
                    previous = _json_object(previous_raw)
                    old_identity = {k: v for k, v in previous.items() if k != "observed_at"}
                    new_identity = {k: v for k, v in receipt_data.items() if k != "observed_at"}
                    if old_identity == new_identity:
                        receipt_data = previous
                receipt_raw = _encoded(receipt_data)
                receipt_sha = hashlib.sha256(receipt_raw).hexdigest()
                _publish(directory, f"catalog-{parsed.sha256}.json", verified.raw)
                _publish(
                    directory, f"catalog-{parsed.sha256}.{receipt_sha}.receipt.json", receipt_raw
                )
                _read_catalog_context(
                    directory, context, (parsed.sha256, receipt_sha, parsed.revision), None
                )
                head = _encoded(
                    {
                        "format": _CHANNEL_FORMAT,
                        "installation_id": str(context.installation_id),
                        "installation_binding": asdict(context.binding),
                        "catalog_sha256": parsed.sha256,
                        "catalog_context_sha256": receipt_sha,
                        "revision": parsed.revision,
                        "last_checked_at": datetime.now(UTC).isoformat(),
                    }
                )
                outcome = _replace_pin(directory, head, cancellation, "channel.json")
                effect_started = outcome in ("saved", "unknown")
                observed = (
                    _read_channel_directory(context, directory, None) if effect_started else before
                )
            finally:
                os.close(directory)
        return ChannelMutation("observed" if outcome == "saved" else outcome, observed)
    except OSError, ValueError, SupportStoreError, ActivationError, InstallationError:
        if effect_started:
            unavailable = ChannelObservation(
                "unavailable",
                None,
                None,
                None,
                None,
                "Catalog replacement outcome requires offline observation.",
            )
            return ChannelMutation("unknown", unavailable)
        raise


def _catalog_record_context(
    context: SupportContext, assessment: CatalogAssessment, catalog_context_sha: str
) -> dict[str, object]:
    return {
        "format": _CATALOG_RECORD_FORMAT,
        "installation_id": str(context.installation_id),
        "installation_binding": asdict(context.binding),
        "artifact": {"sha256": assessment.decision.record_sha256, "size": len(assessment.raw)},
        "origin": "catalog_authenticated_membership",
        "catalog": {
            "sha256": assessment.verified_catalog.catalog.sha256,
            "context_sha256": catalog_context_sha,
            "revision": assessment.verified_catalog.catalog.revision,
        },
        "consumer_manifest_sha256": assessment.manifest_sha256,
        "target": asdict(assessment.decision.target),
    }


def _read_catalog_record(
    context: SupportContext,
    directory: int,
    record_data: tuple[bytes, str],
    receipt_data: tuple[bytes, str],
    budget: ReadBudget | None,
) -> CatalogRecordReceipt:
    raw, record_sha = record_data
    receipt_raw, context_sha = receipt_data
    receipt = _json_object(receipt_raw)
    if hashlib.sha256(receipt_raw).hexdigest() != context_sha or set(receipt) != {
        "format",
        "installation_id",
        "installation_binding",
        "artifact",
        "origin",
        "catalog",
        "consumer_manifest_sha256",
        "target",
    }:
        _fail("Catalog record receipt is invalid.")
    artifact = receipt["artifact"]
    catalog_info = receipt["catalog"]
    target = receipt["target"]
    if (
        receipt["format"] != _CATALOG_RECORD_FORMAT
        or receipt["installation_id"] != str(context.installation_id)
        or not _same_object(receipt["installation_binding"], asdict(context.binding))
        or receipt["origin"] != "catalog_authenticated_membership"
        or receipt["consumer_manifest_sha256"] != context.binding.manifest_sha256
        or not isinstance(artifact, dict)
        or set(artifact) != {"sha256", "size"}
        or artifact["sha256"] != record_sha
        or type(artifact["size"]) is not int
        or artifact["size"] != len(raw)
        or hashlib.sha256(raw).hexdigest() != record_sha
        or not isinstance(catalog_info, dict)
        or set(catalog_info) != {"sha256", "context_sha256", "revision"}
        or not isinstance(catalog_info["sha256"], str)
        or not isinstance(catalog_info["context_sha256"], str)
        or type(catalog_info["revision"]) is not int
        or catalog_info["revision"] <= 0
        or not isinstance(target, dict)
        or set(target) != {"repository", "source"}
        or not isinstance(target["source"], dict)
        or set(target["source"]) != {"commit", "ref"}
    ):
        _fail("Catalog record receipt context is invalid.")
    catalog, publication = _read_catalog_context(
        directory,
        context,
        (catalog_info["sha256"], catalog_info["context_sha256"], catalog_info["revision"]),
        budget,
    )
    record = parse_record(raw)
    selected_target = CatalogTarget(record.target.repository, record.target.source)
    if target != asdict(selected_target):
        _fail("Catalog record target differs from its receipt.")
    lookup = resolve_decision(catalog, context.binding.manifest_sha256, selected_target)
    if (
        lookup.decision is None
        or lookup.decision.record_sha256 != record_sha
        or lookup.decision.state is not DecisionState.SUPPORTED
    ):
        _fail("Catalog record is not a supported member of its recorded decision.")
    validate_assessment(catalog, context.binding.manifest_sha256, lookup.decision, raw)
    return CatalogRecordReceipt(
        context.installation_id,
        context.binding,
        ArtifactIdentity(record_sha, len(raw)),
        context_sha,
        catalog.sha256,
        catalog_info["context_sha256"],
        catalog.revision,
        context.binding.manifest_sha256,
        selected_target,
        publication,
    )


def promote_catalog_assessment(
    context: SupportContext, assessment: CatalogAssessment
) -> CatalogRecordReceipt:
    """Persist verified catalog membership without fabricating a direct record signature."""
    if (
        type(assessment) is not CatalogAssessment
        or assessment.manifest_sha256 != context.binding.manifest_sha256
    ):
        _fail("Catalog assessment does not identify this installation.")
    parsed = validate_assessment(
        assessment.verified_catalog.catalog,
        assessment.manifest_sha256,
        assessment.decision,
        assessment.raw,
    )
    if parsed != assessment.record or assessment.decision.state is not DecisionState.SUPPORTED:
        _fail("Catalog assessment is not an admitted supported decision.")
    with (
        installation_lock(context.layout),
        completed_installation(context.layout, context.installation_id) as installed,
    ):
        if installed.binding != context.binding or installed.release != context.release:
            _fail("Installation changed since context resolution.")
        directory = _open_store(context.layout, context.installation_id, create=True)
        try:
            head = _read_channel_directory(context, directory, None)
            if (
                head.catalog is None
                or head.catalog_context_sha256 is None
                or head.catalog.sha256 != assessment.verified_catalog.catalog.sha256
            ):
                msg = "Catalog observation changed before record promotion."
                raise SupportConflictError(msg)
            data = _catalog_record_context(context, assessment, head.catalog_context_sha256)
            receipt_raw = _encoded(data)
            context_sha = hashlib.sha256(receipt_raw).hexdigest()
            receipt = _read_catalog_record(
                context,
                directory,
                (assessment.raw, assessment.decision.record_sha256),
                (receipt_raw, context_sha),
                None,
            )
            _publish(directory, f"{receipt.artifact.sha256}.json", assessment.raw)
            _publish(
                directory, f"{receipt.artifact.sha256}.{context_sha}.receipt.json", receipt_raw
            )
            return receipt
        finally:
            os.close(directory)


def _selected_claim_bytes(
    context: SupportContext, selection: object | None, budget: ReadBudget | None
) -> bytes:
    if isinstance(selection, ImportedSupport):
        if (
            selection.layout != context.layout
            or selection.installation_id != context.installation_id
        ):
            _fail("Selected support belongs to a different installation.")
        stored = read_selected_support(
            selection, budget or ReadBudget(512 * 1024 * 1024, time.monotonic() + 120), None
        )
        raw = stored.raw
    elif isinstance(selection, BundledSupport):
        resources = read_installed_support_resources(
            context, budget or ReadBudget(512 * 1024 * 1024, time.monotonic() + 120)
        )
        if resources.record_raw is None:
            _fail("Bundled support record is unavailable.")
        raw = resources.record_raw
    else:
        _fail("Selected support target is unavailable.")
    return raw


def resolve_channel_disposition(
    context: SupportContext, selection: object | None, budget: ReadBudget | None = None
) -> ChannelDisposition:
    """Resolve an exact claim against the last local catalog without changing either."""
    head = read_channel(context, budget)
    if head.status == "unavailable":
        return ChannelDisposition("unavailable", None, None, None, None, head.detail)
    if head.catalog is None:
        return ChannelDisposition("channel_not_observed", None, None, None, None, head.detail)
    try:
        raw = _selected_claim_bytes(context, selection, budget)
        record = parse_record(raw)
        lookup = resolve_decision(
            head.catalog,
            context.binding.manifest_sha256,
            CatalogTarget(record.target.repository, record.target.source),
        )
        if lookup.decision is None:
            status = lookup.state.value
        elif lookup.decision.state is DecisionState.WITHDRAWN:
            status = "withdrawn"
        elif lookup.decision.record_sha256 != hashlib.sha256(raw).hexdigest():
            status = "superseded"
        else:
            status = "supported_as_observed"
        return ChannelDisposition(
            status,
            head.catalog.sha256,
            head.catalog.revision,
            head.last_checked_at,
            lookup.decision,
            head.detail,
        )
    except (OSError, ValueError, SupportStoreError, ActivationError, InstallationError) as error:
        return ChannelDisposition(
            "unavailable",
            head.catalog.sha256,
            head.catalog.revision,
            head.last_checked_at,
            None,
            str(error),
        )
