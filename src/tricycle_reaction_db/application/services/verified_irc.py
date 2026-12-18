"""Replay independently reviewed intrinsic reaction coordinates for one project file.

Only a trusted intake can register evidence. An uploaded file, title, client metadata,
or shared parse snapshot cannot opt a frame into this path. The durable copy lives
outside the disposable parse revisions. Invalid registered evidence stops that file
from silently creating a different reaction from a harmonic displacement.
"""

from __future__ import annotations

import io
import json
import math
import zipfile
from dataclasses import dataclass, replace
from hashlib import sha256
from typing import Annotated, Any, Literal
from uuid import UUID

import numpy as np
from molop.io.base_models.Molecule import Molecule
from pydantic import BaseModel, ConfigDict, Field
from rdkit import Chem
from sqlmodel import Session

from tricycle_reaction_db.db.models import ArtifactFile, ArtifactIngestion
from tricycle_reaction_db.domain.enums import ArtifactKind, ScientificArrayKind, StorageStatus
from tricycle_reaction_db.domain.reaction_frames import is_transition_state_frame_eligible
from tricycle_reaction_db.ingestion.molop import reconstruct_in_source_axes
from tricycle_reaction_db.ingestion.molop_calculations import MolOPFrameRecords

from .artifact_molop_inference import (
    infer_endpoint_stereochemistry_from_3d,
    mapped_reaction_smiles,
)
from .artifact_upload_types import _ParsedArtifact, _SuccessfulInference
from .ts_endpoint_fallback import ENDPOINT_PROVENANCE_PROP

_Digest = Annotated[str, Field(pattern="^[0-9a-f]{64}$")]


class IRCBranch(BaseModel):
    """One converged step in TS atom order, with a signed projection onto its mode."""

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    trajectory_member: str = Field(min_length=1)
    trajectory_sha256: _Digest
    source_sha256: _Digest
    file_frame_index: int = Field(ge=0)
    direction: Literal["forward", "reverse"]
    normal_termination: Literal[True]
    initial_coordinates: list[tuple[float, float, float]] = Field(min_length=1)
    point_number: int = Field(gt=0)
    coordinates: list[tuple[float, float, float]] = Field(min_length=1)
    coordinate_sha256: _Digest
    projection: float
    initial_mode_cosine: float = Field(ge=-1, le=1)
    provenance: dict[str, Any] = Field(default_factory=dict)


class VerifiedIRCFrame(BaseModel):
    """One reviewed pair, bound to the original TS and an immutable evidence file."""

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    version: Literal[1] = 1
    project_id: UUID
    source_id: UUID
    source_sha256: _Digest
    evidence_id: UUID
    evidence_sha256: _Digest
    file_frame_index: int = Field(ge=0)
    observed_coordinate_hash: _Digest
    atomic_numbers: list[int] = Field(min_length=1)
    charge: int
    multiplicity: int = Field(gt=0)
    imaginary_mode_index: int = Field(ge=0)
    imaginary_frequency_cm1: float = Field(lt=0)
    mode_sha256: _Digest
    method: str = Field(min_length=1, max_length=128)
    reaction_smiles: str = Field(min_length=1)
    negative: IRCBranch
    positive: IRCBranch
    verification: dict[str, Any] = Field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class IRCInference(_SuccessfulInference):
    """Project-local inference created after the shared parser has finished."""

    evidence: VerifiedIRCFrame

    def settings(self) -> dict[str, Any]:
        """The same method and provenance for ingestion and graph maintenance."""
        from .ts_endpoint_fallback import endpoint_provenance

        proof = self.evidence
        return {
            **proof.verification,
            "endpoint_selection": "verified_irc",
            "side_topology": "MolGR on verified bidirectional IRC coordinates",
            "irc_evidence_artifact_id": str(proof.evidence_id),
            "evidence_zip_sha256": proof.evidence_sha256,
            "irc_normal_termination": True,
            "endpoint_validation": {
                "negative": endpoint_provenance(self.negative_endpoint),
                "positive": endpoint_provenance(self.positive_endpoint),
            },
            "strict_validation_passed": True,
        }


