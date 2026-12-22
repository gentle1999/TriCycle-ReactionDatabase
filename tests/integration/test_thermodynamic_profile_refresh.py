"""Regression tests for durable thermodynamic profile refreshes."""

from __future__ import annotations

import asyncio
import hashlib
import os
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from threading import Event, Thread
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, delete, text
from sqlmodel import Session, col, select
from test_domain_query_filters import _create_domain_sample, _delete_domain_sample

from tricycle_reaction_db.application.services import (
    mapped_reaction_thermodynamics_persistence,
    thermodynamic_profile_refresh,
)
from tricycle_reaction_db.application.services.mapped_reaction_thermodynamics_persistence import (
    MAPPED_REACTION_THERMODYNAMICS_POLICY_VERSION,
    enqueue_mapped_reaction_profile_refresh,
    refresh_mapped_reactions_thermodynamics,
)
from tricycle_reaction_db.application.services.molecular_geometry import GeometryPersistenceContext
from tricycle_reaction_db.application.services.molop_artifact_ingestion import (
    reconcile_molop_geometry_context,
)
from tricycle_reaction_db.application.services.reaction_geometry_reconciliation import (
    ensure_transition_state_path,
    mapped_reactions_bound_to_geometries,
    reconcilable_geometry_ids,
    reconcile_geometry_with_reactions,
)
from tricycle_reaction_db.core.config import get_settings
from tricycle_reaction_db.db.models import (
    CalculationFrame,
    CalculationProtocol,
    CalculationSegment,
    LogicalReaction,
    LogicalReactionParticipant,
    MappedReaction,
    MappedReactionEdge,
    MappedReactionNode,
    MappedReactionNodeGeometry,
    MappedReactionParticipant,
    MappedReactionThermodynamicProfile,
    MappedReactionThermodynamicProfileRefreshJob,
    MappedReactionThermodynamicProfileSource,
    Organization,
    Project,
    ThermochemistryResult,
)
from tricycle_reaction_db.db.session import session_factory
from tricycle_reaction_db.domain.enums import (
    LogicalReactionParticipantSide,
    MappedReactionEdgeKind,
    MappedReactionKind,
    MappedReactionNodeRole,
    OptimizationStatus,
    ThermodynamicProfileRefreshJobStatus,
    ThermodynamicProfileSourceVisibility,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.getenv("TRICYCLE_RUN_DATABASE_TESTS") != "1",
        reason="set TRICYCLE_RUN_DATABASE_TESTS=1 to run database tests",
    ),
]


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _uuid(value: UUID | None, *, label: str) -> UUID:
    if not isinstance(value, UUID):
        raise AssertionError(f"{label} must have a UUID")
    return value


def _create_lock_test_graph(engine: object) -> tuple[UUID, UUID, UUID, UUID]:
    """Create a project with exactly one profile-refresh job."""

    organization_id = uuid4()
    project_id = uuid4()
    logical_reaction_id = uuid4()
    mapped_reaction_id = uuid4()
    suffix = uuid4().hex
    with Session(engine, expire_on_commit=False) as session:
        session.add_all(
            [
                Organization(
                    id=organization_id,
                    slug=f"profile-lock-{suffix}",
                    name="Profile lock regression",
                ),
                Project(
                    id=project_id,
                    organization_id=organization_id,
                    slug="profile-lock-test",
                    name="Profile lock regression project",
                ),
            ]
        )
        session.flush()
        session.add_all(
            [
                LogicalReaction(
                    id=logical_reaction_id,
                    project_id=project_id,
                    reaction_key=f"profile-lock-{suffix}",
                    reaction_hash=_hash(f"profile-lock-reaction:{suffix}"),
                ),
                MappedReaction(
                    id=mapped_reaction_id,
                    project_id=project_id,
                    logical_reaction_id=logical_reaction_id,
                    mapped_reaction_key="profile-lock-path",
                    mapped_reaction_kind=MappedReactionKind.OTHER,
                    mapped_reaction_smiles="[H:1][H:2]>>[H:1][H:2]",
                    mapping_hash=_hash(f"profile-lock-mapping:{suffix}"),
                ),
            ]
        )
        session.flush()
        mapped_reaction = session.get(MappedReaction, mapped_reaction_id)
        assert mapped_reaction is not None
        enqueue_mapped_reaction_profile_refresh(
            session,
            [mapped_reaction],
            immediate=True,
        )
        session.commit()
    return organization_id, project_id, logical_reaction_id, mapped_reaction_id


