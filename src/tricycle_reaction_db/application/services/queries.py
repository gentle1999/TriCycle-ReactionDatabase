"""Read-only NexusX use cases for the reaction database."""

import base64
import json
from collections.abc import Mapping, Sequence
from datetime import datetime
from math import isfinite
from typing import Annotated, Any, Literal, cast
from uuid import UUID

from molalchemy.helpers import rdkit_col
from molalchemy.rdkit.functions import (
    dice_sml,
    mol_amw,
    mol_from_smiles,
    mol_hba,
    mol_hbd,
    mol_logp,
    mol_murckoscaffold,
    mol_numrings,
    mol_to_smiles,
    mol_tpsa,
    morganbv_fp,
    qmol_from_smarts,
    reaction_from_smarts,
    reaction_from_smiles,
    reaction_structural_bfp,
    substruct_count,
    substruct_count_chiral,
    tanimoto_sml,
)
from molalchemy.types import CString
from nexusx import UseCaseService, query  # type: ignore[import-untyped]
from pydantic import BaseModel, ConfigDict, Field
from rdkit import Chem
from rdkit.Chem import rdChemReactions
from sqlalchemy import Boolean, Text, and_, case, false, func, literal, not_, or_, select
from sqlalchemy import cast as sql_cast
from sqlalchemy.dialects.postgresql import ARRAY, aggregate_order_by, array
from sqlalchemy.orm import aliased, defer, joinedload, load_only
from sqlmodel import col
from sqlmodel import select as sqlmodel_select

from tricycle_reaction_db.application.dtos import (
    ArtifactPage,
    ArtifactSummary,
    CalculationFrameDetail,
    CalculationFramePage,
    CalculationFrameSummary,
    CalculationProtocolView,
    CalculationStatusView,
    EnergyObservationView,
    FrameEnergyView,
    GeometryOptimizationView,
    LogicalReactionDetail,
    LogicalReactionPage,
    LogicalReactionParticipantView,
    LogicalReactionSummary,
    MappedReactionDetail,
    MappedReactionEdgeView,
    MappedReactionNodeGeometryView,
    MappedReactionNodeView,
    MappedReactionPage,
    MappedReactionParticipantView,
    MappedReactionSummary,
    MolecularFormulaPage,
    MolecularFormulaRangeQuery,
    MolecularFormulaSummary,
    MolecularTopologyDerivationView,
    MolecularTopologyFilters,
    MolecularTopologySearchPage,
    MolecularTopologySearchQuery,
    MolecularTopologySearchResult,
    NodeAdditivePropertiesView,
    NodeGeometryMappingView,
    PageInfo,
    ScientificArraySummary,
    SourceSpanView,
    ThermochemistryView,
    TransitionStateEndpointView,
    VibrationView,
    parsed_comments_view,
)
from tricycle_reaction_db.application.dtos.query_views import (
    TopologyCatalogItem,
    TopologyCatalogPage,
)
from tricycle_reaction_db.application.query_cost import (
    QueryBudgetExceeded,
    enforce_structure_input_budget,
)
from tricycle_reaction_db.application.services.artifact_content import (
    artifact_preview_available,
)
from tricycle_reaction_db.application.services.artifact_counts import (
    artifact_count_expression,
    can_share_artifact_count,
    deduplicate_artifacts,
    workspace_artifact_count,
)
from tricycle_reaction_db.application.services.authorization import ProjectPermission
from tricycle_reaction_db.application.services.geometry_energy import (
    GeometryEnergyComposite,
    geometry_energy_composites,
    protocol_level_view,
)
from tricycle_reaction_db.application.services.query_visibility import (
    QueryVisibilityScope,
    calculation_frame_is_visible,
    catalog_topology_is_visible,
    formula_id_is_visible,
    frame_id_is_visible,
    geometry_id_is_visible,
    has_unknown_profile_sources,
    logical_reaction_id_is_visible,
    mapped_reaction_id_is_visible,
    needs_profile_source_checks,
    query_visibility_scope,
    thermodynamic_profile_is_visible,
    topology_derivation_id_is_visible,
    topology_id_is_visible,
    visible_calculation_frame_ingestion_predicate,
    visible_frame_ids,
)
from tricycle_reaction_db.application.services.reaction_geometry_policy import (
    geometry_has_thermodynamic_property_predicate,
    geometry_ids_with_thermodynamic_property,
)
from tricycle_reaction_db.core.config import get_settings
from tricycle_reaction_db.db.models import (
    ArtifactFile,
    ArtifactIngestion,
    CalculationFrame,
    CalculationProtocol,
    CalculationSegment,
    CalculationStatusResult,
    EnergyObservation,
    FrameEnergyResult,
    Geometry,
    GeometryOptimizationResult,
    LogicalParticipantConcreteTopology,
    LogicalReaction,
    LogicalReactionParticipant,
    MappedReaction,
    MappedReactionEdge,
    MappedReactionNode,
    MappedReactionNodeGeometry,
    MappedReactionNodeGeometryMapping,
    MappedReactionParticipant,
    MappedReactionThermodynamicProfile,
    MolecularFormula,
    MolecularTopology,
    MolecularTopologyDerivation,
    ParseRevision,
    ParseRevisionFrameCount,
    ProjectGeometryCatalog,
    ScientificArray,
    ScientificArrayAssignment,
    ThermochemistryResult,
    TopologyGeometryCount,
    TransitionStateEndpoint,
    TransitionStateInference,
    VibrationResult,
)
from tricycle_reaction_db.db.session import session_factory
from tricycle_reaction_db.domain.enums import (
    ArtifactIngestionStatus,
    ArtifactKind,
    FrameRole,
    LogicalReactionParticipantSide,
    MappedReactionKind,
    MappedReactionNodeRole,
    OptimizationStatus,
    ParseStatus,
    ReactionClass,
    SCFStatus,
    SimilarityMetric,
    StereoStatus,
    StorageStatus,
    TopologySanitizationStatus,
    TransitionStateInferenceStatus,
)
from tricycle_reaction_db.domain.fingerprints import (
    MORGAN_BFP_RADIUS,
    REACTION_STRUCTURAL_BFP_RADIUS,
)
from tricycle_reaction_db.domain.precision import round_energy_hartree

from .reaction_compatibility import (
    FALLBACK_FILTERS,
    annotate_reaction_compatibility,
    fallback_predicate,
)

PageLimit = Annotated[int, Field(ge=1, le=500, description="Maximum rows to return.")]
PageOffset = Annotated[int, Field(ge=0, description="Number of rows to skip.")]


def _required_uuid(value: UUID | None, label: str) -> UUID:
    if value is None:
        raise RuntimeError(f"persisted {label} is missing its UUID")
    return value


def _validate_range(
    minimum: Any,
    maximum: Any,
    *,
    minimum_name: str,
    maximum_name: str,
) -> None:
    if minimum is not None and maximum is not None and minimum > maximum:
        raise ValueError(f"{minimum_name} cannot exceed {maximum_name}")


def _validate_nonnegative_integer(value: Any, *, name: str) -> None:
    if value is not None and (isinstance(value, bool) or not isinstance(value, int) or value < 0):
        raise ValueError(f"{name} must be a non-negative integer")


def _logical_reaction_ids_for_topology(topology_id: UUID, *, project_id: UUID) -> Any:
    """Return logical reactions using a topology in any persisted role.

    A topology can be referenced directly by a logical participant, indirectly
    as a concrete participant topology, or as one of the endpoint topologies
    inferred from a transition-state calculation. The latter is the combined
    pre/post topology shown by the topology page and is not a reaction
    participant itself. A transition-state node topology is also a persisted
    reaction usage, but it is connected through Geometry and
    MappedReactionNodeGeometry rather than a participant row.
    """

    participant_reaction_ids: Any = (
        select(col(LogicalReactionParticipant.logical_reaction_id).label("logical_reaction_id"))
        .select_from(LogicalReactionParticipant)
        .join(
            LogicalReaction,
            col(LogicalReaction.id) == col(LogicalReactionParticipant.logical_reaction_id),
        )
        .where(
            col(LogicalReaction.project_id) == project_id,
            or_(
                col(LogicalReactionParticipant.topology_id) == topology_id,
                col(LogicalReactionParticipant.id).in_(
                    select(col(LogicalParticipantConcreteTopology.logical_reaction_participant_id))
                    .select_from(LogicalParticipantConcreteTopology)
                    .join(
                        MolecularTopology,
                        col(MolecularTopology.id)
                        == col(LogicalParticipantConcreteTopology.concrete_topology_id),
                    )
                    .where(
                        col(LogicalParticipantConcreteTopology.concrete_topology_id) == topology_id,
                        col(MolecularTopology.project_id) == project_id,
                    )
                ),
            ),
        )
    )
    endpoint_reaction_ids: Any = (
        select(col(TransitionStateInference.logical_reaction_id).label("logical_reaction_id"))
        .select_from(TransitionStateInference)
        .join(
            TransitionStateEndpoint,
            col(TransitionStateEndpoint.calculation_frame_id)
            == col(TransitionStateInference.calculation_frame_id),
        )
        .join(
            LogicalReaction,
            col(LogicalReaction.id) == col(TransitionStateInference.logical_reaction_id),
        )
        .where(
            col(TransitionStateEndpoint.topology_id) == topology_id,
            col(TransitionStateInference.status) == TransitionStateInferenceStatus.SUCCEEDED,
            col(TransitionStateInference.logical_reaction_id).is_not(None),
            col(LogicalReaction.project_id) == project_id,
        )
    )
    transition_state_node_reaction_ids: Any = (
        select(col(MappedReaction.logical_reaction_id).label("logical_reaction_id"))
        .select_from(MappedReaction)
        .join(
            MappedReactionNode,
            col(MappedReactionNode.mapped_reaction_id) == col(MappedReaction.id),
        )
        .join(
            MappedReactionNodeGeometry,
            col(MappedReactionNodeGeometry.mapped_reaction_node_id) == col(MappedReactionNode.id),
        )
        .join(Geometry, col(MappedReactionNodeGeometry.geometry_id) == col(Geometry.id))
        .join(LogicalReaction, col(LogicalReaction.id) == col(MappedReaction.logical_reaction_id))
        .where(
            col(Geometry.topology_id) == topology_id,
            col(MappedReactionNode.role) == "transition_state",
            col(MappedReaction.project_id) == project_id,
            col(Geometry.project_id) == project_id,
            col(LogicalReaction.project_id) == project_id,
        )
    )
    return participant_reaction_ids.union(
        endpoint_reaction_ids,
        transition_state_node_reaction_ids,
    )


def _mapped_reaction_ids_for_node(
    scope: QueryVisibilityScope,
    *,
    node_role: str | None,
    topology_id: UUID | None = None,
    geometry_id: UUID | None = None,
) -> Any:
    """Match role and geometry constraints on the same node binding."""

    ids = select(col(MappedReactionNode.mapped_reaction_id))
    if node_role is not None:
        ids = ids.where(col(MappedReactionNode.role) == node_role)
    if topology_id is None and geometry_id is None:
        return ids

    ids = ids.join(
        MappedReactionNodeGeometry,
        col(MappedReactionNodeGeometry.mapped_reaction_node_id) == col(MappedReactionNode.id),
    )
    if topology_id is not None:
        ids = ids.join(
            Geometry, col(MappedReactionNodeGeometry.geometry_id) == col(Geometry.id)
        ).where(col(Geometry.topology_id) == topology_id)
    if geometry_id is not None:
        ids = ids.where(
            col(MappedReactionNodeGeometry.geometry_id) == geometry_id,
            geometry_has_thermodynamic_property_predicate(
                col(MappedReactionNodeGeometry.geometry_id)
            ),
            geometry_id_is_visible(scope, literal(geometry_id)),
        )
    else:
        ids = ids.where(geometry_id_is_visible(scope, col(Geometry.id)))
    return ids


def reaction_smarts_from_mol_blocks(
    reactant_mol_block: str | None,
    product_mol_block: str | None,
) -> str | None:
    """Build a reaction SMARTS query from one or both topology-editor MolBlocks."""

    if reactant_mol_block is None and product_mol_block is None:
        return None

    smiles: dict[str, str] = {}
    for name, mol_block in (
        ("reactant_mol_block", reactant_mol_block),
        ("product_mol_block", product_mol_block),
    ):
        if mol_block is None:
            continue
        molecule = Chem.MolFromMolBlock(
            mol_block,
            sanitize=True,
            removeHs=True,
            strictParsing=False,
        )
        # ChemDoodle emits an RXN/MOL block without the optional leading header line.
        if molecule is None and not mol_block.startswith("\n"):
            molecule = Chem.MolFromMolBlock(
                f"\n{mol_block}",
                sanitize=True,
                removeHs=True,
                strictParsing=False,
            )
        if molecule is None:
            raise ValueError(f"{name} must contain a valid molecule")
        smiles[name] = Chem.MolToSmiles(molecule, canonical=True, isomericSmiles=True)
    reaction_smarts = (
        f"{smiles.get('reactant_mol_block', '')}>>{smiles.get('product_mol_block', '')}"
    )
    if rdChemReactions.ReactionFromSmarts(reaction_smarts) is None:
        raise ValueError("reaction structure inputs do not form a valid reaction")
    return reaction_smarts


_LOGICAL_REACTION_QUERY_EXPRESSION_FIELDS = frozenset(
    {
        *FALLBACK_FILTERS,
        "topology_id",
        "reaction_key",
        "label",
        "reaction_hash",
        "reaction_class",
        "smarts",
        "reactant_smarts",
        "product_smarts",
        "reaction_smarts",
        "rxn_smarts",
        "reactant_mol_block",
        "product_mol_block",
        "minimum_activation_gibbs_free_energy_kcal_mol",
        "maximum_activation_gibbs_free_energy_kcal_mol",
        "minimum_reaction_gibbs_free_energy_kcal_mol",
        "maximum_reaction_gibbs_free_energy_kcal_mol",
        "has_activation_gibbs_free_energy",
        "has_reaction_gibbs_free_energy",
        "minimum_mapped_reaction_count",
        "maximum_mapped_reaction_count",
        "reactant_product_changed",
        "created_after",
        "created_before",
    }
)


def _mapped_reaction_structure_match(query_reaction: Any) -> Any:
    """Match a parsed reaction structure against the persisted mapped reaction.

    ``LogicalReaction`` stores the abstract participant topology and does not
    carry an authoritative reaction representation.  Reaction structure
    queries must therefore always use the indexed ``MappedReaction.reaction``
    projection, which is derived from the trusted mapped 3D endpoints.
    """

    return cast(Any, col(MappedReaction.reaction)).op("@>")(query_reaction)


def _logical_reaction_ids_for_mapped_match(scope: Any, match: Any) -> Any:
    """Project visible mapped-reaction matches to their logical reaction IDs."""

    return (
        select(col(MappedReaction.logical_reaction_id))
        .where(
            mapped_reaction_id_is_visible(scope, col(MappedReaction.id)),
            match,
        )
        .correlate(None)
    )


def _reaction_structure_predicate(
    field: str,
    value: object,
    scope: Any,
    structure_predicates: list[Any],
) -> Any:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty string")
    enforce_structure_input_budget(
        {field: value},
        maximum_characters=get_settings().runtime.structure_query_max_characters,
    )
    if field in {"smarts", "reactant_smarts", "product_smarts"}:
        if Chem.MolFromSmarts(value) is None:
            raise ValueError("smarts must contain a valid molecular SMARTS")
        side_smarts = (
            (f"{value}>>",)
            if field == "reactant_smarts"
            else (f">>{value}",)
            if field == "product_smarts"
            else (f"{value}>>", f">>{value}")
        )
        if any(rdChemReactions.ReactionFromSmarts(item) is None for item in side_smarts):
            raise ValueError("smarts must form a valid reaction-side query")
        structure_predicate = or_(
            *(
                _mapped_reaction_structure_match(
                    reaction_from_smarts(cast(CString, sql_cast(item, CString)))
                )
                for item in side_smarts
            )
        )
    else:
        reaction_smarts = (
            value
            if field in {"reaction_smarts", "rxn_smarts"}
            else reaction_smarts_from_mol_blocks(
                value if field == "reactant_mol_block" else None,
                value if field == "product_mol_block" else None,
            )
        )
        if reaction_smarts is None or rdChemReactions.ReactionFromSmarts(reaction_smarts) is None:
            raise ValueError(f"{field} must contain a valid reaction structure")
        structure_predicate = _mapped_reaction_structure_match(
            reaction_from_smarts(cast(CString, sql_cast(reaction_smarts, CString)))
        )
    structure_predicates.append(structure_predicate)
    return structure_predicate


def _logical_reaction_mapped_structure_predicate(
    field: str,
    value: object,
    scope: Any,
    structure_predicates: list[Any],
) -> Any:
    match = _reaction_structure_predicate(field, value, scope, structure_predicates)
    return col(LogicalReaction.id).in_(_logical_reaction_ids_for_mapped_match(scope, match))


def _reaction_topology_side_signature(
    side: LogicalReactionParticipantSide,
    *,
    reaction_id_column: Any | None = None,
    correlation_entity: Any | None = None,
) -> Any:
    """Return an order-independent signature of one reaction side.

    ``canonical_isomeric_smiles`` is the persisted, atom-order-normalized
    topology representation. Including the stoichiometric coefficient and
    sorting inside ``array_agg`` makes this a multiset comparison rather than
    a comparison of input/template order.
    """

    component = func.concat(
        func.coalesce(col(MolecularTopology.canonical_isomeric_smiles), literal("<unknown>")),
        literal(":"),
        sql_cast(col(LogicalReactionParticipant.stoichiometric_coefficient), Text),
    )
    correlation_entity = correlation_entity or (
        MappedReaction if reaction_id_column is not None else LogicalReaction
    )
    correlated_reaction_id = (
        reaction_id_column if reaction_id_column is not None else col(LogicalReaction.id)
    )
    return (
        select(
            func.array_agg(
                aggregate_order_by(
                    component,
                    col(MolecularTopology.canonical_isomeric_smiles),
                    col(LogicalReactionParticipant.stoichiometric_coefficient),
                    col(LogicalReactionParticipant.participant_index),
                )
            )
        )
        .select_from(LogicalReactionParticipant)
        .join(
            MolecularTopology,
            col(LogicalReactionParticipant.topology_id) == col(MolecularTopology.id),
        )
        .where(
            col(LogicalReactionParticipant.logical_reaction_id) == correlated_reaction_id,
            col(LogicalReactionParticipant.side) == side,
        )
        .correlate(correlation_entity)
        .scalar_subquery()
    )


def _reaction_topology_changed_expression(
    *,
    reaction_id_column: Any | None = None,
    correlation_entity: Any | None = None,
) -> Any:
    """Compare canonical reactant/product topology multisets in SQL."""

    reactants = _reaction_topology_side_signature(
        LogicalReactionParticipantSide.REACTANT,
        reaction_id_column=reaction_id_column,
        correlation_entity=correlation_entity,
    )
    products = _reaction_topology_side_signature(
        LogicalReactionParticipantSide.PRODUCT,
        reaction_id_column=reaction_id_column,
        correlation_entity=correlation_entity,
    )
    return case(
        (reactants.is_(None) | products.is_(None), literal(None, type_=Boolean)),
        else_=reactants.is_distinct_from(products),
    )


def _mapped_reaction_count_expression(scope: Any) -> Any:
    """Count visible mapped reactions correlated to the outer logical reaction."""

    return (
        select(func.count(col(MappedReaction.id)))
        .where(
            col(MappedReaction.logical_reaction_id) == col(LogicalReaction.id),
            mapped_reaction_id_is_visible(scope, col(MappedReaction.id)),
        )
        .correlate(LogicalReaction)
        .scalar_subquery()
    )


def _logical_reaction_totals_statement(
    scope: Any, predicates: Sequence[Any], *, matching_profiles: Any = None
) -> Any:
    """Aggregate visible mappings of matched paths, optionally limited to selected profiles."""

    if matching_profiles is not None:
        # A mapping can have several temperatures at the selected level. Deduplicate
        # once and derive both counts from the same rows without rejoining mappings.
        matches = matching_profiles.c
        matched_mapped_ids = (
            select(matches.mapped_reaction_id.label("id"), matches.logical_reaction_id)
            .join(LogicalReaction, col(LogicalReaction.id) == matches.logical_reaction_id)
            .where(*predicates)
            .distinct()
            .cte("matched_mapped_ids")
        )
        logical_count = select(func.count(func.distinct(matched_mapped_ids.c.logical_reaction_id)))
    else:
        matched_logical_ids = (
            select(col(LogicalReaction.id)).where(*predicates).cte("matched_logical_ids")
        )
        matched_mapped_ids = (
            select(col(MappedReaction.id))
            .where(
                col(MappedReaction.logical_reaction_id).in_(select(matched_logical_ids.c.id)),
                (
                    scope.owns(col(MappedReaction.project_id))
                    if scope.uses_project_owned_fast_path
                    else mapped_reaction_id_is_visible(scope, col(MappedReaction.id))
                ),
            )
            .cte("matched_mapped_ids")
        )
        logical_count = select(func.count()).select_from(matched_logical_ids)
    transition_state_count = (
        select(func.count())
        .select_from(MappedReactionNodeGeometry)
        .join(
            MappedReactionNode,
            col(MappedReactionNodeGeometry.mapped_reaction_node_id) == col(MappedReactionNode.id),
        )
        .where(
            col(MappedReactionNode.mapped_reaction_id).in_(select(matched_mapped_ids.c.id)),
            col(MappedReactionNode.role) == "transition_state",
        )
    )
    if scope.uses_project_owned_fast_path:
        # The authorized mapped rows and the project-boundary guards from
        # migrations 0035--0037 already prove that each bound Geometry,
        # topology and formula has this immutable project owner. Only catalog
        # membership still needs checking here; re-reading those wide tables
        # for every TS would repeat the same ownership proof 90,000 times.
        transition_state_count = transition_state_count.join(
            ProjectGeometryCatalog,
            col(ProjectGeometryCatalog.geometry_id) == col(MappedReactionNodeGeometry.geometry_id),
        ).where(
            scope.owns(col(ProjectGeometryCatalog.project_id)),
            col(ProjectGeometryCatalog.has_thermodynamic_property),
        )
    else:
        transition_state_count = transition_state_count.where(
            geometry_id_is_visible(scope, col(MappedReactionNodeGeometry.geometry_id)),
            geometry_has_thermodynamic_property_predicate(
                col(MappedReactionNodeGeometry.geometry_id)
            ),
        )
    return select(
        logical_count.scalar_subquery(),
        select(func.count()).select_from(matched_mapped_ids).scalar_subquery(),
        transition_state_count.scalar_subquery(),
    )


