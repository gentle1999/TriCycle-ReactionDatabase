"""Idempotent persistence for Formula -> Topology -> Geometry."""

import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, cast
from uuid import UUID

import numpy as np
import numpy.typing as npt
from sqlalchemy import SmallInteger, String, and_, text
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlmodel import Session, col, select

from tricycle_reaction_db.application.dtos.chemistry import (
    NormalizedMoleculeRecord,
    NormalizedTopologyRecord,
)
from tricycle_reaction_db.application.services._persistence import (
    _acquire_identity_locks,
    _assert_record_matches,
    _flush_shared_entity,
    _new_entity,
    _project_owner_predicate,
    _require_id,
    source_atom_mapping_is_authoritative,
)
from tricycle_reaction_db.core.chemistry_config import GEOMETRY_MATCH_POLICY_VERSION
from tricycle_reaction_db.core.config import get_settings
from tricycle_reaction_db.core.units import radians_to_degrees
from tricycle_reaction_db.db.models import (
    Geometry,
    LogicalParticipantConcreteTopology,
    LogicalReaction,
    LogicalReactionParticipant,
    MappedReaction,
    MappedReactionParticipant,
    MolecularFormula,
    MolecularTopology,
    MolecularTopologyDerivation,
    ProjectGeometryCatalog,
)
from tricycle_reaction_db.domain.enums import GeometryAssignmentKind
from tricycle_reaction_db.domain.explicit_hydrogens import require_explicit_hydrogens
from tricycle_reaction_db.domain.internal_coordinates import (
    cartesian_from_internal_coordinates,
    proper_rigid_alignment,
)

type _GeometryKey = tuple[UUID, str, str, int, int]
type _MatchKey = tuple[_GeometryKey, int | None]

_IDENTITY_TRANSFORM: tuple[float, ...] = (
    1.0,
    0.0,
    0.0,
    0.0,
    0.0,
    1.0,
    0.0,
    0.0,
    0.0,
    0.0,
    1.0,
    0.0,
    0.0,
    0.0,
    0.0,
    1.0,
)


@dataclass(frozen=True, slots=True)
class PersistedMolecularTopology:
    formula: MolecularFormula
    topology: MolecularTopology
    topology_derivation: MolecularTopologyDerivation


@dataclass(frozen=True, slots=True)
class PersistedMolecularGeometry(PersistedMolecularTopology):
    geometry: Geometry
    geometry_assignment_kind: GeometryAssignmentKind = GeometryAssignmentKind.PARSED_EXACT
    observed_to_geometry_atom_indices: list[int] | None = None
    observed_to_geometry_transform: tuple[float, ...] = _IDENTITY_TRANSFORM
    coordinate_rmsd_angstrom: float = 0.0
    coordinate_max_abs_angstrom: float = 0.0


@dataclass(slots=True)
class GeometryPersistenceContext:
    """File-transaction caches for normalized identities and Geometry matching."""

    # A context is never shared between projects.  Keeping the owner on the
    # context prevents a batch import from falling back to the old global
    # Formula/Topology/Geometry identity namespace.
    project_id: UUID | None = None
    topologies: dict[tuple[str, ...], PersistedMolecularTopology] = field(default_factory=dict)
    formulas_by_hash: dict[str, MolecularFormula] = field(default_factory=dict)
    topologies_by_identity: dict[tuple[str, str], MolecularTopology] = field(default_factory=dict)
    topology_derivations_by_key: dict[tuple[UUID, str, str], MolecularTopologyDerivation] = field(
        default_factory=dict
    )
    # Effective upstreams are cached only for this transaction.  The cache is
    # invalidated whenever a newly materialized abstraction upstream appears
    # in the context, so a previous reflexive fallback cannot hide it.
    topology_upstreams_by_key: dict[tuple[UUID, str], tuple[MolecularTopology, ...]] = field(
        default_factory=dict
    )
    geometries_by_hash: dict[_GeometryKey, Geometry] = field(default_factory=dict)
    # Cache candidate sets, never winners. Precision and newly arrived frequency
    # evidence can change the result even for repeated hashes.
    equivalent_geometry_rows_by_key: dict[_MatchKey, tuple[Geometry, ...]] = field(
        default_factory=dict
    )
    frequency_geometry_ids: set[UUID] = field(default_factory=set)
    # Geometry rows created in the current SQLAlchemy transaction are not
    # visible to PostgreSQL until the fast-insert queue is flushed.  Keep a
    # small in-memory index so two near-equivalent observations in one
    # persistence microbatch reuse the first row instead of creating a pair
    # of hash-distinct Geometry records.
    in_memory_geometries_by_identity: dict[tuple[UUID, str, int, int], tuple[Geometry, ...]] = (
        field(default_factory=dict)
    )
    geometries_to_reconcile: dict[UUID, Geometry] = field(default_factory=dict)
    # Reaction participants are keyed by topology because reconciliation runs
    # once per newly observed Geometry.  Reusing this lookup avoids one SELECT
    # per Geometry when a batch contains many conformers of the same topology.
    reaction_participants_by_topology: dict[UUID, tuple[MappedReactionParticipant, ...]] = field(
        default_factory=dict
    )
    mapped_reactions_by_id: dict[UUID, MappedReaction] = field(default_factory=dict)
    # Reaction expansion visits the same logical reaction once per concrete
    # topology.  Keep its stable participant/reaction lookups in this
    # transaction instead of reloading the same rows for every visit.
    mapped_reactions_by_logical_reaction: dict[UUID, tuple[MappedReaction, ...]] = field(
        default_factory=dict
    )
    mapped_reaction_participants_by_reaction: dict[UUID, tuple[MappedReactionParticipant, ...]] = (
        field(default_factory=dict)
    )
    memberships_by_concrete_topology: dict[UUID, tuple[LogicalParticipantConcreteTopology, ...]] = (
        field(default_factory=dict)
    )
    # Mapping expansion validates many concrete reactions against the same
    # logical reaction. Keep both lookup directions so that validation and
    # target-topology construction do not issue one SELECT per participant.
    logical_participants_by_logical_reaction: dict[UUID, tuple[LogicalReactionParticipant, ...]] = (
        field(default_factory=dict)
    )
    logical_participants_by_id: dict[UUID, LogicalReactionParticipant] = field(default_factory=dict)
    molecular_topologies_by_id: dict[UUID, MolecularTopology] = field(default_factory=dict)
    # A mapped reaction can be created after its endpoint Geometry rows were
    # committed in an earlier ingestion microbatch. Keep those reactions in
    # the batch context so the reconciliation barrier performs the reverse
    # (reaction -> existing Geometry) lookup as well as the normal Geometry ->
    # existing reaction lookup.
    mapped_reactions_to_reconcile: dict[UUID, MappedReaction] = field(default_factory=dict)
    topologies_to_resolve_reactions: set[UUID] = field(default_factory=set)
    # A TS inference binds atom maps directly to its source atom indices.
    # Keep that authority across the later file-level reconciliation barrier,
    # which runs after the per-inference Session flag has been cleared.
    source_atom_order_authoritative: bool = False
    # Batch reaction creation can defer expansion until every topology and
    # participant row is visible to SQL. Keep those logical reactions for the
    # same reconciliation barrier that resolves newly persisted topologies.
    logical_reactions_to_resolve_mappings: dict[UUID, LogicalReaction] = field(default_factory=dict)
    # TS inference commonly repeats the same strict endpoint reaction across
    # files. The cache key is a digest of the mapped reaction plus the strict
    # endpoint/topology identities; reaction_smiles alone is not sufficient
    # because one logical reaction can have several concrete stereochemical
    # variants.
    inferred_reaction_maps_by_key: dict[str, dict[int, int]] = field(default_factory=dict)
    inferred_reaction_ids_by_key: dict[str, tuple[UUID, UUID]] = field(default_factory=dict)
    inferred_reaction_topology_records_by_key: dict[str, tuple[Any, ...]] = field(
        default_factory=dict
    )
    # Keep normalized TS endpoint and participant records for the lifetime of
    # their source inference. The upload path preloads these identities before
    # persistence; reusing them avoids normalizing the same MolGR graphs again
    # during reaction creation and endpoint-row persistence. This is pure
    # input-derived data, so savepoint rollback does not invalidate it and it
    # is intentionally excluded from context snapshots.
    inference_topology_records_by_object_id: dict[int, tuple[Any, Any]] = field(
        default_factory=dict
    )
    inferred_reaction_cache_hits: int = 0
    # Created lazily by batch reconciliation to avoid a module import cycle.
    reconciliation_cache: Any = None