def _require(ok: bool, reason: str) -> None:
    if not ok:
        raise ValueError(f"Verified IRC evidence mismatch: {reason}")


def _verify_files(
    session: Session,
    source: ArtifactFile,
    proof: VerifiedIRCFrame,
) -> None:
    _require(
        source.id == proof.source_id
        and source.project_id == proof.project_id
        and source.content_sha256 == proof.source_sha256
        and source.artifact_kind is ArtifactKind.CALCULATION_OUTPUT
        and source.storage_status is StorageStatus.AVAILABLE,
        "source file or project",
    )
    evidence = session.get(ArtifactFile, proof.evidence_id)
    _require(
        evidence is not None
        and evidence.id == proof.evidence_id
        and evidence.id != source.id
        and evidence.project_id == source.project_id
        and evidence.artifact_kind is ArtifactKind.AUXILIARY
        and evidence.storage_status is StorageStatus.AVAILABLE
        and evidence.content_sha256 == proof.evidence_sha256,
        "evidence file or project",
    )


def _mode(record: MolOPFrameRecords, proof: VerifiedIRCFrame) -> np.ndarray[Any, Any]:
    frame, molecule, vibration = record.frame, record.molecule, record.vibration
    _require(
        frame.file_frame_index == proof.file_frame_index
        and is_transition_state_frame_eligible(frame.frame_role)
        and frame.observed_coordinate_hash
        == molecule.observed_coordinate_hash
        == proof.observed_coordinate_hash
        == sha256(np.asarray(frame.observed_coordinates, dtype="<f8").tobytes()).hexdigest()
        and np.array_equal(frame.observed_coordinates, molecule.observed_coordinates)
        and molecule.observed_atomic_numbers == proof.atomic_numbers
        and frame.charge == molecule.charge == proof.charge
        and frame.multiplicity == molecule.multiplicity == proof.multiplicity,
        "TS frame, atom order or electronic state",
    )
    if vibration is None or vibration.imaginary_mode_count != 1:
        raise ValueError("Verified IRC requires exactly one imaginary frequency")
    (frequencies,) = (
        a.data for a in record.arrays if a.kind is ScientificArrayKind.VIBRATIONAL_FREQUENCIES
    )
    (modes,) = (a.data for a in record.arrays if a.kind is ScientificArrayKind.NORMAL_MODES)
    _require(
        frequencies.shape == (vibration.mode_count,)
        and modes.shape == (vibration.mode_count, len(proof.atomic_numbers), 3)
        and bool(np.isfinite(frequencies).all())
        and bool(np.isfinite(modes).all()),
        "frequency or normal-mode array",
    )
    positions = np.flatnonzero(np.asarray(frequencies, dtype=np.float64) < 0)
    _require(len(positions) == 1, "imaginary frequency count")
    pos = int(positions[0])
    mode = np.asarray(modes[pos], dtype="<f8")
    _require(
        (vibration.mode_indices[pos] if vibration.mode_indices else pos)
        == proof.imaginary_mode_index
        and math.isclose(float(frequencies[pos]), proof.imaginary_frequency_cm1, abs_tol=1e-6)
        and sha256(mode.tobytes()).hexdigest() == proof.mode_sha256
        and float(np.sum(mode * mode)) > 0,
        "imaginary mode",
    )
    return mode


