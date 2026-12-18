"""Review and replay invariants. The test ZIP is an isolated test double for reviewed logs."""

from __future__ import annotations

import io
import os
from dataclasses import replace
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Any
from unittest.mock import Mock
from uuid import uuid4
from zipfile import ZipFile

import numpy as np
import pytest
from sqlalchemy import create_engine
from sqlmodel import Session, select

from tricycle_reaction_db.application.dtos import ArtifactFileRecord
from tricycle_reaction_db.application.services import artifact_uploads as uploads
from tricycle_reaction_db.application.services.artifact_upload_types import (
    _FailedInference,
    _ParsedArtifact,
    _SuccessfulInference,
)
from tricycle_reaction_db.application.services.catalog import persist_artifact_file
from tricycle_reaction_db.application.services.shared_parse import decode_snapshot, encode_snapshot
from tricycle_reaction_db.application.services.verified_irc import (
    IRCBranch,
    IRCInference,
    VerifiedIRCFrame,
    register_verified_irc,
    restore_verified_irc,
    verified_irc_frames,
)
from tricycle_reaction_db.core.config import get_settings
from tricycle_reaction_db.db.models import (
    ArtifactFile,
    ArtifactIngestion,
    MappedReaction,
    TransitionStateEndpoint,
    TransitionStateInference,
)
from tricycle_reaction_db.domain.enums import (
    ArtifactKind,
    ArtifactVisibility,
    MappedReactionKind,
    ScientificArrayKind,
    StorageStatus,
)
from tricycle_reaction_db.domain.identity import DEVELOPMENT_USER_ID, SYSTEM_PROJECT_ID


@pytest.fixture(scope="module")
def sample() -> tuple[_ParsedArtifact, VerifiedIRCFrame, bytes]:
    # Use the fixture's real TS geometry, Hessian mode and signed conformers.
    # The validator is independent of the external review program's log format.
    folder = Path(__file__).parent / "fixtures/da_bench_minimal/complete_set"
    (path,) = folder.glob("*/*/ts/*.log.gz")
    source = path.read_bytes()
    parsed = uploads._parse_calculation_output(source, path.name)
    (inferred,) = parsed.inferences
    assert isinstance(inferred, _SuccessfulInference)
    (frame,) = [
        r for r in parsed.frame_records if r.frame.file_frame_index == inferred.file_frame_index
    ]
    (modes,) = [a.data for a in frame.arrays if a.kind is ScientificArrayKind.NORMAL_MODES]
    assert frame.vibration is not None
    mode = np.asarray(
        modes[frame.vibration.mode_indices.index(inferred.imaginary_mode_index)], dtype="<f8"
    )
    center = frame.frame.observed_coordinates
    data = io.BytesIO()
    branches: dict[str, IRCBranch] = {}
    digest = sha256(source).hexdigest()
    with ZipFile(data, "w") as zip_file:
        for name, sign, endpoint in [
            ("negative", -1, inferred.negative_endpoint),
            ("positive", 1, inferred.positive_endpoint),
        ]:
            coords = np.asarray(endpoint.GetConformer().GetPositions(), dtype="<f8")
            log = name.encode() + coords.tobytes()
            zip_file.writestr(name, log)
            branches[name] = IRCBranch(
                source_sha256=digest,
                file_frame_index=inferred.file_frame_index,
                direction="reverse" if sign < 0 else "forward",
                trajectory_member=name,
                trajectory_sha256=sha256(log).hexdigest(),
                normal_termination=True,
                point_number=8,
                coordinates=coords.tolist(),
                coordinate_sha256=sha256(coords.tobytes()).hexdigest(),
                initial_coordinates=(center - sign * 0.05 * mode).tolist(),
                projection=float(np.sum((center - coords) * mode) / np.sum(mode * mode)),
                initial_mode_cosine=float(-sign),
            )
    archive = data.getvalue()
    proof = VerifiedIRCFrame(
        project_id=SYSTEM_PROJECT_ID,
        source_id=uuid4(),
        source_sha256=digest,
        evidence_id=uuid4(),
        evidence_sha256=sha256(archive).hexdigest(),
        file_frame_index=inferred.file_frame_index,
        observed_coordinate_hash=frame.frame.observed_coordinate_hash,
        atomic_numbers=frame.molecule.observed_atomic_numbers,
        charge=inferred.charge,
        multiplicity=inferred.multiplicity,
        imaginary_mode_index=inferred.imaginary_mode_index,
        imaginary_frequency_cm1=inferred.imaginary_frequency_cm1,
        mode_sha256=sha256(mode.tobytes()).hexdigest(),
        method="test/irc",
        reaction_smiles=inferred.reaction_smiles,
        negative=branches["negative"],
        positive=branches["positive"],
    )
    return parsed, proof, archive