def _require_geometry_project_context(
    context: GeometryPersistenceContext | None,
) -> UUID:
    """Require a project owner before materializing derived chemistry.

    Formula, topology, topology-derivation, and Geometry rows are never
    global identities.  Keeping this check at the persistence boundary makes
    an omitted context fail closed before a legacy ``NULL`` project namespace
    can be queried or populated.
    """

    if context is None or not isinstance(context.project_id, UUID):
        raise ValueError(
            "project-scoped molecular persistence requires a GeometryPersistenceContext "
            "with project_id"
        )
    return context.project_id


# Keep each set-based equivalence statement below the database statement
# timeout even when one file batch contains many thousands of frame keys.


class GeometryAssignmentAmbiguityError(ValueError):
    """Legacy error type retained for callers handling pre-v4 failures."""

    error_code = "geometry_assignment_ambiguous"
    rule_id = "geometry.unique-coordinate-match"

    def __init__(
        self,
        *,
        topology_id: object,
        observed_geometry_hash: str,
        candidate_ids: Sequence[object],
    ) -> None:
        self.topology_id = topology_id
        self.observed_geometry_hash = observed_geometry_hash
        self.candidate_ids = list(candidate_ids)
        super().__init__(
            "Geometry coordinate match is ambiguous under "
            f"{GEOMETRY_MATCH_POLICY_VERSION}: candidates={candidate_ids}"
        )

    def evidence(self) -> dict[str, object]:
        return {
            "rule_id": self.rule_id,
            "policy_version": GEOMETRY_MATCH_POLICY_VERSION,
            "outcome": "fail",
            "error_code": self.error_code,
            "topology_id": str(self.topology_id),
            "observed_geometry_hash": self.observed_geometry_hash,
            "candidate_geometry_ids": [str(candidate_id) for candidate_id in self.candidate_ids],
            "candidate_count": len(self.candidate_ids),
        }


def _topology_order_coordinates(
    coordinates: npt.NDArray[np.generic],
    topology_atom_indices: list[int],
) -> npt.NDArray[np.float64]:
    ordered = np.empty_like(np.asarray(coordinates, dtype=np.float64))
    for source_index, topology_index in enumerate(topology_atom_indices):
        ordered[topology_index] = coordinates[source_index]
    return ordered


def _coordinate_alignment(
    observed: npt.NDArray[np.float64],
    reference: npt.NDArray[np.float64],
) -> tuple[float, float, tuple[float, ...]]:
    """Align observed onto reference with a proper rigid transform."""

    return proper_rigid_alignment(observed, reference)


def _coordinate_tolerance(candidate_places: int | None, observed_places: int | None) -> float:
    if candidate_places is None and observed_places is None:
        return 1e-6
    places = min(p for p in (candidate_places, observed_places) if p is not None)
    return max(1e-8, 1.1 * 10.0 ** (-places))


def _verified_alignment(
    observed: npt.NDArray[np.float64],
    candidate: Geometry,
    coordinate_decimal_places: int | None,
) -> tuple[float, float, tuple[float, ...]] | None:
    # RDKit's serialized conformer may contain float32 coordinates. Reconstruct
    # the same float64 reference used by normalization from the SQL projections.
    projection = _geometry_projection_from_entity(candidate)
    if projection is None or len(observed) != candidate.atom_count:
        return None
    reference = cartesian_from_internal_coordinates(
        [atom.GetSymbol() for atom in candidate.mol.GetAtoms()],  # type: ignore[no-untyped-call]
        np.column_stack(projection),
    )
    alignment = _coordinate_alignment(observed, reference)
    tolerance = _coordinate_tolerance(
        candidate.minimum_coordinate_decimal_places, coordinate_decimal_places
    )
    # RMS over components bounds overall drift. Also bound a single component
    # so a displaced atom cannot hide in a large molecule.
    if alignment[0] <= tolerance and alignment[1] <= 2.2 * tolerance:
        return alignment
    return None


def _nearest_geometry_candidate(
    record: NormalizedMoleculeRecord,
    candidates: Sequence[Geometry],
    *,
    coordinate_decimal_places: int | None = None,
    frequency_geometry_ids: set[UUID] | frozenset[UUID] = frozenset(),
) -> tuple[Geometry, float, float, tuple[float, ...]] | None:
    """Prefer frequency evidence only among Cartesian-verified candidates."""

    observed = _topology_order_coordinates(
        record.observed_coordinates, record.observed_to_geometry_atom_indices
    )
    scored = []
    for candidate in candidates:
        candidate_id = _require_id(candidate, label="Geometry")
        alignment = _verified_alignment(observed, candidate, coordinate_decimal_places)
        if alignment is None:
            continue
        rmsd, max_abs, transform = alignment
        scored.append(
            (
                (candidate_id not in frequency_geometry_ids, rmsd, max_abs, candidate_id),
                (candidate, rmsd, max_abs, transform),
            )
        )
    return min(scored, key=lambda item: item[0])[1] if scored else None


