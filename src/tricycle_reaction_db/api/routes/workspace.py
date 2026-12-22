"""Cross-project read views with the same source visibility as each project catalogue."""

from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import String, and_, cast, false, func, literal, or_, select, tuple_
from sqlmodel import col

from tricycle_reaction_db.api.authentication import (
    get_authenticated_principal,
    get_optional_principal,
)
from tricycle_reaction_db.api.routes.auth import _frontend_url
from tricycle_reaction_db.application.dtos import (
    ArtifactPage,
    CalculationFrameSummary,
    GeometryPage,
    LogicalReactionPage,
    MappedReactionThermodynamicStatistics,
    MolecularTopologyFilters,
    ProjectAccessView,
    UploadBatchPage,
)
from tricycle_reaction_db.application.dtos.query_views import TopologyCatalogPage
from tricycle_reaction_db.application.query_cost import QueryBudgetExceeded
from tricycle_reaction_db.application.services.additional_queries import GeometryQueryService
from tricycle_reaction_db.application.services.artifact_counts import (
    artifact_count_expression,
    can_share_artifact_count,
    workspace_artifact_count,
)
from tricycle_reaction_db.application.services.authentication import AuthenticatedPrincipal
from tricycle_reaction_db.application.services.authorization import (
    AuthorizationService,
    ProjectPermission,
)
from tricycle_reaction_db.application.services.calculation_export import (
    Dataset,
    Selection,
    iter_calculation_export,
    selected_owners,
)
from tricycle_reaction_db.application.services.mapped_reaction_geometry_export import (
    iter_mapped_reaction_geometry_export,
)
from tricycle_reaction_db.application.services.queries import (
    ArtifactQueryService,
    LogicalReactionQueryService,
    MolecularTopologyQueryService,
    PageLimit,
    PageOffset,
    _frame_select,
    _frame_summary,
    visible_frame_count_statement,
)
from tricycle_reaction_db.application.services.query_visibility import (
    QueryVisibilityScope,
    logical_reaction_id_is_visible,
    mapped_reaction_id_is_visible,
    visible_calculation_frame_ingestion_predicate,
)
from tricycle_reaction_db.application.services.reaction_thermodynamic_analytics import (
    ReactionThermodynamicAnalyticsService,
)
from tricycle_reaction_db.application.services.units_ts_dataset_export import (
    iter_units_ts_dataset_jsonl,
)
from tricycle_reaction_db.application.services.upload_batches import UploadBatchService
from tricycle_reaction_db.application.services.workspace_frames import (
    FRAME_SEEK_OFFSET,
    frame_page_ranges,
    workspace_frame_count,
)
from tricycle_reaction_db.db.models import (
    ArtifactFile,
    ArtifactIngestion,
    CalculationFrame,
    Geometry,
    LogicalReaction,
    MappedReaction,
    MolecularFormula,
    MolecularTopology,
    MolecularTopologyDerivation,
    ParseRevision,
    ProjectGeometryCatalog,
    ProjectGeometryCatalogCount,
    UploadBatch,
)
from tricycle_reaction_db.db.session import session_factory
from tricycle_reaction_db.domain.enums import (
    ArtifactIngestionStatus,
    ArtifactKind,
    ParseStatus,
    ReactionClass,
    SimilarityMetric,
    StorageStatus,
)

router = APIRouter(prefix="/api/workspace", tags=["workspace"])
Principal = Annotated[AuthenticatedPrincipal, Depends(get_authenticated_principal)]
Reader = Annotated[AuthenticatedPrincipal | None, Depends(get_optional_principal)]
Resource = Literal["artifacts", "frames", "geometries", "topologies", "reactions", "uploads"]


@router.get("/projects")
async def projects(principal: Reader) -> list[ProjectAccessView]:
    """Return catalogue names and permissions without project management metadata."""
    return await AuthorizationService.project_access_views(principal.user_id if principal else None)


