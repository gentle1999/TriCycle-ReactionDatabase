"""Only files of geometries bound to this mapping contribute to its stage costs."""

import os
from hashlib import sha256
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlmodel import Session, select
from test_domain_query_filters import _create_domain_sample, _delete_domain_sample

from tricycle_reaction_db.application.services.geometry_energy import protocol_level_view
from tricycle_reaction_db.application.services.mapped_reaction_runtime import (
    load_mapped_reaction_runtimes,
    profile_levels,
)
from tricycle_reaction_db.core.config import get_settings
from tricycle_reaction_db.db.models import (
    CalculationFrame,
    Geometry,
    LogicalReactionParticipant,
    MappedReactionNode,
    MappedReactionNodeGeometry,
    MappedReactionParticipant,
)
from tricycle_reaction_db.domain.enums import (
    MappedReactionNodeRole,
    OptimizationStatus,
    StorageStatus,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.getenv("TRICYCLE_RUN_DATABASE_TESTS") != "1",
        reason="requires database tests",
    ),
]


def test_runtime_uses_all_bound_conformers_and_ignores_unbound_topology_matches() -> None:
    engine = create_engine(get_settings().runtime.database_url)
    samples = []
    cleanup_samples = []
    candidate_frame = candidate_geometry = None
    try:
        with Session(engine, expire_on_commit=False) as session:
            samples = [_create_domain_sample(session) for _ in range(3)]
            cleanup_samples = [
                tuple(type(entity)(id=entity.id) for entity in sample) for sample in samples
            ]
            first, second, third = samples
            mapping = first[6]
            level = protocol_level_view(first[3])
            levels = profile_levels(level, level)
            for sample, runtime in zip(samples, [100.0, 200.0, 300.0], strict=True):
                sample[11].running_time_seconds = 1.0
                sample[11].wall_time_seconds = 1.0
                sample[11].cpu_time_seconds = runtime
                sample[11].cpu_time_source = "observed"
                session.add(sample[11])
            participants = session.exec(
                select(LogicalReactionParticipant).where(
                    LogicalReactionParticipant.logical_reaction_id == mapping.logical_reaction_id
                )
            ).all()
            for p in participants:
                session.add(
                    MappedReactionParticipant(
                        mapped_reaction_id=mapping.id,
                        logical_reaction_participant_id=p.id,
                        concrete_topology_id=first[5].id,
                        side=p.side,
                        template_index=0,
                        atom_map_numbers=[1, 2],
                        mapped_smiles="[H:1][H:2]",
                    )
                )
            # The TS has the same topology as both endpoints. Another file also
            # has a frame with that topology, but neither endpoint is bound.
            geometry_values = first[4].model_dump(exclude={"id", "created_at"})
            geometry_values.update(geometry_hash=sha256(uuid4().bytes).hexdigest())
            candidate_geometry = Geometry(id=uuid4(), **geometry_values)
            session.add(candidate_geometry)
            session.flush()
            frame_values = second[1].model_dump(exclude={"id", "created_at"})
            frame_values.update(
                file_frame_index=1,
                frame_index=1,
                geometry_id=candidate_geometry.id,
                topology_id=first[5].id,
                topology_derivation_id=first[12].id,
                optimization_status=OptimizationStatus.NOT_CONVERGED,
            )
            candidate_frame = CalculationFrame(id=uuid4(), **frame_values)
            session.add(candidate_frame)
            node = session.exec(
                select(MappedReactionNode).where(
                    MappedReactionNode.mapped_reaction_id == mapping.id
                )
            ).one()
            session.add(
                MappedReactionNodeGeometry(
                    mapped_reaction_node_id=node.id,
                    geometry_id=third[4].id,
                    component_key="transition-state",
                    component_index=0,
                    coordinate_index=1,
                    is_primary=False,
                )
            )
            session.flush()

            def seconds():
                return (
                    load_mapped_reaction_runtimes(session, [mapping.id])[mapping.id]
                    .for_levels(levels)
                    .seconds()
                )

            assert seconds() == {
                "reactants_running_time_seconds": None,
                "transition_state_running_time_seconds": 400.0,
                "products_running_time_seconds": None,
                "total_running_time_seconds": 400.0,
            }
            # Dropping a TS binding must remove the file even though its
            # successful inference record still refers to this reaction.
            primary = session.exec(
                select(MappedReactionNodeGeometry).where(
                    MappedReactionNodeGeometry.mapped_reaction_node_id == node.id,
                    MappedReactionNodeGeometry.geometry_id == first[4].id,
                )
            ).one()
            session.delete(primary)
            session.flush()
            assert seconds()["transition_state_running_time_seconds"] == 300.0

            # The same file now counts for its explicitly bound stage only.
            endpoint = MappedReactionNode(
                id=uuid4(),
                mapped_reaction_id=mapping.id,
                node_key="reactants",
                node_index=1,
                role=MappedReactionNodeRole.REACTANT,
            )
            session.add(endpoint)
            session.flush()
            session.add(
                MappedReactionNodeGeometry(
                    mapped_reaction_node_id=endpoint.id,
                    geometry_id=candidate_geometry.id,
                    component_key="reactant:0",
                    component_index=0,
                )
            )
            session.flush()
            assert seconds() == {
                "reactants_running_time_seconds": 200.0,
                "transition_state_running_time_seconds": 300.0,
                "products_running_time_seconds": None,
                "total_running_time_seconds": 500.0,
            }
            second[11].cpu_time_seconds = None
            second[11].cpu_time_source = None
            session.add(second[11])
            session.flush()
            times = seconds()
            assert times["total_running_time_seconds"] is None
            assert times["transition_state_running_time_seconds"] == 300.0
            second[10].storage_status = StorageStatus.RETIRED
            session.add(second[10])
            session.flush()
            times = seconds()
            assert times["reactants_running_time_seconds"] is None
            assert times["total_running_time_seconds"] == 300.0
            session.rollback()
    finally:
        with Session(engine) as session:
            for sample in cleanup_samples:
                _delete_domain_sample(session, sample)
        engine.dispose()