def _endpoint(
    proof: VerifiedIRCFrame,
    branch: IRCBranch,
    sign: Literal[-1, 1],
    center: np.ndarray[Any, Any],
    mode: np.ndarray[Any, Any],
) -> Chem.Mol:
    coords = np.asarray(branch.coordinates, dtype="<f8")
    first = np.asarray(branch.initial_coordinates, dtype="<f8")
    _require(
        branch.source_sha256 == proof.source_sha256
        and branch.file_frame_index == proof.file_frame_index
        and branch.normal_termination is True
        and first.shape == coords.shape == center.shape == mode.shape
        and sha256(coords.tobytes()).hexdigest() == branch.coordinate_sha256,
        "endpoint coordinates",
    )
    first_step = first - center
    length = float(np.linalg.norm(first_step) * np.linalg.norm(mode))
    _require(length > 0, "empty initial IRC displacement")
    cosine = float(np.sum(first_step * mode)) / length
    projected = float(np.sum((center - coords) * mode) / np.sum(mode * mode))
    _require(
        projected * sign > 0
        and cosine * sign < 0
        and math.isclose(cosine, branch.initial_mode_cosine, rel_tol=1e-6, abs_tol=1e-8)
        and math.isclose(projected, branch.projection, rel_tol=1e-6, abs_tol=1e-8),
        "endpoint direction",
    )
    table = Chem.GetPeriodicTable()
    symbols = [table.GetElementSymbol(n) for n in proof.atomic_numbers]
    candidate = Molecule.from_coords(symbols, coords, proof.charge, proof.multiplicity)
    graph = reconstruct_in_source_axes(candidate)
    if graph is None or candidate.topology_reconstruction_status != "succeeded":
        raise ValueError("Verified IRC endpoint could not be reconstructed by MolGR")
    _require(
        [a.GetAtomicNum() for a in graph.GetAtoms()] == proof.atomic_numbers  # type: ignore[no-untyped-call]
        and Chem.GetFormalCharge(graph) == proof.charge
        and np.array_equal(graph.GetConformer().GetPositions(), coords)
        and not (
            graph.HasProp("_MolGRReconstructionStatus")
            and graph.GetProp("_MolGRReconstructionStatus") == "suspicious_fallback"
        ),
        "endpoint reconstruction",
    )
    endpoint = infer_endpoint_stereochemistry_from_3d(graph)
    metadata = {
        **branch.provenance,
        "method": proof.method,
        "validation_status": "strict",
        "strict_validation_passed": True,
        "source_ts_sha256": proof.source_sha256,
        "irc_log_sha256": branch.trajectory_sha256,
        "irc_log_member": branch.trajectory_member,
        "irc_direction": branch.direction,
        "irc_normal_termination": True,
        "source_file_frame_index": branch.file_frame_index,
        "point_number": branch.point_number,
        "projection": branch.projection,
        "initial_mode_cosine": branch.initial_mode_cosine,
        "irc_evidence_artifact_id": str(proof.evidence_id),
        "evidence_zip_sha256": proof.evidence_sha256,
    }
    endpoint.SetProp(ENDPOINT_PROVENANCE_PROP, json.dumps(metadata))
    return endpoint


def _replay(parsed: _ParsedArtifact, proof: VerifiedIRCFrame) -> IRCInference:
    _require(parsed.artifact_sha256 == proof.source_sha256, "parsed source digest")
    _require(
        proof.negative.direction != proof.positive.direction
        and proof.negative.trajectory_member != proof.positive.trajectory_member
        and proof.negative.trajectory_sha256 != proof.positive.trajectory_sha256
        and proof.negative.coordinate_sha256 != proof.positive.coordinate_sha256,
        "independent IRC branches",
    )
    records = [
        r for r in parsed.frame_records if r.frame.file_frame_index == proof.file_frame_index
    ]
    candidates = [i for i in parsed.inferences if i.file_frame_index == proof.file_frame_index]
    _require(
        len(records) == len(candidates) == 1
        and candidates[0].imaginary_mode_index == proof.imaginary_mode_index
        and math.isclose(
            candidates[0].imaginary_frequency_cm1, proof.imaginary_frequency_cm1, abs_tol=1e-6
        ),
        "missing, ambiguous or changed TS frame",
    )
    record = records[0]
    mode = _mode(record, proof)
    center = record.frame.observed_coordinates
    negative = _endpoint(proof, proof.negative, -1, center, mode)
    positive = _endpoint(proof, proof.positive, 1, center, mode)
    reactant, product = sorted(
        (negative, positive), key=lambda m: len(Chem.GetMolFrags(m)), reverse=True
    )
    smiles = mapped_reaction_smiles(reactant, product)
    _require(smiles == proof.reaction_smiles, "mapped endpoint connectivity or stereochemistry")
    return IRCInference(
        file_frame_index=proof.file_frame_index,
        imaginary_mode_index=proof.imaginary_mode_index,
        imaginary_frequency_cm1=proof.imaginary_frequency_cm1,
        reaction_smiles=smiles,
        negative_endpoint=negative,
        positive_endpoint=positive,
        negative_displacement_ratio=abs(proof.negative.projection),
        positive_displacement_ratio=proof.positive.projection,
        charge=proof.charge,
        multiplicity=proof.multiplicity,
        evidence=proof,
    )


