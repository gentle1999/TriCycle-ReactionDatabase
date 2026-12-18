import asyncio
import hashlib
import json
import os
from datetime import UTC, datetime
from typing import Any, cast
from uuid import UUID, uuid4

import numpy as np
import pytest
from httpx import ASGITransport, AsyncClient
from rdkit import Chem
from sqlalchemy import create_engine, delete, func, select, text
from sqlmodel import Session, col

from tricycle_reaction_db.api.app import create_app
from tricycle_reaction_db.application.services import (
    CalculationProtocolQueryService,
    CalculationQueryService,
    GeometryQueryService,
    LogicalReactionQueryService,
    MappedReactionQueryService,
    MolecularTopologyDetailQueryService,
    ParseRevisionQueryService,
    ScientificArrayQueryService,
    TransitionStateInferenceQueryService,
)
from tricycle_reaction_db.application.services.authentication import AuthenticationService
from tricycle_reaction_db.application.services.reaction_geometry_policy import (
    geometry_has_thermodynamic_property_predicate,
)
from tricycle_reaction_db.core.chemistry_config import MAPPED_REACTION_THERMODYNAMICS_POLICY_VERSION
from tricycle_reaction_db.core.config import get_settings
from tricycle_reaction_db.core.units import HARTREE_PER_PARTICLE_TO_KCAL_PER_MOLE_FACTOR
from tricycle_reaction_db.db.models import (
    ArtifactFile,
    ArtifactIngestion,
    CalculationFrame,
    CalculationProtocol,
    CalculationSegment,
    Geometry,
    LogicalReaction,
    LogicalReactionParticipant,
    MappedReaction,
    MappedReactionNode,
    MappedReactionNodeGeometry,
    MappedReactionParticipant,
    MappedReactionThermodynamicProfile,
    MolecularFormula,
    MolecularTopology,
    MolecularTopologyDerivation,
    ParseRevision,
    ScientificArray,
    ThermochemistryResult,
    TransitionStateEndpoint,
    TransitionStateInference,
)
from tricycle_reaction_db.db.session import dispose_engine
from tricycle_reaction_db.domain.enums import (
    ArtifactIngestionStatus,
    ArtifactKind,
    ArtifactVisibility,
    FrameRole,
    GeometryAssignmentKind,
    LogicalReactionParticipantSide,
    MappedReactionKind,
    MappedReactionNodeRole,
    ParseStatus,
    QMSoftware,
    ScientificArrayKind,
    SelectedEnergyKind,
    SourceFormat,
    StorageStatus,
    TransitionStateEndpointDirection,
    TransitionStateInferenceStatus,
)
from tricycle_reaction_db.domain.formulas import ELEMENT_COUNT_VECTOR_SIZE
from tricycle_reaction_db.domain.identity import DEVELOPMENT_USER_ID, SYSTEM_PROJECT_ID

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.getenv("TRICYCLE_RUN_DATABASE_TESTS") != "1",
        reason="set TRICYCLE_RUN_DATABASE_TESTS=1 to run database tests",
    ),
]


def _fixture_hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _create_domain_sample(session: Session) -> tuple[Any, ...]:
    suffix = uuid4().hex
    molecule = Chem.MolFromSmiles("[H][H]")
    assert molecule is not None
    vector = [0] * ELEMENT_COUNT_VECTOR_SIZE
    vector[0] = 2
    formula = MolecularFormula(
        id=uuid4(),
        project_id=SYSTEM_PROJECT_ID,
        hill_formula="H2",
        composition=[{"atomic_number": 1, "isotope": 0, "count": 2}],
        atom_count=2,
        composition_hash=_fixture_hash(f"domain-formula:{suffix}"),
        element_count_vector=vector,
    )
    assert formula.id is not None
    topology = MolecularTopology(
        id=uuid4(),
        project_id=SYSTEM_PROJECT_ID,
        formula_id=formula.id,
        formula=formula,
        mol=molecule,
        canonical_isomeric_smiles="[H][H]",
        graph_hash=_fixture_hash(f"domain-topology:{suffix}"),
        identity_schema_version="domain-filter-test-v1",
        atom_count=2,
        heavy_atom_count=0,
        formal_charge=0,
        radical_electron_count=0,
        fragment_count=1,
    )
    assert topology.id is not None
    coordinates = np.array([[0.0, 0.0, 0.0], [0.74, 0.0, 0.0]], dtype=np.float64)
    geometry_molecule = Chem.Mol(molecule)
    conformer = Chem.Conformer(2)
    for atom_index, (x, y, z) in enumerate(coordinates):
        conformer.SetAtomPosition(atom_index, (float(x), float(y), float(z)))
    conformer.Set3D(True)
    geometry_molecule.AddConformer(conformer, assignId=True)
    derivation = MolecularTopologyDerivation(
        id=uuid4(),
        project_id=SYSTEM_PROJECT_ID,
        topology_id=topology.id,
        topology=topology,
        reconstruction_method="test/domain-filter",
        reconstruction_version="1",
        reconstruction_metadata={"fixture": suffix},
        provenance_hash=_fixture_hash(f"domain-derivation:{suffix}"),
    )
    geometry = Geometry(
        id=uuid4(),
        project_id=SYSTEM_PROJECT_ID,
        topology_id=topology.id,
        topology=topology,
        mol=geometry_molecule,
        internal_coordinates=coordinates,
        internal_coordinate_distances_angstrom=[0.74],
        internal_coordinate_angles_degrees=[0.0],
        internal_coordinate_dihedrals_degrees=[0.0],
        internal_coordinate_hash=_fixture_hash(f"domain-internal:{suffix}"),
        geometry_hash=_fixture_hash(f"domain-geometry:{suffix}"),
        canonicalization_version="domain-filter-test-v1",
    )
    artifact = ArtifactFile(
        id=uuid4(),
        project_id=SYSTEM_PROJECT_ID,
        created_by_user_id=DEVELOPMENT_USER_ID,
        visibility=ArtifactVisibility.PROJECT,
        bucket="domain-filter-integration",
        object_key=f"domain-filter/{suffix}.log",
        content_sha256=_fixture_hash(f"domain-artifact:{suffix}"),
        size_bytes=1,
        original_filename=f"domain-filter-{suffix}.log",
        media_type="text/plain",
        artifact_kind=ArtifactKind.CALCULATION_OUTPUT,
        storage_status=StorageStatus.AVAILABLE,
    )
    assert artifact.id is not None
    revision = ParseRevision(
        id=uuid4(),
        artifact_file_id=artifact.id,
        artifact_file=artifact,
        export_schema_version="domain-filter-test-v1",
        parser_version="test-v1",
        parser_id="tests.domain-filter",
        molop_version="test-v1",
        rdkit_version="test-v1",
        parser_provenance={"fixture": "domain-filter"},
        parser_provenance_hash=_fixture_hash(f"domain-provenance:{suffix}"),
        parser_config_hash=_fixture_hash(f"domain-parser:{suffix}"),
        reconstruction_config_hash=_fixture_hash(f"domain-reconstruction:{suffix}"),
        source_format=SourceFormat.GAUSSIAN_LOG,
        source_encoding="utf-8",
        status=ParseStatus.SUCCEEDED,
        record_sha256=artifact.content_sha256,
        completed_at=datetime.now(UTC),
    )
    protocol = CalculationProtocol(
        project_id=SYSTEM_PROJECT_ID,
        id=uuid4(),
        protocol_hash=_fixture_hash(f"domain-protocol:{suffix}"),
        qm_software=QMSoftware.OTHER,
        qm_software_version=f"domain-{suffix}",
        method_family="DFT",
        solvation_model=None,
        task_requests=["frequency"],
        normalized_spec={"fixture": suffix},
    )
    session.add_all([formula, topology, derivation, geometry, artifact, revision, protocol])
    session.flush()
    assert revision.id is not None and protocol.id is not None
    segment = CalculationSegment(
        id=uuid4(),
        parse_revision_id=revision.id,
        protocol_id=protocol.id,
        segment_index=0,
        source_start_byte=0,
        source_end_byte=1,
        source_start_line=1,
        source_end_line=2,
        source_block_sha256=artifact.content_sha256,
    )
    session.add(segment)
    session.flush()
    assert segment.id is not None and geometry.id is not None and derivation.id is not None
    frame = CalculationFrame(
        id=uuid4(),
        parse_revision_id=revision.id,
        segment_id=segment.id,
        frame_index=0,
        file_frame_index=0,
        frame_role=FrameRole.SINGLE_POINT,
        source_start_byte=0,
        source_end_byte=1,
        source_start_line=1,
        source_end_line=2,
        source_block_sha256=artifact.content_sha256,
        geometry_id=geometry.id,
        topology_derivation_id=derivation.id,
        charge=0,
        multiplicity=1,
        geometry_assignment_kind=GeometryAssignmentKind.PARSED_EXACT,
        observed_coordinates=coordinates,
        observed_coordinate_hash=_fixture_hash(f"domain-observed:{suffix}"),
        observed_to_geometry_atom_indices=[0, 1],
        observed_to_geometry_transform=np.eye(4, dtype=np.float64).reshape(-1).tolist(),
        geometry_assignment_rmsd_angstrom=0.0,
        geometry_assignment_max_abs_angstrom=0.0,
        geometry_assignment_policy_version=MAPPED_REACTION_THERMODYNAMICS_POLICY_VERSION,
        electronic_total_energy_hartree=-1.0,
        selected_energy_hartree=-1.0,
        selected_energy_kind=SelectedEnergyKind.ELECTRONIC_TOTAL,
        energy_selection_policy_version=MAPPED_REACTION_THERMODYNAMICS_POLICY_VERSION,
        frequency_count=1,
        negative_frequency_count=1,
        lowest_frequency_cm1=-100.0,
        running_time_seconds=12.5,
        wall_time_seconds=12.5,
        cpu_time_seconds=48.0,
        cpu_time_source="observed",
        cpu_time_num_processes=4,
    )
    session.add(frame)
    session.flush()
    assert frame.id is not None
    values = np.array([-100.0], dtype=np.float64)
    array = ScientificArray(
        id=uuid4(),
        frame_id=frame.id,
        kind=ScientificArrayKind.VIBRATIONAL_FREQUENCIES,
        ordinal=0,
        unit="cm^-1",
        dtype=str(values.dtype),
        shape=list(values.shape),
        array_nbytes=values.nbytes,
        payload_sha256=_fixture_hash(f"domain-array:{suffix}"),
        data=values,
    )
    thermochemistry = ThermochemistryResult(
        frame_id=frame.id,
        temperature_kelvin=298.15,
        pressure_atm=1.0,
        gibbs_free_energy_hartree=-0.9,
        source_schema_version="domain-filter-test-v1",
    )
    logical_reaction = LogicalReaction(
        id=uuid4(),
        project_id=SYSTEM_PROJECT_ID,
        reaction_key=f"domain-filter:{suffix}",
        label=f"Domain filter {suffix}",
        reaction_hash=_fixture_hash(f"domain-logical:{suffix}"),
    )
    assert logical_reaction.id is not None
    mapped_reaction = MappedReaction(
        id=uuid4(),
        project_id=SYSTEM_PROJECT_ID,
        logical_reaction_id=logical_reaction.id,
        logical_reaction=logical_reaction,
        mapped_reaction_key="domain-filter-path",
        label=f"Domain filter path {suffix}",
        mapped_reaction_kind=MappedReactionKind.OTHER,
        mapped_reaction_smiles="[H:1][H:2]>>[H:1][H:2]",
        mapping_hash=_fixture_hash(f"domain-mapped:{suffix}"),
        minimum_reaction_gibbs_free_energy_kcal_mol=1.0,
        maximum_reaction_gibbs_free_energy_kcal_mol=1.0,
    )
    assert mapped_reaction.id is not None
    profile_state = {"topologies": [{"geometry_id": str(geometry.id)}]}
    profile = MappedReactionThermodynamicProfile(
        id=uuid4(),
        mapped_reaction_id=mapped_reaction.id,
        policy_version=MAPPED_REACTION_THERMODYNAMICS_POLICY_VERSION,
        source_key_hash=_fixture_hash(f"domain-profile:{suffix}"),
        electronic_level=["test"],
        thermochemistry_level=["test"],
        temperature_kelvin=298.15,
        pressure_atm=1.0,
        reactants=profile_state,
        transition_state=None,
        products=profile_state,
        reactants_enthalpy_hartree=-10.0,
        reactants_gibbs_free_energy_hartree=-10.0,
        reactants_entropy_cal_mol_k=0.0,
        products_enthalpy_hartree=-10.0,
        products_gibbs_free_energy_hartree=(
            -10.0 + 1.0 / HARTREE_PER_PARTICLE_TO_KCAL_PER_MOLE_FACTOR
        ),
        products_entropy_cal_mol_k=0.0,
    )
    participants = [
        LogicalReactionParticipant(
            logical_reaction_id=logical_reaction.id,
            topology_id=topology.id,
            side=LogicalReactionParticipantSide.REACTANT,
            participant_index=0,
            stoichiometric_coefficient=1,
        ),
        LogicalReactionParticipant(
            logical_reaction_id=logical_reaction.id,
            topology_id=topology.id,
            side=LogicalReactionParticipantSide.PRODUCT,
            participant_index=0,
            stoichiometric_coefficient=1,
        ),
    ]
    session.add_all([array, thermochemistry, mapped_reaction, profile, *participants])
    session.flush()
    assert mapped_reaction.id is not None
    node = MappedReactionNode(
        id=uuid4(),
        mapped_reaction_id=mapped_reaction.id,
        node_key="transition-state",
        node_index=0,
        role=MappedReactionNodeRole.TRANSITION_STATE,
    )
    session.add(node)
    session.flush()
    assert node.id is not None
    session.add(
        MappedReactionNodeGeometry(
            mapped_reaction_node_id=node.id,
            geometry_id=geometry.id,
            component_key="transition-state",
            component_index=0,
        )
    )
    now = datetime.now(UTC)
    ingestion = ArtifactIngestion(
        id=uuid4(),
        artifact_file_id=artifact.id,
        status=ArtifactIngestionStatus.SUCCEEDED,
        parser_version="test-v1",
        source_frame_count=1,
        transition_state_frame_count=1,
        started_at=now,
        completed_at=now,
    )
    session.add(ingestion)
    session.flush()
    assert ingestion.id is not None
    inference = TransitionStateInference(
        id=uuid4(),
        artifact_ingestion_id=ingestion.id,
        parse_revision_id=revision.id,
        file_frame_index=0,
        imaginary_mode_index=0,
        imaginary_frequency_cm1=-100.0,
        status=TransitionStateInferenceStatus.SUCCEEDED,
        logical_reaction_id=logical_reaction.id,
        mapped_reaction_id=mapped_reaction.id,
        calculation_frame_id=frame.id,
    )
    session.add(inference)
    session.commit()
    return (
        inference,
        frame,
        segment,
        protocol,
        geometry,
        topology,
        mapped_reaction,
        logical_reaction,
        array,
        ingestion,
        artifact,
        revision,
        derivation,
        formula,
    )


