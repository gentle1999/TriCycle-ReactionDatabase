import json
import os
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from typing import Any, cast
from uuid import UUID, uuid4

import numpy as np
import pytest
import pytest_asyncio
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport
from httpx import ASGITransport, AsyncClient, Timeout
from httpx import Auth as HttpxAuth
from mcp.types import TextContent
from rdkit import Chem
from sqlalchemy import delete, event, text
from sqlmodel import col

from tricycle_reaction_db.api.app import create_app
from tricycle_reaction_db.api.mcp import mcp_dedicated_app
from tricycle_reaction_db.application.services import (
    ArtifactQueryService,
    CalculationProtocolQueryService,
    CalculationQueryService,
    CalculationResultQueryService,
    GeometryQueryService,
    LogicalReactionQueryService,
    MappedReactionQueryService,
    MolecularTopologyDerivationQueryService,
    MolecularTopologyDetailQueryService,
    ReactionEnergyQueryService,
    ReactionThermodynamicAnalyticsService,
    ScientificArrayContentService,
    ScientificArrayNotFoundError,
    ScientificArrayQueryService,
    WorkflowManifestQueryService,
    get_geometry_dof_depiction,
    get_geometry_sdf,
    get_geometry_xyz,
)
from tricycle_reaction_db.application.services.authentication import (
    AuthenticatedPrincipal,
    AuthenticationService,
    reset_current_principal,
    reset_request_context_active,
    set_current_principal,
    set_request_context_active,
)
from tricycle_reaction_db.core.chemistry_config import MAPPED_REACTION_THERMODYNAMICS_POLICY_VERSION
from tricycle_reaction_db.db.models import (
    ArtifactFile,
    ArtifactIngestion,
    CalculationFrame,
    CalculationProtocol,
    CalculationSegment,
    Geometry,
    LogicalReaction,
    LogicalReactionParticipant,
    ManifestArtifactBinding,
    MappedReaction,
    MappedReactionNode,
    MappedReactionNodeGeometry,
    MappedReactionParticipant,
    MappedReactionThermodynamicProfile,
    MappedReactionThermodynamicProfileSource,
    MolecularFormula,
    MolecularTopology,
    MolecularTopologyDerivation,
    Organization,
    ParseRevision,
    Project,
    ProjectMembership,
    ScientificArray,
    ThermochemistryResult,
    TransitionStateEndpoint,
    UserAccount,
    WorkflowManifest,
)
from tricycle_reaction_db.db.session import dispose_engine, engine, session_factory
from tricycle_reaction_db.domain.enums import (
    ArtifactIngestionStatus,
    ArtifactKind,
    ArtifactResolutionStatus,
    ArtifactVisibility,
    FrameRole,
    GeometryAssignmentKind,
    LogicalReactionParticipantSide,
    ManifestArtifactRole,
    MappedReactionKind,
    MappedReactionNodeRole,
    ParseCompleteness,
    ParseStatus,
    ProjectRole,
    ProjectStatus,
    QMSoftware,
    ReactionClass,
    ScientificArrayKind,
    SourceFormat,
    StorageStatus,
    ThermodynamicProfileSourceVisibility,
    TransitionStateEndpointDirection,
    WorkflowManifestStatus,
)
from tricycle_reaction_db.domain.formulas import ELEMENT_COUNT_VECTOR_SIZE

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.getenv("TRICYCLE_RUN_DATABASE_TESTS") != "1",
        reason="set TRICYCLE_RUN_DATABASE_TESTS=1 to run database tests",
    ),
]


@dataclass(frozen=True, slots=True)
class AuthorizationSample:
    principal: AuthenticatedPrincipal
    project_a_id: UUID
    project_b_id: UUID
    artifact_a_id: UUID
    artifact_b_id: UUID
    artifact_private_id: UUID
    public_artifact_id: UUID
    frame_a_id: UUID
    frame_b_id: UUID
    frame_private_id: UUID
    shared_geometry_id: UUID
    private_geometry_id: UUID
    shared_mapped_reaction_id: UUID
    shared_logical_reaction_id: UUID
    private_mapped_reaction_id: UUID
    private_logical_reaction_id: UUID
    scientific_array_a_id: UUID
    scientific_array_b_id: UUID
    protocol_a_id: UUID | None
    derivation_a_id: UUID
    manifest_id: UUID
    binding_id: UUID
    source_less_mapped_reaction_id: UUID
    source_less_logical_reaction_id: UUID
    transition_state_frame_id: UUID


@dataclass(frozen=True, slots=True)
class CalculationSource:
    artifact_id: UUID
    parse_revision_id: UUID
    frame_id: UUID
    scientific_array_id: UUID
    protocol_id: UUID
    derivation_id: UUID
    geometry_id: UUID


def _fixture_hash(value: str) -> str:
    return sha256(value.encode()).hexdigest()


async def _create_topology_and_geometry(
    session: object,
    *,
    suffix: str,
    project_id: UUID,
) -> tuple[MolecularFormula, MolecularTopology, MolecularTopologyDerivation, Geometry]:
    molecule = Chem.MolFromSmiles("[H][H]")
    assert molecule is not None
    element_count_vector = [0] * ELEMENT_COUNT_VECTOR_SIZE
    element_count_vector[0] = 2
    formula = MolecularFormula(
        id=uuid4(),
        project_id=project_id,
        hill_formula="H2",
        composition=[{"atomic_number": 1, "isotope": 0, "count": 2}],
        atom_count=2,
        composition_hash=_fixture_hash(f"authorization-formula:{suffix}"),
        element_count_vector=element_count_vector,
    )
    assert formula.id is not None
    topology = MolecularTopology(
        id=uuid4(),
        project_id=project_id,
        formula_id=formula.id,
        formula=formula,
        mol=molecule,
        canonical_isomeric_smiles="[H][H]",
        graph_hash=_fixture_hash(f"authorization-topology:{suffix}"),
        identity_schema_version="authorization-test-v1",
        atom_count=2,
        heavy_atom_count=0,
        formal_charge=0,
        radical_electron_count=0,
        fragment_count=1,
    )
    assert topology.id is not None
    coordinates = np.array([[0.0, 0.0, 0.0], [0.74, 0.0, 0.0]], dtype=np.float64)
    derivation = MolecularTopologyDerivation(
        id=uuid4(),
        project_id=project_id,
        topology_id=topology.id,
        topology=topology,
        reconstruction_method="test/authorization",
        reconstruction_version="1",
        reconstruction_metadata={"fixture": suffix},
        provenance_hash=_fixture_hash(f"authorization-derivation:{suffix}"),
    )
    geometry_molecule = Chem.Mol(molecule)
    conformer = Chem.Conformer(2)
    for atom_index, (x, y, z) in enumerate(coordinates):
        conformer.SetAtomPosition(atom_index, (float(x), float(y), float(z)))
    conformer.Set3D(True)
    geometry_molecule.AddConformer(conformer, assignId=True)
    geometry = Geometry(
        id=uuid4(),
        project_id=project_id,
        topology_id=topology.id,
        topology=topology,
        mol=geometry_molecule,
        internal_coordinates=coordinates,
        internal_coordinate_distances_angstrom=[0.74],
        internal_coordinate_angles_degrees=[0.0],
        internal_coordinate_dihedrals_degrees=[0.0],
        internal_coordinate_hash=_fixture_hash(f"authorization-internal:{suffix}"),
        geometry_hash=_fixture_hash(f"authorization-geometry:{suffix}"),
        canonicalization_version="authorization-test-v1",
    )
    session.add_all([formula, topology, derivation, geometry])  # type: ignore[attr-defined]
    await session.flush()  # type: ignore[attr-defined]
    return formula, topology, derivation, geometry


async def _create_calculation_source(
    session: object,
    *,
    project_id: UUID,
    user_id: UUID,
    suffix: str,
    geometry: Geometry,
    derivation: MolecularTopologyDerivation,
) -> CalculationSource:
    content_hash = _fixture_hash(f"authorization-artifact:{suffix}")
    now = datetime.now(UTC)
    artifact = ArtifactFile(
        id=uuid4(),
        project_id=project_id,
        created_by_user_id=user_id,
        visibility=ArtifactVisibility.PROJECT,
        bucket="authorization-integration",
        object_key=f"authorization/{suffix}.log",
        content_sha256=content_hash,
        size_bytes=1,
        original_filename=f"authorization-{suffix}.log",
        media_type="text/plain",
        artifact_kind=ArtifactKind.CALCULATION_OUTPUT,
        storage_status=StorageStatus.AVAILABLE,
    )
    assert artifact.id is not None
    revision = ParseRevision(
        id=uuid4(),
        artifact_file_id=artifact.id,
        artifact_file=artifact,
        export_schema_version="authorization-test-v1",
        parser_version="test-v1",
        parser_id="tests.authorization",
        molop_version="test-v1",
        rdkit_version="test-v1",
        parser_provenance={"fixture": "authorization"},
        parser_provenance_hash=_fixture_hash(f"authorization-provenance:{suffix}"),
        parser_config_hash=_fixture_hash(f"authorization-parser-config:{suffix}"),
        reconstruction_config_hash=_fixture_hash(f"authorization-reconstruction:{suffix}"),
        source_format=SourceFormat.GAUSSIAN_LOG,
        source_encoding="utf-8",
        status=ParseStatus.SUCCEEDED,
        record_sha256=content_hash,
        started_at=now,
        completed_at=now,
    )
    ingestion = ArtifactIngestion(
        id=uuid4(),
        artifact_file_id=artifact.id,
        status=ArtifactIngestionStatus.SUCCEEDED,
        parser_version="test-v1",
        source_frame_count=1,
        transition_state_frame_count=0,
        started_at=now,
        completed_at=now,
    )
    protocol = CalculationProtocol(
        project_id=project_id,
        protocol_hash=_fixture_hash(f"authorization-protocol:{suffix}"),
        qm_software=QMSoftware.OTHER,
        qm_software_version="test-v1",
        method_family="test",
        task_requests=[],
        normalized_spec={"fixture": suffix},
    )
    session.add_all([artifact, revision, protocol, ingestion])  # type: ignore[attr-defined]
    await session.flush()  # type: ignore[attr-defined]
    assert artifact.id is not None and revision.id is not None and protocol.id is not None
    segment = CalculationSegment(
        parse_revision_id=revision.id,
        protocol_id=protocol.id,
        segment_index=0,
        source_start_byte=0,
        source_end_byte=1,
        source_start_line=1,
        source_end_line=2,
        source_block_sha256=content_hash,
    )
    session.add(segment)  # type: ignore[attr-defined]
    await session.flush()  # type: ignore[attr-defined]
    assert segment.id is not None and geometry.id is not None and derivation.id is not None
    coordinates = np.array([[0.0, 0.0, 0.0], [0.74, 0.0, 0.0]], dtype=np.float64)
    frame = CalculationFrame(
        parse_revision_id=revision.id,
        segment_id=segment.id,
        frame_index=0,
        file_frame_index=0,
        frame_role=FrameRole.SINGLE_POINT,
        source_start_byte=0,
        source_end_byte=1,
        source_start_line=1,
        source_end_line=2,
        source_block_sha256=content_hash,
        geometry_id=geometry.id,
        topology_derivation_id=derivation.id,
        charge=0,
        multiplicity=1,
        geometry_assignment_kind=GeometryAssignmentKind.PARSED_EXACT,
        observed_coordinates=coordinates,
        observed_coordinate_hash=_fixture_hash(f"authorization-observed:{suffix}"),
        observed_to_geometry_atom_indices=[0, 1],
        observed_to_geometry_transform=np.eye(4, dtype=np.float64).reshape(-1).tolist(),
        geometry_assignment_rmsd_angstrom=0.0,
        geometry_assignment_max_abs_angstrom=0.0,
        geometry_assignment_policy_version="authorization-test-v1",
    )
    session.add(frame)  # type: ignore[attr-defined]
    await session.flush()  # type: ignore[attr-defined]
    assert frame.id is not None
    session.add(  # type: ignore[attr-defined]
        ThermochemistryResult(
            frame_id=frame.id,
            temperature_kelvin=298.15,
            pressure_atm=1.0,
            gibbs_free_energy_hartree=-1.0,
            source_schema_version="authorization-test-v1",
        )
    )
    values = np.zeros((2, 3), dtype=np.float64)
    array = ScientificArray(
        frame_id=frame.id,
        kind=ScientificArrayKind.FORCES,
        ordinal=0,
        unit="hartree/bohr",
        dtype=str(values.dtype),
        shape=list(values.shape),
        array_nbytes=values.nbytes,
        payload_sha256=_fixture_hash(f"authorization-array:{suffix}"),
        data=values,
    )
    session.add(array)  # type: ignore[attr-defined]
    await session.flush()  # type: ignore[attr-defined]
    assert array.id is not None
    return CalculationSource(
        artifact_id=artifact.id,
        parse_revision_id=revision.id,
        frame_id=frame.id,
        scientific_array_id=array.id,
        protocol_id=protocol.id,
        derivation_id=derivation.id,
        geometry_id=geometry.id,
    )