def _review_hash(data: dict[str, Any]) -> str:
    return sha256(json.dumps(data, sort_keys=True, allow_nan=False).encode()).hexdigest()


def register_verified_irc(
    session: Session,
    ingestion: ArtifactIngestion,
    parsed: _ParsedArtifact,
    proof: VerifiedIRCFrame,
    *,
    archive: bytes,
) -> None:
    """Register only after independent chemical review, with verified auxiliary ZIP bytes.

    The reviewer is responsible for reading the two trajectories and aligning their
    coordinates to the TS. Only this trusted operation can pin a pair. The parser
    never obtains a registration from file contents or a client-supplied manifest.
    """
    _require(ingestion.artifact_file_id == proof.source_id, "ingestion")
    _verify_files(session, ingestion.artifact_file, proof)
    _require(sha256(archive).hexdigest() == proof.evidence_sha256, "archive digest")
    with zipfile.ZipFile(io.BytesIO(archive)) as evidence:
        for branch in (proof.negative, proof.positive):
            member = branch.trajectory_member
            _require(evidence.namelist().count(member) == 1, "missing or ambiguous IRC log")
            with evidence.open(member) as stream:
                digest = sha256()
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(chunk)
                _require(digest.hexdigest() == branch.trajectory_sha256, "IRC log digest")
    _replay(parsed, proof)
    by_frame = dict(ingestion.verified_irc_evidence or {})
    key = str(proof.file_frame_index)
    encoded = proof.model_dump(mode="json")
    entry = {"review": encoded, "sha256": _review_hash(encoded)}
    _require(key not in by_frame or by_frame[key] == entry, "conflicting review")
    by_frame[key] = entry
    ingestion.verified_irc_evidence = by_frame
    session.add(ingestion)


def verified_irc_frames(
    session: Session, ingestion: ArtifactIngestion
) -> tuple[VerifiedIRCFrame, ...]:
    """Check the durable pairing before cleanup or reuse, even on a shared parse hit."""
    registry = ingestion.verified_irc_evidence
    if registry is None:
        return ()
    _require(bool(registry), "empty review")
    frames = []
    for key, entry in registry.items():
        data = entry.get("review")
        _require(
            isinstance(data, dict) and _review_hash(data) == entry.get("sha256"),
            "review digest",
        )
        proof = VerifiedIRCFrame.model_validate(data)
        _require(
            str(proof.file_frame_index) == key and ingestion.artifact_file_id == proof.source_id,
            "frame key or ingestion",
        )
        _verify_files(session, ingestion.artifact_file, proof)
        frames.append(proof)
    return tuple(frames)


def restore_verified_irc(
    session: Session, ingestion: ArtifactIngestion, parsed: _ParsedArtifact
) -> _ParsedArtifact:
    """Overlay only reviewed frames on a private copy, including shared cache hits."""
    if any(isinstance(i, IRCInference) for i in parsed.inferences):
        raise ValueError("A project-local IRC result cannot be reused as a raw parse")
    proofs = verified_irc_frames(session, ingestion)
    if not proofs:
        return parsed
    replacements = {p.file_frame_index: _replay(parsed, p) for p in proofs}
    return replace(
        parsed, inferences=tuple(replacements.get(i.file_frame_index, i) for i in parsed.inferences)
    )