@pytest.fixture
def reservation(
    sample: tuple[_ParsedArtifact, VerifiedIRCFrame, bytes],
) -> tuple[Mock, ArtifactIngestion]:
    _, proof, _ = sample
    source = ArtifactFile(
        id=proof.source_id,
        bucket="unit-test",
        object_key="source",
        size_bytes=1,
        original_filename="source.log",
        media_type="text/plain",
        project_id=proof.project_id,
        content_sha256=proof.source_sha256,
        artifact_kind=ArtifactKind.CALCULATION_OUTPUT,
        storage_status=StorageStatus.AVAILABLE,
    )
    evidence = ArtifactFile(
        id=proof.evidence_id,
        bucket="unit-test",
        object_key="evidence",
        size_bytes=1,
        original_filename="proof.zip",
        media_type="application/zip",
        project_id=proof.project_id,
        content_sha256=proof.evidence_sha256,
        artifact_kind=ArtifactKind.AUXILIARY,
        storage_status=StorageStatus.AVAILABLE,
    )
    session = Mock(spec=Session)
    session.get.return_value = evidence
    return session, ArtifactIngestion(
        artifact_file_id=proof.source_id, artifact_file=source, parser_version="test"
    )


def test_review_survives_reset_and_never_changes_shared_parse(
    sample: Any, reservation: Any
) -> None:
    parsed, proof, archive = sample
    session, ingestion = reservation
    cached = decode_snapshot(*encode_snapshot(parsed))
    ingestion.parser_metadata = {"verified_irc_evidence": proof.model_dump(mode="json")}
    assert restore_verified_irc(session, ingestion, cached) is cached
    session.get.assert_not_called()
    register_verified_irc(session, ingestion, parsed, proof, archive=archive)
    register_verified_irc(session, ingestion, parsed, proof, archive=archive)
    uploads._reset_ingestion_for_clean_reparse(ingestion, started_at=datetime.now(UTC))
    assert verified_irc_frames(session, ingestion) == (proof,)
    assert "verified_irc_evidence" not in ingestion.parser_metadata
    for raw in [parsed, cached]:
        failed = _FailedInference(
            file_frame_index=proof.file_frame_index,
            imaginary_mode_index=proof.imaginary_mode_index,
            imaginary_frequency_cm1=proof.imaginary_frequency_cm1,
            error_code="no_harmonic_endpoints",
            error_message="unresolved",
        )
        sibling = replace(failed, file_frame_index=proof.file_frame_index + 1)
        original = replace(raw, inferences=(failed, sibling))
        restored = restore_verified_irc(session, ingestion, original)
        inference, other = restored.inferences
        assert isinstance(inference, IRCInference)
        assert inference.reaction_smiles == proof.reaction_smiles
        assert inference.settings()["endpoint_selection"] == "verified_irc"
        assert original.inferences == (failed, sibling) and other is sibling
        with pytest.raises(ValueError, match="shared parse cache"):
            encode_snapshot(restored)
        with pytest.raises(ValueError, match="project-local"):
            restore_verified_irc(session, ingestion, restored)


@pytest.mark.parametrize(
    "change",
    [
        {"project_id": uuid4()},
        {"source_id": uuid4()},
        {"source_sha256": "a" * 64},
        {"evidence_id": uuid4()},
        {"evidence_sha256": "b" * 64},
        {"file_frame_index": 100000},
        {"observed_coordinate_hash": "c" * 64},
        {"atomic_numbers": [1, 8, 1]},
        {"multiplicity": 3},
        {"charge": 1},
        {"imaginary_mode_index": 99},
        {"imaginary_frequency_cm1": -1.0},
        {"mode_sha256": "d" * 64},
        {"reaction_smiles": "[C:1]>>[N:1]"},
    ],
)
def test_mismatched_review_rejected_before_registration(
    sample: Any, reservation: Any, change: dict[str, Any]
) -> None:
    parsed, proof, archive = sample
    session, ingestion = reservation
    with pytest.raises(ValueError, match="Verified IRC"):
        register_verified_irc(
            session, ingestion, parsed, proof.model_copy(update=change), archive=archive
        )
    assert ingestion.verified_irc_evidence is None


@pytest.mark.parametrize(
    "change",
    [
        {"direction": "reverse"},
        {"source_sha256": "e" * 64},
        {"file_frame_index": 100000},
        {"initial_mode_cosine": 1.0},
        {"projection": -1.0},
        {"coordinate_sha256": "0" * 64},
        {"trajectory_member": "missing"},
        {"trajectory_sha256": "f" * 64},
        {"coordinates": [[0, 0, 0]]},
        {"normal_termination": False},
    ],
)
def test_bad_branch_is_never_combined_with_harmonic_endpoint(
    sample: Any, reservation: Any, change: dict[str, Any]
) -> None:
    parsed, proof, archive = sample
    session, ingestion = reservation
    changed = proof.model_copy(update={"positive": proof.positive.model_copy(update=change)})
    with pytest.raises(ValueError, match="Verified IRC"):
        register_verified_irc(session, ingestion, parsed, changed, archive=archive)
    assert ingestion.verified_irc_evidence is None


