"""Check the topology worker against the real project catalog and reaction FKs."""

import os
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import numpy as np
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine, delete, select
from sqlmodel import Session, col

from tests.integration.test_domain_query_filters import (
    _create_domain_sample,
    _delete_domain_sample,
    _fixture_hash,
)
from tricycle_reaction_db.api.app import create_app
from tricycle_reaction_db.application.services.topology_retirement import (
    TopologyRetirementAudit,
    reconcile_topology_retirement,
)
from tricycle_reaction_db.core.config import get_settings
from tricycle_reaction_db.db.models import (
    LogicalParticipantConcreteTopology,
    LogicalReactionParticipant,
    MappedReactionNodeGeometry,
    MappedReactionParticipant,
    MolecularTopology,
    ThermochemistryResult,
    TransitionStateEndpoint,
)
from tricycle_reaction_db.db.session import dispose_engine
from tricycle_reaction_db.domain.enums import StorageStatus, TransitionStateEndpointDirection
from tricycle_reaction_db.domain.identity import SYSTEM_PROJECT_ID

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.getenv("TRICYCLE_RUN_DATABASE_TESTS") != "1",
        reason="set TRICYCLE_RUN_DATABASE_TESTS=1 to run database tests",
    ),
]


@pytest.fixture
def sample() -> Iterator[tuple[Session, tuple[Any, ...]]]:
    engine = create_engine(get_settings().runtime.database_url)
    try:
        with Session(engine, expire_on_commit=False) as session:
            data = _create_domain_sample(session)
            try:
                yield session, data
            finally:
                session.rollback()
                _delete_domain_sample(session, data)
    finally:
        engine.dispose()


def _audit(session: Session, key: UUID) -> TopologyRetirementAudit:
    session.flush()
    result = reconcile_topology_retirement(
        session, after_id=UUID(int=key.int - 1), batch_size=1, grace_seconds=0
    )
    assert result.scanned == 1 and result.next_cursor == key
    return result


def _retired_at(session: Session, key: UUID) -> datetime | None:
    return session.execute(
        select(MolecularTopology.retired_at).where(col(MolecularTopology.id) == key)
    ).scalar_one()


@pytest.mark.asyncio
@pytest.mark.usefixtures("authenticated_http")
async def test_retirement_visibility_and_source_reactivation(sample):
    session, data = sample
    key = data[5].id
    session.execute(
        delete(LogicalReactionParticipant).where(
            col(LogicalReactionParticipant.logical_reaction_id) == data[7].id
        )
    )
    session.execute(
        delete(ThermochemistryResult).where(col(ThermochemistryResult.frame_id) == data[1].id)
    )
    data[10].storage_status = StorageStatus.RETIRED
    assert _audit(session, key).retired == 0  # A TS node alone still binds this topology.
    session.execute(
        delete(MappedReactionNodeGeometry).where(
            col(MappedReactionNodeGeometry.geometry_id) == data[4].id
        )
    )
    session.commit()
    with Session(session.get_bind()) as writer:
        writer.execute(
            select(MolecularTopology.id).where(col(MolecularTopology.id) == key).with_for_update()
        )
        assert _audit(session, key).retired == 0
    assert _audit(session, key).retired == 1
    retired = _retired_at(session, key)
    assert retired is not None
    assert _audit(session, key).retired == 0
    assert _retired_at(session, key) == retired
    session.commit()

    params = {"project_id": str(SYSTEM_PROJECT_ID), "topology_id": str(key)}
    path = "/api/workspace/topologies"
    detail = "/api/molecular_topology_detail_query_service/get_topology"
    try:
        async with AsyncClient(
            transport=ASGITransport(app=create_app()), base_url="http://test"
        ) as client:
            response = await client.post(path, json={**params, "thermodynamic_only": False})
            assert response.json()["page"]["total"] == 0
            response = await client.get(
                "/api/workspace/catalog/topologies", params={"search": str(key)}
            )
            assert response.status_code == 200 and response.json() == []
            response = await client.post(detail, json=params)
            assert response.status_code == 200 and response.json() is None
            data[10].storage_status = StorageStatus.AVAILABLE
            session.commit()
            assert _retired_at(session, key) is None
            assert _audit(session, key).retired == 0  # Nonthermal geometry alone suffices.
            response = await client.post(path, json={**params, "thermodynamic_only": False})
            (item,) = response.json()["items"]
            assert item["id"] == str(key) and item["geometry_count"] == 1
            assert item["thermodynamic_geometry_count"] == 0
            response = await client.get(
                "/api/workspace/catalog/topologies", params={"search": str(key)}
            )
            assert response.json()[0]["key"] == str(key)
    finally:
        await dispose_engine()


@pytest.mark.parametrize("link", ["logical", "concrete", "mapped", "endpoint"])
def test_reaction_alone_reactivates_and_protects_topology(sample, link):
    session, data = sample
    graph = data[5]
    key = uuid4()
    orphan = MolecularTopology(
        id=key,
        project_id=graph.project_id,
        formula_id=graph.formula_id,
        mol=graph.mol,
        canonical_isomeric_smiles=graph.canonical_isomeric_smiles,
        graph_hash=_fixture_hash(f"unused:{key}"),
        atom_count=2,
        heavy_atom_count=0,
        formal_charge=0,
        radical_electron_count=0,
        fragment_count=1,
    )
    session.add(orphan)
    session.flush()
    reconcile_topology_retirement(session, after_id=UUID(int=key.int - 1), batch_size=1)
    assert _retired_at(session, key) is None  # Creation grace.
    assert _audit(session, key).retired == 1
    participant = data[7].participants[0]
    if link == "logical":
        participant.topology_id = key
    elif link == "concrete":
        session.add(
            LogicalParticipantConcreteTopology(
                logical_reaction_participant_id=participant.id, concrete_topology_id=key
            )
        )
    elif link == "mapped":
        session.add(
            MappedReactionParticipant(
                mapped_reaction_id=data[6].id,
                logical_reaction_participant_id=participant.id,
                concrete_topology_id=key,
                side=participant.side,
                template_index=0,
                atom_map_numbers=[1, 2],
                mapped_smiles="[H:1][H:2]",
            )
        )
    else:
        session.add(
            TransitionStateEndpoint(
                calculation_frame_id=data[1].id,
                topology_id=key,
                direction=TransitionStateEndpointDirection.NEGATIVE,
                atom_count=2,
                displacement_ratio=0.1,
                source_coordinates=np.array([[0.0, 0.0, 0.0], [0.69, 0.0, 0.0]]),
                source_coordinate_hash=_fixture_hash(f"endpoint:{key}"),
                source_to_topology_atom_indices=[0, 1],
                provenance={},
            )
        )
    session.flush()
    assert _retired_at(session, key) is None
    assert _audit(session, key).retired == 0
    # A missed wake-up is also repaired by the next audit.
    orphan.retired_at = datetime.now(UTC)
    assert _audit(session, key).restored == 1
    assert _retired_at(session, key) is None