def _delete_domain_sample(session: Session, sample: tuple[Any, ...]) -> None:
    (
        _inference,
        _frame,
        _segment,
        protocol,
        geometry,
        topology,
        _mapped_reaction,
        logical_reaction,
        _array,
        ingestion,
        artifact,
        revision,
        derivation,
        formula,
    ) = sample
    for entity in (
        ingestion,
        logical_reaction,
        revision,
        artifact,
        protocol,
        geometry,
        derivation,
        topology,
        formula,
    ):
        stored = session.get(type(entity), entity.id)
        if stored is not None:
            session.delete(stored)
            session.flush()
    session.commit()


def _reaction_geometry_counts(session: Session, mapped_reaction_id: UUID) -> tuple[int, int]:
    total = int(
        session.execute(
            select(func.count())
            .select_from(MappedReactionNodeGeometry)
            .join(
                MappedReactionNode,
                col(MappedReactionNodeGeometry.mapped_reaction_node_id)
                == col(MappedReactionNode.id),
            )
            .where(
                col(MappedReactionNode.mapped_reaction_id) == mapped_reaction_id,
                geometry_has_thermodynamic_property_predicate(
                    col(MappedReactionNodeGeometry.geometry_id)
                ),
            )
        ).scalar_one()
    )
    transition_states = int(
        session.execute(
            select(func.count())
            .select_from(MappedReactionNodeGeometry)
            .join(
                MappedReactionNode,
                col(MappedReactionNodeGeometry.mapped_reaction_node_id)
                == col(MappedReactionNode.id),
            )
            .where(
                col(MappedReactionNode.mapped_reaction_id) == mapped_reaction_id,
                col(MappedReactionNode.role) == MappedReactionNodeRole.TRANSITION_STATE,
                geometry_has_thermodynamic_property_predicate(
                    col(MappedReactionNodeGeometry.geometry_id)
                ),
            )
        ).scalar_one()
    )
    return total, transition_states


def test_frame_detail_links_only_reactions_with_a_bound_transition_state(
    development_query_principal: object,
) -> None:
    engine = create_engine(get_settings().runtime.database_url, pool_pre_ping=True)
    sample: tuple[Any, ...] | None = None
    try:
        with Session(engine, expire_on_commit=False) as session:
            sample = _create_domain_sample(session)
            frame = sample[1]
            geometry = sample[4]
            mapped_reaction = sample[6]
            node = session.execute(
                select(MappedReactionNode).where(
                    col(MappedReactionNode.mapped_reaction_id) == mapped_reaction.id
                )
            ).scalar_one()
            # Multiple TS nodes bound to this geometry must still produce one link.
            second_node = MappedReactionNode(
                id=uuid4(),
                mapped_reaction_id=mapped_reaction.id,
                node_key="transition-state-copy",
                node_index=1,
                role=MappedReactionNodeRole.TRANSITION_STATE,
            )
            session.add(second_node)
            session.flush()
            assert second_node.id is not None
            session.add(
                MappedReactionNodeGeometry(
                    mapped_reaction_node_id=second_node.id,
                    geometry_id=geometry.id,
                    component_key="transition-state-copy",
                    component_index=1,
                    coordinate_index=1,
                    is_primary=False,
                )
            )
            session.commit()

        detail = asyncio.run(
            CalculationQueryService.get_calculation_frame(
                project_id=SYSTEM_PROJECT_ID,
                frame_id=frame.id,
            )
        )
        assert detail is not None
        assert detail.transition_state_mapped_reaction_ids == [mapped_reaction.id]

        with Session(engine) as session:
            for node_id in (node.id, second_node.id):
                stored_node = session.get(MappedReactionNode, node_id)
                assert stored_node is not None
                stored_node.role = MappedReactionNodeRole.REACTANT
            session.commit()

        detail = asyncio.run(
            CalculationQueryService.get_calculation_frame(
                project_id=SYSTEM_PROJECT_ID,
                frame_id=frame.id,
            )
        )
        assert detail is not None
        # The inference still refers to this reaction, but its geometry is no
        # longer bound as a TS. Reactant/product bindings must not yield links.
        assert detail.transition_state_mapped_reaction_ids == []
    finally:
        if sample is not None:
            with Session(engine) as session:
                _delete_domain_sample(session, sample)
        engine.dispose()
        asyncio.run(dispose_engine())


