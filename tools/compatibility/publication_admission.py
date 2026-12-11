# Copyright (c) 2026

"""Bind newly introduced consumers to actual verified assembly manifests."""

from __future__ import annotations

from typing import TYPE_CHECKING

from tools.compatibility.publication_views import ProvenAssembly, _consumer_matches

if TYPE_CHECKING:
    from codex_session_gc.compatibility.catalog import Catalog, CatalogConsumer


class PublicationAdmissionError(ValueError):
    """A catalog consumer is not supported by reviewed assembly evidence."""


def _same_consumer(first: CatalogConsumer, second: CatalogConsumer) -> bool:
    return (
        first.manifest_sha256 == second.manifest_sha256
        and first.version == second.version
        and first.gc_source == second.gc_source
        and first.execution == second.execution
        and first.catalog_client_version == second.catalog_client_version
    )


def validate_consumer_assemblies(
    candidate: Catalog,
    previous: Catalog | None,
    new_assemblies: tuple[ProvenAssembly, ...],
) -> None:
    """Check new identities against live verified leases, reusing accepted prior identities.

    The caller must authenticate the previous publication and independently
    verify the named assembly run and consumer qualification. This function
    does not infer acceptance or authorization from catalog fields.
    """
    for proof in new_assemblies:
        if type(proof) is not ProvenAssembly:
            msg = "New assembly evidence is not a verified lease-backed proof."
            raise PublicationAdmissionError(msg)
        proof.validate()
    old = {} if previous is None else {item.manifest_sha256: item for item in previous.consumers}
    for consumer in candidate.consumers:
        previous_consumer = old.get(consumer.manifest_sha256)
        if previous_consumer is not None and _same_consumer(consumer, previous_consumer):
            continue
        matches = [
            proof
            for proof in new_assemblies
            if _consumer_matches(consumer, proof.assembly, proof.identity)
        ]
        if len(matches) != 1:
            msg = "New catalog consumer lacks one matching verified assembly."
            raise PublicationAdmissionError(msg)