async def _scopes(
    principal: AuthenticatedPrincipal | None,
    organization_id: UUID | None,
    permission: ProjectPermission = ProjectPermission.ARTIFACT_READ,
) -> list[QueryVisibilityScope]:
    accesses = await AuthorizationService.project_accesses(principal.user_id if principal else None)
    return [
        QueryVisibilityScope(
            principal=principal,
            permission=permission,
            project_ids=frozenset({pid}),
            requested_project_id=pid,
            requested_project_permitted=True,
        )
        for access in accesses
        if (pid := access.project.id) is not None
        and permission in access.permissions
        and (organization_id is None or access.project.organization_id == organization_id)
    ]


class Source(BaseModel):
    id: UUID
    project_id: UUID
    label: str


class Entry(BaseModel):
    key: str
    sources: list[Source]
    frame: CalculationFrameSummary | None = None


class ReactionCatalogQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")
    profile_level: str | None = None
    topology_id: UUID | None = None
    reaction_key: str | None = None
    label: str | None = None
    reaction_hash: str | None = None
    reaction_class: ReactionClass | None = None
    reaction_smarts: str | None = None
    similarity_reaction_smiles: str | None = None
    similarity_metric: SimilarityMetric = SimilarityMetric.tanimoto
    reactant_mol_block: str | None = None
    product_mol_block: str | None = None
    minimum_activation_gibbs_free_energy_kcal_mol: float | None = None
    maximum_activation_gibbs_free_energy_kcal_mol: float | None = None
    minimum_reaction_gibbs_free_energy_kcal_mol: float | None = None
    maximum_reaction_gibbs_free_energy_kcal_mol: float | None = None
    minimum_mapped_reaction_count: int | None = None
    maximum_mapped_reaction_count: int | None = None
    has_activation_gibbs_free_energy: bool | None = None
    has_reaction_gibbs_free_energy: bool | None = None
    reactant_product_changed: bool | None = None
    has_compatibility_endpoints: bool | None = None
    has_single_endpoint_fallback: bool | None = None
    has_dual_endpoint_fallback: bool | None = None
    created_after: datetime | None = None
    created_before: datetime | None = None
    limit: PageLimit = 50
    offset: PageOffset = 0
    filter_expression: str | None = None
    sort_by: str = "default"
    sort_direction: str = "asc"
    include_totals: bool = True
    totals_only: bool = False


class GeometryCatalogQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")
    topology_id: UUID | None = None
    geometry_hash: str | None = None
    internal_coordinate_hash: str | None = None
    canonicalization_version: str | None = None
    topology_derivation_id: UUID | None = None
    reaction_node_role: str | None = None
    topology_smiles: str | None = None
    topology_mol_block: str | None = None
    topology_smarts: str | None = None
    similarity_smiles: str | None = None
    similarity_metric: SimilarityMetric = SimilarityMetric.tanimoto
    thermodynamic_only: bool = False
    imaginary_frequency_status: str | None = None
    minimum_atom_count: int | None = None
    maximum_atom_count: int | None = None
    limit: PageLimit = 50
    offset: PageOffset = 0
    filter_expression: str | None = None
    sort_by: str = "default"
    sort_direction: str = "asc"


class ArtifactCatalogQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")
    artifact_id: UUID | None = None
    artifact_kind: ArtifactKind | None = None
    content_sha256: str | None = None
    storage_status: StorageStatus | None = None
    ingestion_status: ArtifactIngestionStatus | None = None
    original_filename_contains: str | None = None
    limit: PageLimit = 50
    offset: PageOffset = 0
    sort_by: str = "created_at"
    sort_direction: str = "desc"


class WorkspaceArtifactPage(ArtifactPage):
    sources: dict[str, list[Source]]


async def _catalog_scope(
    principal: Reader, organization_id: UUID | None = None
) -> QueryVisibilityScope:
    return _workspace_scope(principal, await _scopes(principal, organization_id))


def _workspace_scope(
    principal: AuthenticatedPrincipal | None, scopes: list[QueryVisibilityScope]
) -> QueryVisibilityScope:
    return QueryVisibilityScope(
        principal=principal,
        project_ids=frozenset(pid for scope in scopes for pid in scope.project_ids),
        requested_project_permitted=True,
        workspace=True,
    )


CatalogScope = Annotated[QueryVisibilityScope, Depends(_catalog_scope)]


