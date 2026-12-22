"""Reusable full-frame persistence for one MolOP-parsed calculation artifact."""

from __future__ import annotations

import json
import logging
from collections import Counter
from contextlib import nullcontext, suppress
from copy import copy
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from typing import Any
from uuid import UUID

from sqlmodel import Session, select

from tricycle_reaction_db.application.dtos import (
    ParseRevisionCompletionRecord,
)
from tricycle_reaction_db.application.services._persistence import (
    _attach_or_reuse_entity,
    _attach_pending_entities,
    _fast_pending_entity_count,
    _flush_if_needed,
    _set_fast_pending_entities,
    _truncate_fast_pending_entities,
    source_atom_order_authoritative,
)
from tricycle_reaction_db.application.services.calculations import (
    finalize_parse_revision,
    persist_atomic_population_series,
    persist_bond_order_result,
    persist_calculation_frame,
    persist_calculation_segment,
    persist_calculation_status_result,
    persist_charge_spin_population_result,
    persist_electronic_configuration,
    persist_electronic_state,
    persist_electronic_state_set,
    persist_energy_observation,
    persist_frame_energy_result,
    persist_geometry_optimization_result,
    persist_implicit_solvation_result,
    persist_molecular_orbital_result,
    persist_multireference_result,
    persist_nmr_result,
    persist_nmr_shielding_tensor,
    persist_parse_revision,
    persist_polarizability_result,
    persist_scientific_array,
    persist_scientific_array_assignment,
    persist_single_point_property_result,
    persist_thermochemistry_result,
    persist_total_spin_result,
    persist_vibration_result,
)
from tricycle_reaction_db.application.services.catalog import persist_calculation_protocol
from tricycle_reaction_db.application.services.mapped_reaction_thermodynamics_persistence import (
    mark_mapped_reactions_thermodynamics_dirty,
    refresh_mapped_reactions_thermodynamics,
)
from tricycle_reaction_db.application.services.molecular_geometry import (
    GEOMETRY_MATCH_POLICY_VERSION,
    GeometryPersistenceContext,
    persist_molecular_geometry,
    preload_molecular_geometry_context,
)
from tricycle_reaction_db.application.services.reaction_geometry_reconciliation import (
    ReconciliationBatchCache,
    mapped_reactions_bound_to_geometries,
    preload_reconciliation_context,
    reconcilable_geometry_ids,
    reconcile_geometry_with_reactions,
    reconcile_mapped_reaction_with_geometries,
    share_mapped_reaction_evidence,
)
from tricycle_reaction_db.application.services.shared_parse import FileEvidence
from tricycle_reaction_db.db.models import (
    ArtifactFile,
    CalculationFrame,
    ElectronicState,
    MappedReaction,
    MolecularTopology,
    ParseRevision,
)
from tricycle_reaction_db.domain.enums import (
    ElectronicStateSetKind,
    GeometryAssignmentKind,
    ParseCompleteness,
    ParseStatus,
    ScientificArrayOwnerKind,
)
from tricycle_reaction_db.ingestion import (
    MolOPFrameRecords,
    frame_records_from_molop,
    parse_revision_record_from_molop,
    protocol_record_from_molop_segment,
    segment_record_from_molop,
)

logger = logging.getLogger(__name__)


class NoPersistableCalculationFramesError(RuntimeError):
    """MolOP located frames, but every frame failed conversion or persistence."""

    error_code = "calculation_frames_not_persisted"

    def __init__(
        self,
        message: str,
        *,
        source_frame_count: int,
        diagnostics: list[dict[str, Any]] | tuple[dict[str, Any], ...],
    ) -> None:
        self.source_frame_count = source_frame_count
        self.diagnostics = tuple(diagnostics)
        super().__init__(message)

    def evidence(self) -> dict[str, Any]:
        counts = Counter(str(item.get("code", "unknown")) for item in self.diagnostics)
        return {
            "failure_stage": "frame_processing",
            "source_frame_count": self.source_frame_count,
            "persisted_frame_count": 0,
            "failed_frame_count": len(self.diagnostics),
            "diagnostic_counts": dict(sorted(counts.items())),
            "diagnostic_samples": list(self.diagnostics[:8]),
        }


@dataclass(frozen=True, slots=True)
class PersistedMolOPArtifact:
    parse_revision: ParseRevision
    frames_by_file_index: dict[int, CalculationFrame]
    frame_count: int
    array_counts: dict[str, int]
    failed_frame_count: int = 0
    parse_diagnostics: tuple[dict[str, Any], ...] = ()
    parse_completeness: ParseCompleteness = ParseCompleteness.COMPLETE