async def _delete_lock_test_graph(
    organization_id: UUID,
    project_id: UUID,
    logical_reaction_id: UUID,
) -> None:
    async with session_factory() as session:
        await session.exec(
            delete(LogicalReaction).where(col(LogicalReaction.id) == logical_reaction_id)
        )
        await session.exec(delete(Project).where(col(Project.id) == project_id))
        await session.exec(delete(Organization).where(col(Organization.id) == organization_id))
        await session.commit()


@pytest.fixture
def profile_session() -> Iterator[Session]:
    """Roll back sample commits, including additional single-point segments."""
    engine = create_engine(get_settings().runtime.database_url)
    try:
        with engine.connect() as connection:
            connection.begin()
            with Session(
                connection, join_transaction_mode="create_savepoint", expire_on_commit=False
            ) as session:
                yield session
    finally:
        engine.dispose()


def _add_single_point(
    session: Session, frame: CalculationFrame, protocol: CalculationProtocol
) -> CalculationFrame:
    """Reuse the TS coordinates for a higher-level electronic calculation."""
    single_point = CalculationProtocol(
        project_id=protocol.project_id,
        protocol_hash=_hash(str(uuid4())),
        qm_software=protocol.qm_software,
        qm_software_version=protocol.qm_software_version,
        method_family="DFT",
        functional="WB97M-V",
        basis_set="DEF2-TZVPP",
        task_requests=["single_point"],
    )
    session.add(single_point)
    session.flush()
    new_segment = CalculationSegment(
        parse_revision_id=frame.parse_revision_id,
        protocol_id=single_point.id,
        segment_index=1,
        source_block_sha256=_hash(str(uuid4())),
    )
    session.add(new_segment)
    session.flush()
    new_frame = CalculationFrame(
        **{
            **frame.model_dump(exclude={"created_at"}),
            "id": uuid4(),
            "segment_id": new_segment.id,
            "file_frame_index": 1,
            "source_block_sha256": new_segment.source_block_sha256,
            "optimization_status": OptimizationStatus.NOT_REQUESTED,
            "frequency_count": None,
            "negative_frequency_count": None,
            "lowest_frequency_cm1": None,
            "electronic_total_energy_hartree": -1.2,
            "selected_energy_hartree": -1.2,
        }
    )
    session.add(new_frame)
    session.flush()
    return new_frame


@pytest.mark.parametrize("mode", ["deferred", "immediate", "direct"])
def test_late_single_point_refreshes_bound_transition_state(
    profile_session: Session, mode: str
) -> None:
    """A TS can gain electronic evidence without becoming an eligible endpoint."""
    session = profile_session
    sample = _create_domain_sample(session)
    frame, _, protocol, geometry = sample[1:5]
    reaction = sample[6]
    frame.optimization_status = OptimizationStatus.CONVERGED
    protocol.functional = "B3LYP"
    protocol.basis_set = "DEF2SVP"
    thermal = session.exec(
        select(ThermochemistryResult).where(ThermochemistryResult.frame_id == frame.id)
    ).one()
    thermal.enthalpy_hartree = -0.95
    thermal.entropy_cal_mol_k = 10.0
    thermal.thermal_enthalpy_correction_hartree = 0.05
    thermal.thermal_gibbs_correction_hartree = 0.1
    ts_node = ensure_transition_state_path(session, mapped_reaction=reaction)
    (initial,) = refresh_mapped_reactions_thermodynamics(session, [reaction])
    assert len(initial.profiles) == 1
    assert "B3LYP" in initial.profiles[0].electronic_level
    session.commit()

    new_frame = _add_single_point(session, frame, protocol)
    assert not reconcilable_geometry_ids(session, {geometry.id}, project_id=reaction.project_id)
    if mode == "direct":
        reconcile_geometry_with_reactions(session, geometry)
    else:
        context = GeometryPersistenceContext(
            project_id=reaction.project_id,
            source_atom_order_authoritative=mode == "deferred",
        )
        context.geometries_to_reconcile[geometry.id] = geometry
        assert reconcile_molop_geometry_context(
            session, context, refresh_thermodynamics=mode == "immediate"
        ) == {reaction.id}
    if mode == "deferred":
        job = session.get(MappedReactionThermodynamicProfileRefreshJob, reaction.id)
        assert job is not None
        assert job.requested_generation == reaction.thermodynamic_profile_generation == 1
        refresh_mapped_reactions_thermodynamics(session, [reaction])

    profiles = session.exec(
        select(MappedReactionThermodynamicProfile).where(
            MappedReactionThermodynamicProfile.mapped_reaction_id == reaction.id
        )
    ).all()
    assert len(profiles) == 2
    (composite,) = [p for p in profiles if "WB97M-V" in p.electronic_level]
    assert "B3LYP" in composite.thermochemistry_level
    assert composite.transition_state_gibbs_free_energy_hartree == pytest.approx(-1.1)
    assert composite.reactants is None and composite.products is None
    sources = session.exec(
        select(MappedReactionThermodynamicProfileSource.calculation_frame_id).where(
            MappedReactionThermodynamicProfileSource.profile_id == composite.id
        )
    ).all()
    assert set(sources) == {frame.id, new_frame.id}
    (source,) = composite.transition_state["topologies"]
    assert source["electronic_source_frame_id"] == str(new_frame.id)
    assert source["thermochemistry_source_frame_id"] == str(frame.id)
    assert (
        session.exec(
            select(MappedReactionNodeGeometry.mapped_reaction_node_id).where(
                MappedReactionNodeGeometry.geometry_id == geometry.id
            )
        ).one()
        == ts_node.id
    )


