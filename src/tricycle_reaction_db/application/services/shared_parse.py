"""Project-independent MolOP results. Project labels and database IDs stay outside the snapshot."""

from __future__ import annotations

import asyncio
import base64
import gzip
import io
import json
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import asdict, dataclass, fields
from decimal import Decimal
from functools import lru_cache
from hashlib import sha256
from importlib.metadata import version
from typing import Any
from uuid import UUID, uuid4

import numpy as np
from molgr.config import CONFIG
from molop.io.codec_types import ParseOptions
from pydantic import BaseModel, TypeAdapter
from rdkit import Chem
from sqlalchemy import text
from sqlmodel.ext.asyncio.session import AsyncSession

from tricycle_reaction_db.application.dtos import (
    CalculationProtocolRecord,
    CalculationSegmentRecord,
    ParseRevisionRecord,
)
from tricycle_reaction_db.application.services.artifact_upload_types import (
    _FailedInference,
    _ParsedArtifact,
    _SuccessfulInference,
)
from tricycle_reaction_db.application.services.artifact_upload_validation import safe_parser_suffix
from tricycle_reaction_db.application.services.verified_irc import IRCInference
from tricycle_reaction_db.core.chemistry_config import (
    CALCULATION_PROTOCOL_VERSION,
    FORMULA_COMPOSITION_VERSION,
    GEOMETRY_CANONICALIZATION_VERSION,
    INVERSION_LABILE_RULES,
    INVERSION_STEREO_PROJECTION_POLICY_VERSION,
    TOPOLOGY_DERIVATION_VERSION,
    TOPOLOGY_IDENTITY_VERSION,
    TOPOLOGY_SOURCE_ORDER_STEREO_IDENTITY_VERSION,
    TOPOLOGY_STEREO_AGNOSTIC_GRAPH_HASH_VERSION,
)
from tricycle_reaction_db.core.config import get_settings
from tricycle_reaction_db.db.session import session_factory
from tricycle_reaction_db.ingestion import (
    MolOPFrameRecords,
    parse_revision_record_from_molop,
    protocol_record_from_molop_segment,
    segment_record_from_molop,
)
from tricycle_reaction_db.ingestion.molop import configure_molecular_graph_reconstruction
from tricycle_reaction_db.ingestion.molop_calculations import MOLOP_MAPPING_VERSION


@dataclass(frozen=True)
class FileEvidence:
    revision: ParseRevisionRecord
    segments: tuple[tuple[CalculationSegmentRecord, CalculationProtocolRecord | None], ...]
    frame_count: int


@lru_cache(maxsize=1)
def _versions() -> dict[str, str]:
    return {name: version(name) for name in ("molop", "molgr", "rdkit", "openbabel")}


def input_key(digest: str, filename: str, options: ParseOptions) -> str:
    configure_molecular_graph_reconstruction()
    identity = {
        "schema": "tricycle-normalized-parse-v1",
        "versions": _versions(),
        "mapping": MOLOP_MAPPING_VERSION,
        "policies": (
            CALCULATION_PROTOCOL_VERSION,
            FORMULA_COMPOSITION_VERSION,
            GEOMETRY_CANONICALIZATION_VERSION,
            INVERSION_STEREO_PROJECTION_POLICY_VERSION,
            TOPOLOGY_DERIVATION_VERSION,
            TOPOLOGY_IDENTITY_VERSION,
            TOPOLOGY_SOURCE_ORDER_STEREO_IDENTITY_VERSION,
            TOPOLOGY_STEREO_AGNOSTIC_GRAPH_HASH_VERSION,
        ),
        "inversion_rules": [asdict(rule) for rule in INVERSION_LABILE_RULES],
        "max_upload_bytes": get_settings().ingestion.max_upload_bytes,
        "source": digest,
        "parser_suffix": safe_parser_suffix(filename),
        "options": asdict(options.resolved()),
        "molgr": asdict(CONFIG),
        "fallback": get_settings().ingestion.ts_endpoint_openbabel_fallback,
    }
    return sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()