_GEOMETRY_CONTEXT_FIELDS = (
    "topologies",
    "formulas_by_hash",
    "topologies_by_identity",
    "topology_derivations_by_key",
    "topology_upstreams_by_key",
    "geometries_by_hash",
    "equivalent_geometry_rows_by_key",
    "frequency_geometry_ids",
    "in_memory_geometries_by_identity",
    "geometries_to_reconcile",
    "topologies_to_resolve_reactions",
    "logical_reactions_to_resolve_mappings",
    "reaction_participants_by_topology",
    "mapped_reactions_by_id",
    "mapped_reactions_by_logical_reaction",
    "mapped_reaction_participants_by_reaction",
    "memberships_by_concrete_topology",
    "logical_participants_by_logical_reaction",
    "logical_participants_by_id",
    "molecular_topologies_by_id",
    "mapped_reactions_to_reconcile",
)


def _snapshot_geometry_context(context: GeometryPersistenceContext) -> dict[str, Any]:
    return {field: copy(getattr(context, field)) for field in _GEOMETRY_CONTEXT_FIELDS}


def _restore_geometry_context(
    context: GeometryPersistenceContext,
    snapshot: dict[str, Any],
) -> None:
    for field, value in snapshot.items():
        current = getattr(context, field)
        current.clear()
        current.update(value)


def _frame_failure_diagnostic(
    *,
    file_frame_index: int | None,
    segment_index: int,
    error: Exception,
    stage: str,
) -> dict[str, Any]:
    explicit_code = getattr(error, "error_code", None)
    code = (
        explicit_code
        if isinstance(explicit_code, str) and explicit_code
        else {
            "conversion": "frame_conversion_failed",
            "inference": "ts_inference_failed",
            "persistence": "frame_persistence_failed",
        }.get(stage, "frame_processing_failed")
    )
    evidence = getattr(error, "evidence", None)
    metadata = evidence() if callable(evidence) else None
    return {
        "code": code,
        "stage": stage,
        "segment_index": segment_index,
        "file_frame_index": file_frame_index,
        "error_type": type(error).__name__,
        "message": str(error) or type(error).__name__,
        **({"metadata": metadata} if isinstance(metadata, dict) else {}),
    }


def _json_sha256(value: object) -> str:
    payload = json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return sha256(payload).hexdigest()


def _revision_record_hash(
    artifact: ArtifactFile | str,
    chem_file: Any,
    records: list[MolOPFrameRecords],
) -> str:
    artifact_sha256 = artifact.content_sha256 if isinstance(artifact, ArtifactFile) else artifact
    file_comments = getattr(chem_file, "comments", None)
    if file_comments is None:
        comments_dump: object = {"items": []}
    else:
        model_dump = getattr(file_comments, "model_dump", None)
        comments_dump = model_dump(mode="json") if callable(model_dump) else file_comments
    return _json_sha256(
        {
            "artifact_sha256": artifact_sha256,
            "export_schema_version": chem_file.schema_version,
            "comments": comments_dump,
            "segments": [
                segment.model_dump(mode="json", exclude_none=True)
                for segment in chem_file.source_segments
            ],
            "frames": [
                {
                    "frame": record.frame.model_dump(
                        mode="json",
                        exclude={"observed_coordinates"},
                    ),
                    "geometry_hash": record.molecule.geometry.geometry_hash,
                    "energy": record.energy.model_dump(mode="json") if record.energy else None,
                    "energy_observations": [
                        item.model_dump(mode="json") for item in record.energy_observations
                    ],
                    "optimization": (
                        record.optimization.model_dump(mode="json") if record.optimization else None
                    ),
                    "vibration": (
                        record.vibration.model_dump(mode="json") if record.vibration else None
                    ),
                    "thermochemistry": (
                        record.thermochemistry.model_dump(mode="json")
                        if record.thermochemistry
                        else None
                    ),
                    "status": record.status.model_dump(mode="json") if record.status else None,
                    "molecular_orbitals": (
                        record.molecular_orbitals.model_dump(mode="json")
                        if record.molecular_orbitals
                        else None
                    ),
                    "charge_spin_populations": (
                        record.charge_spin_populations.model_dump(mode="json")
                        if record.charge_spin_populations
                        else None
                    ),
                    "atomic_population_series": [
                        item.model_dump(mode="json") for item in record.atomic_population_series
                    ],
                    "polarizability": (
                        record.polarizability.model_dump(mode="json")
                        if record.polarizability
                        else None
                    ),
                    "nmr": record.nmr.model_dump(mode="json") if record.nmr else None,
                    "nmr_shielding_tensors": [
                        item.model_dump(mode="json") for item in record.nmr_shielding_tensors
                    ],
                    "bond_orders": (
                        record.bond_orders.model_dump(mode="json") if record.bond_orders else None
                    ),
                    "total_spin": (
                        record.total_spin.model_dump(mode="json") if record.total_spin else None
                    ),
                    "single_point_properties": (
                        record.single_point_properties.model_dump(mode="json")
                        if record.single_point_properties
                        else None
                    ),
                    "electronic_state_sets": [
                        item.model_dump(mode="json") for item in record.electronic_state_sets
                    ],
                    "electronic_states": [
                        item.model_dump(mode="json") for item in record.electronic_states
                    ],
                    "electronic_configurations": [
                        item.model_dump(mode="json") for item in record.electronic_configurations
                    ],
                    "multireference": (
                        record.multireference.model_dump(mode="json")
                        if record.multireference
                        else None
                    ),
                    "implicit_solvation": (
                        record.implicit_solvation.model_dump(mode="json")
                        if record.implicit_solvation
                        else None
                    ),
                    "arrays": [
                        item.model_dump(mode="json", exclude={"data"}) for item in record.arrays
                    ],
                    "array_assignments": [
                        item.model_dump(mode="json") for item in record.array_assignments
                    ],
                }
                for record in records
            ],
        }
    )