def _coordinate_error(
    observed: npt.NDArray[np.float64],
    reference: npt.NDArray[np.float64],
) -> tuple[float, float]:
    rmsd, max_abs, _ = _coordinate_alignment(observed, reference)
    return rmsd, max_abs


def _internal_coordinate_projection(
    internal_coordinates: npt.NDArray[np.generic],
) -> tuple[list[float], list[float], list[float]]:
    values = np.asarray(internal_coordinates, dtype=np.float64)
    if values.ndim != 2 or values.shape[1] != 3:
        raise ValueError("Geometry internal coordinates must have shape (atom_count, 3)")
    return (
        [float(value) for value in values[:, 0]],
        [float(value) for value in values[:, 1]],
        [float(value) for value in values[:, 2]],
    )


def _internal_coordinate_arrays_equivalent(
    candidate_distances: Sequence[float],
    candidate_angles: Sequence[float],
    candidate_dihedrals: Sequence[float],
    candidate_minimum_coordinate_decimal_places: int | None,
    observed_distances: Sequence[float],
    observed_angles: Sequence[float],
    observed_dihedrals: Sequence[float],
    observed_coordinate_decimal_places: int | None,
) -> bool:
    """Mirror the PostgreSQL geometry-equivalence predicate for pending rows."""

    candidate_distance_values = np.asarray(candidate_distances, dtype=np.float64)
    candidate_angle_values = np.asarray(candidate_angles, dtype=np.float64)
    candidate_dihedral_values = np.asarray(candidate_dihedrals, dtype=np.float64)
    observed_distance_values = np.asarray(observed_distances, dtype=np.float64)
    observed_angle_values = np.asarray(observed_angles, dtype=np.float64)
    observed_dihedral_values = np.asarray(observed_dihedrals, dtype=np.float64)
    arrays = (
        candidate_distance_values,
        candidate_angle_values,
        candidate_dihedral_values,
        observed_distance_values,
        observed_angle_values,
        observed_dihedral_values,
    )
    if any(array.ndim != 1 for array in arrays):
        return False
    candidate_length = candidate_distance_values.size
    observed_length = observed_distance_values.size
    if (
        candidate_length == 0
        or candidate_length != observed_length
        or candidate_angle_values.size != candidate_length
        or candidate_dihedral_values.size != candidate_length
        or observed_angle_values.size != observed_length
        or observed_dihedral_values.size != observed_length
    ):
        return False

    coordinate_tolerance = _coordinate_tolerance(
        candidate_minimum_coordinate_decimal_places, observed_coordinate_decimal_places
    )
    distance_tolerance = 2.2 * coordinate_tolerance
    if np.any(np.abs(candidate_distance_values - observed_distance_values) > distance_tolerance):
        return False

    # Most pending candidates differ in distance. Reject them before the six
    # finiteness reductions; candidates that might match still undergo every
    # validation, including angle/dihedral values ignored for linear atoms.
    if any(not np.isfinite(array).all() for array in arrays):
        return False

    positive_distances = np.concatenate(
        (
            candidate_distance_values[candidate_distance_values > 1e-8],
            observed_distance_values[observed_distance_values > 1e-8],
        )
    )
    minimum_positive_distance = (
        float(np.min(positive_distances)) if positive_distances.size else 1.0
    )
    length_scale = max(minimum_positive_distance, 0.1)
    angular_tolerance = max(
        1e-6,
        float(radians_to_degrees(4.0 * coordinate_tolerance / length_scale)),
    )
    if np.any(np.abs(candidate_angle_values - observed_angle_values) > angular_tolerance):
        return False

    delta = candidate_dihedral_values - observed_dihedral_values
    delta = np.abs(delta - 360.0 * np.floor((delta + 180.0) / 360.0))
    if not np.any(delta > angular_tolerance):
        return True

    # Each plane normal scales with sin(theta). Use the worse of both
    # adjacent angles in both structures, continuously across all angles.
    # The Cartesian residual gate remains mandatory for every candidate.
    linear_distance = np.minimum.reduce(
        (
            np.abs(candidate_angle_values),
            np.abs(180.0 - candidate_angle_values),
            np.abs(observed_angle_values),
            np.abs(180.0 - observed_angle_values),
        )
    )
    delta[linear_distance <= angular_tolerance] = 0.0
    plane_angle = np.minimum(linear_distance[2:-1], linear_distance[3:])
    weight = np.sin(np.deg2rad(plane_angle))
    delta[3:] *= np.where(plane_angle <= angular_tolerance, 0.0, weight)
    return bool(np.all(delta <= angular_tolerance))


def _geometry_match_identity(
    *,
    topology_id: UUID,
    canonicalization_version: str,
    charge: int,
    multiplicity: int,
) -> tuple[UUID, str, int, int]:
    return topology_id, canonicalization_version, charge, multiplicity


def _geometry_projection_from_entity(
    geometry: Geometry,
) -> tuple[Sequence[float], Sequence[float], Sequence[float]] | None:
    """Read the non-deferred projection without triggering a lazy load."""

    values = tuple(
        geometry.__dict__.get(field_name)
        for field_name in (
            "internal_coordinate_distances_angstrom",
            "internal_coordinate_angles_degrees",
            "internal_coordinate_dihedrals_degrees",
        )
    )
    if any(value is None for value in values):
        return None
    return cast(
        tuple[Sequence[float], Sequence[float], Sequence[float]],
        values,
    )


def _register_in_memory_geometry(
    context: GeometryPersistenceContext,
    geometry: Geometry,
    *,
    topology_id: UUID,
    canonicalization_version: str,
    charge: int,
    multiplicity: int,
) -> None:
    """Make a transaction-local Geometry visible to later frame writes."""

    if not isinstance(geometry.id, UUID):
        return
    if _geometry_projection_from_entity(geometry) is None:
        return
    identity = _geometry_match_identity(
        topology_id=topology_id,
        canonicalization_version=canonicalization_version,
        charge=charge,
        multiplicity=multiplicity,
    )
    candidates = context.in_memory_geometries_by_identity.get(identity, ())
    if all(candidate.id != geometry.id for candidate in candidates):
        context.in_memory_geometries_by_identity[identity] = (*candidates, geometry)


