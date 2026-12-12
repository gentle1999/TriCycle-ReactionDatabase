import asyncio
import gzip
import os
from dataclasses import replace
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlmodel import Session, select

from tricycle_reaction_db.application.dtos import ArtifactFileRecord
from tricycle_reaction_db.application.services import artifact_uploads as uploads
from tricycle_reaction_db.application.services import shared_parse
from tricycle_reaction_db.application.services.catalog import persist_artifact_file
from tricycle_reaction_db.application.services.shared_parse import input_key
from tricycle_reaction_db.db.models import ParseRevision, Project
from tricycle_reaction_db.db.session import session_factory
from tricycle_reaction_db.domain.enums import ArtifactKind, ArtifactVisibility, StorageStatus
from tricycle_reaction_db.domain.identity import DEVELOPMENT_USER_ID, SYSTEM_PROJECT_ID

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.getenv("TRICYCLE_RUN_DATABASE_TESTS") != "1", reason="requires database"),
]


@pytest.mark.asyncio
async def test_concurrent_projects_reuse_one_parse_and_preserve_project_frames(monkeypatch):
    path = next((Path(__file__).parents[1] / "fixtures/da_bench_minimal").rglob("*ts*.log.gz"))
    payload = gzip.compress(gzip.decompress(path.read_bytes()) + f"\n{uuid4()}\n".encode())
    digest = sha256(payload).hexdigest()
    key = input_key(digest, "first.log", uploads.MOLOP_PARSE_OPTIONS)
    with monkeypatch.context() as previous:
        previous.setattr(shared_parse, "MOLOP_MAPPING_VERSION", "molop-calculation-mapping-v3")
        assert key != input_key(digest, "first.log", uploads.MOLOP_PARSE_OPTIONS)
    changed = replace(uploads.MOLOP_PARSE_OPTIONS, only_last_frame=True)
    assert key != input_key(digest, "second.log", changed)
    calls = 0
    original = uploads._run_molop_file_pipeline

    async def parse(*args, **kwargs):
        nonlocal calls
        calls += 1
        return await original(*args, **kwargs)

    monkeypatch.setattr(uploads, "_run_molop_file_pipeline", parse)
    try:
        results = await asyncio.gather(
            *(
                uploads._shared_molop_pipeline(payload, name, artifact_sha256=digest)
                for name in ("first.log.gz", "second.log")
            )
        )
        assert calls == 1
        assert sum(p.file_evidence is not None for p in results) == 1
        assert results[0].record_sha256 == results[1].record_sha256
        now = datetime.now(UTC)

        def persist_both(session: Session) -> None:
            parent = session.get(Project, SYSTEM_PROJECT_ID)
            frames = []
            for index, parsed in enumerate(results):
                owner = Project(
                    organization_id=parent.organization_id,
                    slug=f"reuse-{uuid4().hex}",
                    name=f"Project {index}",
                    owner_user_id=DEVELOPMENT_USER_ID,
                )
                session.add(owner)
                session.flush()
                artifact = persist_artifact_file(
                    session,
                    ArtifactFileRecord(
                        project_id=owner.id,
                        created_by_user_id=DEVELOPMENT_USER_ID,
                        visibility=ArtifactVisibility.PROJECT,
                        bucket="fixture",
                        object_key=digest,
                        content_sha256=digest,
                        size_bytes=len(payload),
                        original_filename=f"source-{index}.log",
                        media_type="text/plain",
                        artifact_kind=ArtifactKind.CALCULATION_OUTPUT,
                        storage_status=StorageStatus.AVAILABLE,
                        storage_verified_at=now,
                    ),
                )
                ingestion, _ = uploads._create_pending_ingestion(
                    session, artifact=artifact, started_at=now
                )
                revision_id, _ = uploads._persist_parsed_artifact(
                    session,
                    ingestion_id=ingestion.id,
                    parsed=parsed,
                    started_at=now,
                    completed_at=now,
                )
                revision = session.exec(
                    select(ParseRevision).where(ParseRevision.id == revision_id)
                ).one()
                session.refresh(revision)
                assert revision.artifact_file_id == artifact.id
                frames.append(revision)
            assert frames[0].id != frames[1].id
            assert (
                frames[0].shared_result_id
                and frames[0].shared_result_id == frames[1].shared_result_id
            )
            coordinates = session.execute(
                text("""
                SELECT file_frame_index, count(DISTINCT observed_coordinates), count(DISTINCT id)
                FROM calculation_frame WHERE parse_revision_id IN (:a, :b)
                GROUP BY file_frame_index
            """),
                {"a": frames[0].id, "b": frames[1].id},
            ).all()
            assert len(coordinates) == results[0].source_frame_count
            assert all(payloads == 1 and aliases == 2 for _, payloads, aliases in coordinates)

        async with session_factory() as session:
            await session.run_sync(persist_both)
            await session.rollback()
    finally:
        async with session_factory() as session:
            await session.execute(
                text("DELETE FROM shared_parse_snapshot WHERE input_key=:key"), {"key": key}
            )
            await session.commit()
        await uploads.close_molop_process_pool()