def test_domain_filters_compose_and_preserve_pagination_totals(
    development_query_principal: object,
) -> None:
    engine = create_engine(get_settings().runtime.database_url, pool_pre_ping=True)
    sample: tuple[Any, ...] | None = None
    try:
        with Session(engine, expire_on_commit=False) as session:
            sample = _create_domain_sample(session)
            (
                inference,
                frame,
                segment,
                protocol,
                geometry,
                topology,
                mapped_reaction,
                logical_reaction,
                array,
            ) = sample[:9]
            assert mapped_reaction.id is not None
            geometry_count, ts_geometry_count = _reaction_geometry_counts(
                session, mapped_reaction.id
            )

        inference_page = asyncio.run(
            TransitionStateInferenceQueryService.list_transition_state_inferences(
                project_id=SYSTEM_PROJECT_ID,
                logical_reaction_id=logical_reaction.id,
                mapped_reaction_id=mapped_reaction.id,
                calculation_frame_id=frame.id,
                minimum_imaginary_frequency_cm1=inference.imaginary_frequency_cm1,
                maximum_imaginary_frequency_cm1=inference.imaginary_frequency_cm1,
                limit=1,
                offset=0,
            )
        )
        assert inference_page.page.total == 1
        assert [item.id for item in inference_page.items] == [inference.id]
        assert inference_page.items[0].reactant_product_changed is False

        inference_unchanged_page = asyncio.run(
            TransitionStateInferenceQueryService.list_transition_state_inferences(
                project_id=SYSTEM_PROJECT_ID,
                logical_reaction_id=logical_reaction.id,
                reactant_product_changed=False,
                limit=1,
                offset=0,
            )
        )
        assert inference_unchanged_page.page.total == 1
        inference_changed_page = asyncio.run(
            TransitionStateInferenceQueryService.list_transition_state_inferences(
                project_id=SYSTEM_PROJECT_ID,
                logical_reaction_id=logical_reaction.id,
                reactant_product_changed=True,
                limit=1,
                offset=0,
            )
        )
        assert inference_changed_page.page.total == 0

        frame_page = asyncio.run(
            CalculationQueryService.list_calculation_frames(
                project_id=SYSTEM_PROJECT_ID,
                geometry_id=geometry.id,
                protocol_id=protocol.id,
                segment_index=segment.segment_index,
                frame_index=frame.frame_index,
                file_frame_index=frame.file_frame_index,
                charge=frame.charge,
                multiplicity=frame.multiplicity,
                minimum_frequency_count=frame.frequency_count,
                maximum_frequency_count=frame.frequency_count,
                minimum_negative_frequency_count=frame.negative_frequency_count,
                maximum_negative_frequency_count=frame.negative_frequency_count,
                minimum_lowest_frequency_cm1=frame.lowest_frequency_cm1,
                maximum_lowest_frequency_cm1=frame.lowest_frequency_cm1,
                minimum_energy_hartree=float(frame.selected_energy_hartree),
                maximum_energy_hartree=float(frame.selected_energy_hartree),
                limit=1,
                offset=0,
            )
        )
        assert frame_page.page.total == 1
        assert [item.id for item in frame_page.items] == [frame.id]
        # List summaries are serialized after the query session is closed.
        # Every new clock/provenance field must be in the lightweight projection.
        summary = frame_page.items[0]
        assert summary.running_time_seconds == summary.wall_time_seconds == 12.5
        assert summary.cpu_time_seconds == 48.0
        assert summary.cpu_time_source == "observed"
        assert summary.cpu_time_num_processes == 4

        array_page = asyncio.run(
            ScientificArrayQueryService.list_scientific_arrays(
                project_id=SYSTEM_PROJECT_ID,
                frame_id=frame.id,
                kind=str(array.kind),
                dtype=array.dtype,
                shape=list(array.shape),
                payload_sha256=array.payload_sha256,
                limit=1,
                offset=0,
            )
        )
        assert array_page.page.total == 1
        assert [item.id for item in array_page.items] == [array.id]

        geometry_page = asyncio.run(
            GeometryQueryService.list_geometries(
                project_id=SYSTEM_PROJECT_ID,
                topology_id=topology.id,
                geometry_hash=geometry.geometry_hash,
                topology_derivation_id=frame.topology_derivation_id,
                reaction_node_role=MappedReactionNodeRole.TRANSITION_STATE.value,
                imaginary_frequency_status="transition_state",
                minimum_atom_count=topology.atom_count,
                maximum_atom_count=topology.atom_count,
                limit=1,
                offset=0,
            )
        )
        assert geometry_page.page.total == 1
        assert [item.id for item in geometry_page.items] == [geometry.id]
        assert geometry_page.items[0].is_transition_state is True
        assert geometry_page.items[0].imaginary_frequency_status == "present"

        # Compare the narrow TS candidate page with the ordinary expression
        # path, including pages beyond the result set and identical ordering.
        for page_offset in (0, 1, 10):
            ts_page = asyncio.run(
                GeometryQueryService.list_geometries(
                    project_id=SYSTEM_PROJECT_ID,
                    imaginary_frequency_status="transition_state",
                    limit=1,
                    offset=page_offset,
                )
            )
            reference_page = asyncio.run(
                GeometryQueryService.list_geometries(
                    project_id=SYSTEM_PROJECT_ID,
                    filter_expression=json.dumps(
                        {
                            "operator": "and",
                            "conditions": [
                                {
                                    "field": "imaginary_frequency_status",
                                    "value": "transition_state",
                                },
                                {"field": "minimum_atom_count", "value": 1},
                            ],
                        }
                    ),
                    limit=1,
                    offset=page_offset,
                )
            )
            assert ts_page.page.total == reference_page.page.total
            assert [item.id for item in ts_page.items] == [item.id for item in reference_page.items]

        geometry_detail = asyncio.run(
            GeometryQueryService.get_geometry(
                project_id=SYSTEM_PROJECT_ID,
                geometry_id=geometry.id,
            )
        )
        assert geometry_detail is not None
        assert geometry_detail.is_transition_state is True
        assert geometry_detail.imaginary_frequency_status == "present"

        geometry_and_page = asyncio.run(
            GeometryQueryService.list_geometries(
                project_id=SYSTEM_PROJECT_ID,
                filter_expression=json.dumps(
                    {
                        "operator": "and",
                        "conditions": [
                            {"field": "topology_id", "value": str(topology.id)},
                            {"field": "geometry_hash", "value": geometry.geometry_hash},
                            {
                                "field": "imaginary_frequency_status",
                                "value": "transition_state",
                            },
                            {"field": "minimum_atom_count", "value": topology.atom_count},
                        ],
                    }
                ),
                limit=10,
                offset=0,
            )
        )
        assert geometry_and_page.page.total == 1
        assert [item.id for item in geometry_and_page.items] == [geometry.id]

        geometry_or_page = asyncio.run(
            GeometryQueryService.list_geometries(
                project_id=SYSTEM_PROJECT_ID,
                filter_expression=json.dumps(
                    {
                        "operator": "or",
                        "conditions": [
                            {"field": "geometry_hash", "value": geometry.geometry_hash},
                            {"field": "geometry_hash", "value": "not-a-real-hash"},
                        ],
                    }
                ),
                limit=10,
                offset=0,
            )
        )
        assert geometry_or_page.page.total == 1
        assert [item.id for item in geometry_or_page.items] == [geometry.id]

        geometry_not_page = asyncio.run(
            GeometryQueryService.list_geometries(
                project_id=SYSTEM_PROJECT_ID,
                filter_expression=json.dumps(
                    {
                        "operator": "and",
                        "conditions": [
                            {"field": "geometry_hash", "value": geometry.geometry_hash},
                            {
                                "field": "geometry_hash",
                                "value": geometry.geometry_hash,
                                "negated": True,
                            },
                        ],
                    }
                ),
                limit=10,
                offset=0,
            )
        )
        assert geometry_not_page.page.total == 0
        assert geometry_not_page.items == []

        mapped_page = asyncio.run(
            MappedReactionQueryService.list_mapped_reactions(
                project_id=SYSTEM_PROJECT_ID,
                logical_reaction_id=logical_reaction.id,
                mapping_hash=mapped_reaction.mapping_hash,
                label=mapped_reaction.label,
                node_role=MappedReactionNodeRole.TRANSITION_STATE.value,
                minimum_transition_state_geometry_count=ts_geometry_count,
                maximum_transition_state_geometry_count=ts_geometry_count,
                minimum_geometry_count=geometry_count,
                maximum_geometry_count=geometry_count,
                created_after=mapped_reaction.created_at,
                created_before=mapped_reaction.created_at,
                limit=1,
                offset=0,
            )
        )
        assert mapped_page.page.total == 1
        assert [item.id for item in mapped_page.items] == [mapped_reaction.id]
        assert mapped_page.items[0].reactant_product_changed is False
        mapped_changed_page = asyncio.run(
            MappedReactionQueryService.list_mapped_reactions(
                project_id=SYSTEM_PROJECT_ID,
                logical_reaction_id=logical_reaction.id,
                reactant_product_changed=True,
                limit=1,
                offset=0,
            )
        )
        assert mapped_changed_page.page.total == 0
        assert mapped_reaction.minimum_reaction_gibbs_free_energy_kcal_mol is not None
        reaction_gibbs = mapped_reaction.minimum_reaction_gibbs_free_energy_kcal_mol
        mapped_reaction_gibbs_page = asyncio.run(
            MappedReactionQueryService.list_mapped_reactions(
                project_id=SYSTEM_PROJECT_ID,
                logical_reaction_id=logical_reaction.id,
                minimum_reaction_gibbs_free_energy_kcal_mol=reaction_gibbs - 0.01,
                maximum_reaction_gibbs_free_energy_kcal_mol=reaction_gibbs + 0.01,
                limit=1,
                offset=0,
            )
        )
        assert mapped_reaction_gibbs_page.page.total == 1
        assert [item.id for item in mapped_reaction_gibbs_page.items] == [mapped_reaction.id]

        mapped_second_page = asyncio.run(
            MappedReactionQueryService.list_mapped_reactions(
                project_id=SYSTEM_PROJECT_ID,
                mapping_hash=mapped_reaction.mapping_hash,
                node_role=MappedReactionNodeRole.TRANSITION_STATE.value,
                limit=1,
                offset=1,
            )
        )
        assert mapped_second_page.page.total == 1
        assert mapped_second_page.items == []

        # A negative frequency alone must not classify a geometry as a transition state.
        with Session(engine) as session:
            node = (
                session.execute(
                    select(MappedReactionNode).where(
                        col(MappedReactionNode.mapped_reaction_id) == mapped_reaction.id
                    )
                )
                .scalars()
                .one()
            )
            node.role = MappedReactionNodeRole.INTERMEDIATE
            session.add(node)
            session.commit()
        non_transition_state_detail = asyncio.run(
            GeometryQueryService.get_geometry(
                project_id=SYSTEM_PROJECT_ID,
                geometry_id=geometry.id,
            )
        )
        assert non_transition_state_detail is not None
        assert non_transition_state_detail.is_transition_state is False
        assert non_transition_state_detail.imaginary_frequency_status == "present"

        non_transition_state_page = asyncio.run(
            GeometryQueryService.list_geometries(
                project_id=SYSTEM_PROJECT_ID,
                geometry_hash=geometry.geometry_hash,
                imaginary_frequency_status="transition_state",
                limit=1,
            )
        )
        assert non_transition_state_page.page.total == 0
        negated_transition_state_page = asyncio.run(
            GeometryQueryService.list_geometries(
                project_id=SYSTEM_PROJECT_ID,
                filter_expression=json.dumps(
                    {
                        "operator": "and",
                        "conditions": [
                            {"field": "geometry_hash", "value": geometry.geometry_hash},
                            {
                                "field": "imaginary_frequency_status",
                                "value": "transition_state",
                                "negated": True,
                            },
                        ],
                    }
                ),
                limit=1,
            )
        )
        assert [item.id for item in negated_transition_state_page.items] == [geometry.id]

        logical_page = asyncio.run(
            LogicalReactionQueryService.list_logical_reactions(
                project_id=SYSTEM_PROJECT_ID,
                reaction_hash=logical_reaction.reaction_hash,
                label=logical_reaction.label,
                created_after=logical_reaction.created_at,
                created_before=logical_reaction.created_at,
                limit=1,
                offset=0,
            )
        )
        assert logical_page.page.total == 1
        assert [item.id for item in logical_page.items] == [logical_reaction.id]
        assert logical_page.items[0].reactant_product_changed is False
        logical_min_mapped_page = asyncio.run(
            LogicalReactionQueryService.list_logical_reactions(
                project_id=SYSTEM_PROJECT_ID,
                reaction_hash=logical_reaction.reaction_hash,
                minimum_mapped_reaction_count=1,
                limit=1,
                offset=0,
            )
        )
        assert logical_min_mapped_page.page.total == 1
        assert [item.id for item in logical_min_mapped_page.items] == [logical_reaction.id]
        logical_zero_mapped_page = asyncio.run(
            LogicalReactionQueryService.list_logical_reactions(
                project_id=SYSTEM_PROJECT_ID,
                reaction_hash=logical_reaction.reaction_hash,
                maximum_mapped_reaction_count=0,
                limit=1,
                offset=0,
            )
        )
        assert logical_zero_mapped_page.page.total == 0
        logical_count_expression_page = asyncio.run(
            LogicalReactionQueryService.list_logical_reactions(
                project_id=SYSTEM_PROJECT_ID,
                filter_expression=json.dumps(
                    {
                        "operator": "and",
                        "conditions": [
                            {"field": "reaction_hash", "value": logical_reaction.reaction_hash},
                            {"field": "minimum_mapped_reaction_count", "value": 1},
                        ],
                    }
                ),
                limit=1,
                offset=0,
            )
        )
        assert logical_count_expression_page.page.total == 1
        logical_changed_page = asyncio.run(
            LogicalReactionQueryService.list_logical_reactions(
                project_id=SYSTEM_PROJECT_ID,
                reaction_hash=logical_reaction.reaction_hash,
                reactant_product_changed=True,
                limit=1,
                offset=0,
            )
        )
        assert logical_changed_page.page.total == 0
        with Session(engine) as session:
            product_participant = (
                session.execute(
                    select(LogicalReactionParticipant).where(
                        col(LogicalReactionParticipant.logical_reaction_id) == logical_reaction.id,
                        col(LogicalReactionParticipant.side)
                        == LogicalReactionParticipantSide.PRODUCT,
                    )
                )
                .scalars()
                .one()
            )
            product_participant.stoichiometric_coefficient = 2
            session.add(product_participant)
            session.commit()
        logical_stoichiometry_page = asyncio.run(
            LogicalReactionQueryService.list_logical_reactions(
                project_id=SYSTEM_PROJECT_ID,
                reaction_hash=logical_reaction.reaction_hash,
                reactant_product_changed=True,
                limit=1,
                offset=0,
            )
        )
        assert logical_stoichiometry_page.page.total == 1
        logical_expression_page = asyncio.run(
            LogicalReactionQueryService.list_logical_reactions(
                project_id=SYSTEM_PROJECT_ID,
                filter_expression=json.dumps(
                    {
                        "operator": "and",
                        "conditions": [
                            {"field": "reaction_hash", "value": logical_reaction.reaction_hash},
                            {"field": "reactant_product_changed", "value": True},
                        ],
                    }
                ),
                limit=1,
                offset=0,
            )
        )
        assert logical_expression_page.page.total == 1
        logical_reaction_gibbs_page = asyncio.run(
            LogicalReactionQueryService.list_logical_reactions(
                project_id=SYSTEM_PROJECT_ID,
                reaction_hash=logical_reaction.reaction_hash,
                minimum_reaction_gibbs_free_energy_kcal_mol=reaction_gibbs - 0.01,
                maximum_reaction_gibbs_free_energy_kcal_mol=reaction_gibbs + 0.01,
                limit=1,
                offset=0,
            )
        )
        assert logical_reaction_gibbs_page.page.total == 1
        assert [item.id for item in logical_reaction_gibbs_page.items] == [logical_reaction.id]
        logical_has_reaction_gibbs_page = asyncio.run(
            LogicalReactionQueryService.list_logical_reactions(
                project_id=SYSTEM_PROJECT_ID,
                reaction_hash=logical_reaction.reaction_hash,
                has_reaction_gibbs_free_energy=True,
                limit=1,
                offset=0,
            )
        )
        assert logical_has_reaction_gibbs_page.page.total == 1
        assert [item.id for item in logical_has_reaction_gibbs_page.items] == [logical_reaction.id]
        logical_has_activation_gibbs_page = asyncio.run(
            LogicalReactionQueryService.list_logical_reactions(
                project_id=SYSTEM_PROJECT_ID,
                reaction_hash=logical_reaction.reaction_hash,
                has_activation_gibbs_free_energy=True,
                limit=1,
                offset=0,
            )
        )
        assert logical_has_activation_gibbs_page.page.total == 0
        logical_expression_has_reaction_page = asyncio.run(
            LogicalReactionQueryService.list_logical_reactions(
                project_id=SYSTEM_PROJECT_ID,
                filter_expression=json.dumps(
                    {
                        "operator": "and",
                        "conditions": [
                            {"field": "reaction_hash", "value": logical_reaction.reaction_hash},
                            {"field": "has_reaction_gibbs_free_energy", "value": True},
                        ],
                    }
                ),
                limit=1,
                offset=0,
            )
        )
        assert logical_expression_has_reaction_page.page.total == 1
        logical_expression_without_activation_page = asyncio.run(
            LogicalReactionQueryService.list_logical_reactions(
                project_id=SYSTEM_PROJECT_ID,
                filter_expression=json.dumps(
                    {
                        "operator": "and",
                        "conditions": [
                            {"field": "reaction_hash", "value": logical_reaction.reaction_hash},
                            {"field": "has_activation_gibbs_free_energy", "value": False},
                        ],
                    }
                ),
                limit=1,
                offset=0,
            )
        )
        assert logical_expression_without_activation_page.page.total == 1
    finally:
        if sample is not None:
            with Session(engine) as session:
                _delete_domain_sample(session, sample)
        engine.dispose()
        asyncio.run(dispose_engine())