def _distance_compatible_geometry_candidates(
    candidates: Sequence[Geometry],
    observed_distances: Sequence[float],
    observed_coordinate_decimal_places: int | None,
) -> list[Geometry]:
    """Reject distance mismatches in bounded NumPy batches.

    This is only a necessary-condition filter. Survivors still pass the full
    equivalence predicate, including finite evidence, angles and torsions.
    Read each candidate's current precision so a later observation that
    refines it cannot leave a stale tolerance in an index.
    """

    observed = np.asarray(observed_distances, dtype=np.float64)
    if observed.ndim != 1 or not observed.size or not np.isfinite(observed).all():
        return []
    matches: list[Geometry] = []
    for start in range(0, len(candidates), 256):
        rows: list[Geometry] = []
        distances: list[Sequence[float]] = []
        tolerances: list[float] = []
        for candidate in candidates[start : start + 256]:
            projection = _geometry_projection_from_entity(candidate)
            if projection is None:
                continue
            candidate_distances = projection[0]
            if len(candidate_distances) != observed.size:
                continue
            tolerance = _coordinate_tolerance(
                candidate.minimum_coordinate_decimal_places, observed_coordinate_decimal_places
            )
            rows.append(candidate)
            distances.append(candidate_distances)
            tolerances.append(2.2 * tolerance)
        if not rows:
            continue
        try:
            values = np.asarray(distances, dtype=np.float64)
        except ValueError:
            matches.extend(rows)
            continue
        if values.ndim != 2:
            # Persisted projections are one-dimensional; malformed evidence
            # remains subject to the original predicate rather than reshaping.
            matches.extend(rows)
            continue
        rejected = np.any(np.abs(values - observed) > np.asarray(tolerances)[:, np.newaxis], axis=1)
        matches.extend(
            candidate for candidate, reject in zip(rows, rejected, strict=True) if not reject
        )
    return matches


def _in_memory_geometry_candidates(
    context: GeometryPersistenceContext,
    *,
    topology_id: UUID,
    record: NormalizedMoleculeRecord,
    coordinate_decimal_places: int | None,
) -> list[Geometry]:
    """Filter pending transaction rows before combining them with SQL matches."""

    identity = _geometry_match_identity(
        topology_id=topology_id,
        canonicalization_version=record.geometry.canonicalization_version,
        charge=record.charge,
        multiplicity=record.multiplicity,
    )
    candidates = context.in_memory_geometries_by_identity.get(identity, ())
    if not candidates:
        return []
    observed_distances, observed_angles, observed_dihedrals = _internal_coordinate_projection(
        record.geometry.internal_coordinates
    )
    matches: list[Geometry] = []
    if len(candidates) >= 8:
        candidates = tuple(
            _distance_compatible_geometry_candidates(
                candidates, observed_distances, coordinate_decimal_places
            )
        )
    for candidate in candidates:
        projection = _geometry_projection_from_entity(candidate)
        if projection is None:
            continue
        candidate_distances, candidate_angles, candidate_dihedrals = projection
        if _internal_coordinate_arrays_equivalent(
            candidate_distances,
            candidate_angles,
            candidate_dihedrals,
            candidate.minimum_coordinate_decimal_places,
            observed_distances,
            observed_angles,
            observed_dihedrals,
            coordinate_decimal_places,
        ):
            matches.append(candidate)
    return matches


def _topology_context_key(record: NormalizedTopologyRecord) -> tuple[str, ...]:
    return (
        record.formula.composition_hash,
        record.topology.identity_schema_version,
        record.topology.graph_hash,
        record.topology_derivation.provenance_schema_version,
        record.topology_derivation.provenance_hash,
    )


def _validate_cached_topology(
    persisted: PersistedMolecularTopology,
    record: NormalizedTopologyRecord,
) -> None:
    require_explicit_hydrogens(persisted.topology.mol)
    if persisted.topology.mol.GetNumAtoms() != record.topology.atom_count:
        raise ValueError("stored topology atom inventory requires repair from its source")
    if persisted.formula.composition_hash != record.formula.composition_hash:
        raise ValueError("cached molecular formula identity is inconsistent")
    topology = persisted.topology
    if (
        topology.formula_id != persisted.formula.id
        or topology.identity_schema_version != record.topology.identity_schema_version
        or topology.graph_hash != record.topology.graph_hash
    ):
        raise ValueError("cached molecular topology identity is inconsistent")
    if (
        getattr(topology, "stereo_agnostic_graph_hash", None) is not None
        and record.topology.stereo_agnostic_graph_hash is not None
        and topology.stereo_agnostic_graph_hash != record.topology.stereo_agnostic_graph_hash
    ):
        raise ValueError("cached molecular topology DAG hash is inconsistent")
    if (
        getattr(topology, "stereo_agnostic_graph_hash", None) is None
        and record.topology.stereo_agnostic_graph_hash is not None
    ):
        topology.stereo_agnostic_graph_hash = record.topology.stereo_agnostic_graph_hash
    _assert_record_matches(
        persisted.topology_derivation,
        record.topology_derivation,
        label="MolecularTopologyDerivation",
    )


def _promote_stereo_abstraction_upstream_marker(
    session: Session,
    topology: MolecularTopology,
    should_mark: bool,
    *,
    context: GeometryPersistenceContext | None,
) -> None:
    """Monotonically promote a topology proven by the TS abstraction path."""

    if not should_mark or topology.is_stereo_abstraction_upstream:
        return
    topology.is_stereo_abstraction_upstream = True
    if context is not None:
        context.topology_upstreams_by_key.clear()

    state = cast(Any, sa_inspect(topology))
    if state.persistent:
        session.flush([topology])
    elif state.detached:
        # Fast bulk insertion detaches rows after the Core INSERT.  A later
        # explicit proof of the marker must still update that already inserted
        # row, while transient/pending rows will carry the changed field into
        # their deferred INSERT naturally.
        topology_id = _require_id(topology, label="MolecularTopology")
        session.execute(
            text(
                "UPDATE molecular_topology "
                "SET is_stereo_abstraction_upstream = true "
                "WHERE id = :topology_id"
            ),
            {"topology_id": topology_id},
        )


def _register_topology_upstreams(
    session: Session,
    topology: MolecularTopology,
    *,
    context: GeometryPersistenceContext | None,
) -> tuple[MolecularTopology, ...]:
    """Resolve and persist marked abstraction upstreams for one topology."""

    if context is not None and context.source_atom_order_authoritative:
        # Source-order-authoritative imports must not discover unrelated
        # stereo-abstraction links by running another graph correspondence
        # search during Geometry preload.
        return (topology,)

    from tricycle_reaction_db.application.services.topology_abstraction import (
        STEREO_ABSTRACTION_POLICY_VERSION,
        ensure_topology_upstreams,
    )

    topology_id = _require_id(topology, label="MolecularTopology")
    cache_key = (topology_id, STEREO_ABSTRACTION_POLICY_VERSION)
    if context is not None:
        cached = context.topology_upstreams_by_key.get(cache_key)
        if cached is not None:
            return cached

    candidates: list[MolecularTopology] = []
    if context is not None:
        candidates.extend(context.topologies_by_identity.values())
    session_info = getattr(session, "info", {})
    candidates.extend(
        entity
        for entity in session_info.get("_fast_pending_entities", ())
        if isinstance(entity, MolecularTopology)
    )
    upstreams = ensure_topology_upstreams(
        session,
        topology,
        project_id=(
            context.project_id if context is not None else getattr(topology, "project_id", None)
        ),
        abstraction_policy_version=STEREO_ABSTRACTION_POLICY_VERSION,
        candidate_topologies=candidates,
    )
    if context is not None:
        context.topology_upstreams_by_key[cache_key] = upstreams
    return upstreams