@router.get("/reaction-profile-levels")
async def reaction_profile_levels(
    principal: Reader, organization_id: UUID | None = None, project_id: UUID | None = None
) -> list[str]:
    scopes = await _scopes(principal, organization_id)
    if project_id is not None:
        scopes = [scope for scope in scopes if scope.requested_project_id == project_id]
    if not scopes:
        return []
    scope = scopes[0] if len(scopes) == 1 else _workspace_scope(principal, scopes)
    return await ReactionThermodynamicAnalyticsService.available_levels(scope)


@router.post("/reactions")
async def reactions(query: ReactionCatalogQuery, scope: CatalogScope) -> LogicalReactionPage:
    try:
        return await LogicalReactionQueryService.list_for_scope(scope, **query.model_dump())
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


class TopologyCatalogQuery(MolecularTopologyFilters):
    model_config = ConfigDict(extra="forbid")
    project_id: UUID | None = None
    term: str = Field(default="", max_length=256)
    filter_expression: str | None = Field(default=None, max_length=65_536)
    thermodynamic_only: bool = False
    sort_by: Literal[
        "created_at",
        "hill_formula",
        "geometry_count",
        "thermodynamic_geometry_count",
        "conformer_count",
        "atom_count",
        "heavy_atom_count",
        "formal_charge",
        "similarity",
    ] = "created_at"
    sort_direction: Literal["asc", "desc"] = "desc"
    limit: PageLimit = 24
    offset: PageOffset = 0


@router.post("/topologies")
async def topologies(query: TopologyCatalogQuery, scope: CatalogScope) -> TopologyCatalogPage:
    if query.project_id is not None:
        if query.project_id not in scope.project_ids:
            raise HTTPException(403, "Project is not accessible in this scope")
        scope = replace(scope, project_ids=frozenset({query.project_id}))
    try:
        return await MolecularTopologyQueryService.list_for_scope(
            scope,
            query,
            term=query.term.strip(),
            thermodynamic_only=query.thermodynamic_only,
            filter_expression=query.filter_expression,
            sort_by=query.sort_by,
            sort_direction=query.sort_direction,
            limit=query.limit,
            offset=query.offset,
        )
    except QueryBudgetExceeded:
        raise
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/geometries")
async def geometries(query: GeometryCatalogQuery, scope: CatalogScope) -> GeometryPage:
    try:
        return await GeometryQueryService.list_for_scope(scope, **query.model_dump())
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/artifacts")
async def artifacts(query: ArtifactCatalogQuery, scope: CatalogScope) -> WorkspaceArtifactPage:
    try:
        page = await ArtifactQueryService.list_for_scope(scope, **query.model_dump())
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    sources: dict[str, list[Source]] = {}
    if page.items:
        statement = (
            select(
                col(ArtifactFile.content_sha256),
                col(ArtifactFile.id),
                col(ArtifactFile.project_id),
                col(ArtifactFile.original_filename),
            )
            .where(
                scope.artifact_predicate(),
                col(ArtifactFile.content_sha256).in_([item.content_sha256 for item in page.items]),
            )
            .order_by(col(ArtifactFile.project_id), col(ArtifactFile.id))
        )
        async with session_factory() as session:
            for digest, source_id, owner, filename in await session.execute(statement):
                sources.setdefault(digest, []).append(
                    Source(id=source_id, project_id=owner, label=filename)
                )
    return WorkspaceArtifactPage(items=page.items, page=page.page, sources=sources)


@router.get("/uploads")
async def uploads(
    principal: Principal, scope: CatalogScope, limit: PageLimit = 8, offset: PageOffset = 0
) -> UploadBatchPage:
    return await UploadBatchService.list_batches(
        user_id=principal.user_id, project_id=scope.project_ids, limit=limit, offset=offset
    )