@asynccontextmanager
async def _request_as(principal: AuthenticatedPrincipal) -> AsyncGenerator[None, None]:
    request_token = set_request_context_active()
    principal_token = set_current_principal(principal)
    try:
        yield
    finally:
        reset_current_principal(principal_token)
        reset_request_context_active(request_token)


@pytest_asyncio.fixture
async def authorization_sample() -> AsyncIterator[AuthorizationSample]:
    suffix = uuid4().hex
    user_id = uuid4()
    organization_id = uuid4()
    project_a_id = uuid4()
    project_b_id = uuid4()
    membership_id = uuid4()
    manifest_artifact_id: UUID | None = None
    manifest_id: UUID | None = None
    binding_id: UUID | None = None
    public_artifact_id: UUID | None = None
    source_less_logical_reaction_id: UUID | None = None
    created_artifact_ids: set[UUID] = set()
    created_protocol_ids: set[UUID] = set()
    created_derivation_ids: set[UUID] = set()
    created_geometry_ids: set[UUID] = set()
    created_topology_ids: set[UUID] = set()
    created_formula_ids: set[UUID] = set()
    created_logical_reaction_ids: set[UUID] = set()

    async with session_factory() as session:
        user = UserAccount(id=user_id, display_name=f"Authorization {suffix}")
        organization = Organization(
            id=organization_id,
            slug=f"authorization-{suffix}",
            name=f"Authorization {suffix}",
        )
        project_a = Project(
            id=project_a_id,
            organization_id=organization_id,
            slug="project-a",
            name="Project A",
        )
        project_b = Project(
            id=project_b_id,
            organization_id=organization_id,
            slug="project-b",
            name="Project B",
        )
        membership = ProjectMembership(
            id=membership_id,
            project_id=project_a_id,
            user_id=user_id,
            role=ProjectRole.VIEWER,
        )
        session.add_all([user, organization, project_a, project_b, membership])
        await session.flush()

        (
            shared_formula,
            shared_topology,
            shared_derivation,
            shared_geometry,
        ) = await _create_topology_and_geometry(
            session,
            project_id=project_a_id,
            suffix=f"{suffix}-project-a",
        )
        (
            project_b_formula,
            project_b_topology,
            project_b_derivation,
            project_b_geometry,
        ) = await _create_topology_and_geometry(
            session,
            project_id=project_b_id,
            suffix=f"{suffix}-project-b",
        )
        (
            private_formula,
            private_topology,
            private_derivation,
            private_geometry,
        ) = await _create_topology_and_geometry(
            session,
            project_id=project_b_id,
            suffix=f"{suffix}-private",
        )
        source_a = await _create_calculation_source(
            session,
            project_id=project_a_id,
            user_id=user_id,
            suffix=f"{suffix}-a",
            geometry=shared_geometry,
            derivation=shared_derivation,
        )
        source_b = await _create_calculation_source(
            session,
            project_id=project_b_id,
            user_id=user_id,
            suffix=f"{suffix}-b",
            geometry=project_b_geometry,
            derivation=project_b_derivation,
        )
        private_source = await _create_calculation_source(
            session,
            project_id=project_b_id,
            user_id=user_id,
            suffix=f"{suffix}-private",
            geometry=private_geometry,
            derivation=private_derivation,
        )

        shared_logical_reaction = LogicalReaction(
            id=uuid4(),
            project_id=project_a_id,
            reaction_key=f"authorization-shared:{suffix}",
            label="Authorization shared reaction",
            reaction_hash=_fixture_hash(f"authorization-shared-logical:{suffix}"),
        )
        assert shared_logical_reaction.id is not None
        shared_mapped_reaction = MappedReaction(
            logical_reaction_id=shared_logical_reaction.id,
            logical_reaction=shared_logical_reaction,
            project_id=project_a_id,
            mapped_reaction_key="shared-path",
            label="Authorization shared mapped reaction",
            mapped_reaction_kind=MappedReactionKind.OTHER,
            mapped_reaction_smiles="[H:1][H:2]>>[H:1][H:2]",
            mapping_hash=_fixture_hash(f"authorization-shared-mapped:{suffix}"),
        )
        private_logical_reaction = LogicalReaction(
            id=uuid4(),
            project_id=project_b_id,
            reaction_key=f"authorization-private:{suffix}",
            label="Authorization private reaction",
            reaction_hash=_fixture_hash(f"authorization-private-logical:{suffix}"),
        )
        assert private_logical_reaction.id is not None
        private_mapped_reaction = MappedReaction(
            logical_reaction_id=private_logical_reaction.id,
            logical_reaction=private_logical_reaction,
            project_id=project_b_id,
            mapped_reaction_key="private-path",
            label="Authorization private mapped reaction",
            mapped_reaction_kind=MappedReactionKind.OTHER,
            mapped_reaction_smiles="[H:1][H:2]>>[H:1][H:2]",
            mapping_hash=_fixture_hash(f"authorization-private-mapped:{suffix}"),
        )
        session.add_all([shared_mapped_reaction, private_mapped_reaction])
        await session.flush()
        assert shared_mapped_reaction.id is not None
        assert shared_logical_reaction.id is not None
        assert private_mapped_reaction.id is not None
        assert private_logical_reaction.id is not None
        shared_node = MappedReactionNode(
            mapped_reaction_id=shared_mapped_reaction.id,
            node_key="shared-node",
            node_index=0,
            role=MappedReactionNodeRole.TRANSITION_STATE,
        )
        private_node = MappedReactionNode(
            mapped_reaction_id=private_mapped_reaction.id,
            node_key="private-node",
            node_index=0,
            role=MappedReactionNodeRole.TRANSITION_STATE,
        )
        session.add_all([shared_node, private_node])
        await session.flush()
        assert shared_node.id is not None and private_node.id is not None
        assert shared_geometry.id is not None and private_geometry.id is not None
        session.add_all(
            [
                MappedReactionNodeGeometry(
                    mapped_reaction_node_id=shared_node.id,
                    geometry_id=shared_geometry.id,
                    component_key="shared",
                    component_index=0,
                ),
                MappedReactionNodeGeometry(
                    mapped_reaction_node_id=private_node.id,
                    geometry_id=private_geometry.id,
                    component_key="private",
                    component_index=0,
                ),
            ]
        )

        assert shared_topology.id is not None
        ts_coordinates = np.array([[0.0, 0.0, 0.0], [0.74, 0.0, 0.0]], dtype=np.float64)
        for direction, displacement in (
            (TransitionStateEndpointDirection.NEGATIVE, -0.05),
            (TransitionStateEndpointDirection.POSITIVE, 0.05),
        ):
            endpoint_coordinates = ts_coordinates.copy()
            endpoint_coordinates[1, 0] += displacement
            session.add(
                TransitionStateEndpoint(
                    calculation_frame_id=source_a.frame_id,
                    topology_id=shared_topology.id,
                    direction=direction,
                    atom_count=2,
                    displacement_ratio=0.1,
                    source_coordinates=endpoint_coordinates,
                    source_coordinate_hash=_fixture_hash(
                        f"authorization-endpoint:{suffix}:{direction.value}"
                    ),
                    source_to_topology_atom_indices=[0, 1],
                    provenance={"fixture": "authorization"},
                )
            )

        artifact_a_id = source_a.artifact_id
        artifact_b_id = source_b.artifact_id
        artifact_private_id = private_source.artifact_id
        frame_a_id = source_a.frame_id
        frame_b_id = source_b.frame_id
        frame_private_id = private_source.frame_id
        array_a_id = source_a.scientific_array_id
        array_b_id = source_b.scientific_array_id
        shared_geometry_id = source_a.geometry_id
        private_geometry_id = private_source.geometry_id
        shared_mapped_reaction_id = shared_mapped_reaction.id
        shared_logical_reaction_id = shared_logical_reaction.id
        private_mapped_reaction_id = private_mapped_reaction.id
        private_logical_reaction_id = private_logical_reaction.id
        created_artifact_ids.update({artifact_a_id, artifact_b_id, artifact_private_id})
        created_protocol_ids.update(
            {source_a.protocol_id, source_b.protocol_id, private_source.protocol_id}
        )
        created_derivation_ids.update(
            {
                source_a.derivation_id,
                source_b.derivation_id,
                private_source.derivation_id,
            }
        )
        created_geometry_ids.update({shared_geometry_id, source_b.geometry_id, private_geometry_id})
        assert private_topology.id is not None
        assert project_b_topology.id is not None
        created_topology_ids.update(
            {shared_topology.id, project_b_topology.id, private_topology.id}
        )
        assert (
            shared_formula.id is not None
            and project_b_formula.id is not None
            and private_formula.id is not None
        )
        created_formula_ids.update({shared_formula.id, project_b_formula.id, private_formula.id})
        created_logical_reaction_ids.update(
            {shared_logical_reaction_id, private_logical_reaction_id}
        )

        public_artifact = ArtifactFile(
            id=uuid4(),
            project_id=project_b_id,
            created_by_user_id=user_id,
            visibility=ArtifactVisibility.PUBLIC,
            bucket=f"authorization-{suffix}",
            object_key=f"authorization/{suffix}/public.log",
            content_sha256=sha256(f"authorization-public:{suffix}".encode()).hexdigest(),
            size_bytes=0,
            original_filename="authorization-public.log",
            media_type="text/plain",
            artifact_kind=ArtifactKind.CALCULATION_OUTPUT,
            storage_status=StorageStatus.PENDING,
        )
        source_less_logical_reaction_id = uuid4()
        source_less_logical_reaction = LogicalReaction(
            id=source_less_logical_reaction_id,
            project_id=project_a_id,
            reaction_key=f"authorization-source-less:{suffix}",
            label="Authorization source-less reaction",
            reaction_class=ReactionClass.CYCLOADDITION,
            reaction_hash=sha256(f"authorization-logical:{suffix}".encode()).hexdigest(),
        )
        source_less_mapped_reaction = MappedReaction(
            logical_reaction_id=source_less_logical_reaction_id,
            logical_reaction=source_less_logical_reaction,
            project_id=project_a_id,
            mapped_reaction_key="source-less-path",
            label="Authorization source-less mapped reaction",
            mapped_reaction_kind=MappedReactionKind.OTHER,
            mapped_reaction_smiles="[H:1][H:2]>>[H:1][H:2]",
            mapping_hash=sha256(f"authorization-mapped:{suffix}".encode()).hexdigest(),
        )
        session.add_all([public_artifact, source_less_mapped_reaction])
        await session.flush()
        assert public_artifact.id is not None
        assert source_less_logical_reaction.id is not None
        assert source_less_mapped_reaction.id is not None
        public_artifact_id = public_artifact.id
        source_less_logical_reaction_id = source_less_logical_reaction.id
        source_less_mapped_reaction_id = source_less_mapped_reaction.id

        manifest_artifact = ArtifactFile(
            id=uuid4(),
            project_id=project_a_id,
            created_by_user_id=user_id,
            visibility=ArtifactVisibility.PROJECT,
            bucket=f"authorization-{suffix}",
            object_key=f"authorization/{suffix}/manifest.json",
            content_sha256=sha256(f"authorization:{suffix}".encode()).hexdigest(),
            size_bytes=2,
            original_filename="manifest.json",
            media_type="application/json",
            artifact_kind=ArtifactKind.WORKFLOW_MANIFEST,
            storage_status=StorageStatus.AVAILABLE,
        )
        session.add(manifest_artifact)
        await session.flush()
        assert manifest_artifact.id is not None
        manifest_artifact_id = manifest_artifact.id
        manifest = WorkflowManifest(
            artifact_file_id=manifest_artifact_id,
            manifest_key=f"authorization:{suffix}",
            revision=1,
            schema_version="authorization-v1",
            payload_sha256=manifest_artifact.content_sha256,
            qc_policy_version="authorization-v1",
            status=WorkflowManifestStatus.VALIDATED,
        )
        session.add(manifest)
        await session.flush()
        assert manifest.id is not None
        manifest_id = manifest.id
        target = await session.get(ArtifactFile, artifact_a_id)
        assert target is not None
        binding = ManifestArtifactBinding(
            workflow_manifest_id=manifest_id,
            artifact_key="project-a-target",
            artifact_file_id=artifact_a_id,
            expected_content_sha256=target.content_sha256,
            artifact_role=ManifestArtifactRole.SUPPORTING,
            reaction_key="authorization",
            path_key="path",
            node_key="node",
            segment_index=0,
            frame_index=0,
            resolution_status=ArtifactResolutionStatus.RESOLVED,
        )
        session.add(binding)
        await session.flush()
        assert binding.id is not None
        binding_id = binding.id
        assert public_artifact_id is not None and manifest_artifact_id is not None
        assert source_less_logical_reaction_id is not None
        created_artifact_ids.update({public_artifact_id, manifest_artifact_id})
        created_logical_reaction_ids.add(source_less_logical_reaction_id)
        await session.commit()

    principal = AuthenticatedPrincipal(
        user_id=user_id,
        display_name=f"Authorization {suffix}",
        primary_email=None,
        is_service_account=False,
        issuer="urn:test:authorization",
        subject=suffix,
    )
    try:
        assert manifest_id is not None and binding_id is not None
        yield AuthorizationSample(
            principal=principal,
            project_a_id=project_a_id,
            project_b_id=project_b_id,
            artifact_a_id=artifact_a_id,
            artifact_b_id=artifact_b_id,
            artifact_private_id=artifact_private_id,
            public_artifact_id=public_artifact_id,
            frame_a_id=frame_a_id,
            frame_b_id=frame_b_id,
            frame_private_id=frame_private_id,
            shared_geometry_id=shared_geometry_id,
            private_geometry_id=private_geometry_id,
            shared_mapped_reaction_id=shared_mapped_reaction_id,
            shared_logical_reaction_id=shared_logical_reaction_id,
            private_mapped_reaction_id=private_mapped_reaction_id,
            private_logical_reaction_id=private_logical_reaction_id,
            scientific_array_a_id=array_a_id,
            scientific_array_b_id=array_b_id,
            protocol_a_id=source_a.protocol_id,
            derivation_a_id=source_a.derivation_id,
            manifest_id=manifest_id,
            binding_id=binding_id,
            source_less_mapped_reaction_id=source_less_mapped_reaction_id,
            source_less_logical_reaction_id=source_less_logical_reaction_id,
            transition_state_frame_id=source_a.frame_id,
        )
    finally:
        async with session_factory() as session:
            if manifest_id is not None:
                await session.execute(
                    delete(WorkflowManifest).where(col(WorkflowManifest.id) == manifest_id)
                )
            if created_logical_reaction_ids:
                await session.execute(
                    delete(LogicalReaction).where(
                        col(LogicalReaction.id).in_(created_logical_reaction_ids)
                    )
                )
            if created_artifact_ids:
                await session.execute(
                    delete(ParseRevision).where(
                        col(ParseRevision.artifact_file_id).in_(created_artifact_ids)
                    )
                )
                await session.execute(
                    delete(ArtifactFile).where(col(ArtifactFile.id).in_(created_artifact_ids))
                )
            if created_protocol_ids:
                await session.execute(
                    delete(CalculationProtocol).where(
                        col(CalculationProtocol.id).in_(created_protocol_ids)
                    )
                )
            if created_geometry_ids:
                await session.execute(
                    delete(Geometry).where(col(Geometry.id).in_(created_geometry_ids))
                )
            if created_derivation_ids:
                await session.execute(
                    delete(MolecularTopologyDerivation).where(
                        col(MolecularTopologyDerivation.id).in_(created_derivation_ids)
                    )
                )
            if created_topology_ids:
                await session.execute(
                    delete(MolecularTopology).where(
                        col(MolecularTopology.id).in_(created_topology_ids)
                    )
                )
            if created_formula_ids:
                await session.execute(
                    delete(MolecularFormula).where(
                        col(MolecularFormula.id).in_(created_formula_ids)
                    )
                )
            await session.execute(
                delete(ProjectMembership).where(col(ProjectMembership.id) == membership_id)
            )
            await session.execute(
                delete(Project).where(col(Project.id).in_({project_a_id, project_b_id}))
            )
            await session.execute(
                delete(Organization).where(col(Organization.id) == organization_id)
            )
            await session.execute(delete(UserAccount).where(col(UserAccount.id) == user_id))
            await session.commit()
        await dispose_engine()