def _legacy_bulk_import_enabled(session: Session) -> bool:
    return source_atom_mapping_is_authoritative(session)


def _preload_molecular_topologies(
    session: Session,
    records: Sequence[NormalizedTopologyRecord],
    *,
    context: GeometryPersistenceContext,
) -> None:
    """Resolve a batch of shared molecular identities with set-based reads."""

    project_id = _require_geometry_project_context(context)
    pending: dict[tuple[str, ...], NormalizedTopologyRecord] = {}
    for record in records:
        require_explicit_hydrogens(record.topology.mol)
        context_key = _topology_context_key(record)
        if context_key not in context.topologies:
            pending.setdefault(context_key, record)
    if not pending:
        return

    formula_hashes = {
        record.formula.composition_hash
        for record in pending.values()
        if record.formula.composition_hash not in context.formulas_by_hash
    }
    topology_identity_keys = {
        (record.topology.identity_schema_version, record.topology.graph_hash)
        for record in pending.values()
        if (
            record.topology.identity_schema_version,
            record.topology.graph_hash,
        )
        not in context.topologies_by_identity
    }
    if formula_hashes or topology_identity_keys:
        _acquire_identity_locks(
            session,
            *(
                ("molecular_formula", project_id, composition_hash)
                for composition_hash in sorted(formula_hashes)
            ),
            *(
                ("molecular_topology", project_id, schema_version, graph_hash)
                for schema_version, graph_hash in sorted(topology_identity_keys)
            ),
        )

    if formula_hashes:
        for existing_formula in session.exec(
            select(MolecularFormula).where(
                col(MolecularFormula.composition_hash).in_(formula_hashes),
                _project_owner_predicate(col(MolecularFormula.project_id), project_id),
            )
        ).all():
            context.formulas_by_hash[existing_formula.composition_hash] = existing_formula
    for record in pending.values():
        composition_hash = record.formula.composition_hash
        formula = context.formulas_by_hash.get(composition_hash)
        if formula is not None:
            continue
        formula = _new_entity(
            session,
            MolecularFormula,
            project_id=project_id,
            **record.formula.model_dump(),
        )
        _flush_shared_entity(
            session,
            formula,
            label="MolecularFormula",
            defer_if_fast=True,
        )
        context.formulas_by_hash[composition_hash] = formula

    if topology_identity_keys:
        for existing_topology in session.exec(
            select(MolecularTopology).where(
                col(MolecularTopology.identity_schema_version).in_(
                    {schema_version for schema_version, _ in topology_identity_keys}
                ),
                col(MolecularTopology.graph_hash).in_(
                    {graph_hash for _, graph_hash in topology_identity_keys}
                ),
                _project_owner_predicate(col(MolecularTopology.project_id), project_id),
            )
        ).all():
            context.topologies_by_identity[
                (existing_topology.identity_schema_version, existing_topology.graph_hash)
            ] = existing_topology
    for record in pending.values():
        identity_key = (
            record.topology.identity_schema_version,
            record.topology.graph_hash,
        )
        formula = context.formulas_by_hash[record.formula.composition_hash]
        topology = context.topologies_by_identity.get(identity_key)
        if topology is not None:
            if topology.formula_id != formula.id:
                raise ValueError("topology identity resolved to a different molecular formula")
            _promote_stereo_abstraction_upstream_marker(
                session,
                topology,
                record.topology.is_stereo_abstraction_upstream,
                context=context,
            )
            continue
        topology = _new_entity(
            session,
            MolecularTopology,
            project_id=project_id,
            formula=formula,
            **record.topology.model_dump(),
        )
        _flush_shared_entity(
            session,
            topology,
            label="MolecularTopology",
            defer_if_fast=True,
        )
        context.topologies_by_identity[identity_key] = topology
        if topology.is_stereo_abstraction_upstream:
            context.topology_upstreams_by_key.clear()

    derivation_keys = {
        (
            _require_id(
                context.topologies_by_identity[
                    (record.topology.identity_schema_version, record.topology.graph_hash)
                ],
                label="MolecularTopology",
            ),
            record.topology_derivation.provenance_schema_version,
            record.topology_derivation.provenance_hash,
        )
        for record in pending.values()
    }
    missing_derivation_keys = {
        key for key in derivation_keys if key not in context.topology_derivations_by_key
    }
    if missing_derivation_keys:
        _acquire_identity_locks(
            session,
            *(
                (
                    "molecular_topology_derivation",
                    topology_id,
                    provenance_schema_version,
                    provenance_hash,
                )
                for topology_id, provenance_schema_version, provenance_hash in sorted(
                    missing_derivation_keys,
                    key=str,
                )
            ),
        )
        for derivation in session.exec(
            select(MolecularTopologyDerivation).where(
                col(MolecularTopologyDerivation.topology_id).in_(
                    {key[0] for key in missing_derivation_keys}
                ),
                col(MolecularTopologyDerivation.provenance_schema_version).in_(
                    {key[1] for key in missing_derivation_keys}
                ),
                col(MolecularTopologyDerivation.provenance_hash).in_(
                    {key[2] for key in missing_derivation_keys}
                ),
                _project_owner_predicate(
                    col(MolecularTopologyDerivation.project_id),
                    project_id,
                ),
            )
        ).all():
            context.topology_derivations_by_key[
                (
                    derivation.topology_id,
                    derivation.provenance_schema_version,
                    derivation.provenance_hash,
                )
            ] = derivation
    for context_key, record in pending.items():
        topology = context.topologies_by_identity[
            (record.topology.identity_schema_version, record.topology.graph_hash)
        ]
        topology_id = _require_id(topology, label="MolecularTopology")
        derivation_key = (
            topology_id,
            record.topology_derivation.provenance_schema_version,
            record.topology_derivation.provenance_hash,
        )
        topology_derivation = context.topology_derivations_by_key.get(derivation_key)
        if topology_derivation is None:
            topology_derivation = _new_entity(
                session,
                MolecularTopologyDerivation,
                project_id=project_id,
                topology=topology,
                **record.topology_derivation.model_dump(),
            )
            _flush_shared_entity(
                session,
                topology_derivation,
                label="MolecularTopologyDerivation",
                defer_if_fast=True,
            )
            context.topology_derivations_by_key[derivation_key] = topology_derivation
        else:
            _assert_record_matches(
                topology_derivation,
                record.topology_derivation,
                label="MolecularTopologyDerivation",
            )
        persisted = PersistedMolecularTopology(
            formula=context.formulas_by_hash[record.formula.composition_hash],
            topology=topology,
            topology_derivation=topology_derivation,
        )
        context.topologies[context_key] = persisted
        if not _legacy_bulk_import_enabled(session):
            _register_topology_upstreams(session, topology, context=context)