def test_endpoint_topology_resolves_logical_reactions(
    development_query_principal: object,
) -> None:
    """A TS endpoint topology must be searchable as a reaction topology."""

    engine = create_engine(get_settings().runtime.database_url, pool_pre_ping=True)
    sample: tuple[Any, ...] | None = None
    endpoint_topology: MolecularTopology | None = None
    endpoint_topology_id: UUID | None = None
    endpoint: TransitionStateEndpoint | None = None
    try:
        with Session(engine, expire_on_commit=False) as session:
            sample = _create_domain_sample(session)
            inference, frame, *_rest = sample
            formula = sample[-1]
            assert isinstance(inference, TransitionStateInference)
            assert isinstance(frame, CalculationFrame)
            assert isinstance(formula, MolecularFormula)
            assert formula.id is not None and frame.id is not None
            endpoint_molecule = Chem.MolFromSmiles("[H][H]")
            assert endpoint_molecule is not None

            endpoint_topology = MolecularTopology(
                id=uuid4(),
                project_id=SYSTEM_PROJECT_ID,
                formula_id=formula.id,
                formula=formula,
                mol=endpoint_molecule,
                canonical_isomeric_smiles="[H][H]",
                graph_hash=_fixture_hash(f"domain-endpoint-topology:{uuid4()}"),
                identity_schema_version="domain-filter-test-v1",
                atom_count=2,
                heavy_atom_count=0,
                formal_charge=0,
                radical_electron_count=0,
                fragment_count=1,
            )
            assert endpoint_topology.id is not None
            endpoint_topology_id = endpoint_topology.id
            session.add(endpoint_topology)
            session.flush()
            endpoint = TransitionStateEndpoint(
                id=uuid4(),
                calculation_frame_id=frame.id,
                topology_id=endpoint_topology.id,
                direction=TransitionStateEndpointDirection.NEGATIVE,
                atom_count=2,
                displacement_ratio=0.1,
                source_coordinates=np.array([[0.0, 0.0, 0.0], [0.69, 0.0, 0.0]], dtype=np.float64),
                source_coordinate_hash=_fixture_hash(f"domain-endpoint:{uuid4()}"),
                source_to_topology_atom_indices=[0, 1],
                provenance={"fixture": "domain-filter-endpoint"},
            )
            session.add(endpoint)
            session.commit()

        assert endpoint_topology_id is not None
        detail = asyncio.run(
            MolecularTopologyDetailQueryService.get_topology(
                project_id=SYSTEM_PROJECT_ID,
                topology_id=endpoint_topology_id,
            )
        )
        assert detail is not None
        assert detail.logical_reaction_count == 1

        reactions = asyncio.run(
            LogicalReactionQueryService.list_logical_reactions(
                project_id=SYSTEM_PROJECT_ID,
                topology_id=endpoint_topology_id,
                limit=10,
                offset=0,
            )
        )
        assert reactions.page.total == 1
        assert [item.id for item in reactions.items] == [sample[7].id]
    finally:
        with Session(engine) as session:
            if endpoint is not None and endpoint.id is not None:
                stored_endpoint = session.get(TransitionStateEndpoint, endpoint.id)
                if stored_endpoint is not None:
                    session.delete(stored_endpoint)
                    session.flush()
            if endpoint_topology is not None and endpoint_topology.id is not None:
                stored_topology = session.get(MolecularTopology, endpoint_topology.id)
                if stored_topology is not None:
                    session.delete(stored_topology)
                    session.flush()
            if sample is not None:
                _delete_domain_sample(session, sample)
        engine.dispose()
        asyncio.run(dispose_engine())


