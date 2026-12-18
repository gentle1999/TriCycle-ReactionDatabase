"""Stream structured file and frame metadata without fetching scientific arrays."""

import json
from collections.abc import AsyncIterator, Sequence
from typing import Any, Literal, cast
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import joinedload, undefer
from sqlmodel import col

from tricycle_reaction_db.application.dtos.query_views import (
    CalculationStatusView,
    FrameEnergyView,
    GeometryOptimizationView,
    QueryView,
    ThermochemistryView,
    VibrationView,
)
from tricycle_reaction_db.application.services.additional_queries import (
    _parse_revision_summary,
    _protocol_view,
    _revision_protocols,
)
from tricycle_reaction_db.application.services.queries import (
    _artifact_summary,
    _frame_candidates,
    _frame_select,
    _frame_summary,
)
from tricycle_reaction_db.application.services.query_visibility import QueryVisibilityScope
from tricycle_reaction_db.db.models import (
    ArtifactFile,
    CalculationFrame,
    CalculationProtocol,
    CalculationStatusResult,
    FrameEnergyResult,
    GeometryOptimizationResult,
    ParseRevision,
    ThermochemistryResult,
    VibrationResult,
)
from tricycle_reaction_db.db.session import session_factory

Dataset = Literal["files", "frames"]
Selection = Literal["scope", "files", "frames"]
_PAGE_SIZE = 256


async def selected_owners(
    scope: QueryVisibilityScope, selection: Selection, ids: Sequence[UUID]
) -> dict[UUID, list[UUID]]:
    """Check the complete selection before sending any response bytes."""
    if selection == "frames":
        statement = _frame_candidates(scope, [col(CalculationFrame.id).in_(ids)]).add_columns(
            col(ArtifactFile.project_id)
        )
    else:
        statement = select(col(ArtifactFile.id), col(ArtifactFile.project_id)).where(
            scope.derived_artifact_predicate(), col(ArtifactFile.id).in_(ids)
        )
    async with session_factory() as session:
        rows = (await session.execute(statement)).all()
    if len(rows) != len(set(ids)):
        raise PermissionError("Selection includes missing or inaccessible records")
    owners: dict[UUID, list[UUID]] = {}
    for record_id, project_id in rows:
        owners.setdefault(project_id, []).append(record_id)
    return owners


def _files(scope: QueryVisibilityScope, ids: Sequence[UUID]) -> Any:
    assert scope.requested_project_id is not None
    latest = (
        select(col(ParseRevision.id))
        .where(col(ParseRevision.artifact_file_id) == col(ArtifactFile.id))
        .order_by(col(ParseRevision.revision_number).desc(), col(ParseRevision.id).desc())
        .limit(1)
        .correlate(ArtifactFile)
        .scalar_subquery()
    )
    statement = (
        select(ArtifactFile, ParseRevision)
        .outerjoin(ParseRevision, col(ParseRevision.id) == latest)
        .options(
            joinedload(cast(Any, ArtifactFile.ingestion)),
            _revision_protocols(scope.requested_project_id),
        )
        .where(scope.derived_artifact_predicate())
    )
    return statement.where(col(ArtifactFile.id).in_(ids)) if ids else statement


def _file_record(artifact: ArtifactFile, revision: ParseRevision | None) -> dict[str, Any]:
    record = _artifact_summary(
        artifact, running_time_seconds=revision.running_time_seconds if revision else None
    ).model_dump(mode="json")
    record["latest_revision"] = (
        _parse_revision_summary(revision, include_protocols=True).model_dump(mode="json")
        if revision
        else None
    )
    return record


_RESULTS: tuple[tuple[str, Any, type[QueryView]], ...] = (
    ("energy", FrameEnergyResult, FrameEnergyView),
    ("optimization", GeometryOptimizationResult, GeometryOptimizationView),
    ("vibration", VibrationResult, VibrationView),
    ("thermochemistry", ThermochemistryResult, ThermochemistryView),
    ("calculation_status", CalculationStatusResult, CalculationStatusView),
)


def _frames(scope: QueryVisibilityScope, selection: Selection, ids: Sequence[UUID]) -> Any:
    predicates = []
    if selection == "files":
        predicates.append(col(ParseRevision.artifact_file_id).in_(ids))
    elif selection == "frames":
        predicates.append(col(CalculationFrame.id).in_(ids))
    return _frame_candidates(scope, predicates)


def _frame_page(candidates: Any) -> Any:
    # Limit narrow, authorized IDs before joining scalar results. Each result
    # table has at most one row per frame.
    statement = (
        _frame_select(lightweight=True)
        .where(col(CalculationFrame.id).in_(candidates))
        .options(
            undefer(cast(Any, CalculationProtocol.qm_software)),
            undefer(cast(Any, CalculationProtocol.qm_software_version)),
            undefer(cast(Any, CalculationProtocol.task_requests)),
            undefer(cast(Any, CalculationFrame.lowest_frequency_cm1)),
        )
    )
    for _, model, _view in _RESULTS:
        statement = statement.add_columns(model).outerjoin(
            model, col(model.frame_id) == col(CalculationFrame.id)
        )
    return statement.order_by(col(CalculationFrame.id))


def _frame_record(project_id: UUID, row: Any) -> dict[str, Any]:
    frame, segment, revision, artifact, geometry, topology, protocol, *results = row
    record = _frame_summary(
        frame, segment, revision, artifact, geometry, topology, protocol
    ).model_dump(mode="json")
    record["project_id"] = str(project_id)
    record["protocol"] = _protocol_view(protocol).model_dump(mode="json") if protocol else None
    record["lowest_frequency_cm1"] = frame.lowest_frequency_cm1
    for (name, _, view), result in zip(_RESULTS, results, strict=True):
        if result is None or (name == "vibration" and not frame.frequency_count):
            record[name] = None
            continue
        values = view.model_validate(result, from_attributes=True).model_dump(mode="json")
        if name == "thermochemistry":
            values["derivations_json"] = json.dumps(result.derivations, sort_keys=True)
        record[name] = values
    return record


async def iter_calculation_export(
    scope: QueryVisibilityScope, dataset: Dataset, selection: Selection, ids: Sequence[UUID]
) -> AsyncIterator[bytes]:
    """Keep no database connection open while a client receives each page."""
    owner = scope.requested_project_id
    assert owner is not None
    if selection != "scope" and not ids:
        raise ValueError("Empty selection")
    files = dataset == "files"
    key = col(ArtifactFile.id) if files else col(CalculationFrame.id)
    base = _files(scope, ids) if files else _frames(scope, selection, ids)
    after = None
    while True:
        page = base.order_by(key).limit(_PAGE_SIZE)
        if after is not None:
            page = page.where(key > after)
        async with session_factory() as session:
            rows = (await session.execute(page if files else _frame_page(page))).all()
        if not rows:
            return
        for row in rows:
            record = _file_record(*row) if files else _frame_record(owner, row)
            yield (
                json.dumps(record, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
                + "\n"
            ).encode()
        if len(rows) < _PAGE_SIZE:
            return
        after = rows[-1][0].id