def test_bound_geometry_refresh_is_scoped_to_touched_project_reactions(
    profile_session: Session,
) -> None:
    session = profile_session
    touched = _create_domain_sample(session)
    untouched = _create_domain_sample(session)
    geometry, reaction = touched[4], touched[6]
    assert not mapped_reactions_bound_to_geometries(session, {geometry.id}, project_id=uuid4())

    context = GeometryPersistenceContext(project_id=reaction.project_id)
    context.geometries_to_reconcile[geometry.id] = geometry
    # An inference and a late frame can both point to the same mapping.
    context.mapped_reactions_to_reconcile[reaction.id] = reaction
    assert reconcile_molop_geometry_context(session, context, refresh_thermodynamics=False) == {
        reaction.id
    }
    assert reaction.thermodynamic_profile_generation == 1
    assert session.get(MappedReactionThermodynamicProfileRefreshJob, untouched[6].id) is None


@pytest.mark.asyncio
async def test_overlapping_uploads_advance_the_locked_profile_generation() -> None:
    """The second upload may already hold a stale ORM identity before taking the lock."""
    engine = create_engine(get_settings().runtime.database_url)
    organization_id, project_id, logical_reaction_id, reaction_id = _create_lock_test_graph(engine)
    try:
        with Session(engine, expire_on_commit=False, autoflush=False) as second:
            stale = second.get(MappedReaction, reaction_id)
            assert stale is not None and stale.thermodynamic_profile_generation == 1
            stale_job = second.get(MappedReactionThermodynamicProfileRefreshJob, reaction_id)
            assert stale_job is not None and stale_job.priority == 0
            with Session(engine) as first:
                reaction = first.get(MappedReaction, reaction_id)
                assert reaction is not None
                enqueue_mapped_reaction_profile_refresh(
                    first, [reaction], immediate=True, priority=80
                )
                first.commit()

            enqueue_mapped_reaction_profile_refresh(
                second, [stale, stale], immediate=True, priority=10
            )
            second.commit()
        with Session(engine) as session:
            current = session.get(MappedReaction, reaction_id)
            job = session.get(MappedReactionThermodynamicProfileRefreshJob, reaction_id)
            assert current is not None and job is not None
            assert current.thermodynamic_profile_generation == job.requested_generation == 3
            assert job.priority == 80
    finally:
        await _delete_lock_test_graph(organization_id, project_id, logical_reaction_id)
        engine.dispose()