@asynccontextmanager
async def _participant_topology_source(
    *,
    logical_reaction_id: UUID,
    mapped_reaction_id: UUID,
    project_id: UUID,
) -> AsyncGenerator[UUID, None]:
    participant_id = uuid4()
    mapped_participant_id = uuid4()
    formula_id: UUID | None = None
    topology_id: UUID | None = None
    async with session_factory() as session:
        formula, topology, derivation, geometry = await _create_topology_and_geometry(
            session,
            suffix=f"participant-{uuid4().hex}",
            project_id=project_id,
        )
        assert formula.id is not None and topology.id is not None
        formula_id = formula.id
        topology_id = topology.id
        await session.delete(geometry)
        await session.delete(derivation)
        await session.flush()
        participant_index = int(
            (
                await session.execute(
                    text(
                        """
                        SELECT COALESCE(MAX(participant_index), -1) + 1
                        FROM logical_reaction_participant
                        WHERE logical_reaction_id = :logical_reaction_id
                        """
                    ).bindparams(logical_reaction_id=logical_reaction_id)
                )
            ).scalar_one()
        )
        template_index = int(
            (
                await session.execute(
                    text(
                        """
                        SELECT COALESCE(MAX(template_index), -1) + 1
                        FROM mapped_reaction_participant
                        WHERE mapped_reaction_id = :mapped_reaction_id
                        """
                    ).bindparams(mapped_reaction_id=mapped_reaction_id)
                )
            ).scalar_one()
        )
        session.add_all(
            [
                LogicalReactionParticipant(
                    id=participant_id,
                    logical_reaction_id=logical_reaction_id,
                    topology_id=topology_id,
                    side=LogicalReactionParticipantSide.REACTANT,
                    participant_index=participant_index,
                    stoichiometric_coefficient=1,
                ),
                MappedReactionParticipant(
                    id=mapped_participant_id,
                    mapped_reaction_id=mapped_reaction_id,
                    logical_reaction_participant_id=participant_id,
                    side=LogicalReactionParticipantSide.REACTANT,
                    template_index=template_index,
                    atom_map_numbers=[1],
                    mapped_smiles="[H:1]",
                ),
            ]
        )
        await session.commit()

    try:
        assert topology_id is not None
        yield topology_id
    finally:
        async with session_factory() as session:
            await session.execute(
                delete(MappedReactionParticipant).where(
                    col(MappedReactionParticipant.id) == mapped_participant_id
                )
            )
            await session.execute(
                delete(LogicalReactionParticipant).where(
                    col(LogicalReactionParticipant.id) == participant_id
                )
            )
            if topology_id is not None:
                await session.execute(
                    delete(MolecularTopology).where(col(MolecularTopology.id) == topology_id)
                )
            if formula_id is not None:
                await session.execute(
                    delete(MolecularFormula).where(col(MolecularFormula.id) == formula_id)
                )
            await session.commit()


@pytest_asyncio.fixture
async def source_backed_participant_topology_id(
    authorization_sample: AuthorizationSample,
) -> AsyncIterator[UUID]:
    sample = authorization_sample
    async with _participant_topology_source(
        logical_reaction_id=sample.shared_logical_reaction_id,
        mapped_reaction_id=sample.shared_mapped_reaction_id,
        project_id=sample.project_a_id,
    ) as topology_id:
        yield topology_id


@pytest_asyncio.fixture
async def private_participant_topology_id(
    authorization_sample: AuthorizationSample,
) -> AsyncIterator[UUID]:
    sample = authorization_sample
    async with _participant_topology_source(
        logical_reaction_id=sample.private_logical_reaction_id,
        mapped_reaction_id=sample.private_mapped_reaction_id,
        project_id=sample.project_b_id,
    ) as topology_id:
        yield topology_id


def _reaction_frame_ids(detail: object) -> set[UUID]:
    return {
        calculation.id
        for node in detail.nodes  # type: ignore[attr-defined]
        for geometry in node.geometries
        for calculation in geometry.calculations
    }


@pytest.mark.asyncio
async def test_artifact_frame_geometry_and_array_visibility(
    authorization_sample: AuthorizationSample,
) -> None:
    sample = authorization_sample
    async with _request_as(sample.principal):
        artifacts = await ArtifactQueryService.list_artifacts(
            project_id=sample.project_a_id,
            limit=200,
            offset=0,
        )
        frames = await CalculationQueryService.list_calculation_frames(
            project_id=sample.project_a_id,
            limit=200,
            offset=0,
        )
        geometries = await GeometryQueryService.list_geometries(
            project_id=sample.project_a_id,
            limit=200,
            offset=0,
        )
        arrays_a = await ScientificArrayQueryService.list_scientific_arrays(
            frame_id=sample.frame_a_id,
            project_id=sample.project_a_id,
            limit=200,
            offset=0,
        )
        arrays_b = await ScientificArrayQueryService.list_scientific_arrays(
            frame_id=sample.frame_b_id,
            project_id=sample.project_a_id,
            limit=200,
            offset=0,
        )
        shared_geometry = await GeometryQueryService.get_geometry(
            geometry_id=sample.shared_geometry_id,
            project_id=sample.project_a_id,
        )

        assert sample.artifact_a_id in {item.id for item in artifacts.items}
        assert sample.artifact_b_id not in {item.id for item in artifacts.items}
        assert sample.frame_a_id in {item.id for item in frames.items}
        assert sample.frame_b_id not in {item.id for item in frames.items}
        assert sample.shared_geometry_id in {item.id for item in geometries.items}
        assert sample.private_geometry_id not in {item.id for item in geometries.items}
        assert sample.scientific_array_a_id in {item.id for item in arrays_a.items}
        assert arrays_b.page.total == 0
        assert sample.scientific_array_b_id not in {item.id for item in arrays_b.items}
        assert shared_geometry is not None
        assert sample.frame_a_id in {frame.id for frame in shared_geometry.frames}
        assert sample.frame_b_id not in {frame.id for frame in shared_geometry.frames}
        assert (
            await GeometryQueryService.get_geometry(
                geometry_id=sample.private_geometry_id,
                project_id=sample.project_a_id,
            )
            is None
        )
        assert (
            await get_geometry_sdf(
                sample.shared_geometry_id,
                project_id=sample.project_a_id,
            )
            is not None
        )
        assert (
            await get_geometry_sdf(
                sample.private_geometry_id,
                project_id=sample.project_a_id,
            )
            is None
        )
        assert (
            await get_geometry_xyz(
                sample.shared_geometry_id,
                project_id=sample.project_a_id,
            )
            is not None
        )
        assert (
            await get_geometry_xyz(
                sample.private_geometry_id,
                project_id=sample.project_a_id,
            )
            is None
        )
        assert (
            await get_geometry_dof_depiction(
                sample.shared_geometry_id,
                project_id=sample.project_a_id,
            )
            is not None
        )
        assert (
            await get_geometry_dof_depiction(
                sample.private_geometry_id,
                project_id=sample.project_a_id,
            )
            is None
        )
        with pytest.raises(ScientificArrayNotFoundError):
            await ScientificArrayContentService.load_npy(
                sample.scientific_array_b_id,
                max_bytes=32 * 1024 * 1024,
                project_id=sample.project_a_id,
            )