def test_transition_state_node_topology_resolves_reactions(
    development_query_principal: object,
) -> None:
    """Only the topology bound at the TS can match a TS-scoped reverse lookup."""

    engine = create_engine(get_settings().runtime.database_url, pool_pre_ping=True)
    sample: tuple[Any, ...] | None = None
    transition_state_topology: MolecularTopology | None = None
    transition_state_derivation: MolecularTopologyDerivation | None = None
    transition_state_geometry: Geometry | None = None
    transition_state_frame: CalculationFrame | None = None
    transition_state_binding: MappedReactionNodeGeometry | None = None
    try:
        with Session(engine, expire_on_commit=False) as session:
            sample = _create_domain_sample(session)
            mapped_reaction = sample[6]
            formula = sample[-1]
            assert isinstance(mapped_reaction, MappedReaction)
            assert isinstance(formula, MolecularFormula)
            assert formula.id is not None

            molecule = Chem.MolFromSmiles("[H][H]")
            assert molecule is not None
            transition_state_topology = MolecularTopology(
                id=uuid4(),
                project_id=SYSTEM_PROJECT_ID,
                formula_id=formula.id,
                mol=molecule,
                canonical_isomeric_smiles="[H][H]",
                graph_hash=_fixture_hash(f"domain-ts-node-topology:{uuid4()}"),
                identity_schema_version="domain-filter-test-v1",
                atom_count=2,
                heavy_atom_count=0,
                formal_charge=0,
                radical_electron_count=0,
                fragment_count=1,
            )
            assert transition_state_topology.id is not None
            transition_state_derivation = MolecularTopologyDerivation(
                id=uuid4(),
                project_id=SYSTEM_PROJECT_ID,
                topology_id=transition_state_topology.id,
                reconstruction_method="test/domain-filter-ts-node",
                reconstruction_version="1",
                reconstruction_metadata={"fixture": "domain-filter-ts-node"},
                provenance_hash=_fixture_hash(f"domain-ts-node-derivation:{uuid4()}"),
            )
            coordinates = np.array(
                [[0.0, 0.0, 0.0], [0.74, 0.0, 0.0]],
                dtype=np.float64,
            )
            geometry_molecule = Chem.Mol(molecule)
            conformer = Chem.Conformer(2)
            for atom_index, (x, y, z) in enumerate(coordinates):
                conformer.SetAtomPosition(atom_index, (float(x), float(y), float(z)))
            conformer.Set3D(True)
            geometry_molecule.AddConformer(conformer, assignId=True)
            transition_state_geometry = Geometry(
                id=uuid4(),
                project_id=SYSTEM_PROJECT_ID,
                topology_id=transition_state_topology.id,
                mol=geometry_molecule,
                internal_coordinates=coordinates,
                internal_coordinate_distances_angstrom=[0.74],
                internal_coordinate_angles_degrees=[0.0],
                internal_coordinate_dihedrals_degrees=[0.0],
                internal_coordinate_hash=_fixture_hash(f"domain-ts-node-internal:{uuid4()}"),
                geometry_hash=_fixture_hash(f"domain-ts-node-geometry:{uuid4()}"),
                canonicalization_version="domain-filter-test-v1",
            )
            session.add_all(
                [
                    transition_state_topology,
                    transition_state_derivation,
                    transition_state_geometry,
                ]
            )
            session.flush()

            sample_frame = sample[1]
            sample_segment = sample[2]
            sample_artifact = sample[10]
            assert isinstance(sample_frame, CalculationFrame)
            assert isinstance(sample_segment, CalculationSegment)
            assert isinstance(sample_artifact, ArtifactFile)
            assert (
                sample_frame.parse_revision_id is not None
                and sample_segment.id is not None
                and transition_state_derivation.id is not None
                and transition_state_geometry.id is not None
            )
            transition_state_frame = CalculationFrame(
                id=uuid4(),
                parse_revision_id=sample_frame.parse_revision_id,
                segment_id=sample_segment.id,
                frame_index=1,
                file_frame_index=1,
                frame_role=FrameRole.SINGLE_POINT,
                source_start_byte=2,
                source_end_byte=3,
                source_start_line=3,
                source_end_line=4,
                source_block_sha256=sample_artifact.content_sha256,
                geometry_id=transition_state_geometry.id,
                topology_derivation_id=transition_state_derivation.id,
                charge=0,
                multiplicity=1,
                geometry_assignment_kind=GeometryAssignmentKind.PARSED_EXACT,
                observed_coordinates=coordinates,
                observed_coordinate_hash=_fixture_hash(f"domain-ts-node-observed:{uuid4()}"),
                observed_to_geometry_atom_indices=[0, 1],
                observed_to_geometry_transform=np.eye(4, dtype=np.float64).reshape(-1).tolist(),
                geometry_assignment_rmsd_angstrom=0.0,
                geometry_assignment_max_abs_angstrom=0.0,
                geometry_assignment_policy_version=MAPPED_REACTION_THERMODYNAMICS_POLICY_VERSION,
                electronic_total_energy_hartree=-1.1,
                selected_energy_hartree=-1.1,
                selected_energy_kind=SelectedEnergyKind.ELECTRONIC_TOTAL,
                energy_selection_policy_version=MAPPED_REACTION_THERMODYNAMICS_POLICY_VERSION,
                frequency_count=1,
                negative_frequency_count=1,
                lowest_frequency_cm1=-100.0,
            )
            session.add(transition_state_frame)
            session.flush()

            # Keep the original topology on the reaction sides, with a distinct TS.
            assert mapped_reaction.id is not None
            reactant_node = (
                session.execute(
                    select(MappedReactionNode)
                    .where(col(MappedReactionNode.mapped_reaction_id) == mapped_reaction.id)
                    .where(col(MappedReactionNode.role) == MappedReactionNodeRole.TRANSITION_STATE)
                )
                .scalars()
                .one()
            )
            reactant_node.role = MappedReactionNodeRole.REACTANT
            reactant_node.node_key = "reactant"
            for participant in sample[7].participants:
                session.add(
                    MappedReactionParticipant(
                        mapped_reaction_id=mapped_reaction.id,
                        logical_reaction_participant_id=participant.id,
                        concrete_topology_id=participant.topology_id,
                        side=participant.side,
                        template_index=0,
                        atom_map_numbers=[1, 2],
                        mapped_smiles="[H:1][H:2]",
                    )
                )
            session.flush()
            node = MappedReactionNode(
                id=uuid4(),
                mapped_reaction_id=mapped_reaction.id,
                node_key="transition-state",
                node_index=1,
                role=MappedReactionNodeRole.TRANSITION_STATE,
            )
            session.add(node)
            session.flush()
            assert node.id is not None and transition_state_geometry.id is not None
            transition_state_binding = MappedReactionNodeGeometry(
                mapped_reaction_node_id=node.id,
                geometry_id=transition_state_geometry.id,
                component_key="transition-state-only-topology",
                component_index=0,
            )
            session.add(transition_state_binding)
            session.commit()

        assert transition_state_topology.id is not None
        detail = asyncio.run(
            MolecularTopologyDetailQueryService.get_topology(
                project_id=SYSTEM_PROJECT_ID,
                topology_id=transition_state_topology.id,
            )
        )
        assert detail is not None
        assert detail.logical_reaction_count == 1

        logical_page = asyncio.run(
            LogicalReactionQueryService.list_logical_reactions(
                project_id=SYSTEM_PROJECT_ID,
                topology_id=transition_state_topology.id,
                limit=10,
                offset=0,
            )
        )
        assert logical_page.page.total == 1
        assert [item.id for item in logical_page.items] == [sample[7].id]

        mapped_page = asyncio.run(
            MappedReactionQueryService.list_mapped_reactions(
                project_id=SYSTEM_PROJECT_ID,
                topology_id=transition_state_topology.id,
                node_role=MappedReactionNodeRole.TRANSITION_STATE.value,
                limit=10,
                offset=0,
            )
        )
        assert mapped_page.page.total == 1
        assert [item.id for item in mapped_page.items] == [sample[6].id]

        participant_page = asyncio.run(
            MappedReactionQueryService.list_mapped_reactions(
                project_id=SYSTEM_PROJECT_ID,
                topology_id=sample[5].id,
            )
        )
        assert [item.id for item in participant_page.items] == [sample[6].id]
        participant_as_ts = asyncio.run(
            MappedReactionQueryService.list_mapped_reactions(
                project_id=SYSTEM_PROJECT_ID,
                topology_id=sample[5].id,
                node_role=MappedReactionNodeRole.TRANSITION_STATE.value,
            )
        )
        assert participant_as_ts.page.total == 0
        assert participant_as_ts.items == []
        for role, expected in (
            (MappedReactionNodeRole.REACTANT, [mapped_reaction.id]),
            (MappedReactionNodeRole.TRANSITION_STATE, []),
        ):
            by_geometry = asyncio.run(
                MappedReactionQueryService.list_mapped_reactions(
                    project_id=SYSTEM_PROJECT_ID,
                    geometry_id=sample[4].id,
                    node_role=role.value,
                )
            )
            assert [item.id for item in by_geometry.items] == expected
    finally:
        with Session(engine) as session:
            if transition_state_binding is not None and transition_state_binding.id is not None:
                stored_binding = session.get(
                    MappedReactionNodeGeometry,
                    transition_state_binding.id,
                )
                if stored_binding is not None:
                    session.delete(stored_binding)
                    session.flush()
            if transition_state_frame is not None and transition_state_frame.id is not None:
                stored_frame = session.get(CalculationFrame, transition_state_frame.id)
                if stored_frame is not None:
                    session.delete(stored_frame)
                    session.flush()
            if transition_state_geometry is not None and transition_state_geometry.id is not None:
                stored_geometry = session.get(Geometry, transition_state_geometry.id)
                if stored_geometry is not None:
                    session.delete(stored_geometry)
                    session.flush()
            if (
                transition_state_derivation is not None
                and transition_state_derivation.id is not None
            ):
                stored_derivation = session.get(
                    MolecularTopologyDerivation,
                    transition_state_derivation.id,
                )
                if stored_derivation is not None:
                    session.delete(stored_derivation)
                    session.flush()
            if transition_state_topology is not None and transition_state_topology.id is not None:
                stored_topology = session.get(MolecularTopology, transition_state_topology.id)
                if stored_topology is not None:
                    session.delete(stored_topology)
                    session.flush()
            if sample is not None:
                _delete_domain_sample(session, sample)
        engine.dispose()
        asyncio.run(dispose_engine())


