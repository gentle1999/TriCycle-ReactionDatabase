"""Prometheus endpoint for private monitoring networks."""

from typing import Any, cast

from fastapi import APIRouter, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from tricycle_reaction_db.core.observability import (
    ARTIFACT_INGESTION_ROWS,
    ARTIFACT_STORAGE_ROWS,
    DATABASE_POOL_CONNECTIONS,
    DATABASE_SERVICE_CONNECTIONS,
    METRICS_COLLECTION_FAILURES,
    WORKER_QUEUE_AGE,
    WORKER_QUEUE_ROWS,
)
from tricycle_reaction_db.db.session import engine, session_factory
from tricycle_reaction_db.domain.enums import ArtifactIngestionStatus, StorageStatus

router = APIRouter(prefix="/internal", include_in_schema=False)

_SERVICES = (
    "tricycle-api",
    "tricycle-upload-worker",
    "tricycle-profile-refresh-worker",
    "tricycle-topology-retirement-worker",
    "tricycle-units-ts-dataset-worker",
)

# Topology retirement scans a cursor rather than consuming a durable queue.
# Count only the active states, keeping terminal history out of these scans.
_QUEUE_METRICS = text(
    """
    WITH jobs(queue, processing, ready_at, lease_until) AS (
        SELECT 'upload', i.status = 'processing', i.updated_at, i.worker_lease_expires_at
        FROM upload_batch_item i JOIN upload_batch b ON b.id = i.batch_id
        WHERE (i.status = 'staged' AND b.status = 'active') OR i.status = 'processing'
        UNION ALL
        SELECT 'profile', status = 'processing', available_at, lease_expires_at
        FROM mapped_reaction_thermodynamic_profile_refresh_job
        UNION ALL
        SELECT 'units', status = 'processing', available_at, lease_expires_at
        FROM units_ts_dataset_export_job
        WHERE (status = 'pending' AND expires_at > now()) OR status = 'processing'
    )
    SELECT queue,
           count(*) FILTER (WHERE NOT processing AND ready_at <= now()),
           count(*) FILTER (WHERE processing),
           count(*) FILTER (WHERE processing AND (lease_until IS NULL OR lease_until <= now())),
           extract(epoch FROM now() - min(ready_at)
                   FILTER (WHERE NOT processing AND ready_at <= now()))
    FROM jobs GROUP BY queue
    """
)


def _refresh_pool_metrics() -> None:
    pool: Any = engine.sync_engine.pool
    for state, method_name in (
        ("checked_in", "checkedin"),
        ("checked_out", "checkedout"),
        ("overflow", "overflow"),
        ("size", "size"),
    ):
        method = getattr(pool, method_name, None)
        if callable(method):
            value = cast(int, method())
            DATABASE_POOL_CONNECTIONS.labels(state=state).set(float(max(0, value)))


async def _refresh_database_row_metrics() -> None:
    for storage_status in StorageStatus:
        ARTIFACT_STORAGE_ROWS.labels(status=storage_status.value).set(0)
    for ingestion_status in ArtifactIngestionStatus:
        ARTIFACT_INGESTION_ROWS.labels(status=ingestion_status.value).set(0)

    try:
        async with session_factory() as session:
            storage_rows = await session.execute(
                text("SELECT storage_status, COUNT(*) FROM artifact_file GROUP BY storage_status")
            )
            ingestion_rows = await session.execute(
                text("SELECT status, COUNT(*) FROM artifact_ingestion GROUP BY status")
            )
            queues = await session.execute(_QUEUE_METRICS)
            services = await session.execute(
                text(
                    """
                    SELECT application_name, count(*), count(*) FILTER (WHERE state = 'active')
                    FROM pg_stat_activity
                    WHERE datname = current_database() AND application_name = ANY(:services)
                    GROUP BY application_name
                    """
                ),
                {"services": list(_SERVICES)},
            )
    except SQLAlchemyError:
        METRICS_COLLECTION_FAILURES.labels(component="database").inc()
        return

    for storage_status, count in storage_rows:
        ARTIFACT_STORAGE_ROWS.labels(status=str(storage_status)).set(float(count))
    for ingestion_status, count in ingestion_rows:
        ARTIFACT_INGESTION_ROWS.labels(status=str(ingestion_status)).set(float(count))
    by_queue = {row[0]: row[1:] for row in queues}
    for queue in ("upload", "profile", "units"):
        ready, processing, expired, age = by_queue.get(queue, (0, 0, 0, 0))
        WORKER_QUEUE_ROWS.labels(queue=queue, state="ready").set(ready)
        WORKER_QUEUE_ROWS.labels(queue=queue, state="processing").set(processing)
        WORKER_QUEUE_ROWS.labels(queue=queue, state="expired_lease").set(expired)
        WORKER_QUEUE_AGE.labels(queue=queue).set(float(age or 0))
    by_service = {row[0]: row[1:] for row in services}
    for service in _SERVICES:
        total, active = by_service.get(service, (0, 0))
        DATABASE_SERVICE_CONNECTIONS.labels(service=service, state="active").set(active)
        DATABASE_SERVICE_CONNECTIONS.labels(service=service, state="inactive").set(total - active)


@router.get("/metrics")
async def prometheus_metrics() -> Response:
    _refresh_pool_metrics()
    await _refresh_database_row_metrics()
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)


__all__ = ["router"]