@router.get("/totals")
async def totals(scope: CatalogScope, project_id: UUID | None = None) -> dict[str, int]:
    """Read the five catalogue totals without fetching or sorting any result rows."""
    if project_id is not None:
        if project_id not in scope.project_ids:
            raise HTTPException(403, "Project is not readable in this scope")
        scope = replace(
            scope,
            project_ids=frozenset({project_id}),
            requested_project_id=project_id,
            workspace=False,
        )

    # Single-project counts match the original file and frame lists. Only the
    # cross-project view collapses identical file content and shared parses.
    shared_count = can_share_artifact_count(scope)
    file_count = (
        literal(0)
        if shared_count
        else select(artifact_count_expression(scope))
        .select_from(ArtifactFile)
        .where(scope.artifact_predicate())
        .scalar_subquery()
    )
    geometry_count = (
        select(func.sum(col(ProjectGeometryCatalogCount.geometry_count)))
        .where(scope.owns(col(ProjectGeometryCatalogCount.project_id)))
        .scalar_subquery()
    )
    frame_count = (
        literal(0) if scope.workspace else visible_frame_count_statement(scope).scalar_subquery()
    )
    statement = (
        select(
            func.count(func.distinct(col(MappedReaction.logical_reaction_id))),
            func.count(),
            geometry_count,
            file_count,
            frame_count,
        )
        .select_from(MappedReaction)
        .join(LogicalReaction, col(LogicalReaction.id) == col(MappedReaction.logical_reaction_id))
        .where(
            scope.owns(col(MappedReaction.project_id)),
            col(LogicalReaction.project_id) == col(MappedReaction.project_id),
        )
    )
    async with session_factory() as session:
        if scope.workspace:
            await session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        workspace_files = await workspace_artifact_count(session, scope) if shared_count else None
        logical, mapped, geometries, artifacts, frames = (await session.execute(statement)).one()
        if workspace_files is not None:
            artifacts = workspace_files
        if scope.workspace:
            frames = await workspace_frame_count(session, scope)
    return {
        "reactions": int(logical),
        "mappedReactions": int(mapped),
        "geometries": int(geometries or 0),
        "artifacts": int(artifacts or 0),
        "frames": int(frames or 0),
    }


LookupResource = Literal[
    "artifacts", "frames", "geometries", "topologies", "reactions", "uploads", "mapped-reactions"
]