def test_logical_reaction_creation_time_and_reactant_order_across_pages(
    development_query_principal: object,
) -> None:
    engine = create_engine(get_settings().runtime.database_url, pool_pre_ping=True)
    grouped_reaction_ids: set[UUID] = set()
    grouped_topology_id: UUID | None = None
    grouped_formula_id: UUID | None = None
    try:
        with Session(engine, expire_on_commit=False) as session:
            suffix = uuid4().hex
            molecule = Chem.MolFromSmiles("[H][H]")
            assert molecule is not None
            vector = [0] * ELEMENT_COUNT_VECTOR_SIZE
            vector[0] = 2
            formula = MolecularFormula(
                id=uuid4(),
                project_id=SYSTEM_PROJECT_ID,
                hill_formula="H2",
                composition=[{"atomic_number": 1, "isotope": 0, "count": 2}],
                atom_count=2,
                composition_hash=_fixture_hash(f"grouped-formula:{suffix}"),
                element_count_vector=vector,
            )
            assert formula.id is not None
            topology = MolecularTopology(
                id=uuid4(),
                project_id=SYSTEM_PROJECT_ID,
                formula_id=formula.id,
                formula=formula,
                mol=molecule,
                canonical_isomeric_smiles="[H][H]",
                graph_hash=_fixture_hash(f"grouped-topology:{suffix}"),
                identity_schema_version="grouped-reaction-test-v1",
                atom_count=2,
                heavy_atom_count=0,
                formal_charge=0,
                radical_electron_count=0,
                fragment_count=1,
            )
            session.add_all([formula, topology])
            session.flush()
            assert topology.id is not None
            grouped_formula_id = formula.id
            grouped_topology_id = topology.id
            for index in range(3):
                logical = LogicalReaction(
                    id=uuid4(),
                    project_id=SYSTEM_PROJECT_ID,
                    created_at=datetime(2025, 1, 1 + index // 2, tzinfo=UTC),
                    reaction_key=f"grouped:{suffix}:{index}",
                    label=f"Grouped reaction {index}",
                    reaction_hash=_fixture_hash(f"grouped-logical:{suffix}:{index}"),
                )
                assert logical.id is not None
                mapped = MappedReaction(
                    project_id=SYSTEM_PROJECT_ID,
                    logical_reaction_id=logical.id,
                    logical_reaction=logical,
                    mapped_reaction_key="source-less",
                    label=f"Grouped path {index}",
                    mapped_reaction_kind=MappedReactionKind.OTHER,
                    mapped_reaction_smiles="[H:1][H:2]>>[H:1][H:2]",
                    mapping_hash=_fixture_hash(f"grouped-mapped:{suffix}:{index}"),
                )
                participant = LogicalReactionParticipant(
                    logical_reaction_id=logical.id,
                    topology_id=topology.id,
                    side=LogicalReactionParticipantSide.REACTANT,
                    participant_index=0,
                    stoichiometric_coefficient=1,
                )
                session.add_all([mapped, participant])
                grouped_reaction_ids.add(logical.id)
            session.commit()

            reaction_rows = session.execute(
                select(col(LogicalReaction.id), col(LogicalReaction.created_at))
            ).all()
            reactants_by_reaction: dict[UUID, list[tuple[str, int]]] = {}
            for logical_reaction_id, smiles, coefficient in session.execute(
                select(
                    col(LogicalReactionParticipant.logical_reaction_id),
                    col(MolecularTopology.canonical_isomeric_smiles),
                    col(LogicalReactionParticipant.stoichiometric_coefficient),
                )
                .join(
                    MolecularTopology,
                    col(LogicalReactionParticipant.topology_id) == col(MolecularTopology.id),
                )
                .where(
                    col(LogicalReactionParticipant.side) == LogicalReactionParticipantSide.REACTANT
                )
            ):
                reactants_by_reaction.setdefault(logical_reaction_id, []).append(
                    (smiles, coefficient)
                )

        reaction_created_at: dict[UUID, datetime] = {}
        for row in reaction_rows:
            reaction_created_at[cast(UUID, row[0])] = cast(datetime, row[1])
        page_size = 2

        def page_ids(**sorting: str) -> list[UUID]:
            ids: list[UUID] = []
            for page_offset in range(0, len(reaction_rows), page_size):
                page = asyncio.run(
                    LogicalReactionQueryService.list_logical_reactions(
                        project_id=SYSTEM_PROJECT_ID,
                        limit=page_size,
                        offset=page_offset,
                        **sorting,
                    )
                )
                assert page.page.total == len(reaction_rows)
                ids.extend(item.id for item in page.items)
            return ids

        newest_first = sorted(
            reaction_created_at,
            key=lambda uid: (reaction_created_at[uid], uid),
            reverse=True,
        )
        assert page_ids() == newest_first
        assert page_ids(sort_by="created_at", sort_direction="desc") == newest_first
        assert page_ids(sort_by="created_at", sort_direction="asc") == newest_first[::-1]
        actual_ids = page_ids(sort_by="reactants")
        assert set(actual_ids) == set(reaction_created_at)

        seen_reactant_sets: set[tuple[tuple[str, int], ...]] = set()
        current_reactant_set: tuple[tuple[str, int], ...] | None = None
        current_group_tie_breakers: list[tuple[datetime, UUID]] = []
        group_sizes: list[int] = []
        for logical_reaction_id in actual_ids:
            reactant_set = tuple(sorted(reactants_by_reaction.get(logical_reaction_id, [])))
            if reactant_set != current_reactant_set:
                if current_reactant_set is not None:
                    assert current_group_tie_breakers == sorted(current_group_tie_breakers)
                    group_sizes.append(len(current_group_tie_breakers))
                assert reactant_set not in seen_reactant_sets
                seen_reactant_sets.add(reactant_set)
                current_reactant_set = reactant_set
                current_group_tie_breakers = []
            current_group_tie_breakers.append(
                (reaction_created_at[logical_reaction_id], logical_reaction_id)
            )
        assert current_group_tie_breakers == sorted(current_group_tie_breakers)
        group_sizes.append(len(current_group_tie_breakers))
        assert any(group_size > page_size for group_size in group_sizes)
    finally:
        if (
            grouped_reaction_ids
            or grouped_topology_id is not None
            or grouped_formula_id is not None
        ):
            with Session(engine) as session:
                if grouped_reaction_ids:
                    rows = session.execute(
                        select(LogicalReaction).where(
                            col(LogicalReaction.id).in_(grouped_reaction_ids)
                        )
                    ).scalars()
                    for row in rows:
                        session.delete(row)
                    session.flush()
                if grouped_topology_id is not None:
                    saved_topology = session.get(MolecularTopology, grouped_topology_id)
                    if saved_topology is not None:
                        session.delete(saved_topology)
                        session.flush()
                if grouped_formula_id is not None:
                    saved_formula = session.get(MolecularFormula, grouped_formula_id)
                    if saved_formula is not None:
                        session.delete(saved_formula)
                session.commit()
        engine.dispose()
        asyncio.run(dispose_engine())


def test_protocol_version_family_and_solvation_filters_compose(
    development_query_principal: object,
) -> None:
    engine = create_engine(get_settings().runtime.database_url, pool_pre_ping=True)
    sample: tuple[Any, ...] | None = None
    protocol_id: UUID | None = None
    segment_id: UUID | None = None
    suffix = uuid4().hex
    try:
        with Session(engine, expire_on_commit=False) as session:
            sample = _create_domain_sample(session)
            revision = cast(ParseRevision, sample[11])
            assert revision.id is not None
            parse_revision_id = revision.id
            next_segment_index = (
                int(
                    session.execute(
                        select(func.coalesce(func.max(CalculationSegment.segment_index), -1)).where(
                            col(CalculationSegment.parse_revision_id) == parse_revision_id
                        )
                    ).scalar_one()
                )
                + 1
            )
            protocol = CalculationProtocol(
                project_id=SYSTEM_PROJECT_ID,
                protocol_hash=hashlib.sha256(suffix.encode()).hexdigest(),
                qm_software=QMSoftware.OTHER,
                qm_software_version=f"query-test-{suffix}",
                method_family=f"method-family-{suffix}",
                solvation_model=f"solvation-model-{suffix}",
                task_requests=[],
                normalized_spec={"query_test": suffix},
            )
            session.add(protocol)
            session.flush()
            assert protocol.id is not None
            segment = CalculationSegment(
                parse_revision_id=parse_revision_id,
                protocol_id=protocol.id,
                segment_index=next_segment_index,
                source_start_byte=0,
                source_end_byte=1,
                source_start_line=1,
                source_end_line=2,
                source_block_sha256=hashlib.sha256(f"segment-{suffix}".encode()).hexdigest(),
            )
            session.add(segment)
            session.commit()
            protocol_id = protocol.id
            assert segment.id is not None
            segment_id = segment.id

        revisions = asyncio.run(
            ParseRevisionQueryService.list_parse_revisions(
                project_id=SYSTEM_PROJECT_ID,
                artifact_file_id=revision.artifact_file_id,
                newest_first=True,
                include_protocols=True,
                limit=1,
            )
        )
        protocols = revisions.items[0].segment_protocols
        assert [item.segment_index for item in protocols] == [0, next_segment_index]
        assert protocols[0].task_requests == ["frequency"]
        assert protocols[1].id == protocol_id
        assert protocols[1].solvation_model == protocol.solvation_model

        page = asyncio.run(
            CalculationProtocolQueryService.list_calculation_protocols(
                project_id=SYSTEM_PROJECT_ID,
                qm_software_version=protocol.qm_software_version,
                method_family=protocol.method_family,
                solvation_model=protocol.solvation_model,
                limit=1,
                offset=0,
            )
        )
        assert page.page.total == 1
        assert [item.id for item in page.items] == [protocol_id]
    finally:
        if protocol_id is not None or segment_id is not None:
            with Session(engine) as session:
                if segment_id is not None:
                    stored_segment = session.get(CalculationSegment, segment_id)
                    if stored_segment is not None:
                        session.delete(stored_segment)
                        session.flush()
                if protocol_id is not None:
                    stored_protocol = session.get(CalculationProtocol, protocol_id)
                    if stored_protocol is not None:
                        session.delete(stored_protocol)
                session.commit()
                if sample is not None:
                    _delete_domain_sample(session, sample)
        elif sample is not None:
            with Session(engine) as session:
                _delete_domain_sample(session, sample)
        engine.dispose()
        asyncio.run(dispose_engine())


def _sequential_scan_relations(plan: dict[str, Any]) -> set[str]:
    relations = {
        str(plan["Relation Name"])
        for _ in [None]
        if plan.get("Node Type") == "Seq Scan" and plan.get("Relation Name") is not None
    }
    for child in plan.get("Plans", []):
        relations.update(_sequential_scan_relations(child))
    return relations


def test_low_selectivity_metadata_scans_have_bounded_cost() -> None:
    engine = create_engine(get_settings().runtime.database_url, pool_pre_ping=True)
    scan_row_limits = {
        "calculation_frame": 10_000,
        "scientific_array": 25_000,
        "molecular_topology": 10_000,
        "calculation_protocol": 1_000,
    }
    statements = {
        "frame frequency metadata": """
            SELECT count(*) FROM calculation_frame
            WHERE frequency_count BETWEEN 1 AND 1000
              AND negative_frequency_count BETWEEN 1 AND 1
        """,
        "array dtype and shape": """
            SELECT count(*) FROM scientific_array
            WHERE dtype = 'float64' AND shape = ARRAY[24, 3]
        """,
        "geometry atom count": """
            SELECT count(*) FROM geometry
            WHERE topology_id IN (
                SELECT id FROM molecular_topology WHERE atom_count BETWEEN 1 AND 100
            )
        """,
        "protocol metadata": """
            SELECT count(*) FROM calculation_protocol
            WHERE qm_software_version IS NOT NULL
              AND method_family = 'DFT'
              AND solvation_model IS NULL
        """,
    }
    try:
        with engine.connect() as connection:
            relation_counts = {
                relation: int(
                    connection.execute(text(f"SELECT count(*) FROM {relation}")).scalar_one()
                )
                for relation in scan_row_limits
            }
            for label, statement in statements.items():
                explain = connection.execute(
                    text(f"EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) {statement}")
                ).scalar_one()[0]
                plan = explain["Plan"]
                execution_time_ms = float(explain["Execution Time"])
                assert execution_time_ms < 250.0, (
                    f"{label} metadata filter took {execution_time_ms:.3f} ms"
                )
                for relation in _sequential_scan_relations(plan):
                    if relation in scan_row_limits:
                        assert relation_counts[relation] <= scan_row_limits[relation], (
                            f"{label} sequentially scans {relation_counts[relation]} rows in "
                            f"{relation}; add a selective index or refresh this benchmark"
                        )
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    ("method", "parameters", "message"),
    [
        (
            LogicalReactionQueryService.list_logical_reactions,
            {
                "created_after": datetime(2026, 1, 2, tzinfo=UTC),
                "created_before": datetime(2026, 1, 1, tzinfo=UTC),
            },
            "created_after cannot exceed created_before",
        ),
        (
            MappedReactionQueryService.list_mapped_reactions,
            {
                "minimum_transition_state_geometry_count": 2,
                "maximum_transition_state_geometry_count": 1,
            },
            "minimum_transition_state_geometry_count cannot exceed",
        ),
        (
            MappedReactionQueryService.list_mapped_reactions,
            {"minimum_geometry_count": 2, "maximum_geometry_count": 1},
            "minimum_geometry_count cannot exceed maximum_geometry_count",
        ),
        (
            LogicalReactionQueryService.list_logical_reactions,
            {
                "minimum_reaction_gibbs_free_energy_kcal_mol": 2.0,
                "maximum_reaction_gibbs_free_energy_kcal_mol": 1.0,
            },
            "minimum_reaction_gibbs_free_energy_kcal_mol cannot exceed",
        ),
        (
            MappedReactionQueryService.list_mapped_reactions,
            {
                "minimum_reaction_gibbs_free_energy_kcal_mol": 2.0,
                "maximum_reaction_gibbs_free_energy_kcal_mol": 1.0,
            },
            "minimum_reaction_gibbs_free_energy_kcal_mol cannot exceed",
        ),
        (
            MappedReactionQueryService.list_mapped_reactions,
            {
                "created_after": datetime(2026, 1, 2, tzinfo=UTC),
                "created_before": datetime(2026, 1, 1, tzinfo=UTC),
            },
            "created_after cannot exceed created_before",
        ),
        (
            GeometryQueryService.list_geometries,
            {"minimum_atom_count": 2, "maximum_atom_count": 1},
            "minimum_atom_count cannot exceed maximum_atom_count",
        ),
        (
            TransitionStateInferenceQueryService.list_transition_state_inferences,
            {
                "minimum_imaginary_frequency_cm1": -100.0,
                "maximum_imaginary_frequency_cm1": -200.0,
            },
            "minimum_imaginary_frequency_cm1 cannot exceed",
        ),
        (
            CalculationQueryService.list_calculation_frames,
            {"minimum_frequency_count": 2, "maximum_frequency_count": 1},
            "minimum_frequency_count cannot exceed maximum_frequency_count",
        ),
        (
            CalculationQueryService.list_calculation_frames,
            {"minimum_negative_frequency_count": 2, "maximum_negative_frequency_count": 1},
            "minimum_negative_frequency_count cannot exceed",
        ),
        (
            CalculationQueryService.list_calculation_frames,
            {"minimum_lowest_frequency_cm1": -100.0, "maximum_lowest_frequency_cm1": -200.0},
            "minimum_lowest_frequency_cm1 cannot exceed",
        ),
        (
            CalculationQueryService.list_calculation_frames,
            {"minimum_energy_hartree": -10.0, "maximum_energy_hartree": -20.0},
            "minimum_energy_hartree cannot exceed maximum_energy_hartree",
        ),
        (
            ScientificArrayQueryService.list_scientific_arrays,
            {"shape": []},
            "shape must contain nonnegative dimensions",
        ),
        (
            ScientificArrayQueryService.list_scientific_arrays,
            {"shape": [3, -1]},
            "shape must contain nonnegative dimensions",
        ),
    ],
)
def test_domain_filter_bounds_are_validated(
    method: Any,
    parameters: dict[str, Any],
    message: str,
) -> None:
    with pytest.raises(ValueError, match=message):
        asyncio.run(method(project_id=SYSTEM_PROJECT_ID, **parameters))