def _persist_extended_results(
    session: Session,
    frame: CalculationFrame,
    record: MolOPFrameRecords,
    array_counts: dict[str, int],
) -> None:
    owners: dict[tuple[ScientificArrayOwnerKind, str | None], Any] = {}
    if record.molecular_orbitals is not None:
        owners[(ScientificArrayOwnerKind.MOLECULAR_ORBITAL_RESULT, None)] = (
            persist_molecular_orbital_result(session, frame, record.molecular_orbitals)
        )
    if record.charge_spin_populations is not None:
        population = persist_charge_spin_population_result(
            session, frame, record.charge_spin_populations
        )
        for series_record in record.atomic_population_series:
            series = persist_atomic_population_series(session, population, series_record)
            owners[
                (ScientificArrayOwnerKind.ATOMIC_POPULATION_SERIES, series_record.series_key)
            ] = series
    if record.polarizability is not None:
        owners[(ScientificArrayOwnerKind.POLARIZABILITY_RESULT, None)] = (
            persist_polarizability_result(session, frame, record.polarizability)
        )
    if record.nmr is not None:
        nmr = persist_nmr_result(session, frame, record.nmr)
        owners[(ScientificArrayOwnerKind.NMR_RESULT, None)] = nmr
        for tensor_record in record.nmr_shielding_tensors:
            tensor = persist_nmr_shielding_tensor(session, nmr, tensor_record)
            owners[(ScientificArrayOwnerKind.NMR_SHIELDING_TENSOR, str(tensor.atom_index))] = tensor
    if record.bond_orders is not None:
        owners[(ScientificArrayOwnerKind.BOND_ORDER_RESULT, None)] = persist_bond_order_result(
            session, frame, record.bond_orders
        )
    if record.total_spin is not None:
        persist_total_spin_result(session, frame, record.total_spin)
    if record.single_point_properties is not None:
        owners[(ScientificArrayOwnerKind.SINGLE_POINT_PROPERTY_RESULT, None)] = (
            persist_single_point_property_result(session, frame, record.single_point_properties)
        )

    state_sets = {
        item.kind: persist_electronic_state_set(session, frame, item)
        for item in record.electronic_state_sets
    }
    states: dict[tuple[ElectronicStateSetKind, int], ElectronicState] = {}
    for state_record in record.electronic_states:
        state = persist_electronic_state(session, state_sets[state_record.set_kind], state_record)
        states[(state_record.set_kind, state_record.state_ordinal)] = state
        owners[
            (
                ScientificArrayOwnerKind.ELECTRONIC_STATE,
                f"{state_record.set_kind.value}:{state_record.state_ordinal}",
            )
        ] = state
    for configuration in record.electronic_configurations:
        persist_electronic_configuration(
            session,
            states[(configuration.set_kind, configuration.state_ordinal)],
            configuration,
        )
    if record.multireference is not None:
        persist_multireference_result(
            session,
            frame,
            record.multireference,
            state_sets.get(ElectronicStateSetKind.MULTIREFERENCE),
        )
    if record.implicit_solvation is not None:
        persist_implicit_solvation_result(session, frame, record.implicit_solvation)

    arrays = {}
    for array_record in record.arrays:
        array = persist_scientific_array(session, frame, array_record)
        arrays[(array_record.kind, array_record.ordinal)] = array
        key = array_record.kind.value
        array_counts[key] = array_counts.get(key, 0) + 1
    for assignment in record.array_assignments:
        persist_scientific_array_assignment(
            session,
            arrays[(assignment.array_kind, assignment.array_ordinal)],
            owners[(assignment.owner_kind, assignment.owner_key)],
            assignment,
        )