def persist_molecular_topology(
    session: Session,
    record: NormalizedTopologyRecord,
    *,
    context: GeometryPersistenceContext | None = None,
    register_upstream: bool = True,
) -> PersistedMolecularTopology:
    """Insert or reuse Formula and Topology without requiring a Geometry."""

    project_id = _require_geometry_project_context(context)
    require_explicit_hydrogens(record.topology.mol)
    context_key = _topology_context_key(record)
    if context is not None and (cached := context.topologies.get(context_key)) is not None:
        _validate_cached_topology(cached, record)
        _promote_stereo_abstraction_upstream_marker(
            session,
            cached.topology,
            record.topology.is_stereo_abstraction_upstream,
            context=context,
        )
        if register_upstream and not _legacy_bulk_import_enabled(session):
            _register_topology_upstreams(session, cached.topology, context=context)
        return cached

    formula = (
        context.formulas_by_hash.get(record.formula.composition_hash)
        if context is not None
        else None
    )
    topology_identity = (
        record.topology.identity_schema_version,
        record.topology.graph_hash,
    )
    topology = (
        context.topologies_by_identity.get(topology_identity) if context is not None else None
    )
    if formula is None or topology is None:
        lock_keys: list[tuple[object, ...]] = []
        if formula is None:
            lock_keys.append(("molecular_formula", project_id, record.formula.composition_hash))
        if topology is None:
            lock_keys.append(("molecular_topology", project_id, *topology_identity))
        _acquire_identity_locks(session, *lock_keys)
    if formula is None:
        formula = session.exec(
            select(MolecularFormula).where(
                MolecularFormula.composition_hash == record.formula.composition_hash,
                _project_owner_predicate(MolecularFormula.project_id, project_id),
            )
        ).first()
    if formula is None:
        formula = _new_entity(
            session,
            MolecularFormula,
            project_id=project_id,
            **record.formula.model_dump(),
        )
        _flush_shared_entity(session, formula, label="MolecularFormula", defer_if_fast=True)
    if context is not None:
        context.formulas_by_hash[record.formula.composition_hash] = formula
    if formula.id is None:
        raise RuntimeError("database did not generate MolecularFormula.id")

    if topology is None:
        topology = session.exec(
            select(MolecularTopology).where(
                MolecularTopology.identity_schema_version
                == record.topology.identity_schema_version,
                MolecularTopology.graph_hash == record.topology.graph_hash,
                _project_owner_predicate(MolecularTopology.project_id, project_id),
            )
        ).first()
    topology_created = topology is None
    if topology is None:
        topology = _new_entity(
            session,
            MolecularTopology,
            project_id=project_id,
            formula=formula,
            **record.topology.model_dump(),
        )
        _flush_shared_entity(session, topology, label="MolecularTopology", defer_if_fast=True)
    elif topology.formula_id != formula.id:
        raise ValueError("topology identity resolved to a different molecular formula")
    require_explicit_hydrogens(topology.mol)
    if topology.mol.GetNumAtoms() != record.topology.atom_count:
        raise ValueError("stored topology atom inventory requires repair from its source")
    _promote_stereo_abstraction_upstream_marker(
        session,
        topology,
        record.topology.is_stereo_abstraction_upstream,
        context=context,
    )
    if context is not None:
        context.topologies_by_identity[topology_identity] = topology
        if topology_created and topology.is_stereo_abstraction_upstream:
            context.topology_upstreams_by_key.clear()
    # The graph identity is canonical, but the stored descriptors are one
    # projection of that graph.  A batch may legitimately produce another
    # projection for the same identity, so the first persisted projection wins.
    if topology.id is None:
        raise RuntimeError("database did not generate MolecularTopology.id")
    topology_id = _require_id(topology, label="MolecularTopology")

    derivation_key = (
        topology_id,
        record.topology_derivation.provenance_schema_version,
        record.topology_derivation.provenance_hash,
    )
    topology_derivation = (
        context.topology_derivations_by_key.get(derivation_key) if context is not None else None
    )
    if topology_derivation is None:
        _acquire_identity_locks(
            session,
            (
                "molecular_topology_derivation",
                topology_id,
                record.topology_derivation.provenance_schema_version,
                record.topology_derivation.provenance_hash,
            ),
        )
        topology_derivation = session.exec(
            select(MolecularTopologyDerivation).where(
                MolecularTopologyDerivation.topology_id == topology_id,
                MolecularTopologyDerivation.provenance_schema_version
                == record.topology_derivation.provenance_schema_version,
                MolecularTopologyDerivation.provenance_hash
                == record.topology_derivation.provenance_hash,
                _project_owner_predicate(
                    MolecularTopologyDerivation.project_id,
                    project_id,
                ),
            )
        ).first()
    if topology_derivation is None:
        topology_derivation = _new_entity(
            session,
            MolecularTopologyDerivation,
            project_id=project_id,
            topology=topology,
            **record.topology_derivation.model_dump(),
        )
        _flush_shared_entity(
            session,
            topology_derivation,
            label="MolecularTopologyDerivation",
            defer_if_fast=True,
        )
    else:
        _assert_record_matches(
            topology_derivation,
            record.topology_derivation,
            label="MolecularTopologyDerivation",
        )
    if context is not None:
        context.topology_derivations_by_key[derivation_key] = topology_derivation
    persisted = PersistedMolecularTopology(
        formula=formula,
        topology=topology,
        topology_derivation=topology_derivation,
    )
    if context is not None:
        context.topologies[context_key] = persisted
    if register_upstream and not _legacy_bulk_import_enabled(session):
        _register_topology_upstreams(session, topology, context=context)
    return persisted