@pytest.mark.asyncio
async def test_detail_and_derivation_queries_have_bounded_round_trips(
    authorization_sample: AuthorizationSample,
) -> None:
    sample = authorization_sample
    project = sample.project_a_id
    # Include an unreferenced derivation to distinguish page totals from
    # the count of derivations actually used by visible frames.
    unused_id = uuid4()
    async with session_factory() as session:
        source = await session.get(MolecularTopologyDerivation, sample.derivation_a_id)
        assert source is not None
        session.add(
            MolecularTopologyDerivation(
                id=unused_id,
                project_id=project,
                topology_id=source.topology_id,
                reconstruction_method="test/unused",
                reconstruction_version="1",
                reconstruction_metadata={},
                provenance_hash=_fixture_hash(str(unused_id)),
            )
        )
        await session.commit()
    statements: list[str] = []

    def capture(_conn: Any, _cursor: Any, statement: str, *_args: Any) -> None:
        if statement.lstrip().startswith(("SELECT", "WITH")):
            statements.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", capture)
    try:
        async with _request_as(sample.principal):
            page = await MolecularTopologyDerivationQueryService.list_topology_derivations(
                project_id=project, limit=200, offset=0
            )
            unused = next(item for item in page.items if item.id == unused_id)
            assert unused.calculation_frame_count == unused.referenced_geometry_count == 0
            derivation = next(item for item in page.items if item.id == sample.derivation_a_id)
            assert derivation.calculation_frame_count == derivation.referenced_geometry_count == 1
            assert len(statements) <= 4

            statements.clear()
            topology = await MolecularTopologyDetailQueryService.get_topology(
                project_id=project, topology_id=derivation.topology_id
            )
            assert topology is not None
            assert topology.derivation_count == 1
            assert len(statements) <= 5

            statements.clear()
            geometry = await GeometryQueryService.get_geometry(
                project_id=project, geometry_id=sample.shared_geometry_id
            )
            assert geometry is not None
            assert geometry.calculation_count == len(geometry.frames)
            assert len(statements) <= 4

            statements.clear()
            frame = await CalculationQueryService.get_calculation_frame(
                project_id=project, frame_id=sample.frame_a_id
            )
            assert frame is not None
            assert frame.geometry_id == geometry.id
            assert len(statements) <= 6
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", capture)
        async with session_factory() as session:
            await session.execute(
                delete(MolecularTopologyDerivation).where(
                    col(MolecularTopologyDerivation.id) == unused_id
                )
            )
            await session.commit()