@pytest.mark.asyncio
async def test_enqueue_generation_does_not_block_on_source_foreign_key_lock() -> None:
    """Profile/source FK checks must not deadlock a generation lock upgrade."""
    engine = create_engine(get_settings().runtime.database_url, pool_pre_ping=True)
    organization_id, project_id, logical_reaction_id, mapped_reaction_id = _create_lock_test_graph(
        engine
    )
    try:
        # A second transaction models the FK lock retained by a profile
        # writer. The former FOR UPDATE enqueue blocked on this key-share
        # lock while that writer could be waiting for upload source rows.
        with engine.connect() as source_writer:
            source_writer.execute(
                text("SELECT id FROM mapped_reaction WHERE id = :id FOR KEY SHARE"),
                {"id": mapped_reaction_id},
            )
            with Session(engine, expire_on_commit=False) as session:
                session.execute(text("SET LOCAL lock_timeout = '500ms'"))
                reaction = session.get(MappedReaction, mapped_reaction_id)
                assert reaction is not None
                enqueue_mapped_reaction_profile_refresh(session, [reaction], immediate=True)
                session.commit()
                assert reaction.thermodynamic_profile_generation == 2
    finally:
        await _delete_lock_test_graph(organization_id, project_id, logical_reaction_id)
        engine.dispose()