def persist_molop_calculation_artifact(
    session: Session,
    *,
    artifact: ArtifactFile,
    chem_file: Any,
    started_at: datetime,
    completed_at: datetime,
    evidence: FileEvidence | None = None,
    records: list[MolOPFrameRecords] | None = None,
    source_compression: str | None = None,
    record_sha256: str | None = None,
    force_new_revision: bool = False,
    fast_insert: bool = False,
    parallel_frame_persistence: bool = False,
    geometry_context: GeometryPersistenceContext | None = None,
    preload_geometry_context: bool = True,
    defer_reconciliation: bool = False,
    parse_diagnostics: list[dict[str, Any]] | tuple[dict[str, Any], ...] | None = None,
) -> PersistedMolOPArtifact:
    """Persist every parsed segment, frame, graph, coordinate, scalar, and array."""

    if evidence is not None:
        if source_compression is None and (
            evidence.revision.source_content_sha256 != artifact.content_sha256
            or evidence.revision.source_size_bytes != artifact.size_bytes
        ):
            raise ValueError("shared parse does not match the project artifact")
    elif source_compression is None:
        if (
            chem_file.artifact_sha256 is not None
            and chem_file.artifact_sha256 != artifact.content_sha256
        ):
            raise ValueError("MolOP source bytes do not match the stored ArtifactFile SHA-256")
        if (
            chem_file.artifact_size_bytes is not None
            and chem_file.artifact_size_bytes != artifact.size_bytes
        ):
            raise ValueError("MolOP source byte size does not match the stored ArtifactFile")
    diagnostics: list[dict[str, Any]] = list(parse_diagnostics or ())
    if records is None:
        frame_records: list[MolOPFrameRecords] = []
        for fallback_index, frame in enumerate(chem_file):
            try:
                frame_records.append(
                    frame_records_from_molop(
                        frame,
                        export_schema_version=chem_file.schema_version,
                        fallback_index=fallback_index,
                    )
                )
            except Exception as error:
                diagnostics.append(
                    _frame_failure_diagnostic(
                        file_frame_index=int(
                            getattr(frame, "file_frame_index", fallback_index) or fallback_index
                        ),
                        segment_index=int(getattr(frame, "segment_index", 0) or 0),
                        error=error,
                        stage="conversion",
                    )
                )
    else:
        frame_records = list(records)
    failed_frame_count = sum(
        item.get("stage") in {"conversion", "persistence", "inference"} for item in diagnostics
    )
    # Parallel frame persistence here means batched, revision-local writes in
    # one transaction. A shared SQLAlchemy Session cannot be forked safely;
    # client-side IDs and deferred flushes provide multi-row batching without
    # weakening rollback or idempotency guarantees.
    effective_fast_insert = fast_insert or (parallel_frame_persistence and not force_new_revision)
    previous_fast_insert = session.info.get("tricycle_fast_insert", False)
    previous_autoflush = session.autoflush
    session.info["tricycle_fast_insert"] = effective_fast_insert
    if effective_fast_insert:
        session.autoflush = False
    try:
        revision = persist_parse_revision(
            session,
            artifact,
            evidence.revision.model_copy(update={"started_at": started_at})
            if evidence
            else parse_revision_record_from_molop(
                chem_file,
                started_at=started_at,
                source_compression=source_compression,
                # MolOP's source spans and identity describe the decoded
                # stream for compressed uploads.  Only uncompressed inputs
                # can use ArtifactFile's byte identity directly.
                artifact_sha256=(artifact.content_sha256 if source_compression is None else None),
                artifact_size_bytes=(artifact.size_bytes if source_compression is None else None),
            ),
            force_new_revision=force_new_revision,
        )
        frames_by_file_index: dict[int, CalculationFrame] = {}
        array_counts: dict[str, int] = {}
        active_geometry_context = geometry_context or GeometryPersistenceContext(
            project_id=artifact.project_id
        )
        if active_geometry_context.project_id != artifact.project_id:
            raise ValueError(
                "GeometryPersistenceContext project does not match ArtifactFile project"
            )
        if preload_geometry_context:
            preload_snapshot = _snapshot_geometry_context(active_geometry_context)
            pending_snapshot: list[Any] | None = list(
                session.info.get("_fast_pending_entities", ())
            )
            try:
                preload_scope = nullcontext() if effective_fast_insert else session.begin_nested()
                with preload_scope:
                    preload_molecular_geometry_context(
                        session,
                        [
                            (record.molecule, record.frame.coordinate_decimal_places)
                            for record in frame_records
                        ],
                        context=active_geometry_context,
                    )
            except Exception as error:
                # A malformed frame must not prevent the remaining frames from
                # using the regular per-frame persistence path.  Roll back
                # only the preload savepoint and discard its cache additions.
                _restore_geometry_context(active_geometry_context, preload_snapshot)
                if effective_fast_insert:
                    assert pending_snapshot is not None
                    _set_fast_pending_entities(session, pending_snapshot)
                diagnostics.append(
                    {
                        "code": "geometry_preload_failed",
                        "stage": "preload",
                        "error_type": type(error).__name__,
                        "message": str(error) or type(error).__name__,
                    }
                )
                logger.warning(
                    "geometry preload failed; falling back to per-frame writes",
                    exc_info=True,
                )
                preload_geometry_context = False
        records_by_segment: dict[int, list[MolOPFrameRecords]] = {}
        for record in frame_records:
            records_by_segment.setdefault(record.segment_index, []).append(record)
        segments = (
            evidence.segments
            if evidence
            else tuple(
                (segment_record_from_molop(s), protocol_record_from_molop_segment(s))
                for s in (getattr(chem_file, "source_segments", ()) or ())
            )
        )
        if frame_records and not segments:
            raise ValueError("MolOP source evidence is required: no source segments were captured")
        persisted_segments = []
        for segment_record, protocol_record in segments:
            segment_index = segment_record.segment_index
            protocol = (
                persist_calculation_protocol(
                    session,
                    protocol_record,
                    project_id=artifact.project_id,
                )
                if protocol_record is not None
                else None
            )
            segment = persist_calculation_segment(
                session,
                revision,
                protocol,
                segment_record,
            )
            persisted_segments.append(segment)
            segment_frames = records_by_segment.get(segment_index, [])
            segment_diagnostics = list(segment_record.parse_diagnostics)
            captured_indices = set(
                segment_record.program_metadata.get("molop_captured_frame_indices", ())
            )
            segment_diagnostics.extend(
                diagnostic
                for diagnostic in diagnostics
                if (
                    diagnostic.get("segment_index") == segment_index
                    or diagnostic.get("file_frame_index") in captured_indices
                )
                and diagnostic not in segment_diagnostics
            )
            segment_failed = any(
                record.frame.parse_completeness is ParseCompleteness.PARTIAL
                for record in segment_frames
            )
            if segment_failed:
                frame_diagnostics = [
                    diagnostic
                    for record in segment_frames
                    for diagnostic in record.frame.parse_diagnostics
                ]
                segment_diagnostics.extend(frame_diagnostics)
                diagnostics.extend(frame_diagnostics)
            for record in segment_frames:
                file_frame_index = record.frame.file_frame_index
                # The old high-throughput path deliberately did not copy the
                # entire, growing GeometryPersistenceContext for every frame.
                # In the deferred fast path those copies turn persistence into
                # O(frames * context-size), which is especially costly for a
                # long-running streaming worker cycle.  The normal/audit path
                # keeps the per-frame savepoint snapshot; the fast path relies
                # on the enclosing batch transaction and parser-side frame
                # diagnostics instead of paying that copy on every success.
                frame_snapshot = (
                    None
                    if effective_fast_insert
                    else _snapshot_geometry_context(active_geometry_context)
                )
                pending_snapshot = (
                    None
                    if effective_fast_insert
                    else list(session.info.get("_fast_pending_entities", ()))
                )
                pending_checkpoint = (
                    _fast_pending_entity_count(session) if effective_fast_insert else None
                )
                array_counts_snapshot = None if effective_fast_insert else dict(array_counts)
                persisted_frame: CalculationFrame | None = None
                try:
                    # Fast ingestion defers all INSERTs to the batch flush;
                    # opening a savepoint would force SQLAlchemy to flush
                    # revision-local rows before their deferred Geometry
                    # parents.  Its pending queue is therefore the frame
                    # isolation boundary.  The regular path uses a real
                    # savepoint because each child is flushed immediately.
                    frame_scope = nullcontext() if effective_fast_insert else session.begin_nested()
                    with frame_scope:
                        if file_frame_index is None or record.frame.frame_index is None:
                            raise ValueError("MolOP frame is missing stable source indices")
                        molecule = persist_molecular_geometry(
                            session,
                            record.molecule,
                            coordinate_decimal_places=record.frame.coordinate_decimal_places,
                            context=active_geometry_context,
                        )
                        frame_record = record.frame
                        if (
                            molecule.geometry_assignment_kind
                            is GeometryAssignmentKind.MATCHED_EXISTING_GEOMETRY
                        ):
                            frame_record = frame_record.model_copy(
                                update={
                                    "geometry_assignment_kind": (
                                        GeometryAssignmentKind.MATCHED_EXISTING_GEOMETRY
                                    ),
                                    "observed_coordinate_hash": (
                                        record.molecule.observed_coordinate_hash
                                    ),
                                    "observed_to_geometry_atom_indices": (
                                        molecule.observed_to_geometry_atom_indices
                                    ),
                                    "observed_to_geometry_transform": list(
                                        molecule.observed_to_geometry_transform
                                    ),
                                    "geometry_assignment_rmsd_angstrom": (
                                        molecule.coordinate_rmsd_angstrom
                                    ),
                                    "geometry_assignment_max_abs_angstrom": (
                                        molecule.coordinate_max_abs_angstrom
                                    ),
                                    "geometry_assignment_policy_version": (
                                        GEOMETRY_MATCH_POLICY_VERSION
                                    ),
                                }
                            )
                        persisted_frame = persist_calculation_frame(
                            session,
                            segment,
                            molecule.geometry,
                            molecule.topology_derivation,
                            frame_record,
                            reconcile=False,
                        )
                        frames_by_file_index[file_frame_index] = persisted_frame
                        if record.energy is not None:
                            energy = persist_frame_energy_result(
                                session, persisted_frame, record.energy
                            )
                            for observation in record.energy_observations:
                                persist_energy_observation(session, energy, observation)
                        if record.optimization is not None:
                            persist_geometry_optimization_result(
                                session, persisted_frame, record.optimization
                            )
                        if record.vibration is not None:
                            persist_vibration_result(session, persisted_frame, record.vibration)
                        if record.status is not None:
                            persist_calculation_status_result(
                                session, persisted_frame, record.status
                            )
                        _persist_extended_results(session, persisted_frame, record, array_counts)
                        if record.thermochemistry is not None:
                            persist_thermochemistry_result(
                                session,
                                persisted_frame,
                                record.thermochemistry,
                                reconcile=False,
                            )
                    if (frame_record.frequency_count or 0) > 0:
                        active_geometry_context.frequency_geometry_ids.add(
                            persisted_frame.geometry_id
                        )
                except Exception as error:
                    segment_failed = True
                    failed_frame_count += 1
                    frames_by_file_index.pop(file_frame_index, None)
                    if persisted_frame is not None:
                        segment_frames_collection = segment.__dict__.get("frames")
                        if isinstance(segment_frames_collection, list):
                            with suppress(ValueError):
                                segment_frames_collection.remove(persisted_frame)
                    if frame_snapshot is not None:
                        _restore_geometry_context(active_geometry_context, frame_snapshot)
                    if pending_snapshot is not None:
                        _set_fast_pending_entities(session, pending_snapshot)
                    elif pending_checkpoint is not None:
                        _truncate_fast_pending_entities(session, pending_checkpoint)
                    if array_counts_snapshot is not None:
                        array_counts.clear()
                        array_counts.update(array_counts_snapshot)
                    diagnostic = _frame_failure_diagnostic(
                        file_frame_index=file_frame_index,
                        segment_index=segment.segment_index,
                        error=error,
                        stage="persistence",
                    )
                    diagnostics.append(diagnostic)
                    segment_diagnostics.append(diagnostic)
                    logger.warning(
                        "skipping failed calculation frame %s in segment %s",
                        file_frame_index,
                        segment.segment_index,
                        exc_info=True,
                    )
            if segment_failed or (
                segment_record.source_frame_count is not None
                and len(segment_frames) != segment_record.source_frame_count
            ):
                segment.parse_completeness = ParseCompleteness.PARTIAL
                segment.parse_diagnostics = segment_diagnostics
                _attach_or_reuse_entity(session, segment)
            elif segment.parse_completeness is ParseCompleteness.PARTIAL:
                segment.parse_diagnostics = segment_diagnostics
                _attach_or_reuse_entity(session, segment)

        # A stereo projection warning does not make the frame unpersistable,
        # but it is still a file-level quality diagnostic. Surface it on the
        # revision/ingestion summary as well as on the individual frame.
        for record in frame_records:
            for diagnostic in record.frame.parse_diagnostics:
                if (
                    diagnostic.get("code") == "stereo_projection_failed"
                    and diagnostic not in diagnostics
                ):
                    diagnostics.append(diagnostic)

        if not frames_by_file_index:
            failure = NoPersistableCalculationFramesError(
                "no calculation frames could be persisted from the source",
                source_frame_count=evidence.frame_count if evidence else len(chem_file),
                diagnostics=diagnostics,
            )
            revision.parse_completeness = ParseCompleteness.PARTIAL
            revision.parse_diagnostics = [*revision.parse_diagnostics, *diagnostics]
            revision.status = ParseStatus.FAILED
            revision.error_code = failure.error_code
            revision.error_message = str(failure)
            revision.error_metadata = failure.evidence()
            revision.completed_at = completed_at
            _attach_or_reuse_entity(session, revision)
            raise failure

        # Batch ingestion can keep revision-local rows pending across files.
        # The shared context owns their identities, and the final reconciliation
        # flush groups each table across the complete batch.
        defer_batch_flush = defer_reconciliation and effective_fast_insert
        if not defer_batch_flush:
            _attach_pending_entities(session)
            session.flush()
        if not defer_reconciliation:
            reconcile_molop_geometry_context(session, active_geometry_context)

        partial_parse = (
            bool(diagnostics)
            or any(
                segment.parse_completeness is ParseCompleteness.PARTIAL
                for segment in persisted_segments
            )
            or any(
                record.frame.parse_completeness is ParseCompleteness.PARTIAL
                for record in frame_records
            )
        )
        if partial_parse:
            revision.parse_completeness = ParseCompleteness.PARTIAL
            revision.parse_diagnostics = [*revision.parse_diagnostics, *diagnostics]
            _attach_or_reuse_entity(session, revision)
            if not defer_batch_flush:
                # The regular partial-file path must publish the revision
                # completeness before finalize_parse_revision refreshes it;
                # otherwise that refresh restores COMPLETE from PostgreSQL
                # and the source/frame-count guard rejects the valid sibling
                # frames that were already written.
                session.flush()

        finalize_parse_revision(
            session,
            revision,
            ParseRevisionCompletionRecord(
                record_sha256=record_sha256
                or _revision_record_hash(
                    artifact,
                    chem_file,
                    frame_records,
                ),
                completed_at=completed_at,
            ),
            defer_flush=defer_batch_flush,
        )
        return PersistedMolOPArtifact(
            parse_revision=revision,
            frames_by_file_index=frames_by_file_index,
            frame_count=len(frames_by_file_index),
            array_counts=array_counts,
            failed_frame_count=failed_frame_count,
            parse_diagnostics=tuple(diagnostics),
            parse_completeness=(
                ParseCompleteness.PARTIAL if partial_parse else ParseCompleteness.COMPLETE
            ),
        )
    finally:
        session.autoflush = previous_autoflush
        session.info["tricycle_fast_insert"] = previous_fast_insert