def _entries(
    resource: LookupResource,
    scopes: list[QueryVisibilityScope],
    principal: AuthenticatedPrincipal | None,
) -> Any:
    def projection(key: Any, model: Any, label: Any, owner: Any) -> Any:
        return select(
            cast(key, String).label("key"),
            col(model.id).label("id"),
            owner.label("project_id"),
            label.label("label"),
        ).select_from(model)

    owner = col(ArtifactFile.project_id)
    project_ids = [s.requested_project_id for s in scopes]
    if resource == "artifacts":
        return projection(
            col(ArtifactFile.content_sha256),
            ArtifactFile,
            col(ArtifactFile.original_filename),
            owner,
        ).where(owner.in_(project_ids), col(ArtifactFile.storage_status) != StorageStatus.RETIRED)
    if resource == "frames":
        key = func.concat(
            func.coalesce(col(ParseRevision.shared_result_id), cast(col(ParseRevision.id), String)),
            "/",
            col(CalculationFrame.file_frame_index),
        )
        label = func.concat(
            col(ArtifactFile.original_filename), " · ", col(CalculationFrame.file_frame_index)
        )
        # Check each frame against its own project, successful source and local
        # geometry/derivation in one join, independent of the number of memberships.
        return (
            projection(key, CalculationFrame, label, owner)
            .add_columns(
                col(ParseRevision.shared_result_id).label("shared"),
                col(CalculationFrame.file_frame_index).label("position"),
            )
            .join(ParseRevision, col(ParseRevision.id) == col(CalculationFrame.parse_revision_id))
            .join(ArtifactFile, col(ArtifactFile.id) == col(ParseRevision.artifact_file_id))
            .join(
                ArtifactIngestion, col(ArtifactIngestion.artifact_file_id) == col(ArtifactFile.id)
            )
            .join(Geometry, col(Geometry.id) == col(CalculationFrame.geometry_id))
            .join(
                MolecularTopologyDerivation,
                col(MolecularTopologyDerivation.id) == col(CalculationFrame.topology_derivation_id),
            )
            .where(
                owner.in_(project_ids),
                col(ArtifactFile.storage_status) != StorageStatus.RETIRED,
                col(ParseRevision.status) == ParseStatus.SUCCEEDED,
                col(Geometry.project_id) == owner,
                col(MolecularTopologyDerivation.project_id) == owner,
                visible_calculation_frame_ingestion_predicate(),
            )
        )
    if resource == "uploads":
        if principal is None:
            raise HTTPException(401, "authentication required")
        return projection(
            col(UploadBatch.id),
            UploadBatch,
            func.concat(col(UploadBatch.status), " · ", col(UploadBatch.total_count)),
            col(UploadBatch.project_id),
        ).where(
            col(UploadBatch.created_by_user_id) == principal.user_id,
            col(UploadBatch.project_id).in_(project_ids),
        )
    if resource in {"geometries", "topologies"}:
        # Each scope here is an authorized project. Check the entire owner chain
        # once per record, including the project catalog for sourced geometries.
        topology_owner = col(MolecularTopology.project_id)
        if resource == "geometries":
            geometry_owner = col(Geometry.project_id)
            query = (
                projection(col(Geometry.id), Geometry, col(Geometry.geometry_hash), geometry_owner)
                .join(
                    ProjectGeometryCatalog,
                    and_(
                        col(ProjectGeometryCatalog.geometry_id) == col(Geometry.id),
                        col(ProjectGeometryCatalog.project_id) == geometry_owner,
                    ),
                )
                .join(
                    MolecularTopology,
                    and_(
                        col(MolecularTopology.id) == col(Geometry.topology_id),
                        topology_owner == geometry_owner,
                    ),
                )
            )
        else:
            topology_label = func.coalesce(
                col(MolecularTopology.canonical_isomeric_smiles), col(MolecularTopology.graph_hash)
            )
            query = projection(
                col(MolecularTopology.id), MolecularTopology, topology_label, topology_owner
            ).where(col(MolecularTopology.retired_at).is_(None))
        return query.join(
            MolecularFormula,
            and_(
                col(MolecularFormula.id) == col(MolecularTopology.formula_id),
                col(MolecularFormula.project_id) == topology_owner,
            ),
        ).where(topology_owner.in_(project_ids))
    models: dict[str, tuple[Any, Any, Any]] = {
        "mapped-reactions": (
            MappedReaction,
            func.coalesce(col(MappedReaction.label), col(MappedReaction.mapped_reaction_key)),
            mapped_reaction_id_is_visible,
        ),
        "reactions": (
            LogicalReaction,
            func.coalesce(col(LogicalReaction.label), col(LogicalReaction.reaction_key)),
            logical_reaction_id_is_visible,
        ),
    }
    model, display_label, visible = models[resource]
    return projection(col(model.id), model, display_label, col(model.project_id)).where(
        or_(false(), *(visible(s, col(model.id)) for s in scopes))
    )