@pytest.mark.asyncio
async def test_profile_calculation_does_not_hold_upload_generation_lock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A source write can advance a generation while profile calculation is paused."""

    sync_engine = create_engine(get_settings().runtime.database_url, pool_pre_ping=True)
    organization_id, project_id, logical_reaction_id, mapped_reaction_id = _create_lock_test_graph(
        sync_engine
    )
    started = Event()
    release = Event()
    write_succeeded = Event()
    thread_errors: list[BaseException] = []

    async def run() -> None:
        async with session_factory() as session:
            job = await session.get(
                MappedReactionThermodynamicProfileRefreshJob,
                mapped_reaction_id,
            )
            assert job is not None
            lease_id = uuid4()
            job.status = ThermodynamicProfileRefreshJobStatus.PROCESSING
            job.lease_id = lease_id
            job.lease_expires_at = datetime.now(UTC) + timedelta(minutes=5)
            session.add(job)
            await session.commit()
            claimed = thermodynamic_profile_refresh.ClaimedProfileRefreshJob(
                mapped_reaction_id=mapped_reaction_id,
                requested_generation=job.requested_generation,
                lease_id=lease_id,
                lease_expires_at=job.lease_expires_at,
            )

        original_build = (
            mapped_reaction_thermodynamics_persistence._build_mapped_reaction_thermodynamics
        )

        def paused_build(*args: object, **kwargs: object) -> object:
            started.set()
            release.wait(timeout=10)
            return original_build(*args, **kwargs)

        monkeypatch.setattr(
            mapped_reaction_thermodynamics_persistence,
            "_build_mapped_reaction_thermodynamics",
            paused_build,
        )

        def perform_upload_generation_write() -> None:
            try:
                if not started.wait(timeout=10):
                    raise AssertionError("profile refresh did not enter its calculation phase")
                with sync_engine.begin() as connection:
                    connection.execute(text("SET LOCAL lock_timeout = '500ms'"))
                    result = connection.execute(
                        text(
                            "UPDATE mapped_reaction "
                            "SET thermodynamic_profile_generation = "
                            "thermodynamic_profile_generation + 1 "
                            "WHERE id = :mapped_reaction_id"
                        ),
                        {"mapped_reaction_id": mapped_reaction_id},
                    )
                    if result.rowcount != 1:
                        raise AssertionError("upload generation update did not match its reaction")
                write_succeeded.set()
            except BaseException as error:  # pragma: no cover - asserted in the test thread
                thread_errors.append(error)
            finally:
                release.set()

        write_thread = Thread(target=perform_upload_generation_write)
        write_thread.start()
        try:
            completed = await asyncio.wait_for(
                thermodynamic_profile_refresh._process_profile_refresh_jobs((claimed,)),
                timeout=20,
            )
        finally:
            release.set()
            write_thread.join(timeout=10)

        assert completed == 0
        assert not write_thread.is_alive()
        assert not thread_errors, thread_errors
        assert write_succeeded.is_set()

        async with session_factory() as session:
            reaction = await session.get(MappedReaction, mapped_reaction_id)
            job = await session.get(
                MappedReactionThermodynamicProfileRefreshJob,
                mapped_reaction_id,
            )
            assert reaction is not None
            assert job is not None
            assert job.status is ThermodynamicProfileRefreshJobStatus.PENDING
            assert job.requested_generation == reaction.thermodynamic_profile_generation
            assert reaction.thermodynamic_profile_generation == 2

    try:
        await run()
    finally:
        await _delete_lock_test_graph(organization_id, project_id, logical_reaction_id)
        sync_engine.dispose()


@pytest.mark.asyncio
async def test_profile_refresh_replaces_stale_rows_and_coalesces_generations() -> None:
    """Queued refreshes replace stale profiles and materialize the newest generation."""

    sync_engine = create_engine(get_settings().runtime.database_url, pool_pre_ping=True)
    sample: tuple[object, ...] | None = None
    mapped_reaction_id: UUID | None = None
    old_profile_id: UUID | None = None
    try:
        with Session(sync_engine, expire_on_commit=False) as session:
            sample = _create_domain_sample(session)
            frame = session.get(
                CalculationFrame,
                _uuid(sample[1].id, label="CalculationFrame"),
            )
            mapped_reaction = session.get(
                MappedReaction,
                _uuid(sample[6].id, label="MappedReaction"),
            )
            logical_reaction = session.get(
                LogicalReaction,
                _uuid(sample[7].id, label="LogicalReaction"),
            )
            geometry_id = _uuid(sample[4].id, label="Geometry")
            assert (
                frame is not None and mapped_reaction is not None and logical_reaction is not None
            )
            assert mapped_reaction.id is not None
            mapped_reaction_id = mapped_reaction.id
            old_profile = session.exec(
                select(MappedReactionThermodynamicProfile).where(
                    col(MappedReactionThermodynamicProfile.mapped_reaction_id) == mapped_reaction.id
                )
            ).one()
            old_profile_id = _uuid(old_profile.id, label="old profile")

            thermochemistry = session.exec(
                select(ThermochemistryResult).where(col(ThermochemistryResult.frame_id) == frame.id)
            ).one()
            thermochemistry.enthalpy_hartree = -0.95
            thermochemistry.entropy_cal_mol_k = 10.0
            frame.optimization_status = OptimizationStatus.CONVERGED
            frame.negative_frequency_count = 0
            frame.lowest_frequency_cm1 = 100.0
            revision = sample[11]
            revision.cpu_time_seconds = 125.0
            revision.cpu_time_source = "observed"
            session.add_all([frame, thermochemistry, revision])

            logical_participants = session.exec(
                select(LogicalReactionParticipant).where(
                    col(LogicalReactionParticipant.logical_reaction_id) == logical_reaction.id
                )
            ).all()
            participants_by_side = {
                participant.side: participant for participant in logical_participants
            }
            reactant_logical = participants_by_side[LogicalReactionParticipantSide.REACTANT]
            product_logical = participants_by_side[LogicalReactionParticipantSide.PRODUCT]
            reactant_participant = MappedReactionParticipant(
                id=uuid4(),
                mapped_reaction_id=mapped_reaction.id,
                logical_reaction_participant_id=_uuid(
                    reactant_logical.id,
                    label="reactant logical participant",
                ),
                side=LogicalReactionParticipantSide.REACTANT,
                template_index=0,
                atom_map_numbers=[1, 2],
                mapped_smiles="[H:1][H:2]",
            )
            product_participant = MappedReactionParticipant(
                id=uuid4(),
                mapped_reaction_id=mapped_reaction.id,
                logical_reaction_participant_id=_uuid(
                    product_logical.id,
                    label="product logical participant",
                ),
                side=LogicalReactionParticipantSide.PRODUCT,
                template_index=0,
                atom_map_numbers=[1, 2],
                mapped_smiles="[H:1][H:2]",
            )
            session.add_all([reactant_participant, product_participant])
            session.flush()

            transition_state_node = session.exec(
                select(MappedReactionNode).where(
                    col(MappedReactionNode.mapped_reaction_id) == mapped_reaction.id,
                    col(MappedReactionNode.role) == MappedReactionNodeRole.TRANSITION_STATE,
                )
            ).one()
            reactant_node = MappedReactionNode(
                id=uuid4(),
                mapped_reaction_id=mapped_reaction.id,
                node_key="profile-refresh-reactant",
                node_index=1,
                role=MappedReactionNodeRole.REACTANT,
            )
            product_node = MappedReactionNode(
                id=uuid4(),
                mapped_reaction_id=mapped_reaction.id,
                node_key="profile-refresh-product",
                node_index=2,
                role=MappedReactionNodeRole.PRODUCT,
            )
            session.add_all([reactant_node, product_node])
            session.flush()
            assert reactant_node.id is not None
            assert product_node.id is not None
            assert transition_state_node.id is not None
            session.add_all(
                [
                    MappedReactionNodeGeometry(
                        mapped_reaction_node_id=reactant_node.id,
                        geometry_id=geometry_id,
                        mapped_reaction_participant_id=_uuid(
                            reactant_participant.id,
                            label="reactant mapped participant",
                        ),
                        component_key="reactant",
                        component_index=0,
                    ),
                    # Leave the product unbound until refresh reconciles its
                    # qualifying geometry. Its cost must appear immediately.
                    MappedReactionEdge(
                        id=uuid4(),
                        mapped_reaction_id=mapped_reaction.id,
                        edge_key="profile-refresh-elementary-step",
                        source_node_id=reactant_node.id,
                        target_node_id=product_node.id,
                        transition_state_node_id=transition_state_node.id,
                        edge_kind=MappedReactionEdgeKind.ELEMENTARY_STEP,
                    ),
                ]
            )
            enqueue_mapped_reaction_profile_refresh(
                session,
                [mapped_reaction],
                immediate=True,
            )
            enqueue_mapped_reaction_profile_refresh(
                session,
                [mapped_reaction],
                immediate=True,
            )
            session.commit()
            assert mapped_reaction.thermodynamic_profile_generation == 2

        assert mapped_reaction_id is not None
        async with session_factory() as session:
            job = await session.get(
                MappedReactionThermodynamicProfileRefreshJob,
                mapped_reaction_id,
            )
            assert job is not None
            lease_id = uuid4()
            job.status = ThermodynamicProfileRefreshJobStatus.PROCESSING
            job.lease_id = lease_id
            job.lease_expires_at = datetime.now(UTC) + timedelta(minutes=5)
            session.add(job)
            await session.commit()
            claimed = thermodynamic_profile_refresh.ClaimedProfileRefreshJob(
                mapped_reaction_id=mapped_reaction_id,
                requested_generation=job.requested_generation,
                lease_id=lease_id,
                lease_expires_at=job.lease_expires_at,
            )

        assert claimed.requested_generation == 2
        assert await thermodynamic_profile_refresh._process_profile_refresh_jobs((claimed,)) == 1

        async with session_factory() as session:
            reaction = await session.get(MappedReaction, mapped_reaction_id)
            assert reaction is not None
            assert reaction.thermodynamic_profile_generation == 2
            assert reaction.thermodynamic_profile_materialized_generation == 2
            assert reaction.thermodynamic_profile_policy_version == (
                MAPPED_REACTION_THERMODYNAMICS_POLICY_VERSION
            )
            profiles = (
                await session.exec(
                    select(MappedReactionThermodynamicProfile).where(
                        col(MappedReactionThermodynamicProfile.mapped_reaction_id)
                        == mapped_reaction_id
                    )
                )
            ).all()
            assert len(profiles) == 1
            profile = profiles[0]
            assert _uuid(profile.id, label="new profile") != old_profile_id
            assert profile.source_evidence_complete is True
            assert profile.source_visibility_status is ThermodynamicProfileSourceVisibility.VISIBLE
            assert profile.reactants is not None
            assert profile.transition_state is not None
            assert profile.products is not None
            assert profile.products_running_time_seconds == 125.0
            assert profile.total_running_time_seconds == 125.0
            assert profile.reactants_gibbs_free_energy_hartree == pytest.approx(-0.9)
            assert profile.transition_state_gibbs_free_energy_hartree == pytest.approx(-0.9)
            assert profile.products_gibbs_free_energy_hartree == pytest.approx(-0.9)
            assert profile.reaction_gibbs_free_energy_kcal_mol == pytest.approx(0.0)
            assert reaction.minimum_reaction_gibbs_free_energy_kcal_mol == pytest.approx(0.0)
            sources = (
                await session.exec(
                    select(MappedReactionThermodynamicProfileSource).where(
                        col(MappedReactionThermodynamicProfileSource.profile_id) == profile.id
                    )
                )
            ).all()
            assert len(sources) >= 1
            assert (
                await session.get(
                    MappedReactionThermodynamicProfileRefreshJob,
                    mapped_reaction_id,
                )
                is None
            )
    finally:
        if sample is not None:
            with Session(sync_engine) as session:
                _delete_domain_sample(session, sample)
        sync_engine.dispose()