def profile_level_expression() -> Any:
    """SQL equivalent of format_composite_level_of_theory, independent of temperature."""

    def protocol(level: Any) -> Any:
        method = func.coalesce(*(func.nullif(level[index].astext, "") for index in (3, 1, 2, 0)))
        basis = func.nullif(level[4].astext, "")
        return func.coalesce(func.nullif(func.concat_ws("/", method, basis), ""), "未标注计算级别")

    profile = MappedReactionThermodynamicProfile
    thermal = protocol(col(profile.thermochemistry_level))
    electronic = protocol(col(profile.electronic_level))
    return func.concat_ws("//", electronic, func.nullif(thermal, electronic))


async def _matching_level_profiles(
    session: Any, scope: QueryVisibilityScope, profile_level: str, profile_conditions: list[Any]
) -> Any:
    """Restrict the profile rows once, before grouping them into paths or ranking energies."""
    include_unknown = not scope.uses_project_owned_fast_path or await needs_profile_source_checks(
        session, scope.owns(col(MappedReaction.project_id))
    )
    profile = MappedReactionThermodynamicProfile
    return (
        select(
            col(MappedReaction.logical_reaction_id),
            col(profile.mapped_reaction_id),
            col(profile.activation_gibbs_free_energy_kcal_mol).label("activation"),
            col(profile.reaction_gibbs_free_energy_kcal_mol).label("reaction"),
        )
        .select_from(profile)
        .join(MappedReaction, col(MappedReaction.id) == col(profile.mapped_reaction_id))
        .where(
            mapped_reaction_id_is_visible(scope, col(MappedReaction.id)),
            thermodynamic_profile_is_visible(
                scope,
                profile,
                mapped_reaction_id=col(MappedReaction.id),
                include_unknown=include_unknown,
            ),
            profile_level_expression() == profile_level,
            *profile_conditions,
        )
        .cte("matching_profiles")
    )


def _profile_mapping_filters(matching_profiles: Any) -> list[Any]:
    if matching_profiles is None:
        return []
    return [col(MappedReaction.id).in_(select(matching_profiles.c.mapped_reaction_id))]


async def _page_profile_bounds(
    session: Any, scope: QueryVisibilityScope, ids: Sequence[UUID], *, logical: bool = False
) -> dict[UUID, tuple[float | None, float | None, float | None, float | None]]:
    """Aggregate the current page by logical reaction or individual mapping."""
    if not ids:
        return {}
    profile = MappedReactionThermodynamicProfile
    key = col(MappedReaction.logical_reaction_id) if logical else col(profile.mapped_reaction_id)
    on_page = key.in_(ids)
    include_unknown = not scope.uses_project_owned_fast_path or await needs_profile_source_checks(
        session,
        scope.owns(col(MappedReaction.project_id)),
        on_page,
    )
    activation = col(profile.activation_gibbs_free_energy_kcal_mol)
    reaction = col(profile.reaction_gibbs_free_energy_kcal_mol)
    rows = (
        await session.execute(
            select(
                key,
                func.min(activation),
                func.max(activation),
                func.min(reaction),
                func.max(reaction),
            )
            .select_from(profile)
            .join(MappedReaction, col(MappedReaction.id) == col(profile.mapped_reaction_id))
            .where(
                on_page,
                mapped_reaction_id_is_visible(scope, col(MappedReaction.id)),
                thermodynamic_profile_is_visible(
                    scope,
                    profile,
                    mapped_reaction_id=col(MappedReaction.id),
                    include_unknown=include_unknown,
                ),
            )
            .group_by(key)
        )
    ).all()
    return {
        key_id: (low, high, reaction_low, reaction_high)
        for key_id, low, high, reaction_low, reaction_high in rows
    }


def mapped_reaction_has_thermodynamic_profile(
    scope: Any,
    mapped_reaction_id: Any,
    *,
    minimum_activation_gibbs_free_energy_kcal_mol: float | None = None,
    maximum_activation_gibbs_free_energy_kcal_mol: float | None = None,
    minimum_reaction_gibbs_free_energy_kcal_mol: float | None = None,
    maximum_reaction_gibbs_free_energy_kcal_mol: float | None = None,
    has_activation_gibbs_free_energy: bool = False,
    has_reaction_gibbs_free_energy: bool = False,
) -> Any:
    """Match one visible profile, keeping all thermodynamic conditions together.

    The denormalized bounds on ``MappedReaction`` remain useful as a cheap
    candidate prefilter, but they cannot prove that one profile satisfies a
    range. This correlated EXISTS is the final predicate and is deliberately
    shared by list, total, and expression-filter paths.
    """

    profile = MappedReactionThermodynamicProfile
    predicates: list[Any] = [
        col(profile.mapped_reaction_id) == mapped_reaction_id,
        thermodynamic_profile_is_visible(
            scope,
            profile,
            mapped_reaction_id=mapped_reaction_id,
        ),
    ]
    if minimum_activation_gibbs_free_energy_kcal_mol is not None:
        predicates.append(
            col(profile.activation_gibbs_free_energy_kcal_mol)
            >= minimum_activation_gibbs_free_energy_kcal_mol
        )
    if maximum_activation_gibbs_free_energy_kcal_mol is not None:
        predicates.append(
            col(profile.activation_gibbs_free_energy_kcal_mol)
            <= maximum_activation_gibbs_free_energy_kcal_mol
        )
    if minimum_reaction_gibbs_free_energy_kcal_mol is not None:
        predicates.append(
            col(profile.reaction_gibbs_free_energy_kcal_mol)
            >= minimum_reaction_gibbs_free_energy_kcal_mol
        )
    if maximum_reaction_gibbs_free_energy_kcal_mol is not None:
        predicates.append(
            col(profile.reaction_gibbs_free_energy_kcal_mol)
            <= maximum_reaction_gibbs_free_energy_kcal_mol
        )
    if has_activation_gibbs_free_energy:
        predicates.append(col(profile.activation_gibbs_free_energy_kcal_mol).is_not(None))
    if has_reaction_gibbs_free_energy:
        predicates.append(col(profile.reaction_gibbs_free_energy_kcal_mol).is_not(None))
    return select(1).select_from(profile).where(*predicates).correlate(MappedReaction).exists()


def _logical_reaction_query_leaf_predicate(
    field: object,
    value: object,
    scope: Any,
    structure_predicates: list[Any],
) -> Any:
    if not isinstance(field, str) or field not in _LOGICAL_REACTION_QUERY_EXPRESSION_FIELDS:
        choices = ", ".join(sorted(_LOGICAL_REACTION_QUERY_EXPRESSION_FIELDS))
        raise ValueError(f"unsupported logical reaction query field; expected one of: {choices}")
    field_name: str = field
    if field_name == "topology_id":
        try:
            topology_id = UUID(str(value))
        except (TypeError, ValueError) as error:
            raise ValueError("topology_id must be a valid UUID") from error
        reaction_ids = select(col(LogicalReactionParticipant.logical_reaction_id)).where(
            or_(
                col(LogicalReactionParticipant.topology_id) == topology_id,
                col(LogicalReactionParticipant.id).in_(
                    select(
                        col(LogicalParticipantConcreteTopology.logical_reaction_participant_id)
                    ).where(
                        col(LogicalParticipantConcreteTopology.concrete_topology_id) == topology_id
                    )
                ),
            )
        )
        return col(LogicalReaction.id).in_(reaction_ids)
    if field_name in {"reaction_key", "label", "reaction_hash"}:
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{field_name} must be a non-empty string")
        text_column = {
            "reaction_key": LogicalReaction.reaction_key,
            "label": LogicalReaction.label,
            "reaction_hash": LogicalReaction.reaction_hash,
        }[field_name]
        return col(text_column) == value
    if field_name == "reaction_class":
        try:
            reaction_class = ReactionClass(str(value))
        except ValueError as error:
            choices = ", ".join(item.value for item in ReactionClass)
            raise ValueError(f"reaction_class must be one of: {choices}") from error
        return col(LogicalReaction.reaction_class) == reaction_class
    if field_name in {
        "smarts",
        "reactant_smarts",
        "product_smarts",
        "reaction_smarts",
        "rxn_smarts",
        "reactant_mol_block",
        "product_mol_block",
    }:
        return _logical_reaction_mapped_structure_predicate(
            field_name,
            value,
            scope,
            structure_predicates,
        )
    if field_name in {
        "minimum_activation_gibbs_free_energy_kcal_mol",
        "maximum_activation_gibbs_free_energy_kcal_mol",
        "minimum_reaction_gibbs_free_energy_kcal_mol",
        "maximum_reaction_gibbs_free_energy_kcal_mol",
    }:
        if isinstance(value, bool) or not isinstance(value, (str, int, float)):
            raise ValueError(f"{field_name} must be a finite number")
        try:
            parsed_value = float(value)
        except (TypeError, ValueError) as error:
            raise ValueError(f"{field_name} must be a finite number") from error
        if not isfinite(parsed_value):
            raise ValueError(f"{field_name} must be a finite number")
        mapped_screening_ids = select(col(MappedReaction.logical_reaction_id)).where(
            mapped_reaction_id_is_visible(scope, col(MappedReaction.id)),
        )
        profile_kwargs: dict[str, Any] = {}
        if field_name.startswith("minimum_activation"):
            profile_kwargs["minimum_activation_gibbs_free_energy_kcal_mol"] = parsed_value
        elif field_name.startswith("maximum_activation"):
            profile_kwargs["maximum_activation_gibbs_free_energy_kcal_mol"] = parsed_value
        elif field_name.startswith("minimum_reaction"):
            profile_kwargs["minimum_reaction_gibbs_free_energy_kcal_mol"] = parsed_value
        else:
            profile_kwargs["maximum_reaction_gibbs_free_energy_kcal_mol"] = parsed_value
        mapped_screening_ids = mapped_screening_ids.where(
            mapped_reaction_has_thermodynamic_profile(
                scope,
                col(MappedReaction.id),
                **profile_kwargs,
            )
        )
        return col(LogicalReaction.id).in_(mapped_screening_ids)
    if field_name in {
        "has_activation_gibbs_free_energy",
        "has_reaction_gibbs_free_energy",
    }:
        if not isinstance(value, bool):
            raise ValueError(f"{field_name} must be a boolean")
        mapped_screening_ids = select(col(MappedReaction.logical_reaction_id)).where(
            mapped_reaction_id_is_visible(scope, col(MappedReaction.id)),
        )
        presence = mapped_reaction_has_thermodynamic_profile(
            scope,
            col(MappedReaction.id),
            has_activation_gibbs_free_energy=(field_name == "has_activation_gibbs_free_energy"),
            has_reaction_gibbs_free_energy=(field_name == "has_reaction_gibbs_free_energy"),
        )
        mapped_screening_ids = mapped_screening_ids.where(presence if value else ~presence)
        return col(LogicalReaction.id).in_(mapped_screening_ids)
    if field_name in {"minimum_mapped_reaction_count", "maximum_mapped_reaction_count"}:
        if isinstance(value, bool) or not isinstance(value, (str, int, float)):
            raise ValueError(f"{field_name} must be a non-negative integer")
        try:
            parsed_float = float(value)
        except (TypeError, ValueError) as error:
            raise ValueError(f"{field_name} must be a non-negative integer") from error
        if not isfinite(parsed_float) or not parsed_float.is_integer() or parsed_float < 0:
            raise ValueError(f"{field_name} must be a non-negative integer")
        comparison_value = int(parsed_float)
        mapped_count = _mapped_reaction_count_expression(scope)
        return (
            mapped_count >= comparison_value
            if field_name == "minimum_mapped_reaction_count"
            else mapped_count <= comparison_value
        )
    if field_name in FALLBACK_FILTERS:
        if not isinstance(value, bool):
            raise ValueError(f"{field_name} must be a boolean")
        return fallback_predicate(field_name) == value
    if field_name == "reactant_product_changed":
        if not isinstance(value, bool):
            raise ValueError("reactant_product_changed must be a boolean")
        return _reaction_topology_changed_expression() == value
    if field_name in {"created_after", "created_before"}:
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{field_name} must be an ISO 8601 datetime")
        try:
            parsed_datetime = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as error:
            raise ValueError(f"{field_name} must be an ISO 8601 datetime") from error
        return (
            col(LogicalReaction.created_at) >= parsed_datetime
            if field_name == "created_after"
            else col(LogicalReaction.created_at) <= parsed_datetime
        )
    raise AssertionError(f"unhandled logical reaction query field: {field_name}")


def _mapped_profile_query_leaf_predicate(
    field: object,
    value: object,
    scope: Any,
    structure_predicates: list[Any],
) -> Any:
    """Keep every expression leaf on the current mapping/profile export row."""

    if isinstance(field, str) and field in {
        "smarts",
        "reactant_smarts",
        "product_smarts",
        "reaction_smarts",
        "rxn_smarts",
        "reactant_mol_block",
        "product_mol_block",
    }:
        return _reaction_structure_predicate(str(field), value, scope, structure_predicates)
    # Reuse the public expression's validation and retain logical identity fields
    # (reaction_key/hash/class and mapping counts) as metadata of this mapping.
    logical_predicate = _logical_reaction_query_leaf_predicate(
        field, value, scope, structure_predicates
    )
    profile = MappedReactionThermodynamicProfile
    if isinstance(field, str) and field.startswith(("minimum_", "maximum_")):
        energy_columns = {
            "activation_gibbs_free_energy_kcal_mol": profile.activation_gibbs_free_energy_kcal_mol,
            "reaction_gibbs_free_energy_kcal_mol": profile.reaction_gibbs_free_energy_kcal_mol,
        }
        energy_column = energy_columns.get(field.split("_", 1)[1])
        if energy_column is not None:
            comparison = (
                col(energy_column) >= float(str(value))
                if field.startswith("minimum_")
                else col(energy_column) <= float(str(value))
            )
            return func.coalesce(comparison, False)
    if field in {"has_activation_gibbs_free_energy", "has_reaction_gibbs_free_energy"}:
        energy_column = (
            profile.activation_gibbs_free_energy_kcal_mol
            if field == "has_activation_gibbs_free_energy"
            else profile.reaction_gibbs_free_energy_kcal_mol
        )
        return col(energy_column).is_not(None) if value else col(energy_column).is_(None)
    if field == "topology_id":
        mapped_ids = (
            select(col(MappedReactionParticipant.mapped_reaction_id))
            .join(LogicalReactionParticipant)
            .where(
                or_(
                    col(MappedReactionParticipant.concrete_topology_id) == UUID(str(value)),
                    col(LogicalReactionParticipant.topology_id) == UUID(str(value)),
                )
            )
        )
        return col(MappedReaction.id).in_(mapped_ids)
    if field == "label":
        return col(MappedReaction.label) == value
    if field in {"created_after", "created_before"}:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return (
            col(MappedReaction.created_at) >= parsed
            if field == "created_after"
            else col(MappedReaction.created_at) <= parsed
        )
    if field in FALLBACK_FILTERS:
        return fallback_predicate(str(field), mapped=True) == value
    return col(MappedReaction.logical_reaction_id).in_(
        select(col(LogicalReaction.id)).where(logical_predicate).correlate(None)
    )


def _logical_reaction_query_expression_predicate(
    node: object,
    scope: Any,
    structure_predicates: list[Any],
    depth: int = 0,
    *,
    mapped_profile: bool = False,
) -> Any:
    if depth > 12:
        raise ValueError("logical reaction query expression is too deeply nested")
    if not isinstance(node, Mapping):
        raise ValueError("logical reaction query expression nodes must be objects")
    operator = node.get("operator")
    if operator is not None:
        children = node.get("conditions")
        if operator not in {"and", "or", "not"} or not isinstance(children, list) or not children:
            raise ValueError("logical nodes require operator and non-empty conditions")
        if operator == "not" and len(children) != 1:
            raise ValueError("not nodes require exactly one condition")
        predicates = [
            _logical_reaction_query_expression_predicate(
                child,
                scope,
                structure_predicates,
                depth + 1,
                mapped_profile=mapped_profile,
            )
            for child in children
        ]
        if operator == "and":
            return and_(*predicates)
        if operator == "or":
            return or_(*predicates)
        return not_(predicates[0])
    if "field" not in node or "value" not in node:
        raise ValueError("leaf nodes require field and value")
    leaf_predicate = (
        _mapped_profile_query_leaf_predicate
        if mapped_profile
        else _logical_reaction_query_leaf_predicate
    )
    predicate = leaf_predicate(
        node.get("field"),
        node.get("value"),
        scope,
        structure_predicates,
    )
    if node.get("negated", False) is True:
        return not_(predicate)
    if node.get("negated", False) not in {False, None}:
        raise ValueError("negated must be a boolean")
    return predicate


def logical_reaction_filter_expression_predicate(
    filter_expression: str,
    scope: Any,
    structure_predicates: list[Any],
    *,
    mapped_profile: bool = False,
) -> Any:
    """Parse one public filter expression with the logical-reaction query rules."""

    if len(filter_expression) > get_settings().runtime.structure_query_max_characters:
        raise ValueError("filter_expression exceeds the configured character budget")
    try:
        expression = json.loads(filter_expression)
    except json.JSONDecodeError as error:
        raise ValueError("filter_expression must contain valid JSON") from error
    return _logical_reaction_query_expression_predicate(
        expression,
        scope,
        structure_predicates,
        mapped_profile=mapped_profile,
    )


async def _enforce_candidate_limit(
    statement: Any,
    *,
    label: str,
    session: Any,
) -> int:
    maximum = get_settings().runtime.structure_candidate_limit
    bounded = sqlmodel_select(func.count()).select_from(statement.limit(maximum + 1).subquery())
    count = int((await session.exec(bounded)).one())
    if count > maximum:
        raise QueryBudgetExceeded(
            f"{label} candidate set exceeds the {maximum}-row limit; add a selective prefilter"
        )
    return count


def _enum_value(value: Any) -> str:
    return str(getattr(value, "value", value))


def _optional_enum_value(value: Any) -> str | None:
    return None if value is None else _enum_value(value)


def _complete_sum(values: Sequence[float | None]) -> float | None:
    if not values or any(value is None for value in values):
        return None
    return round_energy_hartree(sum(value for value in values if value is not None))


def _complete_scalar_sum(values: Sequence[float | None]) -> float | None:
    if not values or any(value is None for value in values):
        return None
    return round(sum(value for value in values if value is not None), 6)


def _aggregate_primary_coordinates(
    coordinates: Sequence[GeometryEnergyComposite],
) -> NodeAdditivePropertiesView | None:
    if not coordinates:
        return None
    electronic_levels = {coordinate.electronic_level for coordinate in coordinates}
    thermochemistry_levels = {coordinate.thermochemistry_level for coordinate in coordinates}
    conditions = {
        (coordinate.view.temperature_kelvin, coordinate.view.pressure_atm)
        for coordinate in coordinates
    }
    levels_compatible = (
        None not in electronic_levels
        and len(electronic_levels) == 1
        and None not in thermochemistry_levels
        and len(thermochemistry_levels) == 1
        and None not in {item for condition in conditions for item in condition}
        and len(conditions) == 1
    )
    first = coordinates[0].view

    def total(attribute: str) -> float | None:
        if not levels_compatible:
            return None
        values = [getattr(coordinate.view, attribute) for coordinate in coordinates]
        return (
            _complete_scalar_sum(values)
            if attribute == "entropy_cal_mol_k"
            else _complete_sum(values)
        )

    return NodeAdditivePropertiesView(
        component_count=len(coordinates),
        policy_version=first.policy_version,
        source_levels_compatible=levels_compatible,
        electronic_energy_hartree=total("electronic_energy_hartree"),
        temperature_kelvin=first.temperature_kelvin if levels_compatible else None,
        pressure_atm=first.pressure_atm if levels_compatible else None,
        zero_point_energy_hartree=total("zero_point_energy_hartree"),
        thermal_internal_energy_hartree=total("thermal_internal_energy_hartree"),
        enthalpy_hartree=total("enthalpy_hartree"),
        gibbs_free_energy_hartree=total("gibbs_free_energy_hartree"),
        entropy_cal_mol_k=total("entropy_cal_mol_k"),
    )


def _canonical_reactant_product_changed(
    participant_rows: Sequence[tuple[LogicalReactionParticipant, MolecularTopology]],
) -> bool | None:
    """Compare participant topology multisets using canonical topology strings."""

    signatures: dict[LogicalReactionParticipantSide, list[tuple[str | None, int]]] = {
        LogicalReactionParticipantSide.REACTANT: [],
        LogicalReactionParticipantSide.PRODUCT: [],
    }
    for participant, topology in participant_rows:
        signatures[participant.side].append(
            (topology.canonical_isomeric_smiles, participant.stoichiometric_coefficient)
        )
    if (
        not signatures[LogicalReactionParticipantSide.REACTANT]
        or not signatures[LogicalReactionParticipantSide.PRODUCT]
    ):
        return None
    if any(smiles is None for side in signatures.values() for smiles, _coefficient in side):
        return None

    def sort_key(item: tuple[str | None, int]) -> tuple[str, int]:
        return item[0] or "", item[1]

    return sorted(signatures[LogicalReactionParticipantSide.REACTANT], key=sort_key) != sorted(
        signatures[LogicalReactionParticipantSide.PRODUCT], key=sort_key
    )


def _reaction_summary(
    reaction: LogicalReaction,
    *,
    mapped_reaction_count: int = 0,
    reactant_product_changed: bool | None = None,
    similarity_score: float | None = None,
    reactant_topology_ids: list[UUID] | None = None,
    product_topology_ids: list[UUID] | None = None,
    transition_state_geometry_id: UUID | None = None,
    minimum_activation_gibbs_free_energy_kcal_mol: float | None = None,
    maximum_activation_gibbs_free_energy_kcal_mol: float | None = None,
    minimum_reaction_gibbs_free_energy_kcal_mol: float | None = None,
    maximum_reaction_gibbs_free_energy_kcal_mol: float | None = None,
) -> LogicalReactionSummary:
    return LogicalReactionSummary(
        id=_required_uuid(reaction.id, "LogicalReaction"),
        project_id=reaction.project_id,
        reaction_key=reaction.reaction_key,
        label=reaction.label,
        reaction_class=_optional_enum_value(reaction.reaction_class),
        cycloaddition_pattern=reaction.cycloaddition_pattern,
        reaction_hash=reaction.reaction_hash,
        mapped_reaction_count=mapped_reaction_count,
        reactant_product_changed=reactant_product_changed,
        similarity_score=similarity_score,
        created_at=reaction.created_at,
        reactant_topology_ids=reactant_topology_ids or [],
        product_topology_ids=product_topology_ids or [],
        transition_state_geometry_id=transition_state_geometry_id,
        minimum_activation_gibbs_free_energy_kcal_mol=(
            minimum_activation_gibbs_free_energy_kcal_mol
        ),
        maximum_activation_gibbs_free_energy_kcal_mol=(
            maximum_activation_gibbs_free_energy_kcal_mol
        ),
        minimum_reaction_gibbs_free_energy_kcal_mol=(minimum_reaction_gibbs_free_energy_kcal_mol),
        maximum_reaction_gibbs_free_energy_kcal_mol=(maximum_reaction_gibbs_free_energy_kcal_mol),
    )