@pytest.mark.asyncio
async def test_reaction_visibility_filters_mixed_calculation_sources(
    authorization_sample: AuthorizationSample,
) -> None:
    sample = authorization_sample
    async with _request_as(sample.principal):
        mapped = await MappedReactionQueryService.list_mapped_reactions(
            project_id=sample.project_a_id,
            limit=200,
            offset=0,
        )
        logical = await LogicalReactionQueryService.list_logical_reactions(
            project_id=sample.project_a_id,
            limit=200,
            offset=0,
        )
        detail = await MappedReactionQueryService.get_mapped_reaction(
            mapped_reaction_id=sample.shared_mapped_reaction_id,
            project_id=sample.project_a_id,
        )

        assert sample.shared_mapped_reaction_id in {item.id for item in mapped.items}
        assert sample.private_mapped_reaction_id not in {item.id for item in mapped.items}
        assert sample.shared_logical_reaction_id in {item.id for item in logical.items}
        assert sample.private_logical_reaction_id not in {item.id for item in logical.items}
        assert sample.source_less_mapped_reaction_id in {item.id for item in mapped.items}
        assert sample.source_less_logical_reaction_id in {item.id for item in logical.items}
        assert detail is not None
        assert sample.frame_a_id in _reaction_frame_ids(detail)
        assert sample.frame_b_id not in _reaction_frame_ids(detail)
        assert (
            await MappedReactionQueryService.get_mapped_reaction(
                mapped_reaction_id=sample.private_mapped_reaction_id,
                project_id=sample.project_a_id,
            )
            is None
        )
        assert (
            await MappedReactionQueryService.get_mapped_reaction(
                mapped_reaction_id=sample.source_less_mapped_reaction_id,
                project_id=sample.project_a_id,
            )
            is not None
        )
        assert (
            await LogicalReactionQueryService.get_logical_reaction(
                logical_reaction_id=sample.source_less_logical_reaction_id,
                project_id=sample.project_a_id,
            )
            is not None
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("legacy", [False, True])
async def test_mapped_detail_and_thermodynamics_share_profile_visibility(
    authorization_sample: AuthorizationSample,
    legacy: bool,
) -> None:
    sample = authorization_sample
    mapped_id = sample.shared_mapped_reaction_id
    status = ThermodynamicProfileSourceVisibility
    async with session_factory() as session:
        geometry = await session.get(Geometry, sample.shared_geometry_id)
        assert geometry is not None
        energies = {
            "enthalpy_hartree": -10.0,
            "gibbs_free_energy_hartree": -10.0,
            "entropy_cal_mol_k": 1.0,
        }
        state = {
            **energies,
            "topologies": [
                {
                    **energies,
                    "side": "reactant",
                    "topology_id": str(geometry.topology_id),
                    "geometry_id": str(geometry.id),
                    "stoichiometric_coefficient": 1,
                }
            ],
        }
        for index, visibility in enumerate(
            [status.UNKNOWN if legacy else status.VISIBLE, status.HIDDEN]
        ):
            profile_id = uuid4()
            session.add(
                MappedReactionThermodynamicProfile(
                    id=profile_id,
                    mapped_reaction_id=mapped_id,
                    policy_version=MAPPED_REACTION_THERMODYNAMICS_POLICY_VERSION,
                    source_key_hash=_fixture_hash(f"{mapped_id}:{index}"),
                    source_evidence_complete=visibility != status.UNKNOWN,
                    electronic_level=["test"],
                    thermochemistry_level=["test"],
                    temperature_kelvin=298.15 + index,
                    pressure_atm=1,
                    reactants=state,
                    reactants_gibbs_free_energy_hartree=-10.0,
                    products_gibbs_free_energy_hartree=-10.0 + index,
                )
            )
            # The database marks complete profiles without a source as hidden.
            await session.flush()
            if visibility == status.VISIBLE:
                session.add(
                    MappedReactionThermodynamicProfileSource(
                        profile_id=profile_id,
                        calculation_frame_id=sample.frame_a_id,
                    )
                )
        await session.commit()

    async with _request_as(sample.principal):
        detail = await MappedReactionQueryService.get_mapped_reaction(
            project_id=sample.project_a_id,
            mapped_reaction_id=mapped_id,
        )
        assert detail is not None
        assert detail.maximum_reaction_gibbs_free_energy_kcal_mol == 0
        mapped = await MappedReactionQueryService.list_mapped_reactions(
            project_id=sample.project_a_id, limit=200, offset=0
        )
        path = next(item for item in mapped.items if item.id == mapped_id)
        assert path.maximum_reaction_gibbs_free_energy_kcal_mol == 0
        logical = await LogicalReactionQueryService.list_logical_reactions(
            project_id=sample.project_a_id, limit=200, offset=0
        )
        reaction = next(
            item for item in logical.items if item.id == sample.shared_logical_reaction_id
        )
        assert reaction.maximum_reaction_gibbs_free_energy_kcal_mol == 0
        statistics = await ReactionThermodynamicAnalyticsService.statistics(sample.project_a_id)
        assert statistics.profile_count == statistics.reaction_profile_count == 1
        assert sum(item.count for item in statistics.reaction_gibbs_free_energy_kcal_mol) == 1
        result = await ReactionEnergyQueryService.get_mapped_reaction_thermodynamics(
            project_id=sample.project_a_id,
            mapped_reaction_id=mapped_id,
        )
        assert result is not None
        assert [profile.temperature_kelvin for profile in result.profiles] == [298.15]
        assert (
            await ReactionEnergyQueryService.get_mapped_reaction_thermodynamics(
                project_id=sample.project_b_id,
                mapped_reaction_id=mapped_id,
            )
            is None
        )


@pytest.mark.asyncio
async def test_public_project_browsing_and_revocation(
    authorization_sample: AuthorizationSample,
) -> None:
    sample = authorization_sample
    owner = sample.project_a_id
    params = {"project_id": str(owner)}
    private = {"project_id": str(sample.project_b_id)}
    async with session_factory() as session:
        project = await session.get(Project, owner)
        assert project is not None and not project.is_public
        project.is_public = True
        await session.commit()

    async with AsyncClient(
        transport=ASGITransport(app=create_app()), base_url="http://test"
    ) as client:
        projects = (await client.get("/api/workspace/projects")).json()
        public = next(item for item in projects if item["project_id"] == str(owner))
        assert public["is_public"] and public["permissions"] == ["artifact:read"]
        assert public["project_role"] is None and "owner_user_id" not in public
        assert all(item["project_id"] != str(sample.project_b_id) for item in projects)
        for resource, record_id in (
            ("artifacts", sample.artifact_a_id),
            ("calculation-frames", sample.frame_a_id),
            ("logical-reactions", sample.shared_logical_reaction_id),
            ("mapped-reactions", sample.shared_mapped_reaction_id),
        ):
            url = f"/api/{resource}/{record_id}"
            response = await client.get(url, params=params)
            assert response.status_code == 200, (url, response.text)
            assert (await client.get(url, params=private)).status_code == 404
        for url in (
            f"/api/depictions/geometry/{sample.shared_geometry_id}.mol",
            f"/api/scientific-arrays/{sample.scientific_array_a_id}/preview",
            "/api/workspace/totals",
        ):
            assert (await client.get(url, params=params)).status_code == 200
        geometry = await client.post(
            "/api/geometry_query_service/get_geometry",
            json={**params, "geometry_id": str(sample.shared_geometry_id)},
        )
        assert geometry.status_code == 200 and geometry.json()["id"] == str(
            sample.shared_geometry_id
        )
        for resource in ("artifacts", "reactions", "geometries"):
            page = await client.post("/api/workspace/" + resource, json={})
            assert page.status_code == 200, page.text
            assert page.json()["items"]
            assert str(sample.project_b_id) not in page.text
        # The historical per-file public flag cannot expose a private project.
        assert (await client.get("/api/artifacts", params=private)).json()["items"] == []
        assert (
            await client.get(f"/api/artifacts/{sample.public_artifact_id}", params=private)
        ).status_code == 404
        for is_public, status in ((False, ProjectStatus.ACTIVE), (True, ProjectStatus.ARCHIVED)):
            async with session_factory() as session:
                project = await session.get(Project, owner)
                assert project is not None
                project.is_public = is_public
                project.status = status
                await session.commit()
            assert (await client.get("/api/artifacts", params=params)).json()["items"] == []
            assert (await client.get("/api/workspace/totals", params=params)).status_code == 403
            assert (
                await client.get(f"/api/calculation-frames/{sample.frame_a_id}", params=params)
            ).status_code == 404
            assert str(owner) not in (await client.get("/api/workspace/projects")).text


@pytest.mark.asyncio
async def test_advanced_protocol_derivation_and_manifest_visibility(
    authorization_sample: AuthorizationSample,
) -> None:
    sample = authorization_sample
    async with _request_as(sample.principal):
        results = await CalculationResultQueryService.list_calculation_results(
            artifact_file_id=sample.artifact_b_id,
            project_id=sample.project_a_id,
            limit=200,
            offset=0,
        )
        derivation = await MolecularTopologyDerivationQueryService.get_topology_derivation(
            derivation_id=sample.derivation_a_id,
            project_id=sample.project_a_id,
        )
        manifests = await WorkflowManifestQueryService.list_workflow_manifests(
            artifact_file_id=None,
            project_id=sample.project_a_id,
            limit=200,
            offset=0,
        )
        manifest = await WorkflowManifestQueryService.get_workflow_manifest(
            workflow_manifest_id=sample.manifest_id,
            project_id=sample.project_a_id,
        )
        binding = await WorkflowManifestQueryService.get_manifest_artifact_binding(
            binding_id=sample.binding_id,
            project_id=sample.project_a_id,
        )
        reverse = await WorkflowManifestQueryService.list_manifest_artifact_bindings(
            artifact_file_id=sample.artifact_b_id,
            project_id=sample.project_a_id,
            limit=200,
            offset=0,
        )

        assert results.page.total == 0
        assert derivation is not None
        assert derivation.calculation_frame_count >= 1
        if sample.protocol_a_id is not None:
            assert (
                await CalculationProtocolQueryService.get_calculation_protocol(
                    protocol_id=sample.protocol_a_id,
                    project_id=sample.project_a_id,
                )
                is not None
            )
        assert sample.manifest_id in {item.id for item in manifests.items}
        assert manifest is not None
        assert manifest.artifact_bindings[0].artifact_file_id == sample.artifact_a_id
        assert binding is not None and binding.artifact_file_id == sample.artifact_a_id
        assert reverse.page.total == 0


@pytest.mark.asyncio
async def test_private_and_missing_detail_ids_have_same_service_semantics(
    authorization_sample: AuthorizationSample,
) -> None:
    sample = authorization_sample
    missing = uuid4()
    async with _request_as(sample.principal):
        assert (
            await ArtifactQueryService.get_artifact(
                artifact_id=sample.artifact_b_id,
                project_id=sample.project_a_id,
            )
            is None
        )
        assert (
            await ArtifactQueryService.get_artifact(
                artifact_id=missing,
                project_id=sample.project_a_id,
            )
            is None
        )
        assert (
            await CalculationQueryService.get_calculation_frame(
                frame_id=sample.frame_b_id,
                project_id=sample.project_a_id,
            )
            is None
        )
        assert (
            await CalculationQueryService.get_calculation_frame(
                frame_id=missing,
                project_id=sample.project_a_id,
            )
            is None
        )
        assert (
            await ScientificArrayQueryService.get_scientific_array(
                array_id=sample.scientific_array_b_id,
                project_id=sample.project_a_id,
            )
            is None
        )
        assert (
            await ScientificArrayQueryService.get_scientific_array(
                array_id=missing,
                project_id=sample.project_a_id,
            )
            is None
        )


@pytest.mark.asyncio
async def test_rest_graphql_and_mcp_share_authorized_visibility(
    authorization_sample: AuthorizationSample,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sample = authorization_sample

    async def authenticate(_: str | None) -> AuthenticatedPrincipal:
        return sample.principal

    monkeypatch.setattr(AuthenticationService, "authenticate", authenticate)
    headers = {"Authorization": "Bearer authorization-test"}
    application = create_app()
    async with AsyncClient(
        transport=ASGITransport(app=application),
        base_url="http://test",
        headers=headers,
    ) as client:
        rest = await client.post(
            "/api/mapped_reaction_query_service/list_mapped_reactions",
            json={
                "project_id": str(sample.project_a_id),
                "limit": 200,
                "offset": 0,
            },
        )
        graphql = await client.post(
            "/graphql",
            json={
                "query": (
                    "{ MappedReactionQueryService { "
                    'list_mapped_reactions(project_id: "'
                    + str(sample.project_a_id)
                    + '", limit: 200, offset: 0) { items { id } } } }'
                )
            },
        )
        private_rest = await client.post(
            "/api/mapped_reaction_query_service/get_mapped_reaction",
            json={
                "mapped_reaction_id": str(sample.private_mapped_reaction_id),
                "project_id": str(sample.project_a_id),
            },
        )

    assert rest.status_code == 200
    assert graphql.status_code == 200
    rest_ids = {UUID(item["id"]) for item in rest.json()["items"]}
    graphql_ids = {
        UUID(item["id"])
        for item in graphql.json()["data"]["MappedReactionQueryService"]["list_mapped_reactions"][
            "items"
        ]
    }
    assert rest_ids == graphql_ids
    assert sample.shared_mapped_reaction_id in rest_ids
    assert sample.private_mapped_reaction_id not in rest_ids
    assert sample.source_less_mapped_reaction_id in rest_ids
    assert private_rest.status_code == 200
    assert private_rest.json() is None

    def client_factory(
        headers: dict[str, str] | None = None,
        timeout: Timeout | None = None,
        auth: HttpxAuth | None = None,
        **kwargs: Any,
    ) -> AsyncClient:
        return AsyncClient(
            transport=ASGITransport(app=mcp_dedicated_app),
            base_url="http://test",
            headers=headers,
            timeout=timeout,
            auth=auth,
            **kwargs,
        )

    transport = StreamableHttpTransport(
        "http://test/mcp",
        headers=headers,
        httpx_client_factory=cast(Any, client_factory),
    )
    async with (
        mcp_dedicated_app.lifespan(mcp_dedicated_app),
        Client(transport) as mcp_client,
    ):
        result = await mcp_client.call_tool(
            "compose_query",
            {
                "app_name": "example-chemistry-database",
                "query": (
                    "{ MappedReactionQueryService { "
                    'list_mapped_reactions(project_id: "'
                    + str(sample.project_a_id)
                    + '", limit: 200, offset: 0) { items { id } } } }'
                ),
            },
        )
    content = result.content[0]
    assert isinstance(content, TextContent)
    payload = json.loads(content.text)
    mcp_ids = {
        UUID(item["id"])
        for item in payload["data"]["MappedReactionQueryService"]["list_mapped_reactions"]["items"]
    }
    assert mcp_ids == rest_ids


@pytest.mark.asyncio
async def test_core_content_routes_do_not_reveal_private_ids(
    authorization_sample: AuthorizationSample,
    source_backed_participant_topology_id: UUID,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sample = authorization_sample

    async def authenticate(_: str | None) -> AuthenticatedPrincipal:
        return sample.principal

    monkeypatch.setattr(AuthenticationService, "authenticate", authenticate)
    application = create_app()
    missing = uuid4()
    async with AsyncClient(
        transport=ASGITransport(app=application),
        base_url="http://test",
        headers={"Authorization": "Bearer authorization-test"},
    ) as client:
        private_artifact = await client.get(
            f"/api/artifacts/{sample.artifact_b_id}/preview",
            params={"project_id": str(sample.project_b_id)},
        )
        missing_artifact = await client.get(
            f"/api/artifacts/{missing}/preview",
            params={"project_id": str(sample.project_b_id)},
        )
        private_array = await client.get(
            f"/api/scientific-arrays/{sample.scientific_array_b_id}.npy",
            params={"project_id": str(sample.project_b_id)},
        )
        missing_array = await client.get(
            f"/api/scientific-arrays/{missing}.npy",
            params={"project_id": str(sample.project_b_id)},
        )
        private_array_preview = await client.get(
            f"/api/scientific-arrays/{sample.scientific_array_b_id}/preview",
            params={"project_id": str(sample.project_b_id)},
        )
        missing_array_preview = await client.get(
            f"/api/scientific-arrays/{missing}/preview",
            params={"project_id": str(sample.project_b_id)},
        )
        private_geometry = await client.get(
            f"/api/depictions/geometry/{sample.private_geometry_id}.sdf",
            params={"project_id": str(sample.project_b_id)},
        )
        missing_geometry = await client.get(
            f"/api/depictions/geometry/{missing}.sdf",
            params={"project_id": str(sample.project_b_id)},
        )
        private_geometry_xyz = await client.get(
            f"/api/depictions/geometry/{sample.private_geometry_id}.xyz",
            params={"project_id": str(sample.project_b_id)},
        )
        missing_geometry_xyz = await client.get(
            f"/api/depictions/geometry/{missing}.xyz",
            params={"project_id": str(sample.project_b_id)},
        )
        private_geometry_svg = await client.get(
            f"/api/depictions/geometry/{sample.private_geometry_id}.svg",
            params={"project_id": str(sample.project_b_id)},
        )
        missing_geometry_svg = await client.get(
            f"/api/depictions/geometry/{missing}.svg",
            params={"project_id": str(sample.project_b_id)},
        )
        participant_topology = await client.get(
            f"/api/depictions/topology/{source_backed_participant_topology_id}.mol",
            params={"project_id": str(sample.project_a_id)},
        )
        missing_topology = await client.get(
            f"/api/depictions/topology/{missing}.mol",
            params={"project_id": str(sample.project_a_id)},
        )

    assert private_artifact.status_code == missing_artifact.status_code == 404
    assert private_artifact.json() == missing_artifact.json() == {"detail": "artifact not found"}
    assert private_array.status_code == missing_array.status_code == 404
    assert private_array.json() == missing_array.json() == {"detail": "scientific array not found"}
    assert private_array_preview.status_code == missing_array_preview.status_code == 404
    assert (
        private_array_preview.json()
        == missing_array_preview.json()
        == {"detail": "scientific array not found"}
    )
    assert private_geometry.status_code == missing_geometry.status_code == 404
    assert private_geometry.json() == missing_geometry.json()
    assert private_geometry_xyz.status_code == missing_geometry_xyz.status_code == 404
    assert private_geometry_xyz.json() == missing_geometry_xyz.json()
    assert private_geometry_svg.status_code == missing_geometry_svg.status_code == 404
    assert private_geometry_svg.json() == missing_geometry_svg.json()
    assert participant_topology.status_code == 200
    assert participant_topology.headers["cache-control"] == "private, no-store"
    assert "V2000" in participant_topology.text
    assert missing_topology.status_code == 404


@pytest.mark.asyncio
async def test_core_topology_list_uses_the_shared_visibility_scope(
    authorization_sample: AuthorizationSample,
    source_backed_participant_topology_id: UUID,
    private_participant_topology_id: UUID,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sample = authorization_sample

    async def authenticate(_: str | None) -> AuthenticatedPrincipal:
        return sample.principal

    async with session_factory() as session:
        shared_geometry = await session.get(Geometry, sample.shared_geometry_id)
        private_geometry = await session.get(Geometry, sample.private_geometry_id)
        assert shared_geometry is not None and private_geometry is not None
        shared_topology_id = shared_geometry.topology_id
        private_topology_id = private_geometry.topology_id

    monkeypatch.setattr(AuthenticationService, "authenticate", authenticate)
    async with AsyncClient(
        transport=ASGITransport(app=create_app()),
        base_url="http://test",
        headers={"Authorization": "Bearer authorization-test"},
    ) as client:
        response = await client.get(
            "/api/topologies",
            params={"project_id": str(sample.project_a_id), "limit": 200},
        )

    assert response.status_code == 200
    topology_ids = {UUID(item["id"]) for item in response.json()}
    assert shared_topology_id in topology_ids
    assert source_backed_participant_topology_id in topology_ids
    assert private_topology_id not in topology_ids
    assert private_participant_topology_id not in topology_ids


@pytest.mark.asyncio
async def test_same_depiction_url_is_not_reused_across_authorization_contexts(
    authorization_sample: AuthorizationSample,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sample = authorization_sample
    outsider = AuthenticatedPrincipal(
        user_id=uuid4(),
        display_name="Authorization outsider",
        primary_email=None,
        is_service_account=False,
        issuer="urn:test:authorization",
        subject="outsider",
    )

    async def authenticate_optional(
        authorization: str | None,
        _session_token: str | None = None,
    ) -> AuthenticatedPrincipal | None:
        if authorization == "Bearer allowed":
            return sample.principal
        if authorization == "Bearer outsider":
            return outsider
        return None

    monkeypatch.setattr(AuthenticationService, "authenticate_optional", authenticate_optional)
    url = (
        f"/api/depictions/geometry/{sample.shared_geometry_id}.mol?project_id={sample.project_a_id}"
    )
    async with AsyncClient(
        transport=ASGITransport(app=create_app()),
        base_url="http://test",
    ) as client:
        allowed = await client.get(url, headers={"Authorization": "Bearer allowed"})
        denied = await client.get(url, headers={"Authorization": "Bearer outsider"})
        anonymous = await client.get(url)

    assert allowed.status_code == 200
    assert allowed.headers["cache-control"] == "private, no-store"
    assert "content-disposition" not in allowed.headers
    assert allowed.headers["content-type"].startswith("text/plain")
    assert denied.status_code == anonymous.status_code == 404
    assert denied.json() == anonymous.json() == {"detail": "molecular geometry not found"}


@pytest.mark.asyncio
async def test_depiction_authorization_matrix_covers_all_roles_and_formats(
    authorization_sample: AuthorizationSample,
    source_backed_participant_topology_id: UUID,
    private_participant_topology_id: UUID,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sample = authorization_sample
    role_users = {
        "viewer": (uuid4(), ProjectRole.VIEWER),
        "contributor": (uuid4(), ProjectRole.CONTRIBUTOR),
        "manager": (uuid4(), ProjectRole.MANAGER),
    }
    outsider_user_id = uuid4()
    created_user_ids = {user_id for user_id, _ in role_users.values()} | {outsider_user_id}
    ts_frame_id = sample.transition_state_frame_id
    async with session_factory() as session:
        session.add_all(
            [
                UserAccount(
                    id=user_id,
                    display_name=f"Depiction {role_name}",
                    primary_email=f"depiction-{role_name}-{user_id}@example.test",
                )
                for role_name, (user_id, _) in role_users.items()
            ]
            + [
                UserAccount(
                    id=outsider_user_id,
                    display_name="Depiction outsider",
                    primary_email=f"depiction-outsider-{outsider_user_id}@example.test",
                )
            ]
        )
        await session.flush()
        session.add_all(
            [
                ProjectMembership(
                    project_id=sample.project_a_id,
                    user_id=user_id,
                    role=role,
                )
                for user_id, role in role_users.values()
            ]
        )
        await session.commit()

    principals = {
        role_name: AuthenticatedPrincipal(
            user_id=user_id,
            display_name=f"Depiction {role_name}",
            primary_email=None,
            is_service_account=False,
            issuer="urn:test:depiction-matrix",
            subject=role_name,
        )
        for role_name, (user_id, _) in role_users.items()
    }
    principals["outsider"] = AuthenticatedPrincipal(
        user_id=outsider_user_id,
        display_name="Depiction outsider",
        primary_email=None,
        is_service_account=False,
        issuer="urn:test:depiction-matrix",
        subject="outsider",
    )

    async def authenticate_optional(
        authorization: str | None,
        _session_token: str | None = None,
    ) -> AuthenticatedPrincipal | None:
        if authorization is None:
            return None
        return principals.get(authorization.removeprefix("Bearer "))

    async def authenticate(authorization: str | None) -> AuthenticatedPrincipal:
        from tricycle_reaction_db.application.services.authentication import AuthenticationError

        principal = await authenticate_optional(authorization)
        if principal is None:
            raise AuthenticationError("authentication required")
        return principal

    monkeypatch.setattr(AuthenticationService, "authenticate", authenticate)
    visible_urls = [
        f"/api/depictions/geometry/{sample.shared_geometry_id}.svg?project_id={sample.project_a_id}",
        f"/api/depictions/geometry/{sample.shared_geometry_id}.sdf?project_id={sample.project_a_id}",
        f"/api/depictions/geometry/{sample.shared_geometry_id}.xyz?project_id={sample.project_a_id}",
        f"/api/depictions/topology/{source_backed_participant_topology_id}.svg?project_id={sample.project_a_id}",
        f"/api/depictions/topology/{source_backed_participant_topology_id}.mol?project_id={sample.project_a_id}",
        f"/api/depictions/calculation-frame/{ts_frame_id}/transition-state/negative.sdf?project_id={sample.project_a_id}",
        f"/api/depictions/calculation-frame/{ts_frame_id}/transition-state/center.sdf?project_id={sample.project_a_id}",
        f"/api/depictions/calculation-frame/{ts_frame_id}/transition-state/positive.sdf?project_id={sample.project_a_id}",
        f"/api/depictions/calculation-frame/{ts_frame_id}/transition-state.svg?project_id={sample.project_a_id}",
    ]
    denied_urls = [
        f"/api/depictions/geometry/{sample.private_geometry_id}.svg?project_id={sample.project_b_id}",
        f"/api/depictions/geometry/{sample.private_geometry_id}.sdf?project_id={sample.project_b_id}",
        f"/api/depictions/geometry/{sample.private_geometry_id}.xyz?project_id={sample.project_b_id}",
        f"/api/depictions/topology/{private_participant_topology_id}.svg?project_id={sample.project_b_id}",
        f"/api/depictions/topology/{private_participant_topology_id}.mol?project_id={sample.project_b_id}",
    ]
    missing = uuid4()
    missing_urls = [
        f"/api/depictions/geometry/{missing}.svg?project_id={sample.project_b_id}",
        f"/api/depictions/geometry/{missing}.sdf?project_id={sample.project_b_id}",
        f"/api/depictions/geometry/{missing}.xyz?project_id={sample.project_b_id}",
        f"/api/depictions/topology/{missing}.svg?project_id={sample.project_b_id}",
        f"/api/depictions/topology/{missing}.mol?project_id={sample.project_b_id}",
        f"/api/depictions/calculation-frame/{missing}/transition-state/center.sdf?project_id={sample.project_a_id}",
    ]

    try:
        async with AsyncClient(
            transport=ASGITransport(app=create_app()),
            base_url="http://test",
        ) as client:
            for role_name in ("viewer", "contributor", "manager"):
                headers = {"Authorization": f"Bearer {role_name}"}
                for url in visible_urls:
                    response = await client.get(url, headers=headers)
                    assert response.status_code == 200, (role_name, url, response.text)
                    assert response.headers["cache-control"] == "private, no-store"
                for denied_url, missing_url in zip(denied_urls, missing_urls, strict=False):
                    denied = await client.get(denied_url, headers=headers)
                    absent = await client.get(missing_url, headers=headers)
                    assert denied.status_code == absent.status_code == 404, (
                        role_name,
                        denied_url,
                        denied.text,
                    )

            for denied_role in ("outsider", None):
                denied_headers = (
                    {"Authorization": f"Bearer {denied_role}"} if denied_role is not None else None
                )
                for visible_url, missing_url in zip(visible_urls, missing_urls, strict=False):
                    denied = await client.get(visible_url, headers=denied_headers)
                    absent = await client.get(missing_url, headers=denied_headers)
                    expected = (
                        401
                        if denied_role is None
                        and (".sdf?" in visible_url or ".xyz?" in visible_url)
                        else 404
                    )
                    assert denied.status_code == absent.status_code == expected, (
                        denied_role,
                        visible_url,
                        denied.text,
                    )
    finally:
        async with session_factory() as session:
            await session.execute(
                delete(ProjectMembership).where(
                    col(ProjectMembership.user_id).in_(created_user_ids)
                )
            )
            await session.execute(
                delete(UserAccount).where(col(UserAccount.id).in_(created_user_ids))
            )
            await session.commit()


@pytest.mark.asyncio
async def test_workspace_catalog_groups_only_permitted_sources(
    authorization_sample: AuthorizationSample,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tricycle_reaction_db.api.routes import workspace
    from tricycle_reaction_db.api.routes.workspace import catalog, sources

    sample = authorization_sample
    async with _request_as(sample.principal):
        # Two records point to identical content under different names.
        async with session_factory() as session:
            a = await session.get(ArtifactFile, sample.artifact_a_id)
            b = await session.get(ArtifactFile, sample.artifact_b_id)
            assert a and b
            b.content_sha256 = a.content_sha256
            b.original_filename = "other-project-only.log"
            await session.flush()
            frame_a = await session.get(CalculationFrame, sample.frame_a_id)
            frame_b = await session.get(CalculationFrame, sample.frame_b_id)
            assert frame_a and frame_b
            rev_a = await session.get(ParseRevision, frame_a.parse_revision_id)
            rev_b = await session.get(ParseRevision, frame_b.parse_revision_id)
            assert rev_a and rev_b
            for field in (
                "parser_provenance_hash",
                "parser_config_hash",
                "reconstruction_config_hash",
                "record_sha256",
            ):
                setattr(rev_b, field, getattr(rev_a, field))
            alias_filename = (
                a.original_filename
                if sample.frame_a_id > sample.frame_b_id
                else b.original_filename
            )
            digest = a.content_sha256
            await session.commit()
        scope = await workspace._catalog_scope(sample.principal)
        query = workspace.ArtifactCatalogQuery(content_sha256=digest)
        page = await workspace.artifacts(query, scope)
        assert page.page.total == 1
        assert [s.id for s in page.sources[digest]] == [sample.artifact_a_id]
        reactions = await workspace.reactions(workspace.ReactionCatalogQuery(), scope)
        assert reactions.items and all(r.project_id == sample.project_a_id for r in reactions.items)
        geometries = await workspace.geometries(workspace.GeometryCatalogQuery(), scope)
        assert all(g.project_id == sample.project_a_id for g in geometries.items)
        empty = await workspace._catalog_scope(sample.principal, uuid4())
        assert not (await workspace.artifacts(query, empty)).items
        assert not (await workspace.geometries(workspace.GeometryCatalogQuery(), empty)).items
        assert not (await workspace.reactions(workspace.ReactionCatalogQuery(), empty)).items
        unknown_topology = workspace.ReactionCatalogQuery(topology_id=uuid4())
        assert not (await workspace.reactions(unknown_topology, scope)).items
        assert not any((await workspace.totals(empty)).values())
        files = await catalog("artifacts", sample.principal, search=digest)
        assert [[source.id for source in item.sources] for item in files] == [
            [sample.artifact_a_id]
        ]
        assert not await sources("artifacts", sample.artifact_b_id, sample.principal)
        # An alias may exist in the trigram index but be outside the scope.
        assert not await catalog("frames", sample.principal, search="other-project-only")
        mappings = await sources(
            "mapped-reactions", sample.shared_mapped_reaction_id, sample.principal
        )
        assert [source.project_id for source in mappings] == [sample.project_a_id]
        for resource in ("frames", "reactions", "geometries", "topologies", "uploads"):
            items = await catalog(resource, sample.principal)
            assert all(s.project_id == sample.project_a_id for item in items for s in item.sources)
        assert not await catalog("artifacts", sample.principal, organization_id=uuid4())
        member = ProjectMembership(
            id=uuid4(),
            project_id=sample.project_b_id,
            user_id=sample.principal.user_id,
            role=ProjectRole.VIEWER,
        )
        async with session_factory() as session:
            session.add(member)
            await session.commit()
        try:
            files = await catalog("artifacts", sample.principal, search=digest, limit=1)
            assert len(files) == 1
            assert files[0].sources == await sources(
                "artifacts", sample.artifact_b_id, sample.principal
            )
            assert {s.id for s in files[0].sources} == {sample.artifact_a_id, sample.artifact_b_id}
            both = await workspace._catalog_scope(sample.principal)
            assert len(await catalog("frames", sample.principal, search="other-project-only")) == 1
            page = await workspace.artifacts(query, both)
            assert page.page.total == len(page.items) == 1
            assert {s.id for s in page.sources[digest]} == {
                sample.artifact_a_id,
                sample.artifact_b_id,
            }
            filtered = await workspace.artifacts(
                workspace.ArtifactCatalogQuery(original_filename_contains=alias_filename), both
            )
            assert filtered.items[0].original_filename == alias_filename
            assert filtered.sources[digest] == page.sources[digest]
            detailed = await catalog(
                "frames", sample.principal, search=alias_filename, include_frames=True
            )
            assert detailed[0].frame and detailed[0].frame.id in {
                sample.frame_a_id,
                sample.frame_b_id,
            }
            files_by_name = await catalog("artifacts", sample.principal, search=alias_filename)
            assert files_by_name == files
            frames = await catalog("frames", sample.principal, search=alias_filename, limit=1)
            assert len(frames) == 1
            assert {s.id for s in frames[0].sources} == {sample.frame_a_id, sample.frame_b_id}
            assert frames[0].sources == await sources("frames", sample.frame_b_id, sample.principal)
            # The second project contributes a distinct private frame as well.
            reference = await catalog("frames", sample.principal, include_frames=True)
            assert len(reference) == 2
            monkeypatch.setattr(workspace, "FRAME_SEEK_OFFSET", 0)
            for offset in range(3):
                assert (
                    await catalog(
                        "frames", sample.principal, include_frames=True, offset=offset, limit=1
                    )
                    == reference[offset : offset + 1]
                )
            for term in (frames[0].key, alias_filename + " · 0", "/0", "0", "%_"):
                matches = [
                    item
                    for item in reference
                    if term in item.key or any(term in source.label for source in item.sources)
                ]
                assert (
                    await catalog("frames", sample.principal, search=term, include_frames=True)
                    == matches
                )
            # Moving one position breaks a shared group without changing the
            # persisted row count. Neither the old page nor its offset is valid.
            async with session_factory() as session:
                changed = await session.get(CalculationFrame, sample.frame_b_id)
                assert changed
                changed.file_frame_index = 12
                await session.commit()
            assert (await workspace.totals(both))["frames"] == 3
            assert len(await catalog("frames", sample.principal, offset=2)) == 1
            moved = await catalog("frames", sample.principal, search="/1")
            assert len(moved) == 1 and moved[0].sources[0].id == sample.frame_b_id
            assert not await catalog("frames", sample.principal, search="/01")
            assert not await catalog("frames", sample.principal, search="/2")
            async with session_factory() as session:
                changed = await session.get(CalculationFrame, sample.frame_b_id)
                assert changed
                changed.file_frame_index = 121
                await session.commit()
            updated = await catalog("frames", sample.principal)
            for term in ("21", "121", "/121", "/21", "/12", "/012", " · 121", "000"):
                expected = [
                    item
                    for item in updated
                    if term in item.key or any(term in source.label for source in item.sources)
                ]
                assert await catalog("frames", sample.principal, search=term) == expected
            async with session_factory() as session:
                changed = await session.get(CalculationFrame, sample.frame_b_id)
                assert changed
                changed.file_frame_index = 0
                await session.commit()
            assert await catalog("frames", sample.principal, include_frames=True) == reference
            assert not await catalog("frames", sample.principal, search=alias_filename, offset=1)
            assert not await catalog(
                "artifacts", sample.principal, search=digest, limit=1, offset=1
            )
        finally:
            async with session_factory() as session:
                await session.execute(
                    delete(ProjectMembership).where(col(ProjectMembership.id) == member.id)
                )
                await session.commit()

        assert not await catalog("frames", sample.principal, search="other-project-only")


@pytest.mark.asyncio
async def test_numeric_index_counts_distinct_positions() -> None:
    # Repeated digits in one position represent one hit. A leading zero
    # can occur within a decimal number but never starts a multi-digit one.
    async with session_factory() as session:
        counts = await session.scalar(
            text("SELECT frame_number_matches(ARRAY[0, 1, 11, 101, 111, 1001, 121])")
        )
    assert counts["1"] == 6
    assert counts["11"] == 2
    assert counts["01"] == 2 and counts["001"] == 1
    assert counts["/0"] == 1 and "/01" not in counts
    assert counts["21"] == 1 and "/21" not in counts
    assert counts["/12"] == 1 and counts["/121"] == 1


@pytest.mark.asyncio
async def test_frame_rank_skips_earlier_blocks_and_counts_visible_aliases_once() -> None:
    from tricycle_reaction_db.application.services.query_visibility import QueryVisibilityScope
    from tricycle_reaction_db.application.services.workspace_frames import (
        frame_page_ranges,
        workspace_frame_count,
    )

    a, b, hidden = uuid4(), uuid4(), uuid4()

    def scope(*projects: UUID) -> QueryVisibilityScope:
        return QueryVisibilityScope(
            principal=None,
            project_ids=frozenset(projects),
            requested_project_permitted=True,
            workspace=True,
        )

    async with session_factory() as session:
        # Use independent synthetic source IDs, all rolled back with this session.
        # Three parents, two children per parent, two buckets per child.
        await session.execute(
            text("""
                INSERT INTO frame_catalog_slice
                SELECT :prefix || chr(97 + i), 0, ARRAY[0, 21, 121, 210] ||
                       ARRAY(SELECT 2100 + j FROM generate_series(0, 99) j),
                       ARRAY[CAST(:h AS uuid), CAST(:a AS uuid), CAST(:b AS uuid)],
                       ARRAY[b, b + 65536, b + 131072],
                       ARRAY['hidden-21 · ', 'file · ', 'alias-21 · '],
                       :prefix || chr(97 + i) || '/' || chr(10) ||
                       'hidden-21 · ' || chr(10) || 'file · ' || chr(10) || 'alias-21 · '
                FROM (
                    SELECT i, (1 + (i / 4) * 196608 + (i / 2 % 2) * 256 + i % 2)::bigint b
                    FROM generate_series(0, 11) i
                ) u
            """),
            {"prefix": a.hex.replace("2", "a"), "h": hidden, "a": a, "b": b},
        )
        assert await workspace_frame_count(session, scope(a, b, hidden)) == 1248

        # Only 103 positions match for A. For A+B the later alias also
        # matches position zero, but A remains the representative.
        for reader, per_bucket, first in (
            (scope(a), 103, 65537),
            (scope(a, b), 104, 65537),
            (scope(b), 104, 131073),
            (scope(a, b, hidden), 104, 1),
        ):
            offset = per_bucket * 4 - 1
            ranges, skip = await frame_page_ranges(session, reader, "21", offset, 2)
            assert [low.int >> 88 for low, _ in ranges] == [first + 257, first + 196608]
            assert skip == per_bucket - 1
            assert await frame_page_ranges(session, reader, "21", per_bucket * 12, 1) == ([], 0)
        await session.execute(
            text("DELETE FROM frame_catalog_slice WHERE projects[1] = :h AND buckets[1] < 65536"),
            {"h": hidden},
        )
        assert await workspace_frame_count(session, scope(a)) == 832
        await session.execute(
            text("""
                UPDATE frame_catalog_slice SET positions = ARRAY[0, 21]
                WHERE projects[1] = :h
            """),
            {"h": hidden},
        )
        assert await workspace_frame_count(session, scope(b)) == 16
        assert await frame_page_ranges(session, scope(b), "/2", 8, 1) == ([], 0)
        await session.rollback()


@pytest.mark.asyncio
async def test_frame_text_search_refreshes_only_changed_partitions() -> None:
    from tricycle_reaction_db.application.services.frame_search import FrameSearchIndex

    # The key and label for a single source are distinct searchable fields.
    # Hidden aliases must neither contribute a hit nor win the ordering.
    a, b, hidden = uuid4(), uuid4(), uuid4()
    both, single = frozenset((a, b)), frozenset((a,))
    index = FrameSearchIndex()
    async with session_factory() as session:
        await session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        await session.execute(
            text("""
                INSERT INTO frame_catalog_slice
                SELECT :key || i, 0, ARRAY[0, 12, 1234, 51234],
                       ARRAY[CAST(:hidden AS uuid), CAST(:a AS uuid), CAST(:b AS uuid)],
                       ARRAY[i, i + 100, i + 200]::bigint[],
                       ARRAY['secret-1234 · ', 'sample.log · ', 'alias-1234 · '],
                       :key || i || '/' || chr(10) || 'secret-1234 · ' || chr(10) ||
                       'sample.log · ' || chr(10) || 'alias-1234 · '
                FROM generate_series(1, 24) i
            """),
            {"key": "prefix-" + a.hex.replace("1", "a") + "-", "hidden": hidden, "a": a, "b": b},
        )
        await index.warm(session)
        assert await index.page(session, single, "secret", 0, 1) == ([], 0)
        assert await index.page(session, single, "alias", 0, 1) == ([], 0)
        assert await index.page(session, single, "1234", 47, 2) == ([124], 1)
        assert await index.page(session, single, "/1234", 24, 2) == ([], 0)
        assert await index.page(session, single, "LOG · 1234", 22, 4) == ([123, 124], 0)
        assert await index.page(session, both, "1234", 47, 2) == ([112, 113], 3)
        assert await index.page(session, both, "ALIAS", 95, 1) == ([124], 3)
        original = index._parts.copy()
        async with session.begin_nested() as savepoint:
            # Even a same-size rename has a new version. Its cached counts
            # must not leak out of this savepoint after rollback.
            await session.execute(
                text("""
                    UPDATE frame_catalog_slice
                    SET labels[3] = 'other-1234 · ',
                        search_text = replace(search_text, 'alias', 'other')
                    WHERE projects[1] = :hidden AND buckets[1] = 1
                """),
                {"hidden": hidden},
            )
            assert await index.page(session, both, "alias", 0, 1) == ([102], 0)
            assert sum(index._parts[k] is not part for k, part in original.items()) == 1
            await savepoint.rollback()
        assert await index.page(session, both, "alias", 0, 1) == ([101], 0)
        await session.execute(
            text("DELETE FROM frame_catalog_slice WHERE projects[1] = :hidden"),
            {"hidden": hidden},
        )
        assert await index.page(session, both, "alias", 0, 1) == ([], 0)
        await session.rollback()


@pytest.mark.asyncio
async def test_frame_page_ranges_track_aliases_and_readable_buckets() -> None:
    from tricycle_reaction_db.application.services.query_visibility import QueryVisibilityScope
    from tricycle_reaction_db.application.services.workspace_frames import frame_page_ranges

    a, b = uuid4(), uuid4()

    def scope(*owners: UUID) -> QueryVisibilityScope:
        return QueryVisibilityScope(
            principal=None,
            project_ids=frozenset(owners),
            requested_project_permitted=True,
            workspace=True,
        )

    async with session_factory() as session:
        await session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        await session.execute(
            text("""
                INSERT INTO frame_catalog_slice
                SELECT :key || i, 0, ARRAY[0, 12, 1234, 51234],
                       ARRAY[CAST(:a AS uuid), CAST(:b AS uuid)],
                       ARRAY[i * 65536, i * 65536 + 256]::bigint[],
                       ARRAY['sample.log · ', 'alias-1234 · '],
                       :key || i || '/' || chr(10) || 'sample.log · ' || chr(10) ||
                       'alias-1234 · '
                FROM generate_series(1, 5) i
            """),
            {"key": a.hex.replace("1", "a") + "-", "a": a, "b": b},
        )

        async def page(
            reader: QueryVisibilityScope, term: str, offset: int
        ) -> tuple[list[int], int]:
            ranges, skip = await frame_page_ranges(session, reader, term, offset, 2)
            return [lo.int >> 88 for lo, _ in ranges], skip

        assert await page(scope(a, b), "alias", 11) == ([196608, 262144], 3)
        assert await page(scope(a), "alias", 0) == ([], 0)
        assert await page(scope(b), "alias", 19) == ([327936], 3)
        assert await page(scope(a), "1234", 9) == ([327680], 1)
        assert await page(scope(a, b), "1234", 9) == ([196608], 1)
        assert await page(scope(a, b), "log · 1234", 4) == ([327680], 0)
        assert await page(scope(a, b), "alias", 19) == ([327680], 3)

        async with session.begin_nested() as savepoint:
            await session.execute(
                text("""
                    UPDATE frame_catalog_slice
                    SET labels = ARRAY['sample.out · ', 'other-1234 · '],
                        search_text = replace(replace(search_text, 'log', 'out'), 'alias', 'other')
                    WHERE projects[1] = :a AND buckets[1] = 65536
                """),
                {"a": a},
            )
            assert await page(scope(a, b), "alias", 11) == ([262144, 327680], 3)
            assert await page(scope(a, b), "log · 1234", 4) == ([], 0)
            await savepoint.rollback()
        assert await page(scope(a, b), "alias", 11) == ([196608, 262144], 3)
        await session.execute(
            text("DELETE FROM frame_catalog_slice WHERE projects[1] = :a"), {"a": a}
        )
        assert await page(scope(a, b), "alias", 0) == ([], 0)
        await session.rollback()


@pytest.mark.asyncio
async def test_frame_text_index_is_persisted_before_first_query_and_refreshes_on_rename(
    authorization_sample: AuthorizationSample, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tricycle_reaction_db.api.routes import workspace
    from tricycle_reaction_db.application.services.frame_search import (
        _PUBLISH,
        FrameSearchIndex,
        _Block,
    )

    sample = authorization_sample
    index = FrameSearchIndex()
    term = "unseen-" + uuid4().hex

    async def versions() -> dict[int, tuple[UUID, bool]]:
        async with session_factory() as session:
            rows = await session.execute(
                text("""SELECT block, version, payload IS NOT NULL
                        FROM frame_search_block WHERE shift = 12""")
            )
            return {k: (v, ready) for k, v, ready in rows}

    async with _request_as(sample.principal):
        await index.synchronize(session_factory)
        before = await versions()
        assert before and all(ready for _, ready in before.values())
        async with session_factory.begin() as session:
            file = await session.get(ArtifactFile, sample.artifact_a_id)
            assert file
            file.original_filename = term + ".log"
        changed = await versions()
        dirty = [k for k, (_, ready) in changed.items() if not ready]
        assert len(dirty) == 1
        k = dirty[0]
        stale = index._parts[k]
        # A publisher that raced with the rename cannot overwrite its version.
        async with session_factory.begin() as writer:
            await writer.execute(
                _PUBLISH, {"part": k, "version": stale.version, "payload": stale.data[:]}
            )
        assert await versions() == changed
        await index.synchronize(session_factory)
        after = await versions()
        assert [i for i in before if before[i] != after[i]] == [k]
        assert after[k][1]

        def unexpected_build(*_args: object) -> None:
            pytest.fail("Restart must load persisted postings without scanning source text")

        monkeypatch.setattr(_Block, "build", unexpected_build)
        replica = FrameSearchIndex()
        scope = await workspace._catalog_scope(sample.principal)
        async with session_factory() as reader:
            await reader.connection(execution_options={"isolation_level": "REPEATABLE READ"})
            await reader.execute(text("SET TRANSACTION READ ONLY"))
            buckets, skip = await replica.page(reader, scope.project_ids, term, 0, 10)
            assert len(buckets) == 1 and skip == 0
        assert len(await workspace.catalog("frames", sample.principal, search=term)) == 1
        assert await versions() == after


@pytest.mark.asyncio
async def test_frame_index_updates_only_changed_sources(
    authorization_sample: AuthorizationSample,
) -> None:
    from tricycle_reaction_db.api.routes.workspace import catalog

    sample = authorization_sample

    async def versions() -> dict[str, str]:
        async with session_factory() as session:
            rows = await session.execute(
                text("""
                    SELECT s.result_key, s.xmin::text FROM frame_catalog_slice s
                    JOIN parse_revision r ON s.result_key = coalesce(r.shared_result_id, r.id::text)
                    WHERE r.artifact_file_id IN (:a, :b)
                """),
                {"a": sample.artifact_a_id, "b": sample.artifact_b_id},
            )
            return dict(rows.tuples().all())

    async with _request_as(sample.principal):
        term = "Renamed_50%!.log"
        original = await versions()
        assert len(original) == 2
        assert not await catalog("frames", sample.principal, search=term)
        async with session_factory() as session:
            file = await session.get(ArtifactFile, sample.artifact_a_id)
            assert file
            file.original_filename = term
            await session.commit()
        renamed = await versions()
        assert renamed.keys() == original.keys()
        assert sum(renamed[k] != original[k] for k in original) == 1
        for search in (term, term.upper() + " · 0", "50%!", "_50"):
            items = await catalog("frames", sample.principal, search=search)
            assert len(items) == 1 and items[0].sources[0].id == sample.frame_a_id
        async with session_factory() as session:
            file = await session.get(ArtifactFile, sample.artifact_a_id)
            assert file
            file.notes = "No index changes"
            await session.commit()
        assert await versions() == renamed
        async with session_factory() as session:
            file = await session.get(ArtifactFile, sample.artifact_a_id)
            assert file
            file.storage_status = StorageStatus.RETIRED
            await session.flush()
            await session.rollback()
        assert await versions() == renamed
        async with session_factory() as session:
            file = await session.get(ArtifactFile, sample.artifact_a_id)
            assert file
            file.storage_status = StorageStatus.RETIRED
            await session.commit()
        assert len(await versions()) == 1
        assert not await catalog("frames", sample.principal, search=term)


@pytest.mark.asyncio
async def test_project_totals_match_visible_catalogues(
    authorization_sample: AuthorizationSample,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sample = authorization_sample

    async def authenticate(_: str | None) -> AuthenticatedPrincipal:
        return sample.principal

    monkeypatch.setattr(AuthenticationService, "authenticate", authenticate)
    async with AsyncClient(
        transport=ASGITransport(app=create_app()),
        base_url="http://test",
        headers={"Authorization": "Bearer authorization-test"},
    ) as client:
        url = "/api/workspace/totals"
        response = await client.get(url, params={"project_id": str(sample.project_a_id)})
        assert response.status_code == 200
        for params in (
            {"project_id": str(sample.project_b_id)},
            {"project_id": str(sample.project_a_id), "organization_id": str(uuid4())},
        ):
            assert (await client.get(url, params=params)).status_code == 403
    async with _request_as(sample.principal):
        args = {"project_id": sample.project_a_id, "limit": 1, "offset": 0}
        assert response.json() == {
            "reactions": (
                await LogicalReactionQueryService.list_logical_reactions(**args)
            ).page.total,
            "mappedReactions": (
                await MappedReactionQueryService.list_mapped_reactions(**args)
            ).page.total,
            "geometries": (await GeometryQueryService.list_geometries(**args)).page.total,
            "artifacts": (await ArtifactQueryService.list_artifacts(**args)).page.total,
            "frames": (await CalculationQueryService.list_calculation_frames(**args)).page.total,
        }


@pytest.mark.asyncio
async def test_frame_paging_ties_and_partial_ingestion_counts(
    authorization_sample: AuthorizationSample,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tricycle_reaction_db.api.routes import workspace
    from tricycle_reaction_db.application.services import queries

    # Exercise filename seeking on the second page of a small fixture.
    monkeypatch.setattr(queries, "_FRAME_SEEK_OFFSET", 1)

    sample = authorization_sample
    owner = sample.project_b_id
    member = ProjectMembership(
        id=uuid4(), project_id=owner, user_id=sample.principal.user_id, role=ProjectRole.VIEWER
    )
    async with _request_as(sample.principal):
        denied = await CalculationQueryService.list_calculation_frames(project_id=owner)
        assert not denied.items and denied.page.total == 0
        async with session_factory() as session:
            session.add(member)
            revisions = {}
            for fid in (sample.frame_b_id, sample.frame_private_id):
                frame = await session.get(CalculationFrame, fid)
                assert frame
                revisions[frame.parse_revision_id] = fid
                rev = await session.get(ParseRevision, frame.parse_revision_id)
                assert rev
                file = await session.get(ArtifactFile, rev.artifact_file_id)
                assert file
                file.original_filename = "same.log"
            await session.commit()
        try:
            scope = await workspace._catalog_scope(sample.principal)
            expected = [revisions[key] for key in sorted(revisions)]
            for offset in (0, 1, 2):
                page = await CalculationQueryService.list_calculation_frames(
                    project_id=owner, limit=1, offset=offset
                )
                assert page.page.total == 2
                assert [f.id for f in page.items] == expected[offset : offset + 1]
            tail = await CalculationQueryService.list_calculation_frames(
                project_id=owner, limit=10, offset=1, frame_role=FrameRole.SINGLE_POINT
            )
            assert tail.page.total == 2
            assert [f.id for f in tail.items] == expected[1:]

            async with session_factory() as session:
                file = await session.get(ArtifactFile, sample.artifact_b_id)
                assert file
                file.original_filename = "first.log"
                await session.execute(
                    text(
                        "UPDATE artifact_ingestion SET status='partial' WHERE artifact_file_id=:id"
                    ),
                    {"id": sample.artifact_b_id},
                )
                await session.commit()
            for state, count in (
                (ParseCompleteness.PARTIAL, 1),
                (ParseCompleteness.COMPLETE, 2),
            ):
                async with session_factory() as session:
                    frame = await session.get(CalculationFrame, sample.frame_b_id)
                    assert frame
                    frame.parse_completeness = state
                    await session.commit()
                page = await CalculationQueryService.list_calculation_frames(project_id=owner)
                assert page.page.total == len(page.items) == count
                assert (await workspace.totals(scope, owner))["frames"] == count
                assert (await workspace.totals(scope))["frames"] == count + 1
                assert (sample.frame_b_id in {f.id for f in page.items}) == (count == 2)
                tail = await CalculationQueryService.list_calculation_frames(
                    project_id=owner, offset=1, limit=10
                )
                assert tail.page.total == count
                assert tail.items == page.items[1:]
            async with session_factory() as session:
                await session.execute(
                    delete(CalculationFrame).where(col(CalculationFrame.id) == sample.frame_b_id)
                )
                await session.commit()
            assert (await workspace.totals(scope, owner))["frames"] == 1
            assert (await workspace.totals(scope))["frames"] == 2
        finally:
            async with session_factory() as session:
                await session.execute(
                    delete(ProjectMembership).where(col(ProjectMembership.id) == member.id)
                )
                await session.commit()


@pytest.mark.asyncio
@pytest.mark.parametrize("probe_limit", [0, 10000])
async def test_workspace_file_pagination_selects_the_sorted_copy_and_latest_runtime(
    authorization_sample: AuthorizationSample, monkeypatch: pytest.MonkeyPatch, probe_limit: int
) -> None:
    from tricycle_reaction_db.application.services import queries
    from tricycle_reaction_db.application.services.query_visibility import QueryVisibilityScope

    monkeypatch.setattr(queries, "_ARTIFACT_RUNTIME_PROBE_LIMIT", probe_limit)
    sample = authorization_sample
    scope = QueryVisibilityScope(
        principal=sample.principal,
        project_ids=frozenset({sample.project_a_id, sample.project_b_id}),
        requested_project_permitted=True,
        workspace=True,
    )
    prefix = uuid4().hex
    async with session_factory() as session:
        digest = _fixture_hash(prefix)
        for index, (file_id, frame_id, runtime) in enumerate(
            [
                (sample.artifact_a_id, sample.frame_a_id, 10.0),
                (sample.artifact_b_id, sample.frame_b_id, 20.0),
                (sample.artifact_private_id, sample.frame_private_id, 30.0),
            ]
        ):
            artifact = await session.get(ArtifactFile, file_id)
            frame = await session.get(CalculationFrame, frame_id)
            assert artifact and frame
            revision = await session.get(ParseRevision, frame.parse_revision_id)
            assert revision
            artifact.original_filename = f"{prefix}-{index}.log"
            revision.running_time_seconds = runtime
            if index < 2:
                artifact.content_sha256 = digest
            else:
                # The latest revision has no runtime. The old 30s value must
                # neither win a descending sort nor appear in the response.
                session.add(
                    ParseRevision(
                        **revision.model_dump(
                            exclude={"id", "revision_number", "running_time_seconds"}
                        ),
                        id=uuid4(),
                        revision_number=2,
                        running_time_seconds=None,
                    )
                )
        await session.commit()

    for direction, winner, runtime in (
        ("asc", sample.artifact_a_id, 10.0),
        ("desc", sample.artifact_b_id, 20.0),
    ):
        for offset in range(3):
            page = await ArtifactQueryService.list_for_scope(
                scope,
                original_filename_contains=prefix,
                ingestion_status=ArtifactIngestionStatus.SUCCEEDED,
                sort_by="running_time_seconds",
                sort_direction=direction,
                limit=1,
                offset=offset,
            )
            assert page.page.total == 2
            assert [(item.id, item.running_time_seconds) for item in page.items] == [
                (winner, runtime),
                (sample.artifact_private_id, None),
            ][offset : offset + 1]