def persist_molecular_geometry(
    session: Session,
    record: NormalizedMoleculeRecord,
    *,
    coordinate_decimal_places: int | None = None,
    context: GeometryPersistenceContext | None = None,
) -> PersistedMolecularGeometry:
    """Insert or reuse one normalized three-level chemical record."""

    project_id = _require_geometry_project_context(context)
    require_explicit_hydrogens(record.geometry.mol)
    persisted_topology = persist_molecular_topology(
        session,
        NormalizedTopologyRecord(
            formula=record.formula,
            topology=record.topology,
            topology_derivation=record.topology_derivation,
        ),
        context=context,
    )
    formula = persisted_topology.formula
    topology = persisted_topology.topology
    topology_derivation = persisted_topology.topology_derivation

    topology_id = _require_id(topology, label="MolecularTopology")
    geometry_key = (
        topology_id,
        record.geometry.canonicalization_version,
        record.geometry.geometry_hash,
        record.charge,
        record.multiplicity,
    )
    assert context is not None  # checked by _require_geometry_project_context
    match_key = (geometry_key, coordinate_decimal_places)
    if match_key not in context.equivalent_geometry_rows_by_key:
        _load_geometry_candidates(session, {match_key: record}, context)
    geometry = context.geometries_by_hash.get(geometry_key)
    assignment_kind = GeometryAssignmentKind.PARSED_EXACT
    assignment_indices = list(record.observed_to_geometry_atom_indices)
    assignment_transform = tuple(record.observed_to_geometry_transform)
    assignment_rmsd = record.geometry_assignment_rmsd_angstrom
    assignment_max_abs = record.geometry_assignment_max_abs_angstrom
    if geometry is None or geometry.id not in context.frequency_geometry_ids:
        candidates = list(context.equivalent_geometry_rows_by_key[match_key])
        candidates.extend(
            _in_memory_geometry_candidates(
                context,
                topology_id=topology_id,
                record=record,
                coordinate_decimal_places=coordinate_decimal_places,
            )
        )
        # An exact hash only loses to a verified alternative with frequency data.
        eligible = {
            row.id: row
            for row in candidates
            if geometry is None or row.id in context.frequency_geometry_ids
        }
        if eligible:
            matched = _nearest_geometry_candidate(
                record,
                tuple(eligible.values()),
                coordinate_decimal_places=coordinate_decimal_places,
                frequency_geometry_ids=context.frequency_geometry_ids,
            )
            if matched is not None:
                geometry, assignment_rmsd, assignment_max_abs, assignment_transform = matched
                assignment_kind = GeometryAssignmentKind.MATCHED_EXISTING_GEOMETRY
    if geometry is not None:
        require_explicit_hydrogens(geometry.mol)
        if geometry.atom_count != record.geometry.atom_count:
            raise ValueError("stored Geometry atom inventory requires repair from its source")
    if geometry is None:
        distances, angles, dihedrals = _internal_coordinate_projection(
            record.geometry.internal_coordinates
        )
        geometry = _new_entity(
            session,
            Geometry,
            project_id=project_id,
            topology=topology,
            **record.geometry.model_dump(),
            internal_coordinate_distances_angstrom=distances,
            internal_coordinate_angles_degrees=angles,
            internal_coordinate_dihedrals_degrees=dihedrals,
            minimum_coordinate_decimal_places=coordinate_decimal_places,
        )
        _flush_shared_entity(session, geometry, label="Geometry", defer_if_fast=True)
    if coordinate_decimal_places is not None:
        current = geometry.minimum_coordinate_decimal_places
        minimum_places = (
            coordinate_decimal_places
            if current is None
            else min(current, coordinate_decimal_places)
        )
        if minimum_places != current:
            geometry.minimum_coordinate_decimal_places = minimum_places
            # Fast ingestion disables autoflush. Persist only this shared
            # projection so a later SQL-side match sees the strictest precision.
            _flush_shared_entity(session, geometry, label="Geometry", defer_if_fast=True)
    if geometry.geometry_hash == record.geometry.geometry_hash:
        context.geometries_by_hash[geometry_key] = geometry
    _register_in_memory_geometry(
        context,
        geometry,
        topology_id=topology_id,
        canonicalization_version=record.geometry.canonicalization_version,
        charge=record.charge,
        multiplicity=record.multiplicity,
    )
    geometry_id = _require_id(geometry, label="Geometry")
    context.topologies_to_resolve_reactions.add(topology_id)
    context.geometries_to_reconcile[geometry_id] = geometry
    return PersistedMolecularGeometry(
        formula=formula,
        topology=topology,
        topology_derivation=topology_derivation,
        geometry=geometry,
        geometry_assignment_kind=assignment_kind,
        observed_to_geometry_atom_indices=assignment_indices,
        observed_to_geometry_transform=assignment_transform,
        coordinate_rmsd_angstrom=assignment_rmsd,
        coordinate_max_abs_angstrom=assignment_max_abs,
    )


def preload_molecular_geometry_context(
    session: Session,
    records: Sequence[tuple[NormalizedMoleculeRecord, int | None]],
    *,
    context: GeometryPersistenceContext,
    topology_records: Sequence[NormalizedTopologyRecord] = (),
) -> None:
    """Resolve shared topology identities and preload project-local candidate sets."""

    _require_geometry_project_context(context)

    frame_topology_records = [
        NormalizedTopologyRecord(
            formula=record.formula,
            topology=record.topology,
            topology_derivation=record.topology_derivation,
        )
        for record, _coordinate_decimal_places in records
    ]
    _preload_molecular_topologies(
        session,
        [*frame_topology_records, *topology_records],
        context=context,
    )

    records_by_key: dict[_MatchKey, NormalizedMoleculeRecord] = {}
    for record, coordinate_decimal_places in records:
        topology_record = NormalizedTopologyRecord(
            formula=record.formula,
            topology=record.topology,
            topology_derivation=record.topology_derivation,
        )
        persisted_topology = persist_molecular_topology(
            session,
            topology_record,
            context=context,
        )
        key = (
            _require_id(persisted_topology.topology, label="MolecularTopology"),
            record.geometry.canonicalization_version,
            record.geometry.geometry_hash,
            record.charge,
            record.multiplicity,
        )
        records_by_key[(key, coordinate_decimal_places)] = record
    _load_geometry_candidates(session, records_by_key, context)