def reconcile_molop_geometry_context(
    session: Session,
    context: GeometryPersistenceContext,
    *,
    refresh_thermodynamics: bool = True,
) -> set[UUID]:
    """Reconcile all geometries from a batch after their rows are flushed."""

    if context.source_atom_order_authoritative:
        with source_atom_order_authoritative(session):
            return _reconcile_molop_geometry_context_impl(
                session,
                context,
                refresh_thermodynamics=refresh_thermodynamics,
            )
    return _reconcile_molop_geometry_context_impl(
        session,
        context,
        refresh_thermodynamics=refresh_thermodynamics,
    )


def _reconcile_molop_geometry_context_impl(
    session: Session,
    context: GeometryPersistenceContext,
    *,
    refresh_thermodynamics: bool = True,
) -> set[UUID]:
    """Run the reconciliation barrier with any source authority re-applied."""

    project_id = context.project_id
    if not isinstance(project_id, UUID):
        raise ValueError("MolOP reconciliation requires a project-owned Geometry context")
    _attach_pending_entities(session)
    _flush_if_needed(session)
    # Deferred TS inference may already have populated path/node identities in
    # this cache before participant reconciliation.  Reuse it so those rows
    # remain visible to the final geometry pass; a fresh cache would discard
    # the in-memory identities and repeat work unnecessarily.
    reconciliation_cache = context.reconciliation_cache
    if not isinstance(reconciliation_cache, ReconciliationBatchCache):
        reconciliation_cache = ReconciliationBatchCache()
    context.reconciliation_cache = reconciliation_cache

    # Geometry persistence and inferred reaction persistence both defer
    # concrete mapping expansion in a batch. Resolve those queues only after
    # the pending topology, membership, and reaction rows have been flushed,
    # so mapping-transfer queries see the complete batch.
    from tricycle_reaction_db.application.services.reaction_mapping_resolution import (
        ensure_mapped_reactions_for_concrete_topology,
        ensure_mapped_reactions_for_logical_reaction,
    )

    previous_fast_insert = session.info.get("tricycle_fast_insert", False)
    previous_expansion_autoflush = session.autoflush
    session.info["tricycle_fast_insert"] = False
    session.autoflush = True
    processed_topology_ids: set[UUID] = set()
    # TS bindings created in the source-authority savepoint must be shared
    # after all rows are visible, including with already existing siblings.
    evidence_sources = tuple(reconciliation_cache.transition_state_sources_by_id.values())
    try:
        for logical_reaction_id in sorted(
            context.logical_reactions_to_resolve_mappings,
            key=str,
        ):
            logical_reaction = context.logical_reactions_to_resolve_mappings[logical_reaction_id]
            if logical_reaction.project_id != project_id:
                raise ValueError("reaction expansion crosses project boundary")
            ensure_mapped_reactions_for_logical_reaction(
                session,
                logical_reaction,
                topology_context=context,
                reconciliation_cache=reconciliation_cache,
                refresh_thermodynamics=False,
            )
        for topology_id in sorted(context.topologies_to_resolve_reactions, key=str):
            if topology_id in processed_topology_ids:
                continue
            topology = context.molecular_topologies_by_id.get(topology_id)
            if topology is None:
                topology = session.get(MolecularTopology, topology_id)
            if topology is None or topology.project_id != project_id:
                raise ValueError("reaction expansion topology crosses project boundary")
            ensure_mapped_reactions_for_concrete_topology(
                session,
                topology,
                topology_context=context,
                reconciliation_cache=reconciliation_cache,
                refresh_thermodynamics=False,
                skip_topology_ids=processed_topology_ids,
            )
        for source in evidence_sources:
            if source.project_id != project_id:
                raise ValueError("reaction evidence sharing crosses project boundary")
            siblings = session.exec(
                select(MappedReaction).where(
                    MappedReaction.project_id == project_id,
                    MappedReaction.logical_reaction_id == source.logical_reaction_id,
                    MappedReaction.id != source.id,
                )
            ).all()
            for target in siblings:
                share_mapped_reaction_evidence(
                    session,
                    source_mapped_reaction=source,
                    target_mapped_reaction=target,
                    cache=reconciliation_cache,
                )
        context.logical_reactions_to_resolve_mappings.clear()
        context.topologies_to_resolve_reactions.clear()
    finally:
        session.autoflush = previous_expansion_autoflush
        session.info["tricycle_fast_insert"] = previous_fast_insert
    _attach_pending_entities(session)
    _flush_if_needed(session)

    geometry_ids = set(context.geometries_to_reconcile)
    reconciliation_cache.affected_reactions_by_id.update(
        mapped_reactions_bound_to_geometries(session, geometry_ids, project_id=project_id)
    )
    reconcilable_ids = reconcilable_geometry_ids(session, geometry_ids, project_id=project_id)

    reconciliation_cache.thermodynamic_property_geometry_ids.update(reconcilable_ids)
    preload_reconciliation_context(
        session,
        {
            geometry.topology_id
            for geometry in context.geometries_to_reconcile.values()
            if geometry.id in reconcilable_ids
        },
        project_id=project_id,
        participants_by_topology=context.reaction_participants_by_topology,
        mapped_reactions_by_id=context.mapped_reactions_by_id,
        cache=reconciliation_cache,
    )
    previous_autoflush = session.autoflush
    session.autoflush = False
    try:
        for geometry in context.geometries_to_reconcile.values():
            geometry_id = geometry.id
            if geometry_id is not None:
                reconcile_geometry_with_reactions(
                    session,
                    geometry,
                    eligibility=geometry_id in reconcilable_ids,
                    participants_by_topology=context.reaction_participants_by_topology,
                    mapped_reactions_by_id=context.mapped_reactions_by_id,
                    cache=reconciliation_cache,
                    refresh_thermodynamics=refresh_thermodynamics,
                )
        # New reactions must also find endpoint geometries from earlier
        # batches, including imports that preserve the source atom order.
        for mapped_reaction in context.mapped_reactions_to_reconcile.values():
            mapped_reaction_id = mapped_reaction.id
            if mapped_reaction_id is None:
                continue
            reconcile_mapped_reaction_with_geometries(
                session,
                mapped_reaction,
                refresh_thermodynamics=False,
                cache=reconciliation_cache,
            )
            reconciliation_cache.affected_reactions_by_id[mapped_reaction_id] = mapped_reaction
        _attach_pending_entities(session)
        _flush_if_needed(session)
        affected_reactions = tuple(reconciliation_cache.affected_reactions_by_id.values())
        if refresh_thermodynamics:
            refresh_mapped_reactions_thermodynamics(session, affected_reactions)
        else:
            mark_mapped_reactions_thermodynamics_dirty(session, affected_reactions)
        reconciliation_cache.transition_state_sources_by_id.clear()
        return {
            mapped_reaction_id
            for mapped_reaction_id in reconciliation_cache.affected_reactions_by_id
            if isinstance(mapped_reaction_id, UUID)
        }
    finally:
        session.autoflush = previous_autoflush


__all__ = [
    "PersistedMolOPArtifact",
    "persist_molop_calculation_artifact",
    "reconcile_molop_geometry_context",
]