@pytest.mark.asyncio
async def test_logical_reaction_totals_include_all_child_paths_before_pagination(
    development_query_principal: object,
) -> None:
    engine = create_engine(get_settings().runtime.database_url, pool_pre_ping=True)
    samples: list[tuple[Any, ...]] = []
    try:
        with Session(engine, expire_on_commit=False) as session:
            samples.extend(_create_domain_sample(session) for _ in range(2))
            geometry = samples[0][4]
            logical = samples[0][7]
            alternate = MappedReaction(
                id=uuid4(),
                project_id=SYSTEM_PROJECT_ID,
                logical_reaction_id=logical.id,
                mapped_reaction_key="alternate-totals-path",
                mapped_reaction_kind=MappedReactionKind.OTHER,
                # This child does not match the structure query below, but is
                # still part of the matched logical path's totals.
                mapped_reaction_smiles="[H:1][H:2]>>[H:1].[H:2]",
                mapping_hash=_fixture_hash(f"totals-alternate:{uuid4()}"),
            )
            session.add(alternate)
            session.flush()
            assert alternate.id is not None
            for index, role in enumerate(
                (MappedReactionNodeRole.TRANSITION_STATE, MappedReactionNodeRole.REACTANT)
            ):
                node = MappedReactionNode(
                    id=uuid4(),
                    mapped_reaction_id=alternate.id,
                    node_key=f"totals-node-{index}",
                    node_index=index,
                    role=role,
                )
                session.add(node)
                session.flush()
                assert node.id is not None
                session.add(
                    MappedReactionNodeGeometry(
                        mapped_reaction_node_id=node.id,
                        geometry_id=geometry.id,
                        component_key="totals-geometry",
                        component_index=0,
                    )
                )
            session.commit()

        expression = json.dumps(
            {
                "operator": "or",
                "conditions": [
                    {"field": "reaction_hash", "value": sample[7].reaction_hash}
                    for sample in samples
                ],
            }
        )
        for offset in (0, 1, 10):
            result = await LogicalReactionQueryService.list_logical_reactions(
                project_id=SYSTEM_PROJECT_ID,
                filter_expression=expression,
                limit=1,
                offset=offset,
            )
            assert result.page.total == 2
            assert result.mapped_reaction_total == 3
            # The same geometry bound to two mapped paths counts under each
            # path; the reactant binding contributes no TS.
            assert result.transition_state_total == 3
            assert len(result.items) == (1 if offset < 2 else 0)

        totals = await LogicalReactionQueryService.list_logical_reactions(
            project_id=SYSTEM_PROJECT_ID,
            filter_expression=expression,
            include_totals=False,
            totals_only=True,
            limit=1,
        )
        assert totals.items == []
        assert (totals.page.total, totals.mapped_reaction_total, totals.transition_state_total) == (
            2,
            3,
            3,
        )
        # A page fetch must neither execute aggregation nor claim zero totals.
        fast_page = await LogicalReactionQueryService.list_logical_reactions(
            project_id=SYSTEM_PROJECT_ID,
            filter_expression=expression,
            include_totals=False,
            limit=1,
        )
        assert fast_page.page.total == 2
        assert len(fast_page.items) == 1
        assert fast_page.mapped_reaction_total is None
        assert fast_page.transition_state_total is None

        structure = await LogicalReactionQueryService.list_logical_reactions(
            project_id=SYSTEM_PROJECT_ID,
            reaction_hash=samples[0][7].reaction_hash,
            reaction_smarts="[H:1][H:2]>>[H:1][H:2]",
        )
        assert structure.page.total == 1
        assert structure.mapped_reaction_total == 2
        assert structure.transition_state_total == 2

        empty = await LogicalReactionQueryService.list_logical_reactions(
            project_id=SYSTEM_PROJECT_ID,
            reaction_hash=_fixture_hash(f"totals-missing:{uuid4()}"),
        )
        assert empty.page.total == empty.mapped_reaction_total == empty.transition_state_total == 0

        # Keep the totals consistent with the TS geometry admission policy.
        with Session(engine) as session:
            thermochemistry = session.execute(
                select(ThermochemistryResult).where(
                    col(ThermochemistryResult.frame_id) == samples[0][1].id
                )
            ).scalar_one()
            session.delete(thermochemistry)
            session.commit()
        result = await LogicalReactionQueryService.list_logical_reactions(
            project_id=SYSTEM_PROJECT_ID,
            filter_expression=expression,
        )
        assert result.mapped_reaction_total == 3
        assert result.transition_state_total == 1
        # Retiring the remaining source removes catalog membership, so the
        # fast ownership path must still exclude its TS from the aggregate.
        with Session(engine) as session:
            artifact = session.get(ArtifactFile, samples[1][10].id)
            assert artifact is not None
            artifact.storage_status = StorageStatus.RETIRED
            session.add(artifact)
            session.commit()
        retired = await LogicalReactionQueryService.list_logical_reactions(
            project_id=SYSTEM_PROJECT_ID,
            filter_expression=expression,
            totals_only=True,
        )
        assert retired.mapped_reaction_total == 3
        assert retired.transition_state_total == 0

        denied = await LogicalReactionQueryService.list_logical_reactions(
            project_id=uuid4(),
            totals_only=True,
        )
        assert (
            denied.page.total == denied.mapped_reaction_total == denied.transition_state_total == 0
        )
    finally:
        with Session(engine) as session:
            for sample in samples:
                _delete_domain_sample(session, sample)
        engine.dispose()


def test_empty_spectrum_is_not_a_zero_negative_frequency_result(
    development_query_principal: object,
) -> None:
    engine = create_engine(get_settings().runtime.database_url, pool_pre_ping=True)
    sample: tuple[Any, ...] | None = None
    try:
        with Session(engine, expire_on_commit=False) as session:
            sample = _create_domain_sample(session)
            frame = cast(CalculationFrame, sample[1])
            for count, status in ((0, "unavailable"), (1, "absent")):
                frame.frequency_count = count
                frame.lowest_frequency_cm1 = 42.0 if count else None
                frame.negative_frequency_count = 0
                session.commit()
                frames = asyncio.run(
                    CalculationQueryService.list_calculation_frames(
                        project_id=SYSTEM_PROJECT_ID,
                        geometry_id=frame.geometry_id,
                        has_frequencies=bool(count),
                    )
                )
                assert frames.page.total == 1
                assert frames.items[0].negative_frequency_count == (0 if count else None)
                matches = asyncio.run(
                    CalculationQueryService.list_calculation_frames(
                        project_id=SYSTEM_PROJECT_ID,
                        geometry_id=frame.geometry_id,
                        maximum_negative_frequency_count=0,
                    )
                )
                assert matches.page.total == count
                detail = asyncio.run(
                    GeometryQueryService.get_geometry(
                        project_id=SYSTEM_PROJECT_ID,
                        geometry_id=frame.geometry_id,
                    )
                )
                assert detail is not None
                assert detail.imaginary_frequency_status == status
                geometries = asyncio.run(
                    GeometryQueryService.list_geometries(
                        project_id=SYSTEM_PROJECT_ID,
                        topology_id=sample[5].id,
                        imaginary_frequency_status=status,
                    )
                )
                assert [item.id for item in geometries.items] == [frame.geometry_id]
    finally:
        if sample is not None:
            with Session(engine) as session:
                _delete_domain_sample(session, sample)
        engine.dispose()