def _mapped_reaction_summary(
    path: MappedReaction,
    *,
    reactant_product_changed: bool | None = None,
    reaction_smarts_match: bool | None = None,
    similarity_score: float | None = None,
    thermodynamic_bounds: tuple[
        float | None,
        float | None,
        float | None,
        float | None,
    ]
    | None = None,
    minimum_reaction_gibbs_free_energy_kcal_mol: float | None = None,
    maximum_reaction_gibbs_free_energy_kcal_mol: float | None = None,
) -> MappedReactionSummary:
    if thermodynamic_bounds is None:
        thermodynamic_bounds = (
            path.minimum_activation_gibbs_free_energy_kcal_mol,
            path.maximum_activation_gibbs_free_energy_kcal_mol,
            path.minimum_reaction_gibbs_free_energy_kcal_mol,
            path.maximum_reaction_gibbs_free_energy_kcal_mol,
        )
    return MappedReactionSummary(
        id=_required_uuid(path.id, "MappedReaction"),
        logical_reaction_id=path.logical_reaction_id,
        mapped_reaction_key=path.mapped_reaction_key,
        label=path.label,
        mapped_reaction_kind=_enum_value(path.mapped_reaction_kind),
        mapped_reaction_smiles=path.mapped_reaction_smiles,
        mapping_hash=path.mapping_hash,
        reaction_structural_bfp_schema_version=(path.reaction_structural_bfp_schema_version),
        reactant_product_changed=reactant_product_changed,
        created_at=path.created_at,
        reaction_smarts_match=reaction_smarts_match,
        similarity_score=similarity_score,
        minimum_activation_gibbs_free_energy_kcal_mol=(thermodynamic_bounds[0]),
        maximum_activation_gibbs_free_energy_kcal_mol=(thermodynamic_bounds[1]),
        minimum_reaction_gibbs_free_energy_kcal_mol=(thermodynamic_bounds[2]),
        maximum_reaction_gibbs_free_energy_kcal_mol=(thermodynamic_bounds[3]),
    )


def _frame_summary(
    frame: CalculationFrame,
    segment: CalculationSegment,
    revision: ParseRevision,
    artifact: ArtifactFile,
    geometry: Geometry,
    topology: MolecularTopology,
    protocol: CalculationProtocol | None = None,
) -> CalculationFrameSummary:
    return CalculationFrameSummary(
        id=_required_uuid(frame.id, "CalculationFrame"),
        artifact_file_id=revision.artifact_file_id,
        original_filename=artifact.original_filename,
        parse_revision_id=frame.parse_revision_id,
        segment_id=frame.segment_id,
        segment_index=segment.segment_index,
        frame_index=frame.frame_index,
        file_frame_index=frame.file_frame_index,
        frame_role=_enum_value(frame.frame_role),
        geometry_id=frame.geometry_id,
        topology_id=geometry.topology_id,
        topology_derivation_id=frame.topology_derivation_id,
        protocol_id=segment.protocol_id,
        protocol_level=protocol_level_view(protocol),
        canonical_isomeric_smiles=topology.canonical_isomeric_smiles,
        charge=frame.charge,
        multiplicity=frame.multiplicity,
        coordinate_decimal_places=frame.coordinate_decimal_places,
        scf_status=_enum_value(frame.scf_status),
        optimization_status=_enum_value(frame.optimization_status),
        selected_energy_hartree=frame.selected_energy_hartree,
        selected_energy_kind=(
            _enum_value(frame.selected_energy_kind)
            if frame.selected_energy_kind is not None
            else None
        ),
        frequency_count=frame.frequency_count,
        negative_frequency_count=(
            frame.negative_frequency_count if frame.frequency_count else None
        ),
        running_time_seconds=frame.running_time_seconds,
        wall_time_seconds=frame.wall_time_seconds,
        cpu_time_seconds=frame.cpu_time_seconds,
        cpu_time_source=frame.cpu_time_source,
        cpu_time_num_processes=frame.cpu_time_num_processes,
    )


def _array_assignment_owner(
    assignment: ScientificArrayAssignment | None,
) -> tuple[str | None, UUID | None]:
    if assignment is None:
        return None, None
    for owner_kind, field_name in (
        ("molecular_orbital_result", "molecular_orbital_result_id"),
        ("atomic_population_series", "atomic_population_series_id"),
        ("polarizability_result", "polarizability_result_id"),
        ("nmr_result", "nmr_result_id"),
        ("nmr_shielding_tensor", "nmr_shielding_tensor_id"),
        ("bond_order_result", "bond_order_result_id"),
        ("single_point_property_result", "single_point_property_result_id"),
        ("electronic_state", "electronic_state_id"),
    ):
        owner_id = getattr(assignment, field_name)
        if owner_id is not None:
            return owner_kind, owner_id
    raise RuntimeError("ScientificArrayAssignment has no result owner")


def _array_population_name(array: ScientificArray) -> str | None:
    metadata = array.array_metadata or {}
    name = metadata.get("population_name")
    if isinstance(name, str) and name:
        return name
    source_field = metadata.get("source_field")
    prefix = "charge_spin_populations.populations."
    suffix = ".values"
    if (
        isinstance(source_field, str)
        and source_field.startswith(prefix)
        and source_field.endswith(suffix)
    ):
        candidate = source_field[len(prefix) : -len(suffix)]
        return candidate or None
    return None


def _frame_select(*, lightweight: bool = False) -> Any:
    """Build frame joins, optionally limiting columns for list summaries.

    A full ``MolecularTopology`` includes a PostgreSQL RDKit ``mol`` value.
    Deserializing that value for every row is unnecessary for a list page,
    which only displays the topology id and serialized SMILES.
    """

    statement = (
        select(
            CalculationFrame,
            CalculationSegment,
            ParseRevision,
            ArtifactFile,
            Geometry,
            MolecularTopology,
            CalculationProtocol,
        )
        .join(
            CalculationSegment,
            col(CalculationFrame.segment_id) == col(CalculationSegment.id),
        )
        .join(
            ParseRevision,
            col(CalculationFrame.parse_revision_id) == col(ParseRevision.id),
        )
        .join(
            ArtifactFile,
            col(ParseRevision.artifact_file_id) == col(ArtifactFile.id),
        )
        .join(Geometry, col(CalculationFrame.geometry_id) == col(Geometry.id))
        .join(
            MolecularTopology,
            col(Geometry.topology_id) == col(MolecularTopology.id),
        )
        .outerjoin(
            CalculationProtocol,
            col(CalculationSegment.protocol_id) == col(CalculationProtocol.id),
        )
    )
    if lightweight:
        frame_orm = cast(Any, CalculationFrame)
        segment_orm = cast(Any, CalculationSegment)
        revision_orm = cast(Any, ParseRevision)
        artifact_orm = cast(Any, ArtifactFile)
        geometry_orm = cast(Any, Geometry)
        topology_orm = cast(Any, MolecularTopology)
        protocol_orm = cast(Any, CalculationProtocol)
        statement = statement.options(
            load_only(
                frame_orm.id,
                frame_orm.parse_revision_id,
                frame_orm.segment_id,
                frame_orm.frame_index,
                frame_orm.file_frame_index,
                frame_orm.frame_role,
                frame_orm.geometry_id,
                frame_orm.topology_derivation_id,
                frame_orm.charge,
                frame_orm.multiplicity,
                frame_orm.coordinate_decimal_places,
                frame_orm.scf_status,
                frame_orm.optimization_status,
                frame_orm.selected_energy_hartree,
                frame_orm.selected_energy_kind,
                frame_orm.frequency_count,
                frame_orm.negative_frequency_count,
                frame_orm.running_time_seconds,
                frame_orm.wall_time_seconds,
                frame_orm.cpu_time_seconds,
                frame_orm.cpu_time_source,
                frame_orm.cpu_time_num_processes,
            ),
            load_only(
                segment_orm.id,
                segment_orm.segment_index,
                segment_orm.protocol_id,
            ),
            load_only(revision_orm.id, revision_orm.artifact_file_id),
            load_only(artifact_orm.id, artifact_orm.original_filename),
            load_only(geometry_orm.id, geometry_orm.topology_id),
            load_only(topology_orm.id, topology_orm.canonical_isomeric_smiles),
            load_only(
                protocol_orm.id,
                protocol_orm.method_family,
                protocol_orm.method,
                protocol_orm.reference_method,
                protocol_orm.functional,
                protocol_orm.basis_set,
                protocol_orm.auxiliary_basis_set,
                protocol_orm.dispersion_model,
                protocol_orm.solvation_model,
                protocol_orm.solvent,
            ),
        )
    return statement


def _geometry_calculations(scope: QueryVisibilityScope, geometry_ids: Sequence[UUID]) -> Any:
    """Load frame summaries and the extra inputs needed for energy selection."""

    # Bound both sides of the semi-join. Otherwise PostgreSQL can materialize
    # every visible frame in the project to check just a few geometries.
    on_path = col(CalculationFrame.geometry_id).in_(geometry_ids)
    visible_on_path = visible_frame_ids(scope).where(on_path)
    frame = cast(Any, CalculationFrame)
    protocol = cast(Any, CalculationProtocol)
    return (
        _frame_select(lightweight=True)
        .add_columns(ThermochemistryResult)
        .outerjoin(
            ThermochemistryResult,
            col(ThermochemistryResult.frame_id) == col(CalculationFrame.id),
        )
        .options(
            load_only(frame.created_at, frame.electronic_state_kind, frame.electronic_state_index),
            load_only(
                protocol.qm_software,
                protocol.spec_schema_version,
                protocol.task_requests,
                protocol.normalized_spec,
            ),
        )
        .where(on_path, col(CalculationFrame.id).in_(visible_on_path))
        .order_by(col(CalculationFrame.geometry_id), col(CalculationFrame.file_frame_index))
    )


def _visible_revision_counts(scope: QueryVisibilityScope) -> Any:
    """Count the same source frames as visible_calculation_frame_ingestion_predicate.

    The geometry catalogue counts occurrences regardless of ingestion status.
    Revision counts keep a partial ingestion's complete subset separately, so
    changing an ingestion or retiring a file takes effect on the next read.
    """
    count = case(
        (
            col(ArtifactIngestion.status) == ArtifactIngestionStatus.SUCCEEDED,
            col(ParseRevisionFrameCount.frame_count),
        ),
        else_=col(ParseRevisionFrameCount.complete_frame_count),
    )
    return (
        select(col(ArtifactFile.original_filename), count.label("frame_count"))
        .select_from(ParseRevisionFrameCount)
        .join(
            ParseRevision, col(ParseRevision.id) == col(ParseRevisionFrameCount.parse_revision_id)
        )
        .join(ArtifactFile, col(ArtifactFile.id) == col(ParseRevision.artifact_file_id))
        .join(ArtifactIngestion, col(ArtifactIngestion.artifact_file_id) == col(ArtifactFile.id))
        .where(
            scope.derived_artifact_predicate(),
            col(ParseRevision.status) == ParseStatus.SUCCEEDED,
            col(ArtifactIngestion.status).in_(
                (ArtifactIngestionStatus.SUCCEEDED, ArtifactIngestionStatus.PARTIAL)
            ),
        )
    )


def visible_frame_count_statement(scope: QueryVisibilityScope) -> Any:
    counts = _visible_revision_counts(scope).subquery()
    return select(func.coalesce(func.sum(counts.c.frame_count), 0))


# Sorting every visible filename costs more than a short indexed scan.
_FRAME_SEEK_OFFSET = 10_000


def _frame_page_bounds(scope: QueryVisibilityScope, offset: int, limit: int) -> Any:
    """Locate a page in the filename order without traversing preceding frames."""
    counts = _visible_revision_counts(scope).subquery()
    name = counts.c.original_filename
    # Frames from revisions with the same filename interleave by frame index.
    # Keep the entire group for the final sort, even across page boundaries.
    size = func.sum(counts.c.frame_count)
    stop = func.sum(size).over(order_by=name, rows=(None, 0))
    groups = (
        select(name, (stop - size).label("start"), stop.label("stop"))
        .group_by(name)
        .having(size > 0)
        .subquery()
    )
    overlaps = (groups.c.stop > offset) & (groups.c.start < offset + limit)
    return select(
        func.coalesce(func.max(groups.c.stop), 0),
        func.min(groups.c.start).filter(overlaps),
        func.max(groups.c.stop).filter(overlaps),
        func.min(groups.c.original_filename).filter(overlaps),
        func.max(groups.c.original_filename).filter(overlaps),
    )


def _frame_candidates(scope: QueryVisibilityScope, predicates: Sequence[Any]) -> Any:
    """Apply source visibility and all filters to a narrow set of frame IDs."""
    candidates = (
        select(col(CalculationFrame.id))
        .select_from(CalculationFrame)
        .join(ParseRevision, col(CalculationFrame.parse_revision_id) == col(ParseRevision.id))
        .join(ArtifactFile, col(ParseRevision.artifact_file_id) == col(ArtifactFile.id))
        .where(scope.derived_artifact_predicate(), *predicates)
    )
    if scope.uses_project_owned_fast_path:
        # The project isolation triggers require a frame's geometry and
        # derivation to belong to its source project. Visibility still depends
        # on the individual frame when an ingestion only partially succeeded.
        candidates = candidates.join(
            ArtifactIngestion, col(ArtifactIngestion.artifact_file_id) == col(ArtifactFile.id)
        ).where(
            col(ParseRevision.status) == ParseStatus.SUCCEEDED,
            visible_calculation_frame_ingestion_predicate(),
            col(CalculationFrame.geometry_id).is_not(None),
        )
    else:
        candidates = candidates.where(frame_id_is_visible(scope, col(CalculationFrame.id)))

    return candidates


def _frame_page_statement(
    scope: QueryVisibilityScope,
    candidates: Any,
    *,
    single_file: bool,
    total: int,
    limit: int,
    offset: int,
) -> Any:
    """Select a page of frame IDs before joining molecular and protocol data."""
    # Identical filenames in different files/revisions must not shuffle rows
    # between pages. (parse_revision_id, file_frame_index) is unique.
    order: tuple[Any, ...]
    if single_file:
        order = (col(ParseRevision.revision_number), col(CalculationFrame.file_frame_index))
    else:
        order = (
            col(ArtifactFile.original_filename),
            col(CalculationFrame.file_frame_index),
            col(CalculationFrame.parse_revision_id),
        )
    # For deep pages skip from the nearer end. Restore ascending order on
    # the small outer result, including a possibly short final page.
    size = min(limit, total - offset)
    from_end = total - offset - size
    if from_end < offset:
        keys = candidates.order_by(*(column.desc() for column in order)).offset(from_end)
    else:
        keys = candidates.order_by(*order).offset(offset)
    page = keys.limit(size).subquery("frame_page")
    statement = _frame_select(lightweight=True).join(page, page.c.id == col(CalculationFrame.id))
    if scope.uses_project_owned_fast_path:
        # Check both owners on the selected rows. Looking up each derivation by
        # PK avoids a project-wide derivation scan when its statistics are stale.
        derivation_owner = (
            select(col(MolecularTopologyDerivation.project_id))
            .where(
                col(MolecularTopologyDerivation.id) == col(CalculationFrame.topology_derivation_id)
            )
            .scalar_subquery()
        )
        statement = statement.where(
            col(Geometry.project_id) == scope.requested_project_id,
            derivation_owner == scope.requested_project_id,
        )
    return statement.order_by(*order)


def _artifact_summary(
    artifact: ArtifactFile,
    *,
    running_time_seconds: float | None = None,
    include_derived_metadata: bool = True,
) -> ArtifactSummary:
    ingestion = artifact.ingestion if include_derived_metadata else None
    return ArtifactSummary(
        id=_required_uuid(artifact.id, "ArtifactFile"),
        project_id=artifact.project_id,
        created_by_user_id=artifact.created_by_user_id,
        created_at=artifact.created_at,
        visibility=_enum_value(artifact.visibility),
        original_filename=artifact.original_filename,
        source_relative_path=artifact.source_relative_path,
        notes=artifact.notes,
        content_sha256=artifact.content_sha256,
        size_bytes=artifact.size_bytes,
        media_type=artifact.media_type,
        artifact_kind=_enum_value(artifact.artifact_kind),
        storage_status=_enum_value(artifact.storage_status),
        storage_verified_at=artifact.storage_verified_at,
        latest_parse_at=ingestion.completed_at if ingestion is not None else None,
        preview_available=artifact_preview_available(artifact.media_type),
        ingestion_status=_enum_value(ingestion.status) if ingestion is not None else None,
        source_frame_count=(ingestion.source_frame_count if ingestion is not None else None),
        transition_state_frame_count=(
            ingestion.transition_state_frame_count if ingestion is not None else None
        ),
        running_time_seconds=(running_time_seconds if include_derived_metadata else None),
        ingestion_error_code=ingestion.error_code if ingestion is not None else None,
        ingestion_error_message=ingestion.error_message if ingestion is not None else None,
    )


def _encode_artifact_cursor(artifact: ArtifactFile) -> str:
    if artifact.id is None or artifact.created_at is None:
        raise RuntimeError("persisted artifact is missing cursor fields")
    value = f"{artifact.created_at.isoformat()}|{artifact.id}"
    return base64.urlsafe_b64encode(value.encode("utf-8")).decode("ascii").rstrip("=")


def _decode_artifact_cursor(cursor: str) -> tuple[datetime, UUID]:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        decoded = base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")
        created_at_raw, artifact_id_raw = decoded.split("|", 1)
        created_at = datetime.fromisoformat(created_at_raw)
        artifact_id = UUID(artifact_id_raw)
    except (ValueError, UnicodeError) as error:
        raise ValueError("invalid artifact cursor") from error
    if created_at.tzinfo is None:
        raise ValueError("invalid artifact cursor")
    return created_at, artifact_id


def _ordered_sort_expression(expression: Any, direction: str) -> Any:
    """Return a null-last sort expression after validating the direction."""

    if direction == "asc":
        return expression.asc().nulls_last()
    if direction == "desc":
        return expression.desc().nulls_last()
    raise ValueError("sort_direction must be asc or desc")


# For small filtered lists, probing the per-file revision index is cheaper
# than sorting the full revision table to find each file's latest runtime.
_ARTIFACT_RUNTIME_PROBE_LIMIT = 10_000