def _load_geometry_candidates(
    session: Session,
    records_by_key: dict[_MatchKey, NormalizedMoleculeRecord],
    context: GeometryPersistenceContext,
) -> None:
    keys = {key for key, _places in records_by_key}
    if not keys:
        return
    geometry_columns = cast(Any, Geometry)
    # Include the trusted owner in each input key. During a bulk import the
    # project can grow from a handful of rows to tens of thousands before
    # ANALYZE. A standalone owner constant can then cost both joins as a
    # one-row scan of the entire project, ignoring the other index keys.
    owner = str(context.project_id) if context.project_id is not None else None
    exact_inputs = (
        text(
            """
            SELECT project_id, topology_id, canonicalization_version,
                   geometry_hash, charge, multiplicity
            FROM jsonb_to_recordset(CAST(:payload AS jsonb)) AS input(
                project_id uuid,
                topology_id uuid,
                canonicalization_version text,
                geometry_hash text,
                charge smallint,
                multiplicity smallint
            )
            """
        )
        .bindparams(
            payload=json.dumps(
                [
                    {
                        "project_id": owner,
                        "topology_id": str(topology_id),
                        "canonicalization_version": canonicalization_version,
                        "geometry_hash": geometry_hash,
                        "charge": charge,
                        "multiplicity": multiplicity,
                    }
                    for (
                        topology_id,
                        canonicalization_version,
                        geometry_hash,
                        charge,
                        multiplicity,
                    ) in keys
                ]
            )
        )
        .columns(
            project_id=PG_UUID(as_uuid=True),
            topology_id=PG_UUID(as_uuid=True),
            canonicalization_version=String,
            geometry_hash=String,
            charge=SmallInteger,
            multiplicity=SmallInteger,
        )
        .subquery("exact_geometry_inputs")
    )
    rows = session.exec(
        select(Geometry, ProjectGeometryCatalog.has_frequency_data)
        .outerjoin(
            ProjectGeometryCatalog,
            and_(
                col(ProjectGeometryCatalog.geometry_id) == geometry_columns.id,
                col(ProjectGeometryCatalog.project_id) == geometry_columns.project_id,
            ),
        )
        .join(
            exact_inputs,
            and_(
                geometry_columns.topology_id == exact_inputs.c.topology_id,
                geometry_columns.canonicalization_version
                == exact_inputs.c.canonicalization_version,
                geometry_columns.geometry_hash == exact_inputs.c.geometry_hash,
                geometry_columns.charge == exact_inputs.c.charge,
                geometry_columns.multiplicity == exact_inputs.c.multiplicity,
            ),
        )
        .where(
            geometry_columns.project_id == exact_inputs.c.project_id
            if owner is not None
            else geometry_columns.project_id.is_(None)
        )
    ).all()
    for exact_geometry, has_frequency in rows:
        if has_frequency:
            context.frequency_geometry_ids.add(_require_id(exact_geometry, label="Geometry"))
        key = (
            exact_geometry.topology_id,
            exact_geometry.canonicalization_version,
            exact_geometry.geometry_hash,
            exact_geometry.charge,
            exact_geometry.multiplicity,
        )
        context.geometries_by_hash[key] = exact_geometry

    input_rows: list[dict[str, object]] = []
    key_by_input: dict[str, _MatchKey] = {}
    for input_index, (match_key, record) in enumerate(records_by_key.items()):
        key, coordinate_decimal_places = match_key
        exact = context.geometries_by_hash.get(key)
        if exact is not None and exact.id in context.frequency_geometry_ids:
            context.equivalent_geometry_rows_by_key[match_key] = ()
            continue
        distances, angles, dihedrals = _internal_coordinate_projection(
            record.geometry.internal_coordinates
        )
        input_key = str(input_index)
        key_by_input[input_key] = match_key
        input_rows.append(
            {
                "project_id": owner,
                "input_key": input_key,
                "has_exact": exact is not None,
                "topology_id": str(key[0]),
                "canonicalization_version": key[1],
                "charge": key[3],
                "multiplicity": key[4],
                "distances": distances,
                "angles": angles,
                "dihedrals": dihedrals,
                "coordinate_decimal_places": coordinate_decimal_places,
            }
        )
    if not input_rows:
        return
    matched_ids: dict[str, list[UUID]] = {}
    statement = text(
        """
        WITH inputs AS (
            SELECT *
            FROM jsonb_to_recordset(CAST(:payload AS jsonb)) AS input(
                input_key text,
                has_exact boolean,
                project_id uuid,
                topology_id uuid,
                canonicalization_version text,
                charge smallint,
                multiplicity smallint,
                distances double precision[],
                angles double precision[],
                dihedrals double precision[],
                coordinate_decimal_places smallint
            )
        )
        SELECT inputs.input_key, geometry.id, catalog.has_frequency_data
        FROM inputs
        JOIN geometry
         ON geometry.topology_id = inputs.topology_id
         AND geometry.canonicalization_version = inputs.canonicalization_version
         AND geometry.charge = inputs.charge
         AND geometry.multiplicity = inputs.multiplicity
         AND geometry.project_id = inputs.project_id
        LEFT JOIN project_geometry_catalog AS catalog
          ON catalog.project_id = geometry.project_id AND catalog.geometry_id = geometry.id
        WHERE (NOT inputs.has_exact OR catalog.has_frequency_data)
          AND geometry_internal_coordinates_candidate_v6(
                geometry.internal_coordinate_distances_angstrom,
                geometry.internal_coordinate_angles_degrees,
                geometry.internal_coordinate_dihedrals_degrees,
                geometry.minimum_coordinate_decimal_places,
                inputs.distances,
                inputs.angles,
                inputs.dihedrals,
                inputs.coordinate_decimal_places
            )
        ORDER BY inputs.input_key, geometry.id
        """
    )
    connection = session.connection()
    # The previous bulk importer evaluated one claim-sized set in one
    # PostgreSQL statement.  Keep that shape for the worker's legacy batch
    # path; the bounded chunks remain important for interactive/non-bulk
    # requests whose input set may be much larger than one claim.
    match_batch_size = (
        len(input_rows)
        if _legacy_bulk_import_enabled(session)
        else get_settings().runtime.geometry_match_input_batch_size
    )
    for start in range(0, len(input_rows), match_batch_size):
        chunk = input_rows[start : start + match_batch_size]
        matches = connection.execute(
            statement,
            {
                "payload": json.dumps(chunk, separators=(",", ":")),
            },
        ).all()
        for input_key, geometry_id, has_frequency in matches:
            if has_frequency:
                context.frequency_geometry_ids.add(geometry_id)
            if isinstance(input_key, str) and isinstance(geometry_id, UUID):
                matched_ids.setdefault(input_key, []).append(geometry_id)
    all_matching_ids = {
        geometry_id for geometry_ids in matched_ids.values() for geometry_id in geometry_ids
    }
    geometries_by_id = {}
    if all_matching_ids:
        matching_geometries = session.exec(
            select(Geometry).where(geometry_columns.id.in_(all_matching_ids))
        ).all()
        geometries_by_id = {row.id: row for row in matching_geometries}
        if len(geometries_by_id) != len(all_matching_ids):
            raise RuntimeError("database returned an incomplete Geometry candidate set")
    for input_key, match_key in key_by_input.items():
        context.equivalent_geometry_rows_by_key[match_key] = tuple(
            geometries_by_id[geometry_id] for geometry_id in matched_ids.get(input_key, ())
        )


__all__ = [
    "GEOMETRY_MATCH_POLICY_VERSION",
    "GeometryPersistenceContext",
    "GeometryAssignmentAmbiguityError",
    "PersistedMolecularGeometry",
    "PersistedMolecularTopology",
    "persist_molecular_geometry",
    "persist_molecular_topology",
    "preload_molecular_geometry_context",
]