@pytest.mark.asyncio
@pytest.mark.usefixtures("authenticated_http")
async def test_calculation_jsonl_native_download_and_scope(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "tricycle_reaction_db.application.services.calculation_export._PAGE_SIZE", 1
    )
    engine = create_engine(get_settings().runtime.database_url, pool_pre_ping=True)
    samples: list[tuple[Any, ...]] = []
    try:
        with Session(engine, expire_on_commit=False) as session:
            for _ in range(2):
                samples.append(_create_domain_sample(session))
            frame = samples[0][1]
            frame.frequency_count = 0
            frame.negative_frequency_count = 0
            frame.lowest_frequency_cm1 = None
            session.commit()
        path = "/api/workspace/calculations.jsonl"
        config = get_settings().identity
        token = AuthenticationService.csrf_token("test-export-session")
        async with AsyncClient(
            transport=ASGITransport(app=create_app()),
            base_url="https://test",
            cookies={
                config.session_cookie_name: "test-export-session",
                config.csrf_cookie_name: token,
            },
        ) as client:
            params = {
                "project_id": str(SYSTEM_PROJECT_ID),
                "dataset": "files",
                "selection": "files",
                "record_ids": [str(sample[10].id) for sample in samples],
            }
            assert (await client.post(path, data=params)).status_code == 403
            params[config.csrf_header_name] = token
            files = await client.post(path, data=params)
            assert files.status_code == 200, files.text
            records = [json.loads(line) for line in files.text.splitlines()]
            assert len(records) == 2
            assert records[0]["latest_revision"]["segment_protocols"][0]["task_requests"] == [
                "frequency"
            ]
            assert files.headers["content-disposition"].endswith('"calculation-files.jsonl"')
            params["dataset"] = "frames"
            frames = await client.post(path, data=params)
            assert frames.status_code == 200, frames.text
            exported = {r["id"]: r for r in map(json.loads, frames.text.splitlines())}
            assert set(exported) == {str(sample[1].id) for sample in samples}
            assert exported[str(frame.id)]["negative_frequency_count"] is None
            assert exported[str(frame.id)]["wall_time_seconds"] == 12.5
            assert exported[str(frame.id)]["cpu_time_seconds"] == 48.0
            assert exported[str(frame.id)]["protocol"]["task_requests"] == ["frequency"]
            assert exported[str(samples[1][1].id)]["negative_frequency_count"] == 1
            params.update(selection="frames", record_ids=[str(frame.id)])
            single = await client.post(path, data=params)
            assert single.json() == exported[str(frame.id)]
            params["record_ids"] = [str(frame.id), str(uuid4())]
            assert (await client.post(path, data=params)).status_code == 403
            del params["record_ids"]
            assert (await client.post(path, data=params)).status_code == 422
            params.update(selection="scope")
            all_frames = await client.post(path, data=params)
            assert set(exported) <= {
                row["id"] for row in map(json.loads, all_frames.text.splitlines())
            }
            params["project_id"] = str(uuid4())
            assert (await client.post(path, data=params)).status_code == 403
    finally:
        await dispose_engine()
        with Session(engine) as session:
            for sample in reversed(samples):
                _delete_domain_sample(session, sample)
        engine.dispose()


@pytest.mark.asyncio
@pytest.mark.usefixtures("authenticated_http")
async def test_topology_card_counts_visible_geometries_with_thermochemistry() -> None:
    engine = create_engine(get_settings().runtime.database_url, pool_pre_ping=True)
    sample = None
    try:
        with Session(engine, expire_on_commit=False) as session:
            sample = _create_domain_sample(session)
            topology_id = str(sample[5].id)
        async with AsyncClient(
            transport=ASGITransport(app=create_app()), base_url="http://test"
        ) as client:
            response = await client.post(
                "/api/workspace/topologies",
                json={
                    "project_id": str(SYSTEM_PROJECT_ID),
                    "topology_id": topology_id,
                },
            )
            assert response.status_code == 200, response.text
            (item,) = response.json()["items"]
            assert item["id"] == topology_id
            assert item["geometry_count"] == item["thermodynamic_geometry_count"] == 1
            detail = await client.post(
                "/api/molecular_topology_detail_query_service/get_topology",
                json={
                    "project_id": str(SYSTEM_PROJECT_ID),
                    "topology_id": topology_id,
                },
            )
            assert detail.status_code == 200, detail.text
            assert (
                detail.json()["thermodynamic_geometry_count"]
                == item["thermodynamic_geometry_count"]
            )
            assert detail.json()["geometry_count"] == item["geometry_count"]
            assert detail.json()["conformer_count"] == item["conformer_count"] == 1

            # Multiple calculations on one geometry count once. A second
            # nonempty spectrum that contradicts the first disqualifies it.
            extra_id = uuid4()
            for negative in (1, 0, None):
                with Session(engine) as session:
                    if negative == 1:
                        extra = CalculationFrame(
                            **sample[1].model_dump(
                                exclude={"id", "frame_index", "file_frame_index", "created_at"}
                            ),
                            id=extra_id,
                            frame_index=1,
                            file_frame_index=1,
                        )
                        session.add(extra)
                    else:
                        extra = session.get(CalculationFrame, extra_id)
                        assert extra is not None
                        if negative == 0:
                            extra.negative_frequency_count = 0
                            extra.lowest_frequency_cm1 = 100.0
                        else:
                            session.delete(extra)
                    session.commit()
                page = await client.post(
                    "/api/workspace/topologies",
                    json={"project_id": str(SYSTEM_PROJECT_ID), "topology_id": topology_id},
                )
                assert page.status_code == 200, page.text
                (card,) = page.json()["items"]
                assert card["conformer_count"] == int(negative != 0)

            for is_ts, modes, negative, expected in (
                (True, 2, 2, 0),
                (True, 1, 0, 0),
                (False, 1, 1, 0),
                (False, 1, 0, 1),
                (False, 0, 0, 0),
                (False, None, None, 0),
            ):
                with Session(engine) as session:
                    frame = session.get(CalculationFrame, sample[1].id)
                    assert frame is not None
                    frame.frequency_count = modes
                    frame.negative_frequency_count = negative
                    frame.lowest_frequency_cm1 = (-100.0 if negative else 100.0) if modes else None
                    node = session.execute(
                        select(MappedReactionNode).where(
                            col(MappedReactionNode.mapped_reaction_id) == sample[6].id
                        )
                    ).scalar_one()
                    node.role = (
                        MappedReactionNodeRole.TRANSITION_STATE
                        if is_ts
                        else MappedReactionNodeRole.INTERMEDIATE
                    )
                    session.commit()
                page = await client.post(
                    "/api/workspace/topologies",
                    json={
                        "project_id": str(SYSTEM_PROJECT_ID),
                        "topology_id": topology_id,
                        "thermodynamic_only": True,
                        "sort_by": "conformer_count",
                    },
                )
                assert page.status_code == 200, page.text
                (card,) = page.json()["items"]
                assert card["geometry_count"] == card["thermodynamic_geometry_count"] == 1
                assert card["conformer_count"] == expected
    finally:
        await dispose_engine()
        if sample:
            with Session(engine) as session:
                _delete_domain_sample(session, sample)
        engine.dispose()


@pytest.mark.asyncio
@pytest.mark.usefixtures("authenticated_http")
async def test_topology_count_order_ranges_and_thermal_membership() -> None:
    engine = create_engine(get_settings().runtime.database_url, pool_pre_ping=True)
    samples: list[tuple[Any, ...]] = []
    try:
        with Session(engine, expire_on_commit=False) as session:
            for _ in range(6):
                samples.append(_create_domain_sample(session))
            ids = [str(s[5].id) for s in samples]
            # Six equivalent fixture graphs. Group their geometries to give
            # the first two topologies opposite total and thermal rankings.
            for index, owner in [(2, 0), (3, 0), (4, 1)]:
                samples[index][4].topology = samples[owner][5]
            session.flush()
            session.execute(
                delete(ThermochemistryResult).where(
                    col(ThermochemistryResult.frame_id).in_([samples[i][1].id for i in (2, 3, 5)])
                )
            )
            session.commit()

        path = "/api/workspace/topologies"
        expression = json.dumps(
            {
                "operator": "or",
                "conditions": [{"field": "topology_id", "value": key} for key in ids],
            }
        )
        async with AsyncClient(
            transport=ASGITransport(app=create_app()), base_url="http://test"
        ) as client:

            async def query(**kwargs: Any) -> dict[str, Any]:
                response = await client.post(
                    path,
                    json={
                        "project_id": str(SYSTEM_PROJECT_ID),
                        "filter_expression": expression,
                        **kwargs,
                    },
                )
                assert response.status_code == 200, response.text
                return response.json()

            for field, expected in (
                ("geometry_count", [0, 1]),
                ("thermodynamic_geometry_count", [1, 0]),
                ("conformer_count", [1, 0]),
            ):
                for direction, order in (("desc", expected), ("asc", expected[::-1])):
                    for offset, index in enumerate(order):
                        result = await query(
                            sort_by=field,
                            sort_direction=direction,
                            thermodynamic_only=True,
                            limit=1,
                            offset=offset,
                        )
                        assert result["page"]["total"] == 2
                        (item,) = result["items"]
                        assert item["id"] == ids[index]
                        assert (item["geometry_count"], item["thermodynamic_geometry_count"]) == [
                            (3, 1),
                            (2, 2),
                        ][index]
            all_items = await query(
                sort_by="geometry_count", sort_direction="asc", thermodynamic_only=False
            )
            assert [i["geometry_count"] for i in all_items["items"]] == [0, 0, 0, 1, 2, 3]
            assert [i["id"] for i in all_items["items"][:3]] == sorted(ids[2:5])
            assert all_items["items"][3]["thermodynamic_geometry_count"] == 0
            assert [i["conformer_count"] for i in all_items["items"]] == [0, 0, 0, 0, 2, 1]
            bounded = await query(
                filter_expression=json.dumps(
                    {
                        "operator": "and",
                        "conditions": [
                            {"field": "topology_id", "value": ids[0]},
                            {"field": "minimum_geometry_count", "value": 3},
                            {"field": "maximum_thermodynamic_geometry_count", "value": 1},
                            {"field": "minimum_conformer_count", "value": 1},
                        ],
                    }
                )
            )
            assert bounded["page"]["total"] == 1
            # Retiring the only thermal source removes topology 0 from the
            # filtered page, while both nonthermal geometries remain visible.
            with Session(engine) as session:
                artifact = session.get(ArtifactFile, samples[0][10].id)
                assert artifact
                artifact.storage_status = StorageStatus.RETIRED
                session.commit()
            assert (await query(thermodynamic_only=True))["page"]["total"] == 1
            remaining = await query(thermodynamic_only=False)
            item = next(i for i in remaining["items"] if i["id"] == ids[0])
            assert (item["geometry_count"], item["thermodynamic_geometry_count"]) == (2, 0)
            assert item["conformer_count"] == 0
            with Session(engine) as session:
                artifact = session.get(ArtifactFile, samples[0][10].id)
                assert artifact
                artifact.storage_status = StorageStatus.AVAILABLE
                session.commit()
            restored = await query(thermodynamic_only=True)
            assert restored["page"]["total"] == 2
            assert next(i for i in restored["items"] if i["id"] == ids[0])["conformer_count"] == 1
    finally:
        await dispose_engine()
        with Session(engine) as session:
            for sample in reversed(samples):
                _delete_domain_sample(session, sample)
        engine.dispose()