class ArtifactQueryService(UseCaseService):  # type: ignore[misc]
    """Browse immutable calculation and manifest artifacts."""

    @query  # type: ignore[untyped-decorator]
    async def list_artifacts(
        cls,
        project_id: UUID,
        artifact_id: UUID | None = None,
        artifact_kind: ArtifactKind | None = None,
        content_sha256: str | None = None,
        storage_status: StorageStatus | None = None,
        ingestion_status: ArtifactIngestionStatus | None = None,
        original_filename_contains: str | None = None,
        limit: PageLimit = 50,
        offset: PageOffset = 0,
        cursor: str | None = None,
        sort_by: str = "created_at",
        sort_direction: str = "desc",
    ) -> ArtifactPage:
        """List artifact catalogue entries without exposing RustFS credentials."""

        scope = await query_visibility_scope(ProjectPermission.ARTIFACT_READ, project_id=project_id)
        return await ArtifactQueryService.list_for_scope(
            scope,
            artifact_id=artifact_id,
            artifact_kind=artifact_kind,
            content_sha256=content_sha256,
            storage_status=storage_status,
            ingestion_status=ingestion_status,
            original_filename_contains=original_filename_contains,
            limit=limit,
            offset=offset,
            cursor=cursor,
            sort_by=sort_by,
            sort_direction=sort_direction,
        )

    @staticmethod
    async def list_for_scope(
        scope: QueryVisibilityScope,
        *,
        artifact_id: UUID | None = None,
        artifact_kind: ArtifactKind | None = None,
        content_sha256: str | None = None,
        storage_status: StorageStatus | None = None,
        ingestion_status: ArtifactIngestionStatus | None = None,
        original_filename_contains: str | None = None,
        limit: PageLimit = 50,
        offset: PageOffset = 0,
        cursor: str | None = None,
        sort_by: str = "created_at",
        sort_direction: str = "desc",
    ) -> ArtifactPage:
        include_derived_metadata = scope.unrestricted or scope.requested_project_permitted
        latest_running_time = (
            (
                select(col(ParseRevision.running_time_seconds))
                .where(col(ParseRevision.artifact_file_id) == col(ArtifactFile.id))
                .order_by(
                    col(ParseRevision.revision_number).desc(),
                    col(ParseRevision.id).desc(),
                )
                .limit(1)
                .correlate(ArtifactFile)
                .scalar_subquery()
            )
            if include_derived_metadata
            else literal(None)
        ).label("running_time_seconds")
        artifact_sort_fields = {
            "latest_parse_at": (
                col(ArtifactIngestion.completed_at) if include_derived_metadata else literal(None)
            ),
            "created_at": col(ArtifactFile.created_at),
            "original_filename": col(ArtifactFile.original_filename),
            "size_bytes": col(ArtifactFile.size_bytes),
            "artifact_kind": col(ArtifactFile.artifact_kind),
            "storage_status": col(ArtifactFile.storage_status),
            "running_time_seconds": latest_running_time,
        }
        sort_expression: Any = artifact_sort_fields.get(sort_by)
        if sort_expression is None:
            raise ValueError(
                "sort_by must be created_at, original_filename, size_bytes, artifact_kind, "
                "storage_status, running_time_seconds, or latest_parse_at"
            )
        if cursor is not None and (sort_by != "created_at" or sort_direction != "desc"):
            raise ValueError("cursor pagination only supports created_at descending order")

        file_id = col(ArtifactFile.id)
        filters = [scope.artifact_predicate()]
        if scope.unrestricted:
            filters.append(col(ArtifactFile.storage_status) != StorageStatus.RETIRED)
        for field, value in (
            (ArtifactFile.artifact_kind, artifact_kind),
            (ArtifactFile.id, artifact_id),
            (ArtifactFile.content_sha256, content_sha256),
            (ArtifactFile.storage_status, storage_status),
        ):
            if value is not None:
                filters.append(col(field) == value)
        if scope.requested_project_id is not None and (scope.unrestricted or scope.workspace):
            filters.append(col(ArtifactFile.project_id) == scope.requested_project_id)
        if original_filename_contains is not None:
            filters.append(
                col(ArtifactFile.original_filename).ilike(f"%{original_filename_contains}%")
            )

        deduplicate = deduplicate_artifacts(scope)
        count_statement = sqlmodel_select(artifact_count_expression(scope)).select_from(
            ArtifactFile
        )
        candidates = select(file_id).select_from(ArtifactFile)
        ingestion_join = col(ArtifactIngestion.artifact_file_id) == file_id
        if ingestion_status is not None:
            if include_derived_metadata:
                # One ingestion per file. Use the same join for filtering and sorting.
                count_statement = count_statement.join(ArtifactIngestion, ingestion_join)
                candidates = candidates.join(ArtifactIngestion, ingestion_join)
                filters.append(col(ArtifactIngestion.status) == ingestion_status)
            else:
                filters.append(false())
        elif sort_by == "latest_parse_at" and include_derived_metadata:
            candidates = candidates.outerjoin(ArtifactIngestion, ingestion_join)

        cursor_mode = cursor is not None
        decoded_cursor = _decode_artifact_cursor(cursor) if cursor else None
        async with session_factory() as session:
            if cursor_mode:
                total = -1
            elif len(filters) == 1 and can_share_artifact_count(scope):
                await session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
                total = await workspace_artifact_count(session, scope)
            else:
                total = int((await session.exec(count_statement.where(*filters))).one())
            if not cursor_mode and offset >= total:
                return ArtifactPage(
                    items=[], page=PageInfo(total=total, limit=limit, offset=offset)
                )

            if (
                sort_by == "running_time_seconds"
                and deduplicate
                and include_derived_metadata
                and total > _ARTIFACT_RUNTIME_PROBE_LIMIT
            ):
                # A cross-project runtime sort otherwise probes parse_revision once
                # per file. Select the latest revision, including a NULL runtime.
                owner = col(ParseRevision.artifact_file_id)
                revisions = (
                    select(owner, col(ParseRevision.running_time_seconds))
                    .distinct(owner)
                    .order_by(
                        owner,
                        col(ParseRevision.revision_number).desc(),
                        col(ParseRevision.id).desc(),
                    )
                    .subquery()
                )
                candidates = candidates.outerjoin(
                    revisions, revisions.c.artifact_file_id == file_id
                )
                sort_expression = revisions.c.running_time_seconds

            candidates = candidates.where(*filters).add_columns(sort_expression.label("rank"))
            if deduplicate:
                digest = col(ArtifactFile.content_sha256).collate("C")
                candidates = candidates.add_columns(digest.label("digest"))
                # At most one copy of each digest per project. The first K * P
                # ordered rows must therefore contain the first K distinct files.
                # Apply the cursor after choosing the representative of each digest.
                candidate_limit = (offset + limit + 1) * len(scope.project_ids)
                if not decoded_cursor and (cursor_mode or candidate_limit < total):
                    candidates = candidates.order_by(
                        _ordered_sort_expression(sort_expression, sort_direction), file_id
                    ).limit(candidate_limit)
                ranked = candidates.subquery()
                candidates = (
                    select(ranked.c.id, ranked.c.rank)
                    .distinct(ranked.c.digest)
                    .order_by(
                        ranked.c.digest,
                        _ordered_sort_expression(ranked.c.rank, sort_direction),
                        ranked.c.id,
                    )
                )
            matches = candidates.subquery()
            page_ids = select(matches.c.id, matches.c.rank)
            if decoded_cursor is not None:
                cursor_created_at, cursor_id = decoded_cursor
                page_ids = page_ids.where(
                    or_(
                        matches.c.rank < cursor_created_at,
                        and_(matches.c.rank == cursor_created_at, matches.c.id > cursor_id),
                    )
                )
            if not cursor_mode:
                page_ids = page_ids.offset(offset)
            page = (
                page_ids.order_by(
                    _ordered_sort_expression(matches.c.rank, sort_direction), matches.c.id
                )
                .limit(limit + 1)
                .subquery()
            )
            # Keep the sort narrow. Only this page needs file details, ingestion
            # diagnostics and (unless already ranked by runtime) a revision lookup.
            runtime = page.c.rank if sort_by == "running_time_seconds" else latest_running_time
            statement = (
                sqlmodel_select(ArtifactFile, runtime)
                .join(page, page.c.id == file_id)
                .order_by(_ordered_sort_expression(page.c.rank, sort_direction), file_id)
            )
            if include_derived_metadata:
                ingestion = cast(Any, ArtifactIngestion)
                statement = statement.options(
                    joinedload(cast(Any, ArtifactFile.ingestion)).load_only(
                        ingestion.completed_at,
                        ingestion.status,
                        ingestion.source_frame_count,
                        ingestion.transition_state_frame_count,
                        ingestion.error_code,
                        ingestion.error_message,
                    )
                )
            rows = (await session.exec(statement)).all()
        has_more = len(rows) > limit
        artifact_rows = rows[:limit]
        next_cursor = (
            _encode_artifact_cursor(artifact_rows[-1][0]) if has_more and artifact_rows else None
        )
        return ArtifactPage(
            items=[
                _artifact_summary(
                    artifact,
                    running_time_seconds=running_time_seconds,
                    include_derived_metadata=include_derived_metadata,
                )
                for artifact, running_time_seconds in artifact_rows
            ],
            page=PageInfo(total=total, limit=limit, offset=offset, next_cursor=next_cursor),
        )

    @query  # type: ignore[untyped-decorator]
    async def get_artifact(
        cls,
        project_id: UUID,
        artifact_id: UUID,
    ) -> ArtifactSummary | None:
        scope = await query_visibility_scope(
            ProjectPermission.ARTIFACT_READ,
            project_id=project_id,
        )
        include_derived_metadata = scope.unrestricted or scope.requested_project_permitted
        latest_running_time = (
            (
                select(col(ParseRevision.running_time_seconds))
                .where(col(ParseRevision.artifact_file_id) == col(ArtifactFile.id))
                .order_by(
                    col(ParseRevision.revision_number).desc(),
                    col(ParseRevision.id).desc(),
                )
                .limit(1)
                .correlate(ArtifactFile)
                .scalar_subquery()
            )
            if include_derived_metadata
            else literal(None)
        ).label("running_time_seconds")
        async with session_factory() as session:
            artifact_statement = sqlmodel_select(ArtifactFile, latest_running_time)
            if include_derived_metadata:
                artifact_statement = artifact_statement.options(
                    joinedload(cast(Any, ArtifactFile.ingestion))
                )
            row = (
                await session.exec(
                    artifact_statement.where(
                        col(ArtifactFile.id) == artifact_id,
                        scope.artifact_predicate(),
                    )
                )
            ).first()
        if row is None:
            return None
        artifact, running_time_seconds = row
        return _artifact_summary(
            artifact,
            running_time_seconds=running_time_seconds,
            include_derived_metadata=include_derived_metadata,
        )


def molecular_formula_range_predicates(
    query: MolecularFormulaRangeQuery,
) -> list[Any]:
    """Encode vector ranges as AND-combined PostgreSQL array comparisons."""

    vector = cast(Any, col(MolecularFormula.element_count_vector))
    predicates: list[Any] = []
    exact_tokens: list[str] = []
    for array_index, (minimum, maximum) in enumerate(
        zip(query.minimum_counts, query.maximum_counts, strict=True),
        start=1,
    ):
        element_count = vector[array_index]
        if minimum is not None:
            predicates.append(element_count >= minimum)
        if maximum is not None:
            predicates.append(element_count <= maximum)
        if minimum is not None and minimum == maximum:
            exact_tokens.append(f"{array_index}:{minimum}")
    if exact_tokens:
        tokens = cast(Any, col(MolecularFormula.element_count_tokens))
        predicates.append(tokens.contains(sql_cast(array(exact_tokens), ARRAY(Text))))
    return predicates


class MolecularFormulaQueryService(UseCaseService):  # type: ignore[misc]
    """Search formula identities by inclusive per-element count ranges."""

    @query  # type: ignore[untyped-decorator]
    async def search_formulas(
        cls,
        minimum_counts: list[int | None],
        maximum_counts: list[int | None],
        project_id: UUID,
        limit: PageLimit = 50,
        offset: PageOffset = 0,
    ) -> MolecularFormulaPage:
        ranges = MolecularFormulaRangeQuery(
            minimum_counts=minimum_counts,
            maximum_counts=maximum_counts,
        )
        scope = await query_visibility_scope(project_id=project_id)
        predicates = molecular_formula_range_predicates(ranges)
        if not scope.unrestricted:
            predicates.append(formula_id_is_visible(scope, col(MolecularFormula.id)))
        count_statement = (
            sqlmodel_select(func.count()).select_from(MolecularFormula).where(*predicates)
        )
        statement = (
            sqlmodel_select(MolecularFormula)
            .where(*predicates)
            .order_by(col(MolecularFormula.hill_formula), col(MolecularFormula.id))
            .offset(offset)
            .limit(limit)
        )
        async with session_factory() as session:
            total = int((await session.exec(count_statement)).one())
            formulas = (await session.exec(statement)).all()
        return MolecularFormulaPage(
            items=[
                MolecularFormulaSummary(
                    id=_required_uuid(formula.id, "MolecularFormula"),
                    hill_formula=formula.hill_formula,
                    atom_count=formula.atom_count,
                    composition_hash=formula.composition_hash,
                    element_count_vector=list(formula.element_count_vector),
                )
                for formula in formulas
            ],
            page=PageInfo(total=total, limit=limit, offset=offset),
        )


def _topology_descriptors() -> tuple[Any, ...]:
    sanitizable = col(MolecularTopology.sanitization_status) == TopologySanitizationStatus.SANITIZED
    molecular_weight = case(
        (sanitizable, cast(Any, mol_amw(MolecularTopology.mol))),
        else_=None,
    )
    logp = case((sanitizable, cast(Any, mol_logp(MolecularTopology.mol))), else_=None)
    tpsa = case((sanitizable, cast(Any, mol_tpsa(MolecularTopology.mol))), else_=None)
    hba_count = case((sanitizable, cast(Any, mol_hba(MolecularTopology.mol))), else_=None)
    hbd_count = case((sanitizable, cast(Any, mol_hbd(MolecularTopology.mol))), else_=None)
    ring_count = case(
        (sanitizable, cast(Any, mol_numrings(MolecularTopology.mol))),
        else_=None,
    )
    scaffold = case(
        (
            sanitizable,
            sql_cast(
                mol_to_smiles(cast(Any, mol_murckoscaffold(MolecularTopology.mol))),
                Text,
            ),
        ),
        else_=None,
    )
    return molecular_weight, logp, tpsa, hba_count, hbd_count, ring_count, scaffold


def _topology_projection(
    descriptors: tuple[Any, ...], match_count: Any, similarity_score: Any
) -> Any:
    molecular_weight, logp, tpsa, hba_count, hbd_count, ring_count, scaffold = descriptors
    return (
        cast(Any, sqlmodel_select)(
            MolecularTopology,
            MolecularFormula,
            match_count.label("substructure_match_count"),
            similarity_score.label("similarity_score"),
            molecular_weight.label("molecular_weight"),
            logp.label("logp"),
            tpsa.label("tpsa"),
            hba_count.label("hba_count"),
            hbd_count.label("hbd_count"),
            ring_count.label("ring_count"),
            scaffold.label("scaffold_smiles"),
            col(MolecularTopology.morgan_bfp).is_not(None).label("morgan_bfp_available"),
        )
        .options(
            defer(cast(Any, MolecularTopology.mol)),
            defer(cast(Any, MolecularTopology.morgan_bfp)),
        )
        .join(
            MolecularFormula,
            col(MolecularTopology.formula_id) == col(MolecularFormula.id),
        )
    )


def _topology_result(row: Any) -> MolecularTopologySearchResult:
    (
        topology,
        formula,
        match_count_value,
        similarity_score_value,
        molecular_weight_value,
        logp_value,
        tpsa_value,
        hba_count_value,
        hbd_count_value,
        ring_count_value,
        scaffold_value,
        morgan_bfp_available,
    ) = row
    return MolecularTopologySearchResult(
        project_id=topology.project_id,
        id=_required_uuid(topology.id, "MolecularTopology"),
        formula_id=topology.formula_id,
        hill_formula=formula.hill_formula,
        formula_composition_hash=formula.composition_hash,
        canonical_isomeric_smiles=topology.canonical_isomeric_smiles,
        graph_hash=topology.graph_hash,
        atom_count=topology.atom_count,
        heavy_atom_count=topology.heavy_atom_count,
        formal_charge=topology.formal_charge,
        radical_electron_count=topology.radical_electron_count,
        fragment_count=topology.fragment_count,
        stereo_status=_enum_value(topology.stereo_status),
        is_stereo_abstraction_upstream=topology.is_stereo_abstraction_upstream,
        sanitization_status=_enum_value(topology.sanitization_status),
        sanitization_error=topology.sanitization_error,
        substructure_match_count=(
            int(match_count_value) if match_count_value is not None else None
        ),
        morgan_bfp_schema_version=topology.morgan_bfp_schema_version,
        morgan_bfp_available=bool(morgan_bfp_available),
        similarity_score=(
            float(similarity_score_value) if similarity_score_value is not None else None
        ),
        molecular_weight=(
            float(molecular_weight_value) if molecular_weight_value is not None else None
        ),
        logp=float(logp_value) if logp_value is not None else None,
        tpsa=float(tpsa_value) if tpsa_value is not None else None,
        hba_count=int(hba_count_value) if hba_count_value is not None else None,
        hbd_count=int(hbd_count_value) if hbd_count_value is not None else None,
        ring_count=int(ring_count_value) if ring_count_value is not None else None,
        scaffold_smiles=str(scaffold_value) if scaffold_value else None,
    )


def _topology_conformer_count(scope: QueryVisibilityScope) -> Any:
    """Count a geometry once, with a nonempty spectrum consistent with its node role."""
    catalog = ProjectGeometryCatalog
    gid = col(catalog.geometry_id) if scope.uses_project_geometry_catalog else col(Geometry.id)
    is_ts = (
        select(col(MappedReactionNodeGeometry.id))
        .join(
            MappedReactionNode,
            col(MappedReactionNode.id) == col(MappedReactionNodeGeometry.mapped_reaction_node_id),
        )
        .where(
            col(MappedReactionNodeGeometry.geometry_id) == gid,
            col(MappedReactionNode.role) == MappedReactionNodeRole.TRANSITION_STATE,
        )
    )
    topology_id = col(MolecularTopology.id)
    if scope.uses_project_geometry_catalog:
        # Ownership is checked on the outer topology. The sparse index only
        # contains confirmed zero- or one-mode geometries. Check TS membership
        # live, since binding changes do not modify the frequency evidence.
        count = (
            select(func.count())
            .select_from(catalog)
            .where(
                col(catalog.conformer_candidate_topology_id) == topology_id,
                col(catalog.has_imaginary_frequency) == is_ts.exists(),
            )
        )
    else:
        is_ts = is_ts.where(
            mapped_reaction_id_is_visible(scope, col(MappedReactionNode.mapped_reaction_id))
        )
        visible = calculation_frame_is_visible(scope, col(CalculationFrame.parse_revision_id))
        negative = col(CalculationFrame.negative_frequency_count)
        spectrum = (
            select(func.min(negative))
            .where(
                visible,
                col(CalculationFrame.geometry_id) == gid,
                col(CalculationFrame.frequency_count) > 0,
            )
            .having(func.min(negative) == func.max(negative))
        )
        count = (
            select(func.count())
            .select_from(Geometry)
            .where(
                col(Geometry.topology_id) == topology_id,
                gid.in_(geometry_ids_with_thermodynamic_property(visible)),
                spectrum.scalar_subquery() == case((is_ts.exists(), 1), else_=0),
            )
        )
    return count.correlate(MolecularTopology).scalar_subquery()


def _topology_count_columns(scope: QueryVisibilityScope) -> dict[str, Any]:
    # A topology may exist without any geometry ever having been visible.
    return {
        "conformer_count": _topology_conformer_count(scope),
        "geometry_count": func.coalesce(col(TopologyGeometryCount.geometry_count), 0),
        "thermodynamic_geometry_count": func.coalesce(
            col(TopologyGeometryCount.thermodynamic_geometry_count), 0
        ),
    }


def _topology_predicates(
    search: MolecularTopologyFilters, term: str, descriptors: tuple[Any, ...]
) -> tuple[list[Any], list[Any]]:
    """Separate searchable columns and indexed SMARTS from computed descriptors."""
    predicates: list[Any] = []
    if term:
        predicates.append(
            or_(
                sql_cast(col(MolecularTopology.id), Text).icontains(term, autoescape=True),
                col(MolecularTopology.canonical_isomeric_smiles).icontains(term, autoescape=True),
                col(MolecularTopology.graph_hash).icontains(term, autoescape=True),
                col(MolecularFormula.hill_formula).icontains(term, autoescape=True),
            )
        )
    if search.topology_id is not None:
        predicates.append(col(MolecularTopology.id) == search.topology_id)
    if search.formula_id is not None:
        predicates.append(col(MolecularTopology.formula_id) == search.formula_id)
    if search.formula_composition_hash is not None:
        predicates.append(col(MolecularFormula.composition_hash) == search.formula_composition_hash)
    if search.formula_hill_formula is not None:
        predicates.append(col(MolecularFormula.hill_formula) == search.formula_hill_formula)
    exact_topology_smiles = search.exact_smiles
    if search.mol_block is not None:
        mol_block_molecule = Chem.MolFromMolBlock(
            search.mol_block,
            sanitize=True,
            removeHs=True,
            strictParsing=False,
        )
        if mol_block_molecule is None:
            raise ValueError("validated mol_block could not be parsed")
        exact_topology_smiles = Chem.MolToSmiles(
            Chem.AddHs(mol_block_molecule),
            canonical=True,
            allHsExplicit=True,
            isomericSmiles=True,
        )
    if exact_topology_smiles is not None:
        predicates.append(col(MolecularTopology.canonical_isomeric_smiles) == exact_topology_smiles)
    if search.formal_charge is not None:
        predicates.append(col(MolecularTopology.formal_charge) == search.formal_charge)
    if search.atom_count is not None:
        predicates.append(col(MolecularTopology.atom_count) == search.atom_count)
    if search.heavy_atom_count is not None:
        predicates.append(col(MolecularTopology.heavy_atom_count) == search.heavy_atom_count)
    if search.stereo_status is not None:
        predicates.append(col(MolecularTopology.stereo_status) == search.stereo_status)
    if search.sanitization_status is not None:
        predicates.append(col(MolecularTopology.sanitization_status) == search.sanitization_status)

    if search.smarts is not None:
        predicates.append(rdkit_col(MolecularTopology.mol).has_smarts(search.smarts))

    computed: list[Any] = []
    molecular_weight, logp, tpsa, hba_count, hbd_count, ring_count, scaffold = descriptors
    for expression, minimum, maximum in (
        (molecular_weight, search.minimum_molecular_weight, search.maximum_molecular_weight),
        (logp, search.minimum_logp, search.maximum_logp),
        (tpsa, search.minimum_tpsa, search.maximum_tpsa),
        (hba_count, search.minimum_hba_count, search.maximum_hba_count),
        (hbd_count, search.minimum_hbd_count, search.maximum_hbd_count),
        (ring_count, search.minimum_ring_count, search.maximum_ring_count),
    ):
        if minimum is not None:
            computed.append(expression >= minimum)
        if maximum is not None:
            computed.append(expression <= maximum)
    if search.scaffold_smiles is not None:
        computed.append(scaffold == search.scaffold_smiles)

    return predicates, computed


