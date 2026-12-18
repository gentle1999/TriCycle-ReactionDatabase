"""File CPU costs of the calculation levels required by each thermodynamic profile."""

from collections import defaultdict
from collections.abc import Sequence
from math import fsum
from typing import Any, cast
from uuid import UUID

from sqlalchemy import case, literal
from sqlalchemy import select as sa_select
from sqlalchemy.orm import defer
from sqlmodel import Session, col, select

from tricycle_reaction_db.application.services.geometry_energy import protocol_level_view
from tricycle_reaction_db.db.models import (
    ArtifactFile,
    CalculationFrame,
    CalculationProtocol,
    CalculationSegment,
    Geometry,
    MappedReaction,
    MappedReactionNode,
    MappedReactionNodeGeometry,
    ParseRevision,
)
from tricycle_reaction_db.domain.enums import (
    MappedReactionNodeRole,
    StorageStatus,
)

STAGES = ("reactants", "transition_state", "products", "total")
RUNTIME_COLUMNS = tuple(f"{stage}_running_time_seconds" for stage in STAGES)
ProtocolLevel = tuple[str | None, ...]
ProfileLevels = frozenset[ProtocolLevel]


def profile_levels(
    electronic_level: Sequence[str | None], thermochemistry_level: Sequence[str | None]
) -> ProfileLevels:
    """A corrected energy depends on both protocols. Thermal assumptions add no job."""
    thermal = tuple(thermochemistry_level)
    if thermal and (thermal[-1] or "").startswith('{"thermal_assumptions_v1":'):
        thermal = thermal[:-1]
    return frozenset(level for level in (tuple(electronic_level), thermal) if level)


class FileCpuTimes:
    """Deduplicate represented file revisions independently per stage and overall."""

    def __init__(self) -> None:
        self.files: dict[str, dict[UUID, tuple[int, float | None]]] = {
            stage: {} for stage in STAGES
        }

    def add(self, role: str, artifact_id: UUID, revision: int, seconds: float | None) -> None:
        for stage in (role, "total"):
            previous = self.files[stage].get(artifact_id)
            if previous is None or revision > previous[0]:
                self.files[stage][artifact_id] = (revision, seconds)

    def _total(self, stage: str) -> float | None:
        files = self.files[stage]
        if not files or any(seconds is None for _, seconds in files.values()):
            return None
        return fsum(seconds for _, seconds in files.values() if seconds is not None)

    def seconds(self) -> dict[str, float | None]:
        return {
            f"{stage}_running_time_seconds": (
                round(seconds, 6) if (seconds := self._total(stage)) is not None else None
            )
            for stage in STAGES
        }

    def hours(self) -> dict[str, float | None]:
        return {
            f"{stage}_cpu_time_hours": (
                seconds / 3600.0 if (seconds := self._total(stage)) is not None else None
            )
            for stage in STAGES
        }


class MappingCpuTimes:
    """Index files from all bound conformers, including non-primary ones."""

    def __init__(self) -> None:
        self.by_level: dict[ProtocolLevel, list[tuple[str, UUID, int, float | None]]] = defaultdict(
            list
        )

    def for_levels(
        self, levels: ProfileLevels, *, shared: FileCpuTimes | None = None
    ) -> FileCpuTimes:
        times = FileCpuTimes()
        for level in levels:
            for role, artifact_id, revision, seconds in self.by_level.get(level, ()):
                times.add(role, artifact_id, revision, seconds)
                if shared is not None:
                    shared.add(role, artifact_id, revision, seconds)
        return times


def load_mapped_reaction_runtimes(
    session: Session, mapped_reaction_ids: Sequence[UUID]
) -> dict[UUID, MappingCpuTimes]:
    """Load the same normalized protocol identities used by energy selection once per batch."""
    result = {mid: MappingCpuTimes() for mid in mapped_reaction_ids}
    if not result:
        return result
    rows = session.exec(mapped_reaction_file_time_statement(mapped_reaction_ids)).all()
    protocol_ids = {row[5] for row in rows if row[5] is not None}
    if not protocol_ids:
        return result
    protocols = session.exec(
        select(CalculationProtocol)
        .where(col(CalculationProtocol.id).in_(protocol_ids))
        .options(defer(cast(Any, CalculationProtocol.normalized_spec)))
    ).all()
    levels = {protocol.id: tuple(protocol_level_view(protocol)) for protocol in protocols}
    for mid, role, artifact_id, revision, seconds, protocol_id in rows:
        if (level := levels.get(protocol_id)) is not None:
            result[mid].by_level[level].append((role, artifact_id, int(revision), seconds))
    return result


def mapped_reaction_file_time_statement(mapped_reaction_ids: Sequence[UUID]) -> Any:
    """Charge files only to the nodes that actually bind their geometry.

    An intermediate TS frame can have the same topology as an endpoint. A
    topology match or an inference alone is not a binding to this reaction.
    """
    binding_role = case(
        (
            col(MappedReactionNode.role).in_(
                [
                    MappedReactionNodeRole.REACTANT,
                    MappedReactionNodeRole.REACTANT_COMPLEX,
                ]
            ),
            literal("reactants"),
        ),
        (
            col(MappedReactionNode.role).in_(
                [
                    MappedReactionNodeRole.PRODUCT,
                    MappedReactionNodeRole.PRODUCT_COMPLEX,
                ]
            ),
            literal("products"),
        ),
        else_=literal("transition_state"),
    )
    return (
        sa_select(
            col(MappedReaction.id),
            binding_role,
            col(ArtifactFile.id),
            col(ParseRevision.revision_number),
            col(ParseRevision.cpu_time_seconds),
            col(CalculationSegment.protocol_id),
        )
        .select_from(MappedReactionNode)
        .join(MappedReaction, col(MappedReactionNode.mapped_reaction_id) == col(MappedReaction.id))
        .join(
            MappedReactionNodeGeometry,
            col(MappedReactionNodeGeometry.mapped_reaction_node_id) == col(MappedReactionNode.id),
        )
        .join(Geometry, col(Geometry.id) == col(MappedReactionNodeGeometry.geometry_id))
        .join(CalculationFrame, col(CalculationFrame.geometry_id) == col(Geometry.id))
        .join(CalculationSegment, col(CalculationFrame.segment_id) == col(CalculationSegment.id))
        .join(ParseRevision, col(CalculationFrame.parse_revision_id) == col(ParseRevision.id))
        .join(ArtifactFile, col(ParseRevision.artifact_file_id) == col(ArtifactFile.id))
        .where(
            col(MappedReaction.id).in_(mapped_reaction_ids),
            col(Geometry.project_id) == col(MappedReaction.project_id),
            col(ArtifactFile.project_id) == col(MappedReaction.project_id),
            col(ArtifactFile.storage_status) != StorageStatus.RETIRED,
            col(MappedReactionNode.role).in_(
                [
                    MappedReactionNodeRole.REACTANT,
                    MappedReactionNodeRole.REACTANT_COMPLEX,
                    MappedReactionNodeRole.TRANSITION_STATE,
                    MappedReactionNodeRole.PRODUCT,
                    MappedReactionNodeRole.PRODUCT_COMPLEX,
                ]
            ),
        )
        .distinct()
    )