def _encode(value: Any, arrays: dict[bytes, bytes]) -> Any:
    if isinstance(value, BaseModel):
        return {k: _encode(getattr(value, k), arrays) for k in type(value).model_fields}
    if isinstance(value, Chem.Mol):
        flags = int(Chem.PropertyPickleOptions.AllProps) | int(
            Chem.PropertyPickleOptions.CoordsAsDouble
        )
        return {"$mol": base64.b64encode(value.ToBinary(flags)).decode("ascii")}
    if isinstance(value, np.ndarray):
        stream = io.BytesIO()
        np.save(stream, value, allow_pickle=False)
        payload = stream.getvalue()
        digest = sha256(payload).digest()
        arrays.setdefault(digest, payload)
        return {"$npy": digest.hex()}
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (list, tuple)):
        return [_encode(item, arrays) for item in value]
    if isinstance(value, dict):
        pairs = {k: _encode(v, arrays) for k, v in value.items()}
        return {"$dict": list(pairs.items())} if any(k.startswith("$") for k in pairs) else pairs
    return value


def _decode(value: dict[str, Any], arrays: dict[bytes, bytes]) -> Any:
    if set(value) == {"$mol"}:
        binary: Any = base64.b64decode(value["$mol"], validate=True)
        return Chem.Mol(binary)
    if set(value) == {"$npy"}:
        return np.load(io.BytesIO(arrays[bytes.fromhex(value["$npy"])]), allow_pickle=False)
    if set(value) == {"$dict"}:
        return dict(value["$dict"])
    return value


_FRAME = TypeAdapter(MolOPFrameRecords)
_EVIDENCE = TypeAdapter(FileEvidence)


def encode_snapshot(parsed: _ParsedArtifact) -> tuple[bytes, dict[bytes, bytes]]:
    if any(isinstance(i, IRCInference) for i in parsed.inferences):
        raise ValueError("Project-local IRC evidence cannot enter the shared parse cache")
    arrays: dict[bytes, bytes] = {}
    chem_file = parsed.chem_file
    evidence = FileEvidence(
        revision=parse_revision_record_from_molop(
            chem_file,
            started_at=None,
            source_compression=parsed.source_compression,
        ),
        segments=tuple(
            (segment_record_from_molop(s), protocol_record_from_molop_segment(s))
            for s in chem_file.source_segments
        ),
        frame_count=parsed.source_frame_count,
    )
    payload = {
        "file": {f.name: _encode(getattr(evidence, f.name), arrays) for f in fields(evidence)},
        "frames": [
            {f.name: _encode(getattr(record, f.name), arrays) for f in fields(record)}
            for record in parsed.frame_records
        ],
        "inferences": [
            {f.name: _encode(getattr(inference, f.name), arrays) for f in fields(inference)}
            for inference in parsed.inferences
        ],
        "source_format": parsed.source_format,
        "record_sha256": parsed.record_sha256,
        "artifact_sha256": parsed.artifact_sha256,
        "diagnostics": _encode(parsed.parse_diagnostics, arrays),
    }
    return gzip.compress(
        json.dumps(payload, separators=(",", ":")).encode(), compresslevel=1
    ), arrays


def decode_snapshot(payload: bytes, arrays: dict[bytes, bytes]) -> _ParsedArtifact:
    record = json.loads(gzip.decompress(payload), object_hook=lambda v: _decode(v, arrays))
    evidence = _EVIDENCE.validate_python(record["file"])
    return _ParsedArtifact(
        chem_file=None,
        file_evidence=evidence,
        frame_records=tuple(_FRAME.validate_python(frame) for frame in record["frames"]),
        source_frame_count=evidence.frame_count,
        source_format=record["source_format"],
        source_compression=evidence.revision.source_compression,
        inferences=tuple(
            _FailedInference(**item) if "error_code" in item else _SuccessfulInference(**item)
            for item in record["inferences"]
        ),
        record_sha256=record["record_sha256"],
        artifact_sha256=record["artifact_sha256"],
        parse_diagnostics=tuple(record["diagnostics"]),
    )