class _TopologyCondition(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    field: str
    value: str | int | float
    negated: bool = False


class _TopologyExpression(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    operator: Literal["and", "or"]
    conditions: list[_TopologyCondition] = Field(min_length=1, max_length=32)


def _topology_expression(
    raw: str, descriptors: tuple[Any, ...], counts: dict[str, Any]
) -> tuple[list[Any], list[Any], bool]:
    if len(raw) > get_settings().runtime.structure_query_max_characters:
        raise ValueError("filter_expression exceeds the configured character budget")
    expression = _TopologyExpression.model_validate_json(raw)
    indexed: list[Any] = []
    computed: list[Any] = []
    has_smarts = False
    for condition in expression.conditions:
        field = condition.field
        value = condition.value
        if isinstance(value, str) and not value.strip():
            raise ValueError("empty topology condition")
        bound, _, name = field.partition("_")
        if bound in {"minimum", "maximum"} and name in counts:
            if not isinstance(value, int) or not 0 <= value <= 2**63 - 1:
                raise ValueError("geometry count must be a nonnegative integer")
            count = counts[name]
            predicate = count >= value if bound == "minimum" else count <= value
            indexed.append(not_(predicate) if condition.negated else predicate)
            continue
        if field == "term":
            if not isinstance(value, str) or len(value) > 256:
                raise ValueError("invalid topology search term")
            search, term = MolecularTopologyFilters(), value.strip()
        else:
            if field not in MolecularTopologyFilters.model_fields or field in {
                "similarity_smiles",
                "similarity_metric",
                "minimum_similarity",
                "match_chirality",
                "minimum_substructure_matches",
                "unique_substructure_matches",
            }:
                raise ValueError("unsupported topology condition")
            search, term = MolecularTopologyFilters.model_validate({field: value}), ""
            if isinstance(getattr(search, field), float) and not isfinite(getattr(search, field)):
                raise ValueError("invalid numeric condition")
        simple, calculated = _topology_predicates(search, term, descriptors)
        (predicate,) = simple + calculated
        target = computed if calculated else indexed
        target.append(predicate.is_not(True) if condition.negated else predicate)
        has_smarts |= field == "smarts"
    if expression.operator == "or":
        # A descriptor branch may match even when none of the indexed branches
        # do. Apply the candidate budget before evaluating the entire disjunction.
        combined = or_(*indexed, *computed)
        return ([], [combined], has_smarts) if computed else ([combined], [], has_smarts)
    return indexed, computed, has_smarts


class MolecularTopologyQueryService(UseCaseService):  # type: ignore[misc]
    """Search reusable molecular graphs before expanding geometry or reaction data."""

    @classmethod
    async def list_visible_topologies(
        cls,
        *,
        project_id: UUID,
        limit: PageLimit = 50,
        offset: PageOffset = 0,
    ) -> MolecularTopologySearchPage:
        """Page through visible topologies without opening unfiltered structure search."""

        scope = await query_visibility_scope(project_id=project_id)
        predicates = [catalog_topology_is_visible(scope)]
        count_statement = (
            sqlmodel_select(func.count()).select_from(MolecularTopology).where(*predicates)
        )
        statement = (
            sqlmodel_select(MolecularTopology, MolecularFormula)
            .add_columns(
                col(MolecularTopology.morgan_bfp).is_not(None).label("morgan_bfp_available")
            )
            .options(
                defer(cast(Any, MolecularTopology.mol)),
                defer(cast(Any, MolecularTopology.morgan_bfp)),
            )
            .join(
                MolecularFormula,
                col(MolecularTopology.formula_id) == col(MolecularFormula.id),
            )
            .where(*predicates)
            .order_by(
                col(MolecularFormula.hill_formula),
                col(MolecularTopology.canonical_isomeric_smiles),
                col(MolecularTopology.id),
            )
            .offset(offset)
            .limit(limit)
        )
        async with session_factory() as session:
            total = int((await session.exec(count_statement)).one())
            rows = (await session.execute(statement)).all()
        return MolecularTopologySearchPage(
            items=[
                MolecularTopologySearchResult(
                    project_id=topology.project_id,
                    id=_required_uuid(topology.id, "MolecularTopology"),
                    formula_id=topology.formula_id,
                    hill_formula=formula.hill_formula,
                    formula_composition_hash=formula.composition_hash,
                    canonical_isomeric_smiles=topology.canonical_isomeric_smiles,
                    graph_hash=topology.graph_hash,
                    atom_count=topology.atom_count,
                    heavy_atom_count=topology.heavy_atom_count,
                    formal_charge=topology.formal_charge,
                    radical_electron_count=topology.radical_electron_count,
                    fragment_count=topology.fragment_count,
                    stereo_status=_enum_value(topology.stereo_status),
                    is_stereo_abstraction_upstream=topology.is_stereo_abstraction_upstream,
                    sanitization_status=_enum_value(topology.sanitization_status),
                    sanitization_error=topology.sanitization_error,
                    substructure_match_count=None,
                    morgan_bfp_schema_version=topology.morgan_bfp_schema_version,
                    morgan_bfp_available=bool(morgan_bfp_available),
                    similarity_score=None,
                    molecular_weight=None,
                    logp=None,
                    tpsa=None,
                    hba_count=None,
                    hbd_count=None,
                    ring_count=None,
                    scaffold_smiles=None,
                )
                for topology, formula, morgan_bfp_available in rows
            ],
            page=PageInfo(total=total, limit=limit, offset=offset),
        )

    @query  # type: ignore[untyped-decorator]
    async def search_topologies(
        cls,
        project_id: UUID,
        topology_id: UUID | None = None,
        formula_id: UUID | None = None,
        formula_composition_hash: str | None = None,
        formula_hill_formula: str | None = None,
        exact_smiles: str | None = None,
        mol_block: str | None = None,
        similarity_smiles: str | None = None,
        similarity_metric: SimilarityMetric = SimilarityMetric.tanimoto,
        minimum_similarity: float | None = None,
        smarts: str | None = None,
        match_chirality: bool = False,
        minimum_substructure_matches: int | None = None,
        unique_substructure_matches: bool = True,
        formal_charge: int | None = None,
        atom_count: int | None = None,
        heavy_atom_count: int | None = None,
        stereo_status: StereoStatus | None = None,
        sanitization_status: TopologySanitizationStatus | None = None,
        minimum_molecular_weight: float | None = None,
        maximum_molecular_weight: float | None = None,
        minimum_logp: float | None = None,
        maximum_logp: float | None = None,
        minimum_tpsa: float | None = None,
        maximum_tpsa: float | None = None,
        minimum_hba_count: int | None = None,
        maximum_hba_count: int | None = None,
        minimum_hbd_count: int | None = None,
        maximum_hbd_count: int | None = None,
        minimum_ring_count: int | None = None,
        maximum_ring_count: int | None = None,
        scaffold_smiles: str | None = None,
        limit: PageLimit = 50,
        offset: PageOffset = 0,
    ) -> MolecularTopologySearchPage:
        """Apply Formula prefilters before topology and fingerprint matching.

        ``exact_smiles`` is a B-tree lookup against the normalized display identity.
        ``has_smarts`` uses the ``mol`` GiST index. Count and chirality predicates are
        applied only after that indexed candidate predicate, keeping cartridge
        functions bounded by the structural candidate set. Similarity uses the
        versioned Morgan bfp GiST projection and never computes fingerprints per row.
        """

        scope = await query_visibility_scope(project_id=project_id)

        search = MolecularTopologySearchQuery(
            topology_id=topology_id,
            formula_id=formula_id,
            formula_composition_hash=formula_composition_hash,
            formula_hill_formula=formula_hill_formula,
            exact_smiles=exact_smiles,
            mol_block=mol_block,
            similarity_smiles=similarity_smiles,
            similarity_metric=similarity_metric,
            minimum_similarity=minimum_similarity,
            smarts=smarts,
            match_chirality=match_chirality,
            minimum_substructure_matches=minimum_substructure_matches,
            unique_substructure_matches=unique_substructure_matches,
            formal_charge=formal_charge,
            atom_count=atom_count,
            heavy_atom_count=heavy_atom_count,
            stereo_status=stereo_status,
            sanitization_status=sanitization_status,
            minimum_molecular_weight=minimum_molecular_weight,
            maximum_molecular_weight=maximum_molecular_weight,
            minimum_logp=minimum_logp,
            maximum_logp=maximum_logp,
            minimum_tpsa=minimum_tpsa,
            maximum_tpsa=maximum_tpsa,
            minimum_hba_count=minimum_hba_count,
            maximum_hba_count=maximum_hba_count,
            minimum_hbd_count=minimum_hbd_count,
            maximum_hbd_count=maximum_hbd_count,
            minimum_ring_count=minimum_ring_count,
            maximum_ring_count=maximum_ring_count,
            scaffold_smiles=scaffold_smiles,
        )
        rows, page = await MolecularTopologyQueryService._topology_rows(
            scope, search, limit=limit, offset=offset
        )
        return MolecularTopologySearchPage(items=[_topology_result(row) for row in rows], page=page)

    @staticmethod
    async def list_for_scope(
        scope: QueryVisibilityScope,
        search: MolecularTopologyFilters,
        *,
        term: str = "",
        filter_expression: str | None = None,
        sort_by: str = "default",
        sort_direction: str = "asc",
        limit: PageLimit = 50,
        offset: PageOffset = 0,
        thermodynamic_only: bool = False,
    ) -> TopologyCatalogPage:
        """Fetch counts with the page, using the same values for ordering and filtering."""
        rows, page = await MolecularTopologyQueryService._topology_rows(
            scope,
            search,
            term=term,
            filter_expression=filter_expression,
            sort_by=sort_by,
            sort_direction=sort_direction,
            limit=limit,
            offset=offset,
            thermodynamic_only=thermodynamic_only,
        )
        items = [
            TopologyCatalogItem(
                **_topology_result(row[:-3]).model_dump(),
                geometry_count=row[-3],
                thermodynamic_geometry_count=row[-2],
                conformer_count=row[-1],
            )
            for row in rows
        ]
        return TopologyCatalogPage(items=items, page=page)

    @staticmethod
    async def _topology_rows(
        scope: QueryVisibilityScope,
        search: MolecularTopologyFilters,
        *,
        term: str = "",
        filter_expression: str | None = None,
        sort_by: str = "default",
        sort_direction: str = "asc",
        limit: PageLimit = 50,
        offset: PageOffset = 0,
        thermodynamic_only: bool | None = None,
    ) -> tuple[Sequence[Any], PageInfo]:
        """Only the workspace catalog needs the two extra geometry columns."""
        enforce_structure_input_budget(
            {
                field: getattr(search, field)
                for field in (
                    "exact_smiles",
                    "mol_block",
                    "similarity_smiles",
                    "smarts",
                    "scaffold_smiles",
                )
            },
            maximum_characters=get_settings().runtime.structure_query_max_characters,
        )
        predicates: list[Any] = []
        if scope.uses_project_owned_fast_path:
            # All statements join the formula, so check its owner without another lookup.
            predicates.extend(
                (
                    col(MolecularTopology.retired_at).is_(None),
                    scope.owns(col(MolecularTopology.project_id)),
                    col(MolecularFormula.project_id) == col(MolecularTopology.project_id),
                )
            )
        else:
            predicates.append(catalog_topology_is_visible(scope))
        if thermodynamic_only:
            predicates.append(col(TopologyGeometryCount.thermodynamic_geometry_count) > 0)

        def with_counts(statement: Any) -> Any:
            if thermodynamic_only is None:
                return statement
            return statement.join(
                TopologyGeometryCount,
                col(TopologyGeometryCount.topology_id) == col(MolecularTopology.id),
                isouter=not thermodynamic_only,
            )

        descriptors = _topology_descriptors()
        counts = _topology_count_columns(scope) if thermodynamic_only is not None else {}
        if filter_expression is not None:
            if term or search.model_fields_set.intersection(MolecularTopologyFilters.model_fields):
                raise ValueError("filter_expression conflicts with flat topology filters")
            indexed, computed, has_smarts = _topology_expression(
                filter_expression, descriptors, counts
            )
        else:
            indexed, computed = _topology_predicates(search, term, descriptors)
            has_smarts = search.smarts is not None
        predicates.extend(indexed)
        candidate_predicates = list(predicates)
        predicates.extend(computed)
        requires_candidate_limit = bool(computed) or has_smarts

        match_count: Any = literal(None)
        if search.smarts is not None:
            query_molecule = qmol_from_smarts(cast(CString, sql_cast(search.smarts, CString)))
            if search.match_chirality:
                match_count = substruct_count_chiral(
                    MolecularTopology.mol,
                    query_molecule,
                    cast(Boolean, search.unique_substructure_matches),
                )
            else:
                match_count = substruct_count(
                    MolecularTopology.mol,
                    query_molecule,
                    search.unique_substructure_matches,
                )
            if search.minimum_substructure_matches is not None:
                predicates.append(match_count >= search.minimum_substructure_matches)
            elif search.match_chirality:
                predicates.append(match_count >= 1)

        similarity_score: Any = literal(None)
        similarity_fingerprint: Any | None = None
        similarity_threshold_setting: str | None = None
        fingerprint_column: Any | None = None
        if search.similarity_smiles is not None:
            query_molecule = Chem.MolFromSmiles(search.similarity_smiles)
            if query_molecule is None:
                raise RuntimeError("validated similarity SMILES could not be reconstructed")
            explicit_query_smiles = Chem.MolToSmiles(
                Chem.AddHs(query_molecule),
                canonical=True,
                isomericSmiles=True,
                allHsExplicit=True,
            )
            similarity_query_molecule = mol_from_smiles(
                cast(CString, sql_cast(explicit_query_smiles, CString))
            )
            similarity_fingerprint = morganbv_fp(
                similarity_query_molecule,
                MORGAN_BFP_RADIUS,
            )
            fingerprint_column = cast(Any, col(MolecularTopology.morgan_bfp))
            assert similarity_fingerprint is not None
            assert fingerprint_column is not None
            similarity_score = (
                tanimoto_sml(fingerprint_column, similarity_fingerprint)
                if search.similarity_metric == "tanimoto"
                else dice_sml(fingerprint_column, similarity_fingerprint)
            )
            if search.minimum_similarity is not None:
                threshold_operator = "%" if search.similarity_metric == "tanimoto" else "#"
                threshold_predicate = fingerprint_column.op(threshold_operator)(
                    similarity_fingerprint
                )
                predicates.append(threshold_predicate)
                candidate_predicates.append(threshold_predicate)
                requires_candidate_limit = True
                similarity_threshold_setting = f"rdkit.{search.similarity_metric}_threshold"

        candidates = with_counts(
            sqlmodel_select(col(MolecularTopology.id))
            .select_from(MolecularTopology)
            .join(
                MolecularFormula,
                col(MolecularTopology.formula_id) == col(MolecularFormula.id),
            )
        )
        count_statement = candidates.with_only_columns(func.count()).where(*predicates)
        sort_fields = {
            **counts,
            "created_at": col(MolecularTopology.created_at),
            "hill_formula": col(MolecularFormula.hill_formula),
            "atom_count": col(MolecularTopology.atom_count),
            "heavy_atom_count": col(MolecularTopology.heavy_atom_count),
            "formal_charge": col(MolecularTopology.formal_charge),
        }
        order_by: list[Any] = [
            col(MolecularFormula.hill_formula),
            col(MolecularTopology.canonical_isomeric_smiles),
            col(MolecularTopology.id),
        ]
        if sort_by in sort_fields:
            order_by = [
                _ordered_sort_expression(sort_fields[sort_by], sort_direction),
                _ordered_sort_expression(col(MolecularTopology.id), sort_direction),
            ]
        elif sort_by not in {"default", "similarity"}:
            raise ValueError("invalid topology sort field")
        elif similarity_fingerprint is not None and fingerprint_column is not None:
            nearest_operator = "<%>" if search.similarity_metric == "tanimoto" else "<#>"
            order_by.insert(0, fingerprint_column.op(nearest_operator)(similarity_fingerprint))
        elif sort_by == "similarity":
            raise ValueError("similarity sorting requires similarity_smiles")
        projection = with_counts(_topology_projection(descriptors, match_count, similarity_score))
        if counts:
            projection = projection.add_columns(
                counts["geometry_count"],
                counts["thermodynamic_geometry_count"],
                counts["conformer_count"],
            )
        if (
            scope.uses_project_owned_fast_path
            and thermodynamic_only is not None
            and sort_by == "created_at"
            and filter_expression is None
            and not indexed
            and not computed
            and similarity_fingerprint is None
        ):
            # The non-null formula FK and migration 0036 guarantee a single
            # formula with the same owner. Sort narrow keys first, and defer
            # the wide formula, descriptor and display-count work to this page.
            keys = sqlmodel_select(col(MolecularTopology.id)).where(
                scope.owns(col(MolecularTopology.project_id)),
                col(MolecularTopology.retired_at).is_(None),
            )
            if thermodynamic_only:
                keys = with_counts(keys).where(
                    col(TopologyGeometryCount.thermodynamic_geometry_count) > 0
                )
            count_statement = keys.with_only_columns(func.count(), maintain_column_froms=True)
            page_ids = keys.order_by(*order_by).offset(offset).limit(limit).subquery()
            statement = (
                projection.join(page_ids, page_ids.c.id == col(MolecularTopology.id))
                .where(*predicates)
                .order_by(*order_by)
            )
        else:
            statement = (
                projection.where(*predicates).order_by(*order_by).offset(offset).limit(limit)
            )
        async with session_factory() as session:
            if similarity_threshold_setting is not None and search.minimum_similarity is not None:
                await session.exec(
                    sqlmodel_select(
                        func.set_config(
                            similarity_threshold_setting,
                            str(search.minimum_similarity),
                            True,
                        )
                    )
                )
            candidate_count = None
            if requires_candidate_limit:
                candidate_count = await _enforce_candidate_limit(
                    candidates.where(*candidate_predicates),
                    label="topology structure query",
                    session=session,
                )
            # Only descriptor and match-count filters further narrow the candidate set.
            if candidate_count is not None and len(predicates) == len(candidate_predicates):
                total = candidate_count
            else:
                total = int((await session.execute(count_statement)).scalar_one())
            rows = (await session.exec(statement)).all()
        return rows, PageInfo(total=total, limit=limit, offset=offset)


class LogicalReactionQueryService(UseCaseService):  # type: ignore[misc]
    """Browse logical reaction groups indexed by their mapped reactions."""

    @query  # type: ignore[untyped-decorator]
    async def list_logical_reactions(
        cls,
        project_id: UUID,
        topology_id: UUID | None = None,
        profile_level: str | None = None,
        reaction_key: str | None = None,
        label: str | None = None,
        reaction_hash: str | None = None,
        reaction_class: ReactionClass | None = None,
        reaction_smarts: str | None = None,
        similarity_reaction_smiles: str | None = None,
        similarity_metric: SimilarityMetric = SimilarityMetric.tanimoto,
        reactant_mol_block: str | None = None,
        product_mol_block: str | None = None,
        minimum_activation_gibbs_free_energy_kcal_mol: float | None = None,
        maximum_activation_gibbs_free_energy_kcal_mol: float | None = None,
        minimum_reaction_gibbs_free_energy_kcal_mol: float | None = None,
        maximum_reaction_gibbs_free_energy_kcal_mol: float | None = None,
        minimum_mapped_reaction_count: int | None = None,
        maximum_mapped_reaction_count: int | None = None,
        has_activation_gibbs_free_energy: bool | None = None,
        has_reaction_gibbs_free_energy: bool | None = None,
        reactant_product_changed: bool | None = None,
        has_compatibility_endpoints: bool | None = None,
        has_single_endpoint_fallback: bool | None = None,
        has_dual_endpoint_fallback: bool | None = None,
        created_after: datetime | None = None,
        created_before: datetime | None = None,
        limit: PageLimit = 50,
        offset: PageOffset = 0,
        filter_expression: str | None = None,
        sort_by: str = "default",
        sort_direction: str = "asc",
        include_totals: bool = True,
        totals_only: bool = False,
    ) -> LogicalReactionPage:
        """List logical paths, matching reaction structures on mapped reactions first.

        Default ordering is newest creation first, or highest similarity
        first for a similarity query. Use "reactants" to group reactant sets.

        A structure query is evaluated against visible ``MappedReaction`` rows
        and then projected to ``LogicalReaction`` IDs.  The logical reaction
        is only the grouped result; its abstract participant topologies are
        never used as the source of a reaction structure match.
        """

        scope = await query_visibility_scope(project_id=project_id)
        return await LogicalReactionQueryService.list_for_scope(
            scope,
            topology_id=topology_id,
            profile_level=profile_level,
            reaction_key=reaction_key,
            label=label,
            reaction_hash=reaction_hash,
            reaction_class=reaction_class,
            reaction_smarts=reaction_smarts,
            similarity_reaction_smiles=similarity_reaction_smiles,
            similarity_metric=similarity_metric,
            reactant_mol_block=reactant_mol_block,
            product_mol_block=product_mol_block,
            minimum_activation_gibbs_free_energy_kcal_mol=minimum_activation_gibbs_free_energy_kcal_mol,
            maximum_activation_gibbs_free_energy_kcal_mol=maximum_activation_gibbs_free_energy_kcal_mol,
            minimum_reaction_gibbs_free_energy_kcal_mol=minimum_reaction_gibbs_free_energy_kcal_mol,
            maximum_reaction_gibbs_free_energy_kcal_mol=maximum_reaction_gibbs_free_energy_kcal_mol,
            minimum_mapped_reaction_count=minimum_mapped_reaction_count,
            maximum_mapped_reaction_count=maximum_mapped_reaction_count,
            has_activation_gibbs_free_energy=has_activation_gibbs_free_energy,
            has_reaction_gibbs_free_energy=has_reaction_gibbs_free_energy,
            reactant_product_changed=reactant_product_changed,
            has_compatibility_endpoints=has_compatibility_endpoints,
            has_single_endpoint_fallback=has_single_endpoint_fallback,
            has_dual_endpoint_fallback=has_dual_endpoint_fallback,
            created_after=created_after,
            created_before=created_before,
            limit=limit,
            offset=offset,
            filter_expression=filter_expression,
            sort_by=sort_by,
            sort_direction=sort_direction,
            include_totals=include_totals,
            totals_only=totals_only,
        )

    @staticmethod
    async def list_for_scope(
        scope: QueryVisibilityScope,
        *,
        topology_id: UUID | None = None,
        profile_level: str | None = None,
        reaction_key: str | None = None,
        label: str | None = None,
        reaction_hash: str | None = None,
        reaction_class: ReactionClass | None = None,
        reaction_smarts: str | None = None,
        similarity_reaction_smiles: str | None = None,
        similarity_metric: SimilarityMetric = SimilarityMetric.tanimoto,
        reactant_mol_block: str | None = None,
        product_mol_block: str | None = None,
        minimum_activation_gibbs_free_energy_kcal_mol: float | None = None,
        maximum_activation_gibbs_free_energy_kcal_mol: float | None = None,
        minimum_reaction_gibbs_free_energy_kcal_mol: float | None = None,
        maximum_reaction_gibbs_free_energy_kcal_mol: float | None = None,
        minimum_mapped_reaction_count: int | None = None,
        maximum_mapped_reaction_count: int | None = None,
        has_activation_gibbs_free_energy: bool | None = None,
        has_reaction_gibbs_free_energy: bool | None = None,
        reactant_product_changed: bool | None = None,
        has_compatibility_endpoints: bool | None = None,
        has_single_endpoint_fallback: bool | None = None,
        has_dual_endpoint_fallback: bool | None = None,
        created_after: datetime | None = None,
        created_before: datetime | None = None,
        limit: PageLimit = 50,
        offset: PageOffset = 0,
        filter_expression: str | None = None,
        sort_by: str = "default",
        sort_direction: str = "asc",
        include_totals: bool = True,
        totals_only: bool = False,
    ) -> LogicalReactionPage:
        if sort_direction not in {"asc", "desc"}:
            raise ValueError("sort_direction must be asc or desc")
        reaction_sort_fields = {
            "created_at": col(LogicalReaction.created_at),
            "reaction_key": col(LogicalReaction.reaction_key),
            "reaction_class": col(LogicalReaction.reaction_class),
        }
        energy_sort_fields = {
            "minimum_activation_gibbs_free_energy": (
                "minimum_activation_gibbs_free_energy_kcal_mol"
            ),
            "minimum_reaction_gibbs_free_energy": ("minimum_reaction_gibbs_free_energy_kcal_mol"),
        }
        if sort_by not in {
            "default",
            "similarity",
            "reactants",
            *reaction_sort_fields,
            *energy_sort_fields,
        }:
            raise ValueError(
                "sort_by must be default, similarity, reactants, created_at, reaction_key, "
                "reaction_class, "
                "minimum_activation_gibbs_free_energy, or minimum_reaction_gibbs_free_energy"
            )
        if sort_by == "similarity" and similarity_reaction_smiles is None:
            raise ValueError("similarity sorting requires similarity_reaction_smiles")

        settings = get_settings()
        flat_filter_values = (
            topology_id,
            reaction_key,
            label,
            reaction_hash,
            reaction_class,
            reaction_smarts,
            similarity_reaction_smiles,
            reactant_mol_block,
            product_mol_block,
            minimum_activation_gibbs_free_energy_kcal_mol,
            maximum_activation_gibbs_free_energy_kcal_mol,
            minimum_reaction_gibbs_free_energy_kcal_mol,
            maximum_reaction_gibbs_free_energy_kcal_mol,
            minimum_mapped_reaction_count,
            maximum_mapped_reaction_count,
            has_activation_gibbs_free_energy,
            has_reaction_gibbs_free_energy,
            reactant_product_changed,
            has_compatibility_endpoints,
            has_single_endpoint_fallback,
            has_dual_endpoint_fallback,
            created_after,
            created_before,
        )
        if filter_expression is not None and any(value is not None for value in flat_filter_values):
            raise ValueError("filter_expression conflicts with flat logical reaction filters")
        structure_inputs = {
            "reaction_smarts": reaction_smarts,
            "similarity_reaction_smiles": similarity_reaction_smiles,
            "reactant_mol_block": reactant_mol_block,
            "product_mol_block": product_mol_block,
        }
        enforce_structure_input_budget(
            structure_inputs,
            maximum_characters=settings.runtime.structure_query_max_characters,
        )
        if reaction_smarts is not None and (
            reactant_mol_block is not None or product_mol_block is not None
        ):
            raise ValueError("reaction_smarts conflicts with reaction MolBlock inputs")
        reaction_smarts = reaction_smarts or reaction_smarts_from_mol_blocks(
            reactant_mol_block,
            product_mol_block,
        )
        predicates: list[Any] = [logical_reaction_id_is_visible(scope, col(LogicalReaction.id))]
        for field, value in (
            ("has_compatibility_endpoints", has_compatibility_endpoints),
            ("has_single_endpoint_fallback", has_single_endpoint_fallback),
            ("has_dual_endpoint_fallback", has_dual_endpoint_fallback),
        ):
            if value is not None:
                predicates.append(fallback_predicate(field) == value)
        if topology_id is not None:
            # A topology has exactly one owner. Resolve it once instead of
            # expanding the participant/endpoint union for every project.
            topology_owner: Any = scope.requested_project_id
            if scope.workspace:
                topology_owner = (
                    select(col(MolecularTopology.project_id))
                    .where(
                        col(MolecularTopology.id) == topology_id,
                        scope.owns(col(MolecularTopology.project_id)),
                    )
                    .correlate(None)
                    .scalar_subquery()
                )
            predicates.append(
                col(LogicalReaction.id).in_(
                    _logical_reaction_ids_for_topology(topology_id, project_id=topology_owner)
                )
            )
        if reaction_key is not None:
            predicates.append(col(LogicalReaction.reaction_key) == reaction_key)
        if label is not None:
            predicates.append(col(LogicalReaction.label) == label)
        if reaction_hash is not None:
            predicates.append(col(LogicalReaction.reaction_hash) == reaction_hash)
        if reaction_class is not None:
            predicates.append(col(LogicalReaction.reaction_class) == reaction_class)
        if reactant_product_changed is not None:
            changed_expression = _reaction_topology_changed_expression()
            predicates.append(changed_expression == reactant_product_changed)
        reaction_structure_predicates: list[Any] = []
        profile_conditions: list[Any] = []
        if reaction_smarts is not None:
            if rdChemReactions.ReactionFromSmarts(reaction_smarts) is None:
                raise ValueError("reaction_smarts must be a valid reaction SMARTS")
            structure_query = reaction_from_smarts(
                cast(CString, sql_cast(reaction_smarts, CString))
            )
            structure_predicate = _mapped_reaction_structure_match(structure_query)
            reaction_structure_predicates.append(structure_predicate)
            if profile_level is not None:
                profile_conditions.append(structure_predicate)
            else:
                mapped_structure_ids = _logical_reaction_ids_for_mapped_match(
                    scope,
                    structure_predicate,
                )
                predicates.append(col(LogicalReaction.id).in_(mapped_structure_ids))
        similarity_score_expression: Any = literal(None)
        similarity_rank: Any | None = None
        stored_reaction_fp = cast(Any, col(MappedReaction.reaction_structural_bfp))
        if similarity_reaction_smiles is not None:
            if (
                rdChemReactions.ReactionFromSmarts(
                    similarity_reaction_smiles,
                    useSmiles=True,
                )
                is None
            ):
                raise ValueError("similarity_reaction_smiles must be a valid reaction SMILES")
            similarity_query_reaction = reaction_from_smiles(
                cast(CString, sql_cast(similarity_reaction_smiles, CString))
            )
            similarity_fingerprint = reaction_structural_bfp(
                similarity_query_reaction,
                REACTION_STRUCTURAL_BFP_RADIUS,
            )
            similarity_score_expression = (
                tanimoto_sml(stored_reaction_fp, similarity_fingerprint)
                if similarity_metric == SimilarityMetric.tanimoto
                else dice_sml(stored_reaction_fp, similarity_fingerprint)
            )
        if filter_expression is not None:
            target = predicates if profile_level is None else profile_conditions
            target.append(
                logical_reaction_filter_expression_predicate(
                    filter_expression,
                    scope,
                    reaction_structure_predicates,
                    mapped_profile=profile_level is not None,
                )
            )
        _validate_range(
            minimum_activation_gibbs_free_energy_kcal_mol,
            maximum_activation_gibbs_free_energy_kcal_mol,
            minimum_name="minimum_activation_gibbs_free_energy_kcal_mol",
            maximum_name="maximum_activation_gibbs_free_energy_kcal_mol",
        )
        _validate_range(
            minimum_reaction_gibbs_free_energy_kcal_mol,
            maximum_reaction_gibbs_free_energy_kcal_mol,
            minimum_name="minimum_reaction_gibbs_free_energy_kcal_mol",
            maximum_name="maximum_reaction_gibbs_free_energy_kcal_mol",
        )
        _validate_nonnegative_integer(
            minimum_mapped_reaction_count,
            name="minimum_mapped_reaction_count",
        )
        _validate_nonnegative_integer(
            maximum_mapped_reaction_count,
            name="maximum_mapped_reaction_count",
        )
        _validate_range(
            minimum_mapped_reaction_count,
            maximum_mapped_reaction_count,
            minimum_name="minimum_mapped_reaction_count",
            maximum_name="maximum_mapped_reaction_count",
        )
        thermodynamic_profile_kwargs: dict[str, Any] = {}
        for name, energy_value in (
            (
                "minimum_activation_gibbs_free_energy_kcal_mol",
                minimum_activation_gibbs_free_energy_kcal_mol,
            ),
            (
                "maximum_activation_gibbs_free_energy_kcal_mol",
                maximum_activation_gibbs_free_energy_kcal_mol,
            ),
            (
                "minimum_reaction_gibbs_free_energy_kcal_mol",
                minimum_reaction_gibbs_free_energy_kcal_mol,
            ),
            (
                "maximum_reaction_gibbs_free_energy_kcal_mol",
                maximum_reaction_gibbs_free_energy_kcal_mol,
            ),
        ):
            if energy_value is not None:
                thermodynamic_profile_kwargs[name] = energy_value
        thermodynamic_presence_predicates: list[Any] = []
        for field, required in (
            ("has_activation_gibbs_free_energy", has_activation_gibbs_free_energy),
            ("has_reaction_gibbs_free_energy", has_reaction_gibbs_free_energy),
        ):
            if required is False and profile_level is None:
                thermodynamic_presence_predicates.append(
                    ~mapped_reaction_has_thermodynamic_profile(
                        scope, col(MappedReaction.id), **{field: True}
                    )
                )
            elif required is not None:
                thermodynamic_profile_kwargs[field] = required
        if profile_level is not None:
            # Apply all energy constraints to one profile, including missing values.
            for field, value in thermodynamic_profile_kwargs.items():
                profile_conditions.append(
                    _mapped_profile_query_leaf_predicate(
                        field, value, scope, reaction_structure_predicates
                    )
                )
        elif thermodynamic_profile_kwargs or thermodynamic_presence_predicates:
            mapped_screening_ids = select(col(MappedReaction.logical_reaction_id)).where(
                mapped_reaction_id_is_visible(scope, col(MappedReaction.id)),
            )
            if thermodynamic_profile_kwargs:
                mapped_screening_ids = mapped_screening_ids.where(
                    mapped_reaction_has_thermodynamic_profile(
                        scope,
                        col(MappedReaction.id),
                        **thermodynamic_profile_kwargs,
                    )
                )
            if thermodynamic_presence_predicates:
                mapped_screening_ids = mapped_screening_ids.where(
                    *thermodynamic_presence_predicates
                )
            predicates.append(col(LogicalReaction.id).in_(mapped_screening_ids))
        if minimum_mapped_reaction_count is not None or maximum_mapped_reaction_count is not None:
            mapped_count = _mapped_reaction_count_expression(scope)
            if minimum_mapped_reaction_count is not None:
                predicates.append(mapped_count >= minimum_mapped_reaction_count)
            if maximum_mapped_reaction_count is not None:
                predicates.append(mapped_count <= maximum_mapped_reaction_count)
        _validate_range(
            created_after,
            created_before,
            minimum_name="created_after",
            maximum_name="created_before",
        )
        if created_after is not None:
            predicates.append(col(LogicalReaction.created_at) >= created_after)
        if created_before is not None:
            predicates.append(col(LogicalReaction.created_at) <= created_before)
        async with session_factory() as session:
            for reaction_structure_predicate in reaction_structure_predicates:
                await _enforce_candidate_limit(
                    sqlmodel_select(col(MappedReaction.id))
                    .select_from(MappedReaction)
                    .where(
                        mapped_reaction_id_is_visible(scope, col(MappedReaction.id)),
                        reaction_structure_predicate,
                    ),
                    label="reaction structure query",
                    session=session,
                )
            matching_profiles = None
            if profile_level is not None:
                matching_profiles = await _matching_level_profiles(
                    session, scope, profile_level, profile_conditions
                )
            mapping_filters = _profile_mapping_filters(matching_profiles)
            if similarity_reaction_smiles is not None:
                # Search and rank individual mapped reactions.  The logical path
                # catalog consumes the maximum score per logical_reaction_id, but
                # never calculates similarity from abstract logical participants.
                similarity_rank = (
                    select(
                        col(MappedReaction.logical_reaction_id).label("logical_reaction_id"),
                        func.max(similarity_score_expression).label("similarity_score"),
                    )
                    .where(
                        mapped_reaction_id_is_visible(scope, col(MappedReaction.id)),
                        stored_reaction_fp.is_not(None),
                        *reaction_structure_predicates,
                        *mapping_filters,
                    )
                    .group_by(col(MappedReaction.logical_reaction_id))
                    .subquery()
                )
            # The page joins the ranked rows directly. Only the totals need
            # a separate membership condition for similarity searches.
            count_predicates = list(predicates)
            if similarity_rank is not None:
                count_predicates.append(
                    col(LogicalReaction.id).in_(select(similarity_rank.c.logical_reaction_id))
                )
            # The energy sort and full totals already join the selected profiles.
            # A second membership test would rescan the same rows per path.
            if matching_profiles is not None and similarity_rank is None:
                membership = col(LogicalReaction.id).in_(
                    select(matching_profiles.c.logical_reaction_id)
                )
                if sort_by not in energy_sort_fields:
                    predicates.append(membership)
                if not (include_totals or totals_only):
                    count_predicates.append(membership)
            mapped_reaction_total = transition_state_total = None
            if include_totals or totals_only:
                total, mapped_reaction_total, transition_state_total = (
                    await session.execute(
                        _logical_reaction_totals_statement(
                            scope, count_predicates, matching_profiles=matching_profiles
                        )
                    )
                ).one()
            else:
                total = (
                    await session.execute(
                        select(func.count()).select_from(LogicalReaction).where(*count_predicates)
                    )
                ).scalar_one()
            if totals_only:
                return LogicalReactionPage(
                    items=[],
                    page=PageInfo(total=int(total), limit=limit, offset=offset),
                    mapped_reaction_total=mapped_reaction_total,
                    transition_state_total=transition_state_total,
                )
            reaction_statement = select(LogicalReaction).where(*predicates)
            if similarity_rank is not None:
                reaction_statement = reaction_statement.add_columns(
                    similarity_rank.c.similarity_score
                ).join(
                    similarity_rank,
                    col(LogicalReaction.id) == similarity_rank.c.logical_reaction_id,
                )
            if similarity_rank is not None and sort_by in {"default", "similarity"}:
                reaction_statement = reaction_statement.order_by(
                    similarity_rank.c.similarity_score.desc().nulls_last(),
                    col(LogicalReaction.id),
                )
            elif sort_by in {"default", "created_at"}:
                # Scan the (created_at, id) index in either direction. The ID
                # keeps rows from the same transaction stable across pages.
                descending = sort_by == "default" or sort_direction == "desc"
                created = col(LogicalReaction.created_at)
                identity = col(LogicalReaction.id)
                reaction_statement = reaction_statement.order_by(
                    created.desc() if descending else created,
                    identity.desc() if descending else identity,
                )
            elif sort_by == "reactants":
                reaction_statement = reaction_statement.order_by(
                    _ordered_sort_expression(
                        col(LogicalReaction.reactant_sort_key), sort_direction
                    ),
                    col(LogicalReaction.created_at),
                    col(LogicalReaction.id),
                )
            elif sort_by in energy_sort_fields:
                energy_field = energy_sort_fields[sort_by]
                if matching_profiles is not None:
                    matches = matching_profiles.c
                    energy = (
                        matches.activation if "activation" in energy_field else matches.reaction
                    )
                    energy_sort_keys = (
                        select(
                            matches.logical_reaction_id, func.min(energy).label("energy_sort_key")
                        )
                        .group_by(matches.logical_reaction_id)
                        .subquery()
                    )
                else:
                    energy_sort_keys = (
                        select(
                            col(MappedReaction.logical_reaction_id).label("logical_reaction_id"),
                            func.min(col(getattr(MappedReaction, energy_field))).label(
                                "energy_sort_key"
                            ),
                        )
                        .where(mapped_reaction_id_is_visible(scope, col(MappedReaction.id)))
                        .group_by(col(MappedReaction.logical_reaction_id))
                        .subquery()
                    )
                reaction_statement = reaction_statement.join(
                    energy_sort_keys,
                    col(LogicalReaction.id) == energy_sort_keys.c.logical_reaction_id,
                    isouter=matching_profiles is None,
                ).order_by(
                    _ordered_sort_expression(energy_sort_keys.c.energy_sort_key, sort_direction),
                    col(LogicalReaction.id),
                )
            else:
                reaction_statement = reaction_statement.order_by(
                    _ordered_sort_expression(reaction_sort_fields[sort_by], sort_direction),
                    col(LogicalReaction.id),
                )
            if similarity_rank is not None:
                reaction_rows = (
                    await session.execute(reaction_statement.offset(offset).limit(limit))
                ).all()
                reactions = [reaction for reaction, _similarity_score in reaction_rows]
                similarity_scores_by_reaction = {
                    _required_uuid(reaction.id, "LogicalReaction"): (
                        float(similarity_score) if similarity_score is not None else None
                    )
                    for reaction, similarity_score in reaction_rows
                }
            else:
                reactions = list(
                    (await session.execute(reaction_statement.offset(offset).limit(limit)))
                    .scalars()
                    .all()
                )
                similarity_scores_by_reaction = {}
            page_reaction_ids = [
                _required_uuid(reaction.id, "LogicalReaction") for reaction in reactions
            ]
            participant_rows = (
                (
                    await session.execute(
                        select(LogicalReactionParticipant, MolecularTopology)
                        .options(defer(MolecularTopology.mol))
                        .join(
                            MolecularTopology,
                            col(LogicalReactionParticipant.topology_id)
                            == col(MolecularTopology.id),
                        )
                        .where(
                            col(LogicalReactionParticipant.logical_reaction_id).in_(
                                page_reaction_ids
                            ),
                            topology_id_is_visible(
                                scope,
                                col(LogicalReactionParticipant.topology_id),
                            ),
                        )
                        .order_by(
                            col(LogicalReactionParticipant.logical_reaction_id),
                            col(LogicalReactionParticipant.side),
                            col(LogicalReactionParticipant.participant_index),
                        )
                    )
                ).all()
                if page_reaction_ids
                else []
            )
            participants_by_reaction: dict[
                UUID, list[tuple[LogicalReactionParticipant, MolecularTopology]]
            ] = {}
            for participant, topology in participant_rows:
                participants_by_reaction.setdefault(participant.logical_reaction_id, []).append(
                    (participant, topology)
                )
            if matching_profiles is None or not page_reaction_ids:
                barriers_by_reaction = await _page_profile_bounds(
                    session, scope, page_reaction_ids, logical=True
                )
                mapped_count_rows = (
                    (
                        await session.execute(
                            select(
                                col(MappedReaction.logical_reaction_id),
                                func.count(col(MappedReaction.id)),
                            )
                            .where(
                                col(MappedReaction.logical_reaction_id).in_(page_reaction_ids),
                                mapped_reaction_id_is_visible(scope, col(MappedReaction.id)),
                            )
                            .group_by(col(MappedReaction.logical_reaction_id))
                        )
                    ).all()
                    if page_reaction_ids
                    else []
                )
                mapped_counts_by_reaction = {
                    logical_id: int(count) for logical_id, count in mapped_count_rows
                }
            else:
                mapped_counts_by_reaction = {}
                barriers_by_reaction = {}
                matches = matching_profiles.c
                bounds = await session.execute(
                    select(
                        matches.logical_reaction_id,
                        func.count(func.distinct(matches.mapped_reaction_id)),
                        func.min(matches.activation),
                        func.max(matches.activation),
                        func.min(matches.reaction),
                        func.max(matches.reaction),
                    )
                    .where(matches.logical_reaction_id.in_(page_reaction_ids))
                    .group_by(matches.logical_reaction_id)
                )
                for key, count, low, high, reaction_low, reaction_high in bounds:
                    mapped_counts_by_reaction[key] = int(count)
                    barriers_by_reaction[key] = (low, high, reaction_low, reaction_high)
            transition_rows = (
                (
                    await session.execute(
                        select(
                            col(MappedReaction.logical_reaction_id),
                            col(MappedReactionNodeGeometry.geometry_id),
                        )
                        .join(
                            MappedReactionNode,
                            col(MappedReactionNode.mapped_reaction_id) == col(MappedReaction.id),
                        )
                        .join(
                            MappedReactionNodeGeometry,
                            col(MappedReactionNodeGeometry.mapped_reaction_node_id)
                            == col(MappedReactionNode.id),
                        )
                        .where(
                            col(MappedReaction.logical_reaction_id).in_(page_reaction_ids),
                            *mapping_filters,
                            col(MappedReactionNode.role) == "transition_state",
                            mapped_reaction_id_is_visible(scope, col(MappedReaction.id)),
                            geometry_id_is_visible(
                                scope,
                                col(MappedReactionNodeGeometry.geometry_id),
                            ),
                            geometry_has_thermodynamic_property_predicate(
                                col(MappedReactionNodeGeometry.geometry_id)
                            ),
                        )
                        .distinct(col(MappedReaction.logical_reaction_id))
                        .order_by(
                            col(MappedReaction.logical_reaction_id),
                            col(MappedReactionNodeGeometry.geometry_id),
                        )
                    )
                ).all()
                if page_reaction_ids
                else []
            )
            transition_by_reaction: dict[UUID, UUID] = {}
            for reaction_id, geometry_id in transition_rows:
                transition_by_reaction[reaction_id] = geometry_id
        result = LogicalReactionPage(
            items=[
                _reaction_summary(
                    reaction,
                    mapped_reaction_count=mapped_counts_by_reaction.get(
                        _required_uuid(reaction.id, "LogicalReaction"), 0
                    ),
                    reactant_product_changed=_canonical_reactant_product_changed(
                        participants_by_reaction.get(
                            _required_uuid(reaction.id, "LogicalReaction"), []
                        )
                    ),
                    reactant_topology_ids=[
                        participant.topology_id
                        for participant, _topology in participants_by_reaction.get(
                            _required_uuid(reaction.id, "LogicalReaction"), []
                        )
                        if participant.side == "reactant"
                    ],
                    product_topology_ids=[
                        participant.topology_id
                        for participant, _topology in participants_by_reaction.get(
                            _required_uuid(reaction.id, "LogicalReaction"), []
                        )
                        if participant.side == "product"
                    ],
                    transition_state_geometry_id=transition_by_reaction.get(
                        _required_uuid(reaction.id, "LogicalReaction")
                    ),
                    minimum_activation_gibbs_free_energy_kcal_mol=barriers_by_reaction.get(
                        _required_uuid(reaction.id, "LogicalReaction"), (None, None, None, None)
                    )[0],
                    maximum_activation_gibbs_free_energy_kcal_mol=barriers_by_reaction.get(
                        _required_uuid(reaction.id, "LogicalReaction"), (None, None, None, None)
                    )[1],
                    minimum_reaction_gibbs_free_energy_kcal_mol=barriers_by_reaction.get(
                        _required_uuid(reaction.id, "LogicalReaction"), (None, None, None, None)
                    )[2],
                    maximum_reaction_gibbs_free_energy_kcal_mol=barriers_by_reaction.get(
                        _required_uuid(reaction.id, "LogicalReaction"), (None, None, None, None)
                    )[3],
                    similarity_score=similarity_scores_by_reaction.get(
                        _required_uuid(reaction.id, "LogicalReaction")
                    ),
                )
                for reaction in reactions
            ],
            page=PageInfo(total=int(total), limit=limit, offset=offset),
            mapped_reaction_total=mapped_reaction_total,
            transition_state_total=transition_state_total,
        )

        return await annotate_reaction_compatibility(result)

    @query  # type: ignore[untyped-decorator]
    async def get_logical_reaction(
        cls,
        project_id: UUID,
        logical_reaction_id: UUID,
    ) -> LogicalReactionDetail | None:
        """Get one logical reaction with topology participants and mapped reactions."""

        scope = await query_visibility_scope(project_id=project_id)
        async with session_factory() as session:
            reaction = (
                await session.execute(
                    select(LogicalReaction).where(
                        col(LogicalReaction.id) == logical_reaction_id,
                        logical_reaction_id_is_visible(scope, col(LogicalReaction.id)),
                    )
                )
            ).scalar_one_or_none()
            if reaction is None:
                return None
            participant_rows = [
                (participant, topology)
                for participant, topology in (
                    await session.execute(
                        select(LogicalReactionParticipant, MolecularTopology)
                        .options(defer(cast(Any, MolecularTopology.mol)))
                        .join(
                            MolecularTopology,
                            col(LogicalReactionParticipant.topology_id)
                            == col(MolecularTopology.id),
                        )
                        .where(
                            col(LogicalReactionParticipant.logical_reaction_id)
                            == logical_reaction_id,
                            topology_id_is_visible(
                                scope,
                                col(LogicalReactionParticipant.topology_id),
                            ),
                        )
                        .order_by(
                            col(LogicalReactionParticipant.side),
                            col(LogicalReactionParticipant.participant_index),
                        )
                    )
                ).all()
            ]
            paths = (
                (
                    await session.execute(
                        select(MappedReaction)
                        .where(
                            col(MappedReaction.logical_reaction_id) == logical_reaction_id,
                            mapped_reaction_id_is_visible(scope, col(MappedReaction.id)),
                        )
                        .order_by(col(MappedReaction.created_at), col(MappedReaction.id))
                    )
                )
                .scalars()
                .all()
            )
            path_ids = [path.id for path in paths if path.id is not None]
            profile_bounds_by_mapped_id = await _page_profile_bounds(session, scope, path_ids)
        profile_bounds = [
            profile_bounds_by_mapped_id.get(
                _required_uuid(path.id, "MappedReaction"),
                (None, None, None, None),
            )
            for path in paths
        ]
        path_minima = [bounds[0] for bounds in profile_bounds if bounds[0] is not None]
        path_maxima = [bounds[1] for bounds in profile_bounds if bounds[1] is not None]
        reaction_path_minima = [bounds[2] for bounds in profile_bounds if bounds[2] is not None]
        reaction_path_maxima = [bounds[3] for bounds in profile_bounds if bounds[3] is not None]
        summary = _reaction_summary(
            reaction,
            mapped_reaction_count=len(paths),
            reactant_product_changed=_canonical_reactant_product_changed(participant_rows),
            minimum_activation_gibbs_free_energy_kcal_mol=(
                min(path_minima) if path_minima else None
            ),
            maximum_activation_gibbs_free_energy_kcal_mol=(
                max(path_maxima) if path_maxima else None
            ),
            minimum_reaction_gibbs_free_energy_kcal_mol=(
                min(reaction_path_minima) if reaction_path_minima else None
            ),
            maximum_reaction_gibbs_free_energy_kcal_mol=(
                max(reaction_path_maxima) if reaction_path_maxima else None
            ),
        )
        result = LogicalReactionDetail(
            **summary.model_dump(),
            participants=[
                LogicalReactionParticipantView(
                    id=_required_uuid(participant.id, "LogicalReactionParticipant"),
                    side=_enum_value(participant.side),
                    participant_index=participant.participant_index,
                    role=_enum_value(participant.role) if participant.role is not None else None,
                    topology_id=participant.topology_id,
                    canonical_isomeric_smiles=topology.canonical_isomeric_smiles,
                    stoichiometric_coefficient=participant.stoichiometric_coefficient,
                )
                for participant, topology in participant_rows
            ],
            mapped_reactions=[
                _mapped_reaction_summary(
                    path,
                    reactant_product_changed=summary.reactant_product_changed,
                    thermodynamic_bounds=profile_bounds_by_mapped_id.get(
                        _required_uuid(path.id, "MappedReaction"),
                        (None, None, None, None),
                    ),
                )
                for path in paths
            ],
        )

        return await annotate_reaction_compatibility(result)


class MappedReactionQueryService(UseCaseService):  # type: ignore[misc]
    """Inspect logical mappings, node coordinates, calculation levels, and composites."""

    @query  # type: ignore[untyped-decorator]
    async def list_mapped_reactions(
        cls,
        project_id: UUID,
        logical_reaction_id: UUID | None = None,
        topology_id: UUID | None = None,
        geometry_id: UUID | None = None,
        mapping_hash: str | None = None,
        mapped_reaction_kind: MappedReactionKind | None = None,
        label: str | None = None,
        node_role: str | None = None,
        minimum_transition_state_geometry_count: int | None = None,
        maximum_transition_state_geometry_count: int | None = None,
        minimum_geometry_count: int | None = None,
        maximum_geometry_count: int | None = None,
        created_after: datetime | None = None,
        created_before: datetime | None = None,
        reaction_smarts: str | None = None,
        similarity_reaction_smiles: str | None = None,
        similarity_metric: SimilarityMetric = SimilarityMetric.tanimoto,
        minimum_similarity: float | None = None,
        minimum_activation_gibbs_free_energy_kcal_mol: float | None = None,
        maximum_activation_gibbs_free_energy_kcal_mol: float | None = None,
        minimum_reaction_gibbs_free_energy_kcal_mol: float | None = None,
        maximum_reaction_gibbs_free_energy_kcal_mol: float | None = None,
        reactant_product_changed: bool | None = None,
        limit: PageLimit = 50,
        offset: PageOffset = 0,
        has_compatibility_endpoints: bool | None = None,
        has_single_endpoint_fallback: bool | None = None,
        has_dual_endpoint_fallback: bool | None = None,
    ) -> MappedReactionPage:
        """List mapped paths, including topology and geometry reverse lookups."""

        settings = get_settings()
        enforce_structure_input_budget(
            {
                "reaction_smarts": reaction_smarts,
                "similarity_reaction_smiles": similarity_reaction_smiles,
            },
            maximum_characters=settings.runtime.structure_query_max_characters,
        )
        scope = await query_visibility_scope(project_id=project_id)
        predicates: list[Any] = [mapped_reaction_id_is_visible(scope, col(MappedReaction.id))]
        for field, value in (
            ("has_compatibility_endpoints", has_compatibility_endpoints),
            ("has_single_endpoint_fallback", has_single_endpoint_fallback),
            ("has_dual_endpoint_fallback", has_dual_endpoint_fallback),
        ):
            if value is not None:
                predicates.append(fallback_predicate(field, mapped=True) == value)
        if logical_reaction_id is not None:
            predicates.append(col(MappedReaction.logical_reaction_id) == logical_reaction_id)
        if topology_id is not None and node_role is None:
            # An unqualified topology lookup also includes both reaction sides.
            participant_ids = (
                select(col(MappedReactionParticipant.mapped_reaction_id))
                .join(
                    LogicalReactionParticipant,
                    col(MappedReactionParticipant.logical_reaction_participant_id)
                    == col(LogicalReactionParticipant.id),
                )
                .where(
                    or_(
                        col(MappedReactionParticipant.concrete_topology_id) == topology_id,
                        col(LogicalReactionParticipant.topology_id) == topology_id,
                    )
                )
            )
            ts_ids = _mapped_reaction_ids_for_node(
                scope, node_role="transition_state", topology_id=topology_id
            )
            predicates.append(col(MappedReaction.id).in_(participant_ids.union(ts_ids)))
        if node_role is not None or geometry_id is not None:
            node_ids = _mapped_reaction_ids_for_node(
                scope,
                node_role=node_role,
                topology_id=topology_id if node_role is not None else None,
                geometry_id=geometry_id,
            )
            predicates.append(col(MappedReaction.id).in_(node_ids))
        if mapping_hash is not None:
            predicates.append(col(MappedReaction.mapping_hash) == mapping_hash)
        if mapped_reaction_kind is not None:
            predicates.append(col(MappedReaction.mapped_reaction_kind) == mapped_reaction_kind)
        if label is not None:
            predicates.append(col(MappedReaction.label) == label)
        if reactant_product_changed is not None:
            predicates.append(
                _reaction_topology_changed_expression(
                    reaction_id_column=col(MappedReaction.logical_reaction_id)
                )
                == reactant_product_changed
            )
        _validate_range(
            minimum_activation_gibbs_free_energy_kcal_mol,
            maximum_activation_gibbs_free_energy_kcal_mol,
            minimum_name="minimum_activation_gibbs_free_energy_kcal_mol",
            maximum_name="maximum_activation_gibbs_free_energy_kcal_mol",
        )
        _validate_range(
            minimum_reaction_gibbs_free_energy_kcal_mol,
            maximum_reaction_gibbs_free_energy_kcal_mol,
            minimum_name="minimum_reaction_gibbs_free_energy_kcal_mol",
            maximum_name="maximum_reaction_gibbs_free_energy_kcal_mol",
        )
        if (
            minimum_activation_gibbs_free_energy_kcal_mol is not None
            or maximum_activation_gibbs_free_energy_kcal_mol is not None
            or minimum_reaction_gibbs_free_energy_kcal_mol is not None
            or maximum_reaction_gibbs_free_energy_kcal_mol is not None
        ):
            predicates.append(
                mapped_reaction_has_thermodynamic_profile(
                    scope,
                    col(MappedReaction.id),
                    minimum_activation_gibbs_free_energy_kcal_mol=(
                        minimum_activation_gibbs_free_energy_kcal_mol
                    ),
                    maximum_activation_gibbs_free_energy_kcal_mol=(
                        maximum_activation_gibbs_free_energy_kcal_mol
                    ),
                    minimum_reaction_gibbs_free_energy_kcal_mol=(
                        minimum_reaction_gibbs_free_energy_kcal_mol
                    ),
                    maximum_reaction_gibbs_free_energy_kcal_mol=(
                        maximum_reaction_gibbs_free_energy_kcal_mol
                    ),
                )
            )
        geometry_count = (
            select(func.count())
            .select_from(MappedReactionNodeGeometry)
            .join(
                MappedReactionNode,
                col(MappedReactionNodeGeometry.mapped_reaction_node_id)
                == col(MappedReactionNode.id),
            )
            .where(
                col(MappedReactionNode.mapped_reaction_id) == col(MappedReaction.id),
                geometry_id_is_visible(
                    scope,
                    col(MappedReactionNodeGeometry.geometry_id),
                ),
                geometry_has_thermodynamic_property_predicate(
                    col(MappedReactionNodeGeometry.geometry_id)
                ),
            )
            .correlate(MappedReaction)
            .scalar_subquery()
        )
        transition_state_geometry_count = (
            select(func.count())
            .select_from(MappedReactionNodeGeometry)
            .join(
                MappedReactionNode,
                col(MappedReactionNodeGeometry.mapped_reaction_node_id)
                == col(MappedReactionNode.id),
            )
            .where(
                col(MappedReactionNode.mapped_reaction_id) == col(MappedReaction.id),
                col(MappedReactionNode.role) == "transition_state",
                geometry_id_is_visible(
                    scope,
                    col(MappedReactionNodeGeometry.geometry_id),
                ),
                geometry_has_thermodynamic_property_predicate(
                    col(MappedReactionNodeGeometry.geometry_id)
                ),
            )
            .correlate(MappedReaction)
            .scalar_subquery()
        )
        for minimum, maximum, expression, minimum_name, maximum_name in (
            (
                minimum_transition_state_geometry_count,
                maximum_transition_state_geometry_count,
                transition_state_geometry_count,
                "minimum_transition_state_geometry_count",
                "maximum_transition_state_geometry_count",
            ),
            (
                minimum_geometry_count,
                maximum_geometry_count,
                geometry_count,
                "minimum_geometry_count",
                "maximum_geometry_count",
            ),
        ):
            _validate_range(
                minimum,
                maximum,
                minimum_name=minimum_name,
                maximum_name=maximum_name,
            )
            if minimum is not None:
                predicates.append(expression >= minimum)
            if maximum is not None:
                predicates.append(expression <= maximum)
        _validate_range(
            created_after,
            created_before,
            minimum_name="created_after",
            maximum_name="created_before",
        )
        if created_after is not None:
            predicates.append(col(MappedReaction.created_at) >= created_after)
        if created_before is not None:
            predicates.append(col(MappedReaction.created_at) <= created_before)
        candidate_predicates = list(predicates)
        smarts_match: Any = literal(None)
        if reaction_smarts is not None:
            if rdChemReactions.ReactionFromSmarts(reaction_smarts) is None:
                raise ValueError("reaction_smarts must be a valid reaction SMARTS")
            smarts_query_reaction = reaction_from_smarts(
                cast(CString, sql_cast(reaction_smarts, CString))
            )
            smarts_match = _mapped_reaction_structure_match(smarts_query_reaction)
            predicates.append(smarts_match)
            candidate_predicates.append(smarts_match)

        similarity_score: Any = literal(None)
        similarity_fingerprint: Any | None = None
        similarity_threshold_setting: str | None = None
        stored_fp: Any = cast(Any, col(MappedReaction.reaction_structural_bfp))
        if similarity_reaction_smiles is not None:
            if (
                rdChemReactions.ReactionFromSmarts(
                    similarity_reaction_smiles,
                    useSmiles=True,
                )
                is None
            ):
                raise ValueError("similarity_reaction_smiles must be a valid reaction SMILES")
            similarity_query_reaction = reaction_from_smiles(
                cast(CString, sql_cast(similarity_reaction_smiles, CString))
            )
            similarity_fingerprint = reaction_structural_bfp(
                similarity_query_reaction,
                REACTION_STRUCTURAL_BFP_RADIUS,
            )
            similarity_score = (
                tanimoto_sml(stored_fp, similarity_fingerprint)
                if similarity_metric is SimilarityMetric.tanimoto
                else dice_sml(stored_fp, similarity_fingerprint)
            )
            if minimum_similarity is not None:
                if not 0 < minimum_similarity <= 1:
                    raise ValueError("minimum_similarity must be in (0, 1]")
                threshold_operator = "%" if similarity_metric is SimilarityMetric.tanimoto else "#"
                threshold_predicate = stored_fp.op(threshold_operator)(similarity_fingerprint)
                predicates.append(threshold_predicate)
                candidate_predicates.append(threshold_predicate)
                similarity_threshold_setting = f"rdkit.{similarity_metric}_threshold"
        elif minimum_similarity is not None:
            raise ValueError("minimum_similarity requires similarity_reaction_smiles")
        count_statement = select(func.count()).select_from(MappedReaction).where(*predicates)
        order_by: list[Any] = [
            col(MappedReaction.created_at),
            col(MappedReaction.id),
        ]
        if similarity_fingerprint is not None:
            nearest_operator = "<%>" if similarity_metric is SimilarityMetric.tanimoto else "<#>"
            order_by = [
                stored_fp.op(nearest_operator)(similarity_fingerprint),
                *order_by,
            ]
        statement = (
            select(
                MappedReaction,
                smarts_match.label("reaction_smarts_match"),
                similarity_score.label("similarity_score"),
                _reaction_topology_changed_expression(
                    reaction_id_column=col(MappedReaction.logical_reaction_id)
                ).label("reactant_product_changed"),
            )
            .where(*predicates)
            .order_by(*order_by)
            .offset(offset)
            .limit(limit)
        )
        async with session_factory() as session:
            if similarity_threshold_setting is not None and minimum_similarity is not None:
                await session.exec(
                    sqlmodel_select(
                        func.set_config(
                            similarity_threshold_setting,
                            str(minimum_similarity),
                            True,
                        )
                    )
                )
            if reaction_smarts is not None or minimum_similarity is not None:
                await _enforce_candidate_limit(
                    sqlmodel_select(col(MappedReaction.id))
                    .select_from(MappedReaction)
                    .where(*candidate_predicates),
                    label="reaction structure query",
                    session=session,
                )
            total = int((await session.execute(count_statement)).scalar_one())
            rows = (await session.execute(statement)).all()
            page_mapped_ids = [
                reaction.id for reaction, *_values in rows if reaction.id is not None
            ]
            profile_bounds_by_mapped_id = await _page_profile_bounds(
                session, scope, page_mapped_ids
            )
        result = MappedReactionPage(
            items=[
                _mapped_reaction_summary(
                    reaction,
                    reactant_product_changed=(
                        bool(changed_value) if changed_value is not None else None
                    ),
                    reaction_smarts_match=(
                        bool(smarts_match_value) if smarts_match_value is not None else None
                    ),
                    similarity_score=(
                        float(similarity_score_value)
                        if similarity_score_value is not None
                        else None
                    ),
                    thermodynamic_bounds=profile_bounds_by_mapped_id.get(
                        _required_uuid(reaction.id, "MappedReaction"),
                        (None, None, None, None),
                    ),
                )
                for (
                    reaction,
                    smarts_match_value,
                    similarity_score_value,
                    changed_value,
                ) in rows
            ],
            page=PageInfo(total=total, limit=limit, offset=offset),
        )

        return await annotate_reaction_compatibility(result)

    @query  # type: ignore[untyped-decorator]
    async def get_mapped_reaction(
        cls,
        project_id: UUID,
        mapped_reaction_id: UUID,
    ) -> MappedReactionDetail | None:
        """Get one mapped reaction whose nodes reference Geometry-owned calculations."""

        scope = await query_visibility_scope(project_id=project_id)
        async with session_factory() as session:
            path_row = (
                await session.execute(
                    select(
                        MappedReaction,
                        LogicalReaction,
                        has_unknown_profile_sources(col(MappedReaction.id)),
                    )
                    .join(
                        LogicalReaction,
                        col(MappedReaction.logical_reaction_id) == col(LogicalReaction.id),
                    )
                    .where(
                        col(MappedReaction.id) == mapped_reaction_id,
                        mapped_reaction_id_is_visible(scope, col(MappedReaction.id)),
                    )
                )
            ).first()
            if path_row is None:
                return None
            path, reaction, has_unknown = path_row
            logical_topology = aliased(MolecularTopology)
            concrete_topology = aliased(MolecularTopology)
            participant_rows = (
                await session.execute(
                    select(
                        MappedReactionParticipant,
                        LogicalReactionParticipant,
                        concrete_topology,
                        logical_topology,
                    )
                    .join(
                        LogicalReactionParticipant,
                        col(MappedReactionParticipant.logical_reaction_participant_id)
                        == col(LogicalReactionParticipant.id),
                    )
                    .join(
                        logical_topology,
                        col(LogicalReactionParticipant.topology_id) == col(logical_topology.id),
                    )
                    .outerjoin(
                        concrete_topology,
                        col(MappedReactionParticipant.concrete_topology_id)
                        == col(concrete_topology.id),
                    )
                    .where(
                        col(MappedReactionParticipant.mapped_reaction_id) == mapped_reaction_id,
                        topology_id_is_visible(
                            scope,
                            col(LogicalReactionParticipant.topology_id),
                        ),
                        or_(
                            col(MappedReactionParticipant.concrete_topology_id).is_(None),
                            topology_id_is_visible(
                                scope,
                                col(concrete_topology.id),
                            ),
                        ),
                    )
                    .order_by(
                        col(MappedReactionParticipant.side),
                        col(MappedReactionParticipant.template_index),
                    )
                )
            ).all()
            nodes = (
                (
                    await session.execute(
                        select(MappedReactionNode)
                        .where(
                            col(MappedReactionNode.mapped_reaction_id) == mapped_reaction_id,
                            select(1)
                            .select_from(MappedReactionNodeGeometry)
                            .where(
                                col(MappedReactionNodeGeometry.mapped_reaction_node_id)
                                == col(MappedReactionNode.id),
                                geometry_id_is_visible(
                                    scope,
                                    col(MappedReactionNodeGeometry.geometry_id),
                                ),
                                geometry_has_thermodynamic_property_predicate(
                                    col(MappedReactionNodeGeometry.geometry_id)
                                ),
                            )
                            .exists(),
                        )
                        .order_by(col(MappedReactionNode.node_index))
                    )
                )
                .scalars()
                .all()
            )
            node_ids = [_required_uuid(node.id, "MappedReactionNode") for node in nodes]
            geometry_rows: Sequence[Any] = ()
            if node_ids:
                geometry_rows = (
                    await session.execute(
                        select(
                            MappedReactionNodeGeometry,
                            Geometry,
                            MolecularTopology,
                            MappedReactionParticipant,
                            LogicalReactionParticipant,
                        )
                        .join(
                            Geometry,
                            col(MappedReactionNodeGeometry.geometry_id) == col(Geometry.id),
                        )
                        .join(
                            MolecularTopology,
                            col(Geometry.topology_id) == col(MolecularTopology.id),
                        )
                        .outerjoin(
                            MappedReactionParticipant,
                            col(MappedReactionNodeGeometry.mapped_reaction_participant_id)
                            == col(MappedReactionParticipant.id),
                        )
                        .outerjoin(
                            LogicalReactionParticipant,
                            col(MappedReactionParticipant.logical_reaction_participant_id)
                            == col(LogicalReactionParticipant.id),
                        )
                        .where(
                            col(MappedReactionNodeGeometry.mapped_reaction_node_id).in_(node_ids),
                            geometry_id_is_visible(
                                scope,
                                col(MappedReactionNodeGeometry.geometry_id),
                            ),
                            geometry_has_thermodynamic_property_predicate(
                                col(MappedReactionNodeGeometry.geometry_id)
                            ),
                        )
                        .order_by(
                            col(MappedReactionNodeGeometry.mapped_reaction_node_id),
                            col(MappedReactionNodeGeometry.component_index),
                            col(MappedReactionNodeGeometry.coordinate_index),
                        )
                    )
                ).all()
            node_geometry_ids = [
                _required_uuid(binding.id, "MappedReactionNodeGeometry")
                for binding, _, _, _, _ in geometry_rows
            ]
            geometry_ids = list(
                dict.fromkeys(geometry.id for _, geometry, _, _, _ in geometry_rows)
            )
            calculation_rows: Sequence[Any] = ()
            geometry_mapping_rows: Sequence[MappedReactionNodeGeometryMapping] = ()
            if node_geometry_ids:
                geometry_mapping_rows = (
                    (
                        await session.execute(
                            select(MappedReactionNodeGeometryMapping)
                            .where(
                                col(
                                    MappedReactionNodeGeometryMapping.mapped_reaction_node_geometry_id
                                ).in_(node_geometry_ids)
                            )
                            .order_by(
                                col(
                                    MappedReactionNodeGeometryMapping.mapped_reaction_node_geometry_id
                                )
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
            if geometry_ids:
                calculation_rows = (
                    await session.execute(_geometry_calculations(scope, geometry_ids))
                ).all()
            edges = (
                (
                    await session.execute(
                        select(MappedReactionEdge)
                        .where(
                            col(MappedReactionEdge.mapped_reaction_id) == mapped_reaction_id,
                            col(MappedReactionEdge.source_node_id).in_(node_ids),
                            col(MappedReactionEdge.target_node_id).in_(node_ids),
                            or_(
                                col(MappedReactionEdge.transition_state_node_id).is_(None),
                                col(MappedReactionEdge.transition_state_node_id).in_(node_ids),
                            ),
                        )
                        .order_by(col(MappedReactionEdge.edge_key))
                    )
                )
                .scalars()
                .all()
            )
            profile_bounds_row = (
                await session.execute(
                    select(
                        func.min(
                            col(
                                MappedReactionThermodynamicProfile.activation_gibbs_free_energy_kcal_mol
                            )
                        ),
                        func.max(
                            col(
                                MappedReactionThermodynamicProfile.activation_gibbs_free_energy_kcal_mol
                            )
                        ),
                        func.min(
                            col(
                                MappedReactionThermodynamicProfile.reaction_gibbs_free_energy_kcal_mol
                            )
                        ),
                        func.max(
                            col(
                                MappedReactionThermodynamicProfile.reaction_gibbs_free_energy_kcal_mol
                            )
                        ),
                    )
                    .select_from(MappedReactionThermodynamicProfile)
                    .where(
                        col(MappedReactionThermodynamicProfile.mapped_reaction_id)
                        == mapped_reaction_id,
                        thermodynamic_profile_is_visible(
                            scope,
                            MappedReactionThermodynamicProfile,
                            include_unknown=has_unknown,
                        ),
                    )
                )
            ).one()
            profile_bounds = cast(
                tuple[float | None, float | None, float | None, float | None],
                tuple(float(value) if value is not None else None for value in profile_bounds_row),
            )

        mappings_by_node_geometry: dict[UUID, list[NodeGeometryMappingView]] = {
            node_geometry_id: [] for node_geometry_id in node_geometry_ids
        }
        for mapping in geometry_mapping_rows:
            mappings_by_node_geometry[mapping.mapped_reaction_node_geometry_id].append(
                NodeGeometryMappingView(
                    id=_required_uuid(mapping.id, "MappedReactionNodeGeometryMapping"),
                    geometry_atom_map_numbers=mapping.geometry_atom_map_numbers,
                    mapped_smiles=mapping.mapped_smiles,
                    mapping_method=mapping.mapping_method,
                    mapping_version=mapping.mapping_version,
                    verified=mapping.verified,
                )
            )
        calculations_by_geometry: dict[UUID, list[CalculationFrameSummary]] = {
            geometry_id: [] for geometry_id in geometry_ids
        }
        energy_rows: list[
            tuple[CalculationFrame, CalculationProtocol | None, ThermochemistryResult | None]
        ] = []
        for (
            frame,
            segment,
            revision,
            artifact,
            geometry,
            topology,
            protocol,
            thermochemistry,
        ) in calculation_rows:
            calculations_by_geometry[frame.geometry_id].append(
                _frame_summary(
                    frame,
                    segment,
                    revision,
                    artifact,
                    geometry,
                    topology,
                    protocol,
                )
            )
            energy_rows.append((frame, protocol, thermochemistry))
        energy_composites = geometry_energy_composites(geometry_ids, energy_rows)

        geometry_views_by_node: dict[UUID, list[MappedReactionNodeGeometryView]] = {
            node_id: [] for node_id in node_ids
        }
        primary_composites_by_node: dict[UUID, list[GeometryEnergyComposite]] = {
            node_id: [] for node_id in node_ids
        }
        for (
            node_geometry,
            geometry,
            topology,
            mapped_participant,
            logical_participant,
        ) in geometry_rows:
            node_geometry_id = _required_uuid(
                node_geometry.id,
                "MappedReactionNodeGeometry",
            )
            composite = energy_composites[geometry.id]
            geometry_views_by_node[node_geometry.mapped_reaction_node_id].append(
                MappedReactionNodeGeometryView(
                    id=node_geometry_id,
                    component_key=node_geometry.component_key,
                    component_index=node_geometry.component_index,
                    coordinate_index=node_geometry.coordinate_index,
                    is_primary=node_geometry.is_primary,
                    mapped_reaction_participant_id=(
                        mapped_participant.id if mapped_participant is not None else None
                    ),
                    logical_reaction_participant_id=(
                        logical_participant.id if logical_participant is not None else None
                    ),
                    participant_role=(
                        _enum_value(logical_participant.role)
                        if logical_participant is not None and logical_participant.role is not None
                        else None
                    ),
                    geometry_id=node_geometry.geometry_id,
                    topology_id=geometry.topology_id,
                    canonical_isomeric_smiles=topology.canonical_isomeric_smiles,
                    mappings=mappings_by_node_geometry[node_geometry_id],
                    calculations=calculations_by_geometry[geometry.id],
                    energy_view=composite.view,
                )
            )
            if node_geometry.is_primary:
                primary_composites_by_node[node_geometry.mapped_reaction_node_id].append(composite)
        summary = _mapped_reaction_summary(
            path,
            reactant_product_changed=_canonical_reactant_product_changed(
                [
                    (logical_participant, _logical_topology)
                    for (
                        _mapped_participant,
                        logical_participant,
                        _concrete_topology,
                        _logical_topology,
                    ) in participant_rows
                ]
            ),
            thermodynamic_bounds=profile_bounds,
        )
        result = MappedReactionDetail(
            **summary.model_dump(),
            reaction_key=reaction.reaction_key,
            participants=[
                MappedReactionParticipantView(
                    id=_required_uuid(mapped_participant.id, "MappedReactionParticipant"),
                    logical_reaction_participant_id=logical_participant.id,
                    side=_enum_value(mapped_participant.side),
                    template_index=mapped_participant.template_index,
                    topology_id=(
                        concrete_topology.id
                        if concrete_topology is not None
                        else logical_topology.id
                    ),
                    logical_topology_id=logical_topology.id,
                    atom_map_numbers=mapped_participant.atom_map_numbers,
                    mapped_smiles=mapped_participant.mapped_smiles,
                )
                for (
                    mapped_participant,
                    logical_participant,
                    concrete_topology,
                    logical_topology,
                ) in participant_rows
            ],
            nodes=[
                MappedReactionNodeView(
                    id=_required_uuid(node.id, "MappedReactionNode"),
                    node_key=node.node_key,
                    node_index=node.node_index,
                    role=_enum_value(node.role),
                    geometries=geometry_views_by_node[
                        _required_uuid(node.id, "MappedReactionNode")
                    ],
                    additive_properties=_aggregate_primary_coordinates(
                        primary_composites_by_node[_required_uuid(node.id, "MappedReactionNode")]
                    ),
                )
                for node in nodes
            ],
            edges=[
                MappedReactionEdgeView(
                    id=_required_uuid(edge.id, "MappedReactionEdge"),
                    edge_key=edge.edge_key,
                    source_node_id=edge.source_node_id,
                    target_node_id=edge.target_node_id,
                    transition_state_node_id=edge.transition_state_node_id,
                    edge_kind=_enum_value(edge.edge_kind),
                )
                for edge in edges
            ],
        )

        return await annotate_reaction_compatibility(result)


class CalculationQueryService(UseCaseService):  # type: ignore[misc]
    """Browse calculation frames and normalized MolOP sub-results."""

    @query  # type: ignore[untyped-decorator]
    async def list_calculation_frames(
        cls,
        project_id: UUID,
        artifact_file_id: UUID | None = None,
        geometry_id: UUID | None = None,
        topology_id: UUID | None = None,
        protocol_id: UUID | None = None,
        segment_index: int | None = None,
        frame_index: int | None = None,
        file_frame_index: int | None = None,
        frame_role: FrameRole | None = None,
        scf_status: SCFStatus | None = None,
        optimization_status: OptimizationStatus | None = None,
        charge: int | None = None,
        multiplicity: int | None = None,
        minimum_frequency_count: int | None = None,
        maximum_frequency_count: int | None = None,
        minimum_negative_frequency_count: int | None = None,
        maximum_negative_frequency_count: int | None = None,
        minimum_lowest_frequency_cm1: float | None = None,
        maximum_lowest_frequency_cm1: float | None = None,
        minimum_energy_hartree: float | None = None,
        maximum_energy_hartree: float | None = None,
        has_selected_energy: bool | None = None,
        has_frequencies: bool | None = None,
        limit: PageLimit = 100,
        offset: PageOffset = 0,
    ) -> CalculationFramePage:
        """List frame summaries with composable identity and calculation filters."""

        scope = await query_visibility_scope(project_id=project_id)
        predicates: list[Any] = []
        if artifact_file_id is not None:
            # The query already joins ParseRevision and ArtifactFile.  Keep
            # this as a direct equality instead of an ``IN`` subquery; the
            # latter makes PostgreSQL consider a broad semi-join over every
            # visible frame before applying the requested file filter.
            predicates.append(col(ParseRevision.artifact_file_id) == artifact_file_id)
        if geometry_id is not None:
            predicates.append(col(CalculationFrame.geometry_id) == geometry_id)
        if topology_id is not None:
            geometry_ids = select(col(Geometry.id)).where(col(Geometry.topology_id) == topology_id)
            predicates.append(col(CalculationFrame.geometry_id).in_(geometry_ids))
        if protocol_id is not None:
            segment_ids = select(col(CalculationSegment.id)).where(
                col(CalculationSegment.protocol_id) == protocol_id
            )
            predicates.append(col(CalculationFrame.segment_id).in_(segment_ids))
        if segment_index is not None:
            segment_ids = select(col(CalculationSegment.id)).where(
                col(CalculationSegment.segment_index) == segment_index
            )
            predicates.append(col(CalculationFrame.segment_id).in_(segment_ids))
        for exact_field, exact_value in (
            (CalculationFrame.frame_index, frame_index),
            (CalculationFrame.file_frame_index, file_frame_index),
            (CalculationFrame.charge, charge),
            (CalculationFrame.multiplicity, multiplicity),
        ):
            if exact_value is not None:
                predicates.append(col(exact_field) == exact_value)
        if frame_role is not None:
            predicates.append(col(CalculationFrame.frame_role) == frame_role)
        if scf_status is not None:
            predicates.append(col(CalculationFrame.scf_status) == scf_status)
        if optimization_status is not None:
            predicates.append(col(CalculationFrame.optimization_status) == optimization_status)
        for minimum, maximum, range_field, minimum_name, maximum_name in (
            (
                minimum_frequency_count,
                maximum_frequency_count,
                CalculationFrame.frequency_count,
                "minimum_frequency_count",
                "maximum_frequency_count",
            ),
            (
                minimum_negative_frequency_count,
                maximum_negative_frequency_count,
                CalculationFrame.negative_frequency_count,
                "minimum_negative_frequency_count",
                "maximum_negative_frequency_count",
            ),
            (
                minimum_lowest_frequency_cm1,
                maximum_lowest_frequency_cm1,
                CalculationFrame.lowest_frequency_cm1,
                "minimum_lowest_frequency_cm1",
                "maximum_lowest_frequency_cm1",
            ),
        ):
            _validate_range(
                minimum,
                maximum,
                minimum_name=minimum_name,
                maximum_name=maximum_name,
            )
            if minimum is not None:
                predicates.append(col(range_field) >= minimum)
            if maximum is not None:
                predicates.append(col(range_field) <= maximum)
        if minimum_energy_hartree is not None:
            predicates.append(
                col(CalculationFrame.selected_energy_hartree)
                >= round_energy_hartree(minimum_energy_hartree)
            )
        if maximum_energy_hartree is not None:
            predicates.append(
                col(CalculationFrame.selected_energy_hartree)
                <= round_energy_hartree(maximum_energy_hartree)
            )
        _validate_range(
            minimum_energy_hartree,
            maximum_energy_hartree,
            minimum_name="minimum_energy_hartree",
            maximum_name="maximum_energy_hartree",
        )
        if has_selected_energy is not None:
            energy_column = col(CalculationFrame.selected_energy_hartree)
            predicates.append(
                energy_column.is_not(None) if has_selected_energy else energy_column.is_(None)
            )
        frequency_column = col(CalculationFrame.frequency_count)
        if (
            minimum_negative_frequency_count is not None
            or maximum_negative_frequency_count is not None
        ):
            predicates.append(frequency_column > 0)
        if has_frequencies is not None:
            predicates.append(
                frequency_column > 0
                if has_frequencies
                else or_(frequency_column.is_(None), frequency_column == 0)
            )
        candidates = _frame_candidates(scope, predicates)
        use_counts = scope.uses_project_owned_fast_path and not predicates
        async with session_factory() as session:
            # Counts, filename ranges and page rows must use the same snapshot
            # even as other sessions ingest files.
            await session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
            start = 0
            if use_counts and offset >= _FRAME_SEEK_OFFSET:
                bounds = await session.execute(_frame_page_bounds(scope, offset, limit))
                count, first, last, low, high = bounds.one()
                total = stop = int(count)
                if offset < total:
                    start, stop = int(first), int(last)
                    candidates = candidates.where(
                        col(ArtifactFile.original_filename).between(low, high)
                    )
            else:
                count_statement = (
                    visible_frame_count_statement(scope)
                    if use_counts
                    else select(func.count()).select_from(candidates.subquery())
                )
                total = stop = int((await session.execute(count_statement)).scalar_one())
            rows: Sequence[Any] = []
            if offset < total:
                statement = _frame_page_statement(
                    scope,
                    candidates,
                    single_file=artifact_file_id is not None,
                    total=stop - start,
                    limit=limit,
                    offset=offset - start,
                )
                rows = (await session.execute(statement)).all()
        return CalculationFramePage(
            items=[_frame_summary(*row) for row in rows],
            page=PageInfo(total=total, limit=limit, offset=offset),
        )

    @query  # type: ignore[untyped-decorator]
    async def get_calculation_frame(
        cls,
        project_id: UUID,
        frame_id: UUID,
    ) -> CalculationFrameDetail | None:
        """Get one frame with scalar results and array metadata, excluding array payloads."""

        scope = await query_visibility_scope(project_id=project_id)
        async with session_factory() as session:
            # Each result table is unique on frame_id. Keep collections in
            # separate queries so observations and arrays cannot multiply rows.
            statement = (
                _frame_select()
                .add_columns(MolecularTopologyDerivation)
                .join(
                    MolecularTopologyDerivation,
                    col(MolecularTopologyDerivation.id)
                    == col(CalculationFrame.topology_derivation_id),
                )
                .options(
                    defer(cast(Any, MolecularTopology.mol)),
                    defer(cast(Any, MolecularTopology.morgan_bfp)),
                )
                .where(
                    col(CalculationFrame.id) == frame_id,
                    frame_id_is_visible(scope, col(CalculationFrame.id)),
                    topology_derivation_id_is_visible(scope, col(MolecularTopologyDerivation.id)),
                )
            )
            for result in (
                FrameEnergyResult,
                GeometryOptimizationResult,
                VibrationResult,
                ThermochemistryResult,
                CalculationStatusResult,
            ):
                statement = statement.add_columns(result).outerjoin(
                    result, col(result.frame_id) == col(CalculationFrame.id)
                )
            row = (await session.execute(statement)).one_or_none()
            if row is None:
                return None
            (
                frame,
                segment,
                revision,
                artifact,
                geometry,
                topology,
                protocol,
                topology_derivation,
                energy,
                optimization,
                vibration,
                thermochemistry,
                calculation_status,
            ) = row
            observations: Sequence[EnergyObservation] = ()
            if energy is not None:
                energy_id = _required_uuid(energy.id, "FrameEnergyResult")
                observations = (
                    (
                        await session.execute(
                            select(EnergyObservation)
                            .where(col(EnergyObservation.energy_result_id) == energy_id)
                            .order_by(col(EnergyObservation.observation_index))
                        )
                    )
                    .scalars()
                    .all()
                )
            array_rows = (
                await session.execute(
                    select(ScientificArray, ScientificArrayAssignment)
                    .outerjoin(
                        ScientificArrayAssignment,
                        col(ScientificArrayAssignment.scientific_array_id)
                        == col(ScientificArray.id),
                    )
                    .where(col(ScientificArray.frame_id) == frame_id)
                    .order_by(col(ScientificArray.kind), col(ScientificArray.ordinal))
                )
            ).all()
            endpoint_rows = (
                (
                    await session.execute(
                        select(TransitionStateEndpoint)
                        .where(
                            col(TransitionStateEndpoint.calculation_frame_id) == frame_id,
                            topology_id_is_visible(
                                scope,
                                col(TransitionStateEndpoint.topology_id),
                            ),
                        )
                        .order_by(col(TransitionStateEndpoint.direction))
                    )
                )
                .scalars()
                .all()
            )
            transition_state_mapped_reaction_ids = (
                (
                    await session.execute(
                        select(col(MappedReactionNode.mapped_reaction_id))
                        .join(
                            MappedReactionNodeGeometry,
                            col(MappedReactionNodeGeometry.mapped_reaction_node_id)
                            == col(MappedReactionNode.id),
                        )
                        .where(
                            col(MappedReactionNodeGeometry.geometry_id) == frame.geometry_id,
                            col(MappedReactionNode.role) == "transition_state",
                            mapped_reaction_id_is_visible(
                                scope,
                                col(MappedReactionNode.mapped_reaction_id),
                            ),
                        )
                        .distinct()
                        .order_by(col(MappedReactionNode.mapped_reaction_id))
                    )
                )
                .scalars()
                .all()
            )

        summary = _frame_summary(
            frame,
            segment,
            revision,
            artifact,
            geometry,
            topology,
            protocol,
        )
        return CalculationFrameDetail(
            **summary.model_dump(),
            source_span=(
                SourceSpanView(
                    start_byte=frame.source_start_byte,
                    end_byte=frame.source_end_byte,
                    start_char=frame.source_start_char,
                    end_char=frame.source_end_char,
                    start_line=frame.source_start_line,
                    end_line=frame.source_end_line,
                    block_sha256=frame.source_block_sha256,
                )
                if frame.source_start_byte is not None
                else None
            ),
            parse_completeness=_enum_value(frame.parse_completeness),
            comments=parsed_comments_view(frame.comments),
            geometry_assignment_kind=_enum_value(frame.geometry_assignment_kind),
            observed_coordinate_hash=frame.observed_coordinate_hash,
            observed_to_geometry_atom_indices=frame.observed_to_geometry_atom_indices,
            observed_to_geometry_transform=frame.observed_to_geometry_transform,
            geometry_assignment_rmsd_angstrom=frame.geometry_assignment_rmsd_angstrom,
            geometry_assignment_max_abs_angstrom=(frame.geometry_assignment_max_abs_angstrom),
            geometry_assignment_policy_version=frame.geometry_assignment_policy_version,
            electronic_state_kind=_enum_value(frame.electronic_state_kind),
            electronic_state_index=frame.electronic_state_index,
            topology_derivation=MolecularTopologyDerivationView(
                id=_required_uuid(
                    topology_derivation.id,
                    "MolecularTopologyDerivation",
                ),
                reconstruction_method=topology_derivation.reconstruction_method,
                reconstruction_version=topology_derivation.reconstruction_version,
                reconstruction_metadata_json=json.dumps(
                    topology_derivation.reconstruction_metadata,
                    sort_keys=True,
                    separators=(",", ":"),
                ),
                provenance_schema_version=topology_derivation.provenance_schema_version,
                provenance_hash=topology_derivation.provenance_hash,
            ),
            protocol=(
                CalculationProtocolView(
                    id=_required_uuid(protocol.id, "CalculationProtocol"),
                    qm_software=_enum_value(protocol.qm_software),
                    qm_software_version=protocol.qm_software_version,
                    method_family=protocol.method_family,
                    method=protocol.method,
                    reference_method=protocol.reference_method,
                    functional=protocol.functional,
                    basis_set=protocol.basis_set,
                    auxiliary_basis_set=protocol.auxiliary_basis_set,
                    dispersion_model=protocol.dispersion_model,
                    solvation_model=protocol.solvation_model,
                    solvent=protocol.solvent,
                    task_requests=protocol.task_requests,
                )
                if protocol is not None
                else None
            ),
            energy=(
                FrameEnergyView.model_validate(energy, from_attributes=True)
                if energy is not None
                else None
            ),
            energy_observations=[
                EnergyObservationView(
                    observation_index=observation.observation_index,
                    method=observation.method,
                    quantity_semantics=_enum_value(observation.quantity_semantics),
                    value_hartree=observation.value_hartree,
                    source_label=observation.source_label,
                )
                for observation in observations
            ],
            optimization=(
                GeometryOptimizationView.model_validate(optimization, from_attributes=True)
                if optimization is not None
                else None
            ),
            vibration=(
                VibrationView.model_validate(vibration, from_attributes=True)
                if vibration is not None
                else None
            ),
            transition_state_mapped_reaction_ids=list(transition_state_mapped_reaction_ids),
            transition_state_endpoints=[
                TransitionStateEndpointView(
                    direction=_enum_value(endpoint.direction),
                    topology_id=endpoint.topology_id,
                    charge=endpoint.charge,
                    multiplicity=endpoint.multiplicity,
                    atom_count=endpoint.atom_count,
                    displacement_ratio=endpoint.displacement_ratio,
                    source_coordinate_hash=endpoint.source_coordinate_hash,
                    source_to_topology_atom_indices=(endpoint.source_to_topology_atom_indices),
                    validation_status=endpoint.provenance.get(
                        "validation_status",
                        "strict"
                        if endpoint.provenance.get("method") == "molop.possible_pre_post_ts"
                        else "unknown",
                    ),
                    strict_validation_passed=endpoint.provenance.get(
                        "strict_validation_passed",
                        endpoint.provenance.get("method") == "molop.possible_pre_post_ts",
                    ),
                    provenance_json=json.dumps(endpoint.provenance, ensure_ascii=False),
                )
                for endpoint in endpoint_rows
            ],
            thermochemistry=(
                ThermochemistryView.model_validate(
                    thermochemistry, from_attributes=True
                ).model_copy(
                    update={
                        "derivations_json": json.dumps(thermochemistry.derivations, sort_keys=True)
                    }
                )
                if thermochemistry is not None
                else None
            ),
            calculation_status=(
                CalculationStatusView.model_validate(calculation_status, from_attributes=True)
                if calculation_status is not None
                else None
            ),
            scientific_arrays=[
                ScientificArraySummary(
                    id=_required_uuid(array.id, "ScientificArray"),
                    kind=_enum_value(array.kind),
                    ordinal=array.ordinal,
                    unit=array.unit,
                    dtype=array.dtype,
                    shape=array.shape,
                    array_nbytes=array.array_nbytes,
                    payload_sha256=array.payload_sha256,
                    owner_kind=_array_assignment_owner(assignment)[0],
                    owner_id=_array_assignment_owner(assignment)[1],
                    slot=assignment.slot if assignment is not None else None,
                    slot_ordinal=(assignment.slot_ordinal if assignment is not None else None),
                    metadata_schema_version=array.metadata_schema_version,
                    metadata_json=json.dumps(
                        array.array_metadata or {}, sort_keys=True, allow_nan=False
                    ),
                    source_field=(array.array_metadata or {}).get("source_field"),
                    source_unit=(array.array_metadata or {}).get("source_unit") or array.unit,
                    population_name=_array_population_name(array),
                    population_scheme=(array.array_metadata or {}).get("population_scheme"),
                    population_quantity=(array.array_metadata or {}).get("population_quantity"),
                    population_spin_channel=(array.array_metadata or {}).get(
                        "population_spin_channel"
                    ),
                    population_source_label=(array.array_metadata or {}).get(
                        "population_source_label"
                    ),
                )
                for array, assignment in array_rows
            ],
        )


__all__ = [
    "ArtifactQueryService",
    "CalculationQueryService",
    "MappedReactionQueryService",
    "LogicalReactionQueryService",
    "MolecularTopologyQueryService",
]