def test_both_trajectories_and_immutable_archive_required(sample: Any, reservation: Any) -> None:
    parsed, proof, archive = sample
    session, ingestion = reservation
    with pytest.raises(ValueError, match="archive digest"):
        register_verified_irc(session, ingestion, parsed, proof, archive=archive + b"changed")
    same = proof.model_copy(update={"positive": proof.negative})
    with pytest.raises(ValueError, match="independent IRC branches"):
        register_verified_irc(session, ingestion, parsed, same, archive=archive)
    register_verified_irc(session, ingestion, parsed, proof, archive=archive)
    with pytest.raises(ValueError, match="conflicting review"):
        register_verified_irc(
            session,
            ingestion,
            parsed,
            proof.model_copy(update={"method": "other"}),
            archive=archive,
        )
    session.get.return_value.storage_status = StorageStatus.RETIRED
    with pytest.raises(ValueError, match="evidence file"):
        restore_verified_irc(session, ingestion, parsed)
    session.get.return_value.storage_status = StorageStatus.AVAILABLE
    session.get.return_value.project_id = uuid4()
    with pytest.raises(ValueError, match="evidence file"):
        restore_verified_irc(session, ingestion, parsed)
    session.get.return_value.project_id = proof.project_id
    with pytest.raises(ValueError, match="source digest"):
        restore_verified_irc(session, ingestion, replace(parsed, artifact_sha256="1" * 64))
    with pytest.raises(ValueError, match="TS frame"):
        restore_verified_irc(session, ingestion, replace(parsed, inferences=()))
    del ingestion.verified_irc_evidence[str(proof.file_frame_index)]["review"]["negative"]
    with pytest.raises(ValueError, match="review digest"):
        restore_verified_irc(session, ingestion, parsed)


@pytest.mark.integration
@pytest.mark.skipif(os.getenv("TRICYCLE_RUN_DATABASE_TESTS") != "1", reason="requires PostgreSQL")
def test_clean_reparse_restores_reviewed_pair_from_database(sample: Any) -> None:
    parsed, proof, archive = sample
    now = datetime.now(UTC)
    engine = create_engine(get_settings().runtime.database_url)
    try:
        with Session(engine, autoflush=False) as session:

            def put(kind: ArtifactKind, digest: str, size: int, filename: str) -> ArtifactFile:
                return persist_artifact_file(
                    session,
                    record=ArtifactFileRecord(
                        project_id=SYSTEM_PROJECT_ID,
                        created_by_user_id=DEVELOPMENT_USER_ID,
                        visibility=ArtifactVisibility.PROJECT,
                        bucket="integration-test",
                        object_key=f"uploads/irc/{digest}",
                        content_sha256=digest,
                        size_bytes=size,
                        original_filename=filename,
                        media_type="application/octet-stream",
                        artifact_kind=kind,
                        storage_status=StorageStatus.AVAILABLE,
                        storage_verified_at=now,
                    ),
                )

            (path,) = (Path(__file__).parent / "fixtures/da_bench_minimal/complete_set").glob(
                "*/*/ts/*.log.gz"
            )
            source = put(
                ArtifactKind.CALCULATION_OUTPUT, proof.source_sha256, path.stat().st_size, path.name
            )
            aux = put(ArtifactKind.AUXILIARY, proof.evidence_sha256, len(archive), "review.zip")
            ingestion, _ = uploads._create_pending_ingestion(
                session, artifact=source, started_at=now
            )
            session.flush()
            proof = proof.model_copy(update={"source_id": source.id, "evidence_id": aux.id})
            register_verified_irc(session, ingestion, parsed, proof, archive=archive)
            session.flush()
            cached = decode_snapshot(*encode_snapshot(parsed))
            for raw in [parsed, cached]:
                if raw is cached:
                    summary = uploads._run_clear_and_reset_parse_state(
                        session, artifact_file_ids=[proof.source_id], started_at=datetime.now(UTC)
                    )
                    assert summary.deleted_inference_count == 1
                    session.flush()
                    session.expire_all()
                    assert verified_irc_frames(session, ingestion) == (proof,)
                assert ingestion.id is not None
                pid, created = uploads._persist_parsed_artifact(
                    session,
                    ingestion_id=ingestion.id,
                    parsed=raw,
                    started_at=ingestion.started_at or now,
                    completed_at=datetime.now(UTC),
                )
                assert created
                session.flush()
                row = session.exec(
                    select(TransitionStateInference).where(
                        TransitionStateInference.parse_revision_id == pid
                    )
                ).one()
                assert row.inference_method == proof.method
                assert row.inference_settings["endpoint_selection"] == "verified_irc"
                assert row.inference_settings["irc_evidence_artifact_id"] == str(aux.id)
                mr = session.get(MappedReaction, row.mapped_reaction_id)
                assert (
                    mr is not None and mr.mapped_reaction_kind is MappedReactionKind.IRC_SUPPORTED
                )
                endpoints = session.exec(
                    select(TransitionStateEndpoint).where(
                        TransitionStateEndpoint.calculation_frame_id == row.calculation_frame_id
                    )
                ).all()
                assert {ep.provenance["irc_log_sha256"] for ep in endpoints} == {
                    proof.negative.trajectory_sha256,
                    proof.positive.trajectory_sha256,
                }
            session.rollback()
    finally:
        engine.dispose()