async def _store_snapshot(session: AsyncSession, key: str, parsed: _ParsedArtifact) -> None:
    payload, arrays = await asyncio.to_thread(encode_snapshot, parsed)
    await session.execute(
        text(
            "INSERT INTO shared_parse_snapshot(input_key,content_sha256,payload) "
            "VALUES (:key,:source,:data)"
        ),
        {"key": key, "source": parsed.artifact_sha256, "data": payload},
    )
    if arrays:
        # Consistent digest order also prevents competing snapshots from locking
        # common payloads in opposite order.
        await session.execute(
            text(
                "INSERT INTO shared_parse_array(digest,payload) VALUES (:digest,:data) "
                "ON CONFLICT DO NOTHING"
            ),
            [{"digest": digest, "data": arrays[digest]} for digest in sorted(arrays)],
        )
        await session.execute(
            text("INSERT INTO shared_parse_snapshot_array(input_key,digest) VALUES (:key,:digest)"),
            [{"key": key, "digest": digest} for digest in sorted(arrays)],
        )


_CLAIM = text("""
    INSERT INTO shared_parse_claim(input_key, owner, expires_at)
    VALUES (:key, :owner, now() + interval '5 minutes')
    ON CONFLICT (input_key) DO UPDATE
        SET owner=EXCLUDED.owner, expires_at=EXCLUDED.expires_at
        WHERE shared_parse_claim.expires_at < now()
    RETURNING owner
""")
_RELEASE = text(
    "DELETE FROM shared_parse_claim WHERE input_key=:key AND owner=:owner RETURNING owner"
)


async def _renew_claim(key: str, owner: UUID) -> None:
    while True:
        await asyncio.sleep(30)
        async with session_factory.begin() as session:
            renewed = await session.execute(
                text(
                    "UPDATE shared_parse_claim SET expires_at=now() + interval '5 minutes' "
                    "WHERE input_key=:key AND owner=:owner RETURNING owner"
                ),
                {"key": key, "owner": owner},
            )
            if renewed.scalar_one_or_none() is None:
                return


async def reuse_parse(key: str, parse: Callable[[], Awaitable[_ParsedArtifact]]) -> _ParsedArtifact:
    # No connection is held while MolOP is running. A dead worker's reservation
    # expires and its successor must still own the claim when publishing.
    owner = uuid4()
    params = {"key": key, "owner": owner}
    delay = 0.1
    while True:
        async with session_factory.begin() as session:
            cached = (
                await session.execute(
                    text(
                        "SELECT payload FROM shared_parse_snapshot WHERE input_key=:key FOR SHARE"
                    ),
                    params,
                )
            ).scalar_one_or_none()
            if cached is not None:
                rows = await session.execute(
                    text(
                        "SELECT digest, payload FROM shared_parse_snapshot_array "
                        "JOIN shared_parse_array USING(digest) WHERE input_key=:key"
                    ),
                    params,
                )
                arrays = {bytes(digest): bytes(data) for digest, data in rows}
                break
            claimed = (await session.execute(_CLAIM, params)).scalar_one_or_none() is not None
            if claimed:
                # A previous publisher may have committed after the initial lookup.
                published = (
                    await session.execute(
                        text("SELECT 1 FROM shared_parse_snapshot WHERE input_key=:key"), params
                    )
                ).scalar_one_or_none()
                if published:
                    await session.execute(_RELEASE, params)
                    continue
        if not claimed:
            await asyncio.sleep(delay)
            delay = min(delay * 2, 2.0)
            continue
        heartbeat = asyncio.create_task(_renew_claim(key, owner))
        released = False
        try:
            parsed = await parse()
            async with session_factory.begin() as session:
                owned = (await session.execute(_RELEASE, params)).scalar_one_or_none()
                if owned is not None:
                    if (
                        parsed.frame_records
                        and parsed.record_sha256
                        and not parsed.parse_diagnostics
                    ):
                        await _store_snapshot(session, key, parsed)
                    released = True
            if released:
                return parsed
        finally:
            heartbeat.cancel()
            with suppress(asyncio.CancelledError):
                await heartbeat
            if not released:
                async with session_factory.begin() as session:
                    await session.execute(_RELEASE, params)
    return await asyncio.to_thread(decode_snapshot, bytes(cached), arrays)