@router.get("/catalog/{resource}")
async def catalog(
    resource: Resource,
    principal: Reader,
    organization_id: UUID | None = None,
    search: Annotated[str, Query(max_length=256)] = "",
    include_frames: bool = False,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[Entry]:
    scopes = await _scopes(principal, organization_id)
    if not scopes:
        return []
    entries = _entries(resource, scopes, principal).cte("visible_entries")
    entries = entries.prefix_with("NOT MATERIALIZED")
    match = entries.c.label.icontains(search, autoescape=True) | entries.c.key.icontains(
        search, autoescape=True
    )
    ordered_frame_keys: list[str] = []
    async with session_factory() as session:
        if resource == "artifacts":
            keys = select(entries.c.key).group_by(entries.c.key)
            if search:
                keys = keys.where(match)
            page = keys.order_by(entries.c.key).offset(offset).limit(limit).subquery()
            rows = select(entries).join(page, page.c.key == entries.c.key)
            rows = rows.order_by(entries.c.key, entries.c.project_id, entries.c.id)
        elif resource == "frames":
            # Page representatives by the first visible frame ID. Indexed lookups
            # on (revision, file_frame_index) can then expand just those groups.
            await session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
            alias = entries.alias("alias")
            same_frame = and_(
                alias.c.shared == entries.c.shared, alias.c.position == entries.c.position
            )
            prior = select(1).select_from(alias).where(same_frame, alias.c.id < entries.c.id)
            candidates = select(entries).where(~prior.exists())
            if search:
                other_match = (
                    select(1)
                    .select_from(alias)
                    .where(same_frame, alias.c.label.icontains(search, autoescape=True))
                )
                candidates = candidates.where(match | other_match.exists())
            if search or offset >= FRAME_SEEK_OFFSET:
                ranges, offset = await frame_page_ranges(
                    session,
                    _workspace_scope(principal, scopes),
                    search,
                    offset,
                    limit,
                )
                if not ranges:
                    return []
                # Restrict only representatives. Earlier duplicates and other
                # project sources can be in any bucket, including hidden gaps.
                candidates = candidates.where(
                    or_(*(entries.c.id.between(low, high) for low, high in ranges))
                )
            page_rows = (
                (
                    await session.execute(
                        candidates.order_by(entries.c.id).offset(offset).limit(limit)
                    )
                )
                .mappings()
                .all()
            )
            if not page_rows:
                return []
            ordered_frame_keys = [row["key"] for row in page_rows]
            shared = [(row["shared"], row["position"]) for row in page_rows if row["shared"]]
            singles = [row["id"] for row in page_rows if not row["shared"]]
            rows = (
                select(entries)
                .where(
                    tuple_(entries.c.shared, entries.c.position).in_(shared)
                    | entries.c.id.in_(singles)
                )
                .order_by(entries.c.project_id, entries.c.id)
            )
        else:
            # These records already have one project owner. Paginate their indexed
            # native IDs before formatting a wire key or retrieving the next page.
            rows = select(entries)
            if search:
                rows = rows.where(match)
            rows = rows.order_by(entries.c.id).offset(offset).limit(limit)
        results = (await session.execute(rows)).mappings().all()
        groups: dict[str, Entry] = {}
        for r in results:
            groups.setdefault(r["key"], Entry(key=r["key"], sources=[])).sources.append(
                Source.model_validate(r)
            )
        if resource == "frames":
            ordered = [groups[key] for key in ordered_frame_keys if key in groups]
            if include_frames and ordered:
                representatives = {entry.sources[0].id: entry for entry in ordered}
                details = await session.execute(
                    _frame_select(lightweight=True).where(
                        col(CalculationFrame.id).in_(representatives.keys()),
                        col(ArtifactFile.project_id).in_([s.requested_project_id for s in scopes]),
                    )
                )
                for row in details:
                    frame = _frame_summary(*row)
                    representatives[frame.id].frame = frame
            return ordered
        return list(groups.values())


@router.get("/sources/{resource}/{record_id}")
async def sources(
    resource: LookupResource,
    record_id: UUID,
    principal: Reader,
    organization_id: UUID | None = None,
) -> list[Source]:
    scopes = await _scopes(principal, organization_id)
    if not scopes:
        return []
    visible = _entries(resource, scopes, principal).subquery()
    async with session_factory() as session:
        target = select(visible).where(visible.c.id == record_id)
        if resource in {"artifacts", "frames"}:
            record = (await session.execute(target)).mappings().one_or_none()
            if record is None:
                return []
            if resource == "artifacts":
                target = select(visible).where(visible.c.key == record["key"])
            elif record["shared"]:
                target = select(visible).where(
                    visible.c.shared == record["shared"], visible.c.position == record["position"]
                )
        rows = await session.execute(target.order_by(visible.c.project_id, visible.c.id))
        return [Source.model_validate(row) for row in rows.mappings()]


class AnalyticsFilter(BaseModel):
    model_config = ConfigDict(extra="forbid")
    profile_level: str | None = None
    organization_id: UUID | None = None
    filter_expression: str | None = None
    has_activation_gibbs_free_energy: bool | None = None
    has_reaction_gibbs_free_energy: bool | None = None


@router.post("/statistics")
async def statistics(
    query: AnalyticsFilter, principal: Reader
) -> MappedReactionThermodynamicStatistics:
    scopes = await _scopes(principal, query.organization_id)
    try:
        return await ReactionThermodynamicAnalyticsService.scoped_statistics(
            scopes, **query.model_dump(exclude={"organization_id"})
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/export.csv", response_class=StreamingResponse)
async def export(
    query: AnalyticsFilter, principal: Principal, request: Request
) -> StreamingResponse:
    scopes = await _scopes(principal, query.organization_id, ProjectPermission.ARTIFACT_DOWNLOAD)
    streams = []
    try:
        for scope in scopes:
            if scope.requested_project_id is not None:
                stream = await ReactionThermodynamicAnalyticsService.export_csv(
                    scope.requested_project_id,
                    frontend_base_url=_frontend_url("/", request),
                    **query.model_dump(exclude={"organization_id"}),
                )
                streams.append((scope.requested_project_id, stream))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc

    async def rows() -> AsyncIterator[str]:
        yield "project_id," + ReactionThermodynamicAnalyticsService.csv_header()
        for project_id, stream in streams:
            await anext(stream)
            async for row in stream:
                yield f"{project_id},{row}"

    return StreamingResponse(
        rows(), media_type="text/csv", headers={"Cache-Control": "private, no-store"}
    )


@router.get("/export/{dataset}.jsonl", response_class=StreamingResponse)
async def export_jsonl(
    dataset: Literal["units", "geometries"],
    principal: Principal,
    organization_id: UUID | None = None,
) -> StreamingResponse:
    scopes = await _scopes(principal, organization_id, ProjectPermission.ARTIFACT_DOWNLOAD)
    exporter = (
        iter_units_ts_dataset_jsonl if dataset == "units" else iter_mapped_reaction_geometry_export
    )

    async def lines() -> AsyncIterator[bytes]:
        for scope in scopes:
            owner = scope.requested_project_id
            if owner is not None:
                async for line in exporter(owner):
                    # Both exporters yield complete JSON objects. Add provenance while
                    # preserving the original numeric precision and atom-map ordering.
                    yield b'{"project_id":"' + str(owner).encode("ascii") + b'",' + line[1:]

    return StreamingResponse(
        lines(),
        media_type="application/x-ndjson",
        headers={
            "Content-Disposition": f'attachment; filename="{dataset}.jsonl"',
            "Cache-Control": "private, no-store",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/calculations.jsonl", response_class=StreamingResponse)
async def calculation_export(
    principal: Principal,
    dataset: Annotated[Dataset, Form()],
    selection: Annotated[Selection, Form()],
    record_ids: Annotated[list[UUID] | None, Form(max_length=500)] = None,
    project_id: Annotated[UUID | None, Form()] = None,
    organization_id: Annotated[UUID | None, Form()] = None,
) -> StreamingResponse:
    """Export selected files, their frames, selected frames or a full download scope."""
    if (selection == "scope") == bool(record_ids) or (dataset == "files" and selection == "frames"):
        raise HTTPException(422, "Invalid export selection")
    permission = ProjectPermission.ARTIFACT_DOWNLOAD
    scopes = await _scopes(principal, organization_id, permission)
    if project_id is not None:
        scopes = [s for s in scopes if s.requested_project_id == project_id]
    if not scopes:
        raise HTTPException(403, "No download permission in the requested scope")
    owners: dict[UUID, list[UUID]] = {}
    if record_ids:
        workspace = QueryVisibilityScope(
            principal=principal,
            permission=permission,
            workspace=True,
            requested_project_permitted=True,
            project_ids=frozenset(pid for scope in scopes for pid in scope.project_ids),
        )
        try:
            owners = await selected_owners(workspace, selection, record_ids)
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from exc

    async def lines() -> AsyncIterator[bytes]:
        for scope in scopes:
            owner = scope.requested_project_id
            if owner is None or (selection != "scope" and owner not in owners):
                continue
            async for line in iter_calculation_export(
                scope, dataset, selection, owners.get(owner, [])
            ):
                yield line

    return StreamingResponse(
        lines(),
        media_type="application/x-ndjson",
        headers={
            "Content-Disposition": f'attachment; filename="calculation-{dataset}.jsonl"',
            "Cache-Control": "private, no-store",
            "X-Accel-Buffering": "no",
        },
    )
