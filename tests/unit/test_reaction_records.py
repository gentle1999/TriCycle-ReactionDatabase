from datetime import UTC, datetime
from types import SimpleNamespace
from typing import cast
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError
from rdkit import Chem
from sqlmodel import Session

import tricycle_reaction_db.application.services.reaction_mapping_resolution as mapping_resolution
import tricycle_reaction_db.application.services.reaction_topology_membership as topology_membership
import tricycle_reaction_db.application.services.reactions as reaction_persistence
from tricycle_reaction_db.application.dtos import (
    CreateReactionCommand,
    LogicalReactionParticipantRecord,
    LogicalReactionRecord,
    ManifestArtifactBindingRecord,
    MappedReactionNodeGeometryMappingRecord,
    MappedReactionRecord,
    WorkflowManifestRecord,
)
from tricycle_reaction_db.application.services._persistence import (
    LEGACY_BULK_IMPORT_SESSION_INFO_KEY,
    _queue_fast_pending_entity,
)
from tricycle_reaction_db.application.services.reaction_commands import (
    _atom_maps_in_persisted_topology_order,
    _mapped_reaction_smiles_from_components,
)
from tricycle_reaction_db.application.services.reaction_geometry_reconciliation import (
    _mapped_reaction_matches_participant_projection,
    _target_ts_geometry_atom_maps,
    _validated_target_ts_geometry_atom_maps,
    share_mapped_reaction_evidence,
)
from tricycle_reaction_db.application.services.reactions import (
    _canonical_mapped_reaction_smiles,
    _canonical_mapped_topology_identity,
    _logical_map_numbers_for_reaction,
    _mapped_reaction_from_smiles,
    _mapping_assignment_for_topology,
    _validate_source_mapped_reaction_smiles,
    atom_maps_from_source_order,
    mapped_reaction_concrete_identity,
    mapped_smiles_for_geometry,
    mapped_smiles_for_topology,
    persist_logical_reaction,
    persist_logical_reaction_participant,
    persist_mapped_reaction,
    persist_mapped_reaction_node_geometry_mapping,
    persist_mapped_reaction_participant,
)
from tricycle_reaction_db.core.chemistry_config import (
    REACTION_TS_GEOMETRY_LINK_METHOD,
    REACTION_TS_GEOMETRY_LINK_POLICY_VERSION,
)
from tricycle_reaction_db.db.models import (
    Geometry,
    LogicalReaction,
    LogicalReactionParticipant,
    MappedReaction,
    MappedReactionParticipant,
    MolecularTopology,
)
from tricycle_reaction_db.domain.enums import (
    ArtifactResolutionStatus,
    LogicalReactionParticipantRole,
    LogicalReactionParticipantSide,
    ManifestArtifactRole,
    MappedReactionKind,
    MappedReactionNodeRole,
    WorkflowManifestStatus,
)
from tricycle_reaction_db.ingestion.normalization import normalize_topology_with_mapping


def test_manifest_record_requires_a_timezone_aware_publication_timestamp() -> None:
    common = {
        "manifest_key": "da-bench:ene_diene:00",
        "revision": 1,
        "schema_version": "da-bench-manifest-v1",
        "payload_sha256": "1" * 64,
        "qc_policy_version": "cycloaddition-qc-v1",
    }

    with pytest.raises(ValidationError, match="requires published_at"):
        WorkflowManifestRecord(**common, status=WorkflowManifestStatus.PUBLISHED)
    with pytest.raises(ValidationError, match="timezone info"):
        WorkflowManifestRecord(
            **common,
            status=WorkflowManifestStatus.PUBLISHED,
            published_at=datetime(2026, 7, 13),
        )
    with pytest.raises(ValidationError, match="cannot have published_at"):
        WorkflowManifestRecord(
            **common,
            status=WorkflowManifestStatus.VALIDATED,
            published_at=datetime.now(UTC),
        )


def test_create_reaction_command_requires_only_a_reaction_representation() -> None:
    command = CreateReactionCommand(reaction="C1CC1>>C=CC")

    assert command.reaction == "C1CC1>>C=CC"
    assert command.reaction_class is None
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        CreateReactionCommand(
            reaction="C1CC1>>C=CC",
            reactants=[{"topology_id": "00000000-0000-0000-0000-000000000000"}],
        )


def test_source_order_mapped_reaction_serialization_is_preserved() -> None:
    source_smiles = "[CH3:1][OH:2]>>[CH2:1]=[O:2]"
    topology_smiles = {
        (LogicalReactionParticipantSide.REACTANT, 0): "[OH:2][CH3:1]",
        (LogicalReactionParticipantSide.PRODUCT, 0): "[O:2]=[CH2:1]",
    }
    expected_maps = {
        LogicalReactionParticipantSide.REACTANT: {1, 2},
        LogicalReactionParticipantSide.PRODUCT: {1, 2},
    }

    selected_serialization = _mapped_reaction_smiles_from_components(
        source_smiles,
        topology_smiles,
        preserve_source_serialization=True,
    )
    serialized = _validate_source_mapped_reaction_smiles(
        selected_serialization,
        expected_atom_maps_by_side=expected_maps,
    )

    assert serialized == source_smiles
    assert (
        _mapped_reaction_smiles_from_components(
            source_smiles,
            topology_smiles,
            preserve_source_serialization=False,
        )
        == "[OH:2][CH3:1]>>[O:2]=[CH2:1]"
    )


def test_source_reaction_components_follow_aligned_participant_indices() -> None:
    source_smiles = "[NH2:3][CH3:4].[CH3:1][OH:2]>>[CH2:3]=[O:4].[NH:1]=[CH2:2]"
    atom_maps = {
        (LogicalReactionParticipantSide.REACTANT, 0): [1, 2],
        (LogicalReactionParticipantSide.REACTANT, 1): [3, 4],
        (LogicalReactionParticipantSide.PRODUCT, 0): [1, 2],
        (LogicalReactionParticipantSide.PRODUCT, 1): [3, 4],
    }

    selected = _mapped_reaction_smiles_from_components(
        source_smiles,
        {},
        preserve_source_serialization=True,
        source_atom_maps_by_template=atom_maps,
    )

    assert selected == ("[CH3:1][OH:2].[NH2:3][CH3:4]>>[NH:1]=[CH2:2].[CH2:3]=[O:4]")
    assert (
        _validate_source_mapped_reaction_smiles(
            selected,
            expected_atom_maps_by_side={
                LogicalReactionParticipantSide.REACTANT: {1, 2, 3, 4},
                LogicalReactionParticipantSide.PRODUCT: {1, 2, 3, 4},
            },
        )
        == selected
    )


def test_fast_batch_reuses_pending_logical_reaction(monkeypatch: pytest.MonkeyPatch) -> None:
    session = Session()
    session.info["tricycle_fast_insert"] = True
    project_id = UUID("00000000-0000-7000-8000-000000000030")
    record = LogicalReactionRecord(
        reaction_key="same-reaction",
        reaction_hash="a" * 64,
    )
    select_count = 0
    next_id = UUID("00000000-0000-7000-8000-000000000031")

    def fake_exec(_statement: object) -> SimpleNamespace:
        nonlocal select_count
        select_count += 1
        return SimpleNamespace(first=lambda: None)

    def fake_new_entity(_session: Session, entity_type: type, **fields: object) -> object:
        return entity_type(id=next_id, **fields)

    monkeypatch.setattr(session, "exec", fake_exec)
    monkeypatch.setattr(reaction_persistence, "_acquire_identity_locks", lambda *_args: None)
    monkeypatch.setattr(reaction_persistence, "_new_entity", fake_new_entity)
    monkeypatch.setattr(
        reaction_persistence,
        "_flush_new_entity",
        lambda target_session, entity, **_kwargs: _queue_fast_pending_entity(
            target_session, entity
        ),
    )

    first = persist_logical_reaction(session, record, project_id=project_id)
    repeated = persist_logical_reaction(session, record, project_id=project_id)

    assert repeated is first
    assert select_count == 1


def test_fast_batch_reuses_pending_logical_participant(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = Session()
    session.info[LEGACY_BULK_IMPORT_SESSION_INFO_KEY] = True
    project_id = UUID("00000000-0000-7000-8000-000000000040")
    topology_id = UUID("00000000-0000-7000-8000-000000000041")
    existing = SimpleNamespace(
        side=LogicalReactionParticipantSide.REACTANT,
        participant_index=0,
        topology_id=topology_id,
        role=None,
        stoichiometric_coefficient=1,
    )
    reaction = SimpleNamespace(
        id=UUID("00000000-0000-7000-8000-000000000042"),
        project_id=project_id,
        participants=[existing],
    )
    topology = SimpleNamespace(id=topology_id, project_id=project_id)
    record = LogicalReactionParticipantRecord(
        side=LogicalReactionParticipantSide.REACTANT,
        participant_index=0,
    )

    monkeypatch.setattr(reaction_persistence, "_acquire_identity_locks", lambda *_args: None)
    monkeypatch.setattr(
        session,
        "exec",
        lambda _statement: pytest.fail("pending participant should be reused from its parent"),
    )

    participant = persist_logical_reaction_participant(
        session,
        cast(reaction_persistence.LogicalReaction, reaction),
        cast(MolecularTopology, topology),
        record,
    )

    assert participant is existing


def test_atom_maps_are_translated_to_reused_topology_atom_order() -> None:
    source_mol = Chem.AddHs(Chem.MolFromSmiles("CCO"))
    assert source_mol is not None
    for index, atom in enumerate(source_mol.GetAtoms(), start=1):
        atom.SetAtomMapNum(index)
    normalized, source_to_topology = normalize_topology_with_mapping(
        source_mol,
        add_hydrogens=False,
        reconstruction_method="unit-test/source-order",
        reconstruction_version="1",
    )
    source_maps = [0] * normalized.topology.atom_count
    for source_index, topology_index in enumerate(source_to_topology):
        source_maps[topology_index] = source_mol.GetAtomWithIdx(source_index).GetAtomMapNum()

    source_atom_properties = {
        source_maps[index]: (
            atom.GetAtomicNum(),
            atom.GetIsotope(),
        )
        for index, atom in enumerate(normalized.topology.mol.GetAtoms())
    }
    reordered_mol = Chem.RenumberAtoms(
        normalized.topology.mol,
        list(reversed(range(normalized.topology.atom_count))),
    )
    persisted_topology = cast(
        MolecularTopology,
        SimpleNamespace(
            mol=reordered_mol,
            atom_count=reordered_mol.GetNumAtoms(),
            stereo_status=normalized.topology.stereo_status,
        ),
    )

    aligned_maps = _atom_maps_in_persisted_topology_order(
        normalized.topology,
        persisted_topology,
        source_maps,
    )

    assert mapped_smiles_for_topology(persisted_topology, aligned_maps) == (
        mapped_smiles_for_topology(cast(MolecularTopology, normalized.topology), source_maps)
    )
    assert {
        aligned_maps[index]: (atom.GetAtomicNum(), atom.GetIsotope())
        for index, atom in enumerate(reordered_mol.GetAtoms())
    } == source_atom_properties


def test_atom_maps_reject_reused_topology_with_opposite_stereochemistry() -> None:
    parsed_source = Chem.MolFromSmiles("C[C@](F)(Cl)Br")
    source_mol = Chem.AddHs(parsed_source) if parsed_source is not None else None
    assert source_mol is not None
    for index, atom in enumerate(source_mol.GetAtoms(), start=1):
        atom.SetAtomMapNum(index)
    normalized, source_to_topology = normalize_topology_with_mapping(
        source_mol,
        add_hydrogens=False,
        reconstruction_method="unit-test/source-order",
        reconstruction_version="1",
    )
    source_maps = [0] * normalized.topology.atom_count
    for source_index, topology_index in enumerate(source_to_topology):
        source_maps[topology_index] = source_mol.GetAtomWithIdx(source_index).GetAtomMapNum()

    reordered_mol = Chem.RenumberAtoms(
        normalized.topology.mol,
        list(reversed(range(normalized.topology.atom_count))),
    )
    chiral_atom = next(
        atom
        for atom in reordered_mol.GetAtoms()
        if atom.GetChiralTag() != Chem.ChiralType.CHI_UNSPECIFIED
    )
    chiral_atom.SetChiralTag(
        Chem.ChiralType.CHI_TETRAHEDRAL_CCW
        if chiral_atom.GetChiralTag() == Chem.ChiralType.CHI_TETRAHEDRAL_CW
        else Chem.ChiralType.CHI_TETRAHEDRAL_CW
    )
    persisted_topology = cast(
        MolecularTopology,
        SimpleNamespace(
            mol=reordered_mol,
            atom_count=reordered_mol.GetNumAtoms(),
            stereo_status=normalized.topology.stereo_status,
        ),
    )

    with pytest.raises(ValueError, match="labelled stereochemical graph"):
        _atom_maps_in_persisted_topology_order(normalized.topology, persisted_topology, source_maps)


@pytest.mark.parametrize(
    ("source_smiles", "expected_maps", "message"),
    [
        (
            "[CH3:1][OH:2]>>[CH2:1]=[O:3]",
            {
                LogicalReactionParticipantSide.REACTANT: {1, 2},
                LogicalReactionParticipantSide.PRODUCT: {1, 2},
            },
            "atom-map sets must match",
        ),
        (
            "[CH3:1][OH:1]>>[CH2:1]=[O:2]",
            {
                LogicalReactionParticipantSide.REACTANT: {1, 2},
                LogicalReactionParticipantSide.PRODUCT: {1, 2},
            },
            "unique per side",
        ),
        (
            "[CH3:1][OH:2]>>[CH2:1]=[O:2]",
            {
                LogicalReactionParticipantSide.REACTANT: {1, 3},
                LogicalReactionParticipantSide.PRODUCT: {1, 3},
            },
            "do not match topology bindings",
        ),
    ],
)
def test_source_order_mapped_reaction_serialization_validates_bindings(
    source_smiles: str,
    expected_maps: dict[LogicalReactionParticipantSide, set[int]],
    message: str,
) -> None:
    with pytest.raises(ValueError, match=message):
        _validate_source_mapped_reaction_smiles(
            source_smiles,
            expected_atom_maps_by_side=expected_maps,
        )


def test_mapped_reaction_persistence_rejects_nonconserving_maps_before_writes() -> None:
    record = MappedReactionRecord(
        mapped_reaction_key="mapping:invalid",
        label="invalid mapping",
        mapped_reaction_kind=MappedReactionKind.CURATED,
        mapped_reaction_smiles="[C:1][O:2]>>[O:1][C:2]",
        mapping_hash="0" * 64,
    )

    with pytest.raises(ValueError, match="change elements"):
        persist_mapped_reaction(
            cast(Session, object()),
            cast(LogicalReaction, object()),
            record,
        )


def test_logical_map_numbers_include_fast_pending_participants() -> None:
    """Fast-path reaction validation must see participants before microbatch flush."""

    mapped_reaction_id = UUID("00000000-0000-0000-0000-000000000101")
    pending_participant = MappedReactionParticipant(
        mapped_reaction_id=mapped_reaction_id,
        logical_reaction_participant_id=UUID("00000000-0000-0000-0000-000000000102"),
        side=LogicalReactionParticipantSide.REACTANT,
        template_index=0,
        atom_map_numbers=[7, 8],
        mapped_smiles="[CH2:7]=[CH2:8]",
    )
    mapped_reaction = cast(
        MappedReaction,
        SimpleNamespace(id=mapped_reaction_id, participants=[]),
    )

    class _Session:
        info = {"_fast_pending_entities": (pending_participant,)}
        new: tuple[object, ...] = ()

        def exec(self, _statement: object) -> "_Session":
            return self

        def all(self) -> list[MappedReactionParticipant]:
            return []

    atom_maps = _logical_map_numbers_for_reaction(
        mapped_reaction,
        session=cast(Session, _Session()),
    )

    assert atom_maps == frozenset({7, 8})


def test_binding_record_requires_complete_selectors_without_software_authority() -> None:
    common = {
        "artifact_key": "orca-ts-sp",
        "artifact_role": ManifestArtifactRole.ORCA_SINGLE_POINT,
        "reaction_key": "reaction-0",
        "path_key": "path-0",
        "node_key": "ts",
    }

    declared = ManifestArtifactBindingRecord(**common)
    assert declared.source_geometry_artifact_key is None
    with pytest.raises(ValidationError, match="must either both be set"):
        ManifestArtifactBindingRecord(
            **common,
            source_geometry_artifact_key="gaussian-ts",
            segment_index=1,
        )
    with pytest.raises(ValidationError, match="requires an expected hash"):
        ManifestArtifactBindingRecord(
            **common,
            source_geometry_artifact_key="gaussian-ts",
            segment_index=1,
            frame_index=18,
            resolution_status=ArtifactResolutionStatus.RESOLVED,
        )


def test_logical_participant_record_rejects_invalid_stoichiometry_and_side_roles() -> None:
    common = {
        "side": LogicalReactionParticipantSide.REACTANT,
        "participant_index": 0,
    }

    with pytest.raises(ValidationError, match="coefficient=1"):
        LogicalReactionParticipantRecord(
            **common,
            stoichiometric_coefficient=2,
        )
    with pytest.raises(ValidationError, match="product role requires"):
        LogicalReactionParticipantRecord(
            **common,
            role=LogicalReactionParticipantRole.PRODUCT,
        )


def test_coordinate_mapping_record_requires_unique_positive_geometry_maps() -> None:
    common = {
        "mapped_smiles": "[C:1][O:2]",
        "mapping_method": "manifest-explicit",
        "mapping_version": "coordinate-map-v1",
        "verified": True,
    }
    with pytest.raises(ValidationError, match="positive"):
        MappedReactionNodeGeometryMappingRecord(
            **common,
            geometry_atom_map_numbers=[0, 2],
        )
    with pytest.raises(ValidationError, match="unique"):
        MappedReactionNodeGeometryMappingRecord(
            **common,
            geometry_atom_map_numbers=[1, 1],
        )


def test_ts_mapping_smiles_uses_geometry_atom_order_not_reused_topology_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    topology_mol = Chem.AddHs(Chem.MolFromSmiles("CO"))
    assert topology_mol is not None
    geometry_mol = Chem.RenumberAtoms(
        topology_mol,
        list(reversed(range(topology_mol.GetNumAtoms()))),
    )
    atom_count = topology_mol.GetNumAtoms()
    topology = SimpleNamespace(
        mol=topology_mol,
        atom_count=atom_count,
        stereo_status=None,
    )
    geometry = SimpleNamespace(mol=geometry_mol, atom_count=atom_count, topology=topology)
    geometry_maps = list(reversed(range(1, atom_count + 1)))
    mapped_smiles = mapped_smiles_for_geometry(
        cast(Geometry, geometry),
        geometry_maps,
        include_stereochemistry=False,
    )
    node = SimpleNamespace(
        role=MappedReactionNodeRole.TRANSITION_STATE,
        mapped_reaction=SimpleNamespace(
            id=UUID("00000000-0000-7000-8000-000000000090"),
            mapped_reaction_smiles="[C:1][O:2]>>[C:1][O:2]",
        ),
    )
    node_geometry = SimpleNamespace(
        id=UUID("00000000-0000-7000-8000-000000000091"),
        mapped_reaction_node=node,
        geometry=geometry,
        mapped_reaction_participant=None,
    )
    session = Session()
    monkeypatch.setattr(
        reaction_persistence,
        "_logical_map_numbers_for_reaction",
        lambda *_args, **_kwargs: frozenset(geometry_maps),
    )
    monkeypatch.setattr(
        reaction_persistence,
        "mapped_reaction_atom_elements",
        lambda _smiles: {
            map_number: geometry_mol.GetAtomWithIdx(index).GetAtomicNum()
            for index, map_number in enumerate(geometry_maps)
        },
    )
    monkeypatch.setattr(
        reaction_persistence,
        "_new_entity",
        lambda _session, _entity_type, **fields: SimpleNamespace(**fields),
    )
    monkeypatch.setattr(
        reaction_persistence,
        "_flush_new_entity",
        lambda *_args, **_kwargs: None,
    )

    record = MappedReactionNodeGeometryMappingRecord(
        geometry_atom_map_numbers=geometry_maps,
        mapped_smiles=mapped_smiles,
        mapping_method="unit-test",
        mapping_version="test-v1",
        verified=True,
    )
    persisted = persist_mapped_reaction_node_geometry_mapping(
        session,
        cast(reaction_persistence.MappedReactionNodeGeometry, node_geometry),
        record,
        identity_is_new=True,
    )

    assert persisted.mapped_smiles == mapped_smiles
    topology_order_smiles = mapped_smiles_for_topology(
        cast(MolecularTopology, topology),
        geometry_maps,
        include_stereochemistry=False,
    )
    assert topology_order_smiles != mapped_smiles
    with pytest.raises(ValueError, match="does not match the converted coordinate mapping"):
        persist_mapped_reaction_node_geometry_mapping(
            session,
            cast(reaction_persistence.MappedReactionNodeGeometry, node_geometry),
            record.model_copy(update={"mapped_smiles": topology_order_smiles}),
            identity_is_new=True,
        )


def test_source_maps_are_permuted_into_geometry_atom_order() -> None:
    geometry = SimpleNamespace(atom_count=3)

    assert atom_maps_from_source_order(cast(Geometry, geometry), [11, 22, 33], [2, 0, 1]) == [
        22,
        33,
        11,
    ]

    with pytest.raises(ValueError, match="full permutation"):
        atom_maps_from_source_order(cast(Geometry, geometry), [11, 22, 33], [0, 0, 2])


def test_ts_mapping_rejects_symmetric_map_swap_on_same_geometry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    molecule = Chem.AddHs(Chem.MolFromSmiles("C"))
    assert molecule is not None
    topology = SimpleNamespace(
        mol=molecule,
        atom_count=molecule.GetNumAtoms(),
        stereo_status=None,
    )
    geometry = SimpleNamespace(
        mol=molecule,
        atom_count=molecule.GetNumAtoms(),
        topology=topology,
    )
    old_maps = [1, 2, 3, 4, 5]
    swapped_maps = [1, 3, 2, 4, 5]
    old_smiles = mapped_smiles_for_geometry(
        cast(Geometry, geometry),
        old_maps,
        include_stereochemistry=False,
    )
    swapped_smiles = mapped_smiles_for_geometry(
        cast(Geometry, geometry),
        swapped_maps,
        include_stereochemistry=False,
    )
    assert swapped_smiles == old_smiles

    node = SimpleNamespace(
        role=MappedReactionNodeRole.TRANSITION_STATE,
        mapped_reaction=SimpleNamespace(
            id=UUID("00000000-0000-7000-8000-000000000092"),
            mapped_reaction_smiles=("[C:1].[H:2].[H:3].[H:4].[H:5]>>[C:1].[H:2].[H:3].[H:4].[H:5]"),
        ),
    )
    node_geometry = SimpleNamespace(
        id=UUID("00000000-0000-7000-8000-000000000093"),
        mapped_reaction_node=node,
        geometry=geometry,
        mapped_reaction_participant=None,
    )
    existing = SimpleNamespace(
        geometry_atom_map_numbers=old_maps,
        mapped_smiles=old_smiles,
        mapping_method="source-atom-order",
        mapping_version="reaction-ts-geometry-link-v1",
    )
    session = Session()
    monkeypatch.setattr(
        reaction_persistence,
        "_logical_map_numbers_for_reaction",
        lambda *_args, **_kwargs: frozenset(old_maps),
    )
    monkeypatch.setattr(
        reaction_persistence,
        "mapped_reaction_atom_elements",
        lambda _smiles: {1: 6, 2: 1, 3: 1, 4: 1, 5: 1},
    )
    monkeypatch.setattr(reaction_persistence, "_acquire_identity_locks", lambda *_args: None)
    monkeypatch.setattr(
        session,
        "exec",
        lambda _statement: SimpleNamespace(first=lambda: existing),
    )

    record = MappedReactionNodeGeometryMappingRecord(
        geometry_atom_map_numbers=swapped_maps,
        mapped_smiles=swapped_smiles,
        mapping_method="source-atom-order",
        mapping_version="reaction-ts-geometry-link-v2",
        verified=True,
    )
    with pytest.raises(ValueError, match="incompatible reaction mapping"):
        persist_mapped_reaction_node_geometry_mapping(
            session,
            cast(reaction_persistence.MappedReactionNodeGeometry, node_geometry),
            record,
        )


def test_ts_mapping_rejects_geometry_element_mismatch_with_reaction_map(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    molecule = Chem.MolFromSmiles("[OH2:1].[CH4:2]")
    assert molecule is not None
    topology = SimpleNamespace(
        mol=molecule,
        atom_count=molecule.GetNumAtoms(),
        stereo_status=None,
    )
    geometry = SimpleNamespace(mol=molecule, atom_count=molecule.GetNumAtoms(), topology=topology)
    geometry_maps = [2, 1]
    mapped_smiles = mapped_smiles_for_geometry(
        cast(Geometry, geometry),
        geometry_maps,
        include_stereochemistry=False,
    )
    node = SimpleNamespace(
        role=MappedReactionNodeRole.TRANSITION_STATE,
        mapped_reaction=SimpleNamespace(
            id=UUID("00000000-0000-7000-8000-000000000094"),
            mapped_reaction_smiles="[O:1].[C:2]>>[O:1].[C:2]",
        ),
    )
    node_geometry = SimpleNamespace(
        id=UUID("00000000-0000-7000-8000-000000000095"),
        mapped_reaction_node=node,
        geometry=geometry,
        mapped_reaction_participant=None,
    )
    session = Session()
    monkeypatch.setattr(
        reaction_persistence,
        "_logical_map_numbers_for_reaction",
        lambda *_args, **_kwargs: frozenset({1, 2}),
    )
    monkeypatch.setattr(
        reaction_persistence,
        "_acquire_identity_locks",
        lambda *_args: None,
    )

    record = MappedReactionNodeGeometryMappingRecord(
        geometry_atom_map_numbers=geometry_maps,
        mapped_smiles=mapped_smiles,
        mapping_method="source-atom-order",
        mapping_version="test-v1",
        verified=True,
    )
    with pytest.raises(ValueError, match="TS Geometry map 2"):
        persist_mapped_reaction_node_geometry_mapping(
            session,
            cast(reaction_persistence.MappedReactionNodeGeometry, node_geometry),
            record,
            identity_is_new=True,
        )


def test_persisted_ts_geometry_mapping_repairs_nonconserving_vector(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    molecule = Chem.MolFromSmiles("CO")
    assert molecule is not None
    topology = SimpleNamespace(stereo_status=None)
    geometry = SimpleNamespace(mol=molecule, atom_count=2, topology=topology)
    reaction_smiles = "[CH3:1][OH:2]>>[CH2:1]=[O:2]"
    reaction = SimpleNamespace(mapped_reaction_smiles=reaction_smiles)
    node = SimpleNamespace(role=MappedReactionNodeRole.TRANSITION_STATE, mapped_reaction=reaction)
    node_geometry = SimpleNamespace(
        id=UUID("00000000-0000-7000-8000-00000000009f"),
        mapped_reaction_node=node,
        geometry=geometry,
        mapped_reaction_participant=None,
    )
    existing = SimpleNamespace(
        geometry_atom_map_numbers=[2, 1],
        mapped_smiles=mapped_smiles_for_geometry(
            cast(Geometry, geometry),
            [2, 1],
            include_stereochemistry=False,
        ),
        mapping_method="unresolved-map-transfer",
        mapping_version="old-v1",
        verified=False,
    )
    session = SimpleNamespace(
        exec=lambda _statement: SimpleNamespace(first=lambda: existing),
        add=lambda _entity: None,
    )
    monkeypatch.setattr(
        reaction_persistence,
        "_logical_map_numbers_for_reaction",
        lambda *_args, **_kwargs: frozenset({1, 2}),
    )
    monkeypatch.setattr(
        reaction_persistence,
        "_acquire_identity_locks",
        lambda *_args: None,
    )
    record = MappedReactionNodeGeometryMappingRecord(
        geometry_atom_map_numbers=[1, 2],
        mapped_smiles=mapped_smiles_for_geometry(
            cast(Geometry, geometry),
            [1, 2],
            include_stereochemistry=False,
        ),
        mapping_method="reaction-ts-geometry-link",
        mapping_version="reaction-ts-geometry-link-v1",
        verified=True,
    )

    repaired = reaction_persistence.persist_mapped_reaction_node_geometry_mapping(
        cast(Session, session),
        cast(reaction_persistence.MappedReactionNodeGeometry, node_geometry),
        record,
    )

    assert repaired is existing
    assert existing.geometry_atom_map_numbers == [1, 2]
    assert existing.verified is True


def test_shared_ts_geometry_maps_are_rebased_between_mapping_variants(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    topology_id = UUID("00000000-0000-7000-8000-000000000096")
    logical_participant_id = UUID("00000000-0000-7000-8000-000000000097")
    side_ids = (
        LogicalReactionParticipantSide.REACTANT,
        LogicalReactionParticipantSide.PRODUCT,
    )
    source_participants = [
        SimpleNamespace(
            side=side,
            template_index=0,
            logical_reaction_participant_id=logical_participant_id,
            concrete_topology_id=topology_id,
            atom_map_numbers=[1, 2],
        )
        for side in side_ids
    ]
    target_participants = [
        SimpleNamespace(
            side=side,
            template_index=0,
            logical_reaction_participant_id=logical_participant_id,
            concrete_topology_id=topology_id,
            atom_map_numbers=[2, 1],
        )
        for side in side_ids
    ]
    session = Session()
    monkeypatch.setattr(
        session,
        "get",
        lambda _model, _topology_id: SimpleNamespace(
            atom_count=2,
            mol=Chem.MolFromSmiles("CO"),
        ),
    )

    assert _target_ts_geometry_atom_maps(
        session,
        source_participants=source_participants,
        target_participants=target_participants,
        source_geometry_atom_maps=[1, 2],
    ) == [2, 1]


@pytest.mark.parametrize(
    ("source_smiles", "target_smiles"),
    [("F/C=C/Cl", "F/C=C\\Cl"), ("F[C@H](Cl)Br", "F[C@@H](Cl)Br")],
)
@pytest.mark.parametrize("changed_side", list(LogicalReactionParticipantSide))
def test_concrete_stereo_variant_rejects_ts_even_with_rebased_atom_maps(
    monkeypatch: pytest.MonkeyPatch,
    source_smiles: str,
    target_smiles: str,
    changed_side: LogicalReactionParticipantSide,
) -> None:
    source_molecule = Chem.MolFromSmiles(source_smiles)
    target_molecule = Chem.MolFromSmiles(target_smiles)
    assert source_molecule is not None and target_molecule is not None
    target_molecule = Chem.RenumberAtoms(target_molecule, [3, 2, 1, 0])
    source_topology_id, target_topology_id = uuid4(), uuid4()
    topologies = {
        source_topology_id: SimpleNamespace(atom_count=4, mol=source_molecule),
        target_topology_id: SimpleNamespace(atom_count=4, mol=target_molecule),
    }
    source_maps = [1, 2, 3, 4]
    translated_maps = [3, 1, 4, 2]

    def participant(
        side: LogicalReactionParticipantSide, topology_id: UUID, maps: list[int]
    ) -> SimpleNamespace:
        return SimpleNamespace(
            side=side,
            template_index=0,
            concrete_topology_id=topology_id,
            atom_map_numbers=maps,
            mapped_smiles=mapped_smiles_for_topology(topologies[topology_id], maps),
        )

    source_participants = [
        participant(side, source_topology_id, source_maps)
        for side in (
            LogicalReactionParticipantSide.REACTANT,
            LogicalReactionParticipantSide.PRODUCT,
        )
    ]
    target_participants = [
        participant(side, target_topology_id, translated_maps[::-1])
        if side is changed_side
        else participant(side, source_topology_id, translated_maps)
        for side in LogicalReactionParticipantSide
    ]
    source_reaction = ">>".join(participant.mapped_smiles for participant in source_participants)
    target_reaction = ">>".join(participant.mapped_smiles for participant in target_participants)
    session = Session()
    monkeypatch.setattr(session, "get", lambda _model, topology_id: topologies[topology_id])
    geometry_maps = [4, 2, 1, 3]
    geometry = SimpleNamespace(id=uuid4(), mol=Chem.RenumberAtoms(source_molecule, [3, 1, 0, 2]))
    inherited_maps = _validated_target_ts_geometry_atom_maps(
        session,
        source_mapped_reaction=SimpleNamespace(id=uuid4(), mapped_reaction_smiles=source_reaction),
        target_mapped_reaction=SimpleNamespace(id=uuid4(), mapped_reaction_smiles=target_reaction),
        source_participants=source_participants,
        target_participants=target_participants,
        source_mapping=SimpleNamespace(
            verified=True,
            mapping_method=REACTION_TS_GEOMETRY_LINK_METHOD,
            mapping_version=REACTION_TS_GEOMETRY_LINK_POLICY_VERSION,
            geometry_atom_map_numbers=geometry_maps,
        ),
        geometry=geometry,
    )
    assert inherited_maps is None


@pytest.mark.parametrize("cross_project", [False, True])
def test_ts_inheritance_rejects_other_logical_reactions_or_projects(cross_project: bool) -> None:
    source_project_id, source_logical_id = uuid4(), uuid4()
    source = SimpleNamespace(
        id=uuid4(), project_id=source_project_id, logical_reaction_id=source_logical_id
    )
    target = SimpleNamespace(
        id=uuid4(),
        project_id=uuid4() if cross_project else source_project_id,
        logical_reaction_id=source_logical_id if cross_project else uuid4(),
    )
    with pytest.raises(ValueError, match="project boundaries|same logical reaction"):
        share_mapped_reaction_evidence(
            Session(), source_mapped_reaction=source, target_mapped_reaction=target
        )


def test_mapped_reaction_projection_rejects_same_element_map_link_mismatch() -> None:
    participants = [
        SimpleNamespace(
            side=LogicalReactionParticipantSide.REACTANT,
            mapped_smiles="[CH3:1][CH2:2][CH3:3]",
        ),
        SimpleNamespace(
            side=LogicalReactionParticipantSide.PRODUCT,
            mapped_smiles="[CH3:1][CH2:2][CH3:3]",
        ),
    ]

    assert _mapped_reaction_matches_participant_projection(
        "[CH3:1][CH2:2][CH3:3]>>[CH3:1][CH2:2][CH3:3]",
        participants,
    )
    assert not _mapped_reaction_matches_participant_projection(
        "[CH3:1][CH2:2][CH3:3]>>[CH3:2][CH2:1][CH3:3]",
        participants,
    )


def test_shared_ts_geometry_is_not_rebased_when_reaction_sides_disagree(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    topology_id = UUID("00000000-0000-7000-8000-000000000098")
    logical_participant_id = UUID("00000000-0000-7000-8000-000000000099")
    source_participants = [
        SimpleNamespace(
            side=side,
            template_index=0,
            logical_reaction_participant_id=logical_participant_id,
            concrete_topology_id=topology_id,
            atom_map_numbers=[1, 2],
        )
        for side in (
            LogicalReactionParticipantSide.REACTANT,
            LogicalReactionParticipantSide.PRODUCT,
        )
    ]
    target_participants = [
        SimpleNamespace(
            side=LogicalReactionParticipantSide.REACTANT,
            template_index=0,
            logical_reaction_participant_id=logical_participant_id,
            concrete_topology_id=topology_id,
            atom_map_numbers=[2, 1],
        ),
        SimpleNamespace(
            side=LogicalReactionParticipantSide.PRODUCT,
            template_index=0,
            logical_reaction_participant_id=logical_participant_id,
            concrete_topology_id=topology_id,
            atom_map_numbers=[1, 2],
        ),
    ]
    session = Session()
    monkeypatch.setattr(
        session,
        "get",
        lambda _model, _topology_id: SimpleNamespace(
            atom_count=2,
            mol=Chem.MolFromSmiles("CO"),
        ),
    )

    assert (
        _target_ts_geometry_atom_maps(
            session,
            source_participants=source_participants,
            target_participants=target_participants,
            source_geometry_atom_maps=[1, 2],
        )
        is None
    )


def test_shared_ts_geometry_skips_element_incompatible_sibling_mapping(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reactant_topology_id = UUID("00000000-0000-7000-8000-00000000009a")
    product_topology_id = UUID("00000000-0000-7000-8000-00000000009f")
    logical_participant_id = UUID("00000000-0000-7000-8000-00000000009b")
    source_participants = [
        SimpleNamespace(
            side=LogicalReactionParticipantSide.REACTANT,
            template_index=0,
            logical_reaction_participant_id=logical_participant_id,
            concrete_topology_id=reactant_topology_id,
            atom_map_numbers=[1, 2],
        ),
        SimpleNamespace(
            side=LogicalReactionParticipantSide.PRODUCT,
            template_index=0,
            logical_reaction_participant_id=logical_participant_id,
            concrete_topology_id=product_topology_id,
            atom_map_numbers=[1, 2],
        ),
    ]
    target_participants = [
        SimpleNamespace(
            side=LogicalReactionParticipantSide.REACTANT,
            template_index=0,
            logical_reaction_participant_id=logical_participant_id,
            concrete_topology_id=reactant_topology_id,
            atom_map_numbers=[2, 1],
        ),
        SimpleNamespace(
            side=LogicalReactionParticipantSide.PRODUCT,
            template_index=0,
            logical_reaction_participant_id=logical_participant_id,
            concrete_topology_id=product_topology_id,
            atom_map_numbers=[2, 1],
        ),
    ]
    session = Session()
    monkeypatch.setattr(
        session,
        "get",
        lambda _model, topology_id: SimpleNamespace(
            atom_count=2,
            mol=Chem.MolFromSmiles("CO" if topology_id == reactant_topology_id else "C=O"),
        ),
    )
    molecule = Chem.MolFromSmiles("CO")
    assert molecule is not None
    geometry = SimpleNamespace(id=UUID("00000000-0000-7000-8000-00000000009c"), mol=molecule)
    reaction = "[CH3:1][OH:2]>>[CH2:1]=[O:2]"
    source_mapping = SimpleNamespace(
        geometry_atom_map_numbers=[1, 2],
        mapping_method=REACTION_TS_GEOMETRY_LINK_METHOD,
        mapping_version=REACTION_TS_GEOMETRY_LINK_POLICY_VERSION,
        verified=True,
    )

    assert (
        _validated_target_ts_geometry_atom_maps(
            session,
            source_mapped_reaction=SimpleNamespace(
                id=UUID("00000000-0000-7000-8000-00000000009d"),
                mapped_reaction_smiles=reaction,
            ),
            target_mapped_reaction=SimpleNamespace(
                id=UUID("00000000-0000-7000-8000-00000000009e"),
                mapped_reaction_smiles=reaction,
            ),
            source_participants=source_participants,
            target_participants=target_participants,
            source_mapping=source_mapping,
            geometry=geometry,
        )
        is None
    )


def test_mapped_reaction_uses_rdkit_reaction_parser_with_agents() -> None:
    reaction = _mapped_reaction_from_smiles(
        "[CH3:1][OH:2]>O>[CH2:1]=[O:2]",
    )

    assert reaction.GetNumReactantTemplates() == 1
    assert reaction.GetNumAgentTemplates() == 1
    assert reaction.GetNumProductTemplates() == 1

    with pytest.raises(ValueError, match="RDKit could not parse"):
        _mapped_reaction_from_smiles("not-a-reaction")


def test_mapped_reaction_canonicalization_is_stable_for_metal_stereo() -> None:
    reaction = (
        "[Cl-:1]->[Ru@OH17+2]([Cl-:2])"
        "([P:3]([H:4])([H:5])[H:6])=[C:7]([H:8])[H:9]"
        ">>"
        "[Cl-:1]->[Ru@OH17+2]([Cl-:2])"
        "([P:3]([H:4])([H:5])[H:6])=[C:7]([H:8])[H:9]"
    )

    canonical = _canonical_mapped_reaction_smiles(_mapped_reaction_from_smiles(reaction))
    reparsed = _canonical_mapped_reaction_smiles(_mapped_reaction_from_smiles(canonical))

    assert canonical == reparsed
    assert "[Ru@" not in canonical


def test_mapping_assignment_uses_source_order_without_topology_normalization() -> None:
    """Mapped endpoint atom positions stay in their calculation-frame order."""

    benzene = Chem.AddHs(Chem.MolFromSmiles("c1ccccc1"))
    template = Chem.RenumberAtoms(benzene, [7, 4, 10, 1, 8, 2, 11, 0, 9, 3, 6, 5])
    for atom_index, atom in enumerate(template.GetAtoms(), start=1):
        atom.SetAtomMapNum(atom_index)
    normalized, _ = normalize_topology_with_mapping(
        template,
        add_hydrogens=False,
        reconstruction_method="molgr/test",
        reconstruction_version="test",
        reconstruction_metadata={"topology_source_trusted": True},
    )
    topology = SimpleNamespace(
        atom_count=normalized.topology.atom_count,
        identity_schema_version=normalized.topology.identity_schema_version,
        graph_hash=normalized.topology.graph_hash,
        mol=normalized.topology.mol,
    )

    atom_maps, mapped_smiles = _mapping_assignment_for_topology(
        template,
        topology,
        source_atom_map_numbers=list(range(1, topology.atom_count + 1)),
    )

    assert atom_maps == list(range(1, topology.atom_count + 1))
    expected = Chem.Mol(topology.mol)
    for atom_index, atom in enumerate(expected.GetAtoms(), start=1):
        atom.SetAtomMapNum(atom_index)
    assert mapped_smiles == Chem.MolToSmiles(
        expected,
        canonical=True,
        isomericSmiles=True,
        allHsExplicit=True,
    )


def test_mapping_assignment_allows_endpoint_graph_change() -> None:
    """Template and persisted endpoint need not have the same bond topology."""

    template = Chem.MolFromSmiles("[CH3:1][CH3:2]")
    endpoint = Chem.MolFromSmiles("[CH2:1]=[CH2:2]")
    topology = SimpleNamespace(atom_count=2, mol=endpoint)

    atom_maps, mapped_smiles = _mapping_assignment_for_topology(template, topology)

    assert atom_maps == [1, 2]
    assert mapped_smiles == "[CH2:1]=[CH2:2]"


def test_mapping_assignment_preserves_global_maps_for_endpoint_fragments() -> None:
    """A fragment keeps the calculation frame's global atom-map numbers."""

    template = Chem.MolFromSmiles("[CH3:7][CH3:8]")
    endpoint = Chem.MolFromSmiles("[CH2]=[CH2]")
    topology = SimpleNamespace(atom_count=2, mol=endpoint)

    atom_maps, mapped_smiles = _mapping_assignment_for_topology(
        template,
        topology,
        source_atom_map_numbers=[7, 8],
    )

    assert atom_maps == [7, 8]
    assert mapped_smiles == "[CH2:7]=[CH2:8]"


def test_concrete_mapping_identity_collapses_symmetric_atom_assignments() -> None:
    """Equivalent source automorphisms do not create a second mapping row."""

    molecule = Chem.MolFromSmiles("C1CC1")
    assert molecule is not None
    topology_id = UUID("00000000-0000-0000-0000-000000000001")
    topology = SimpleNamespace(id=topology_id, atom_count=3, mol=molecule)

    class _Session:
        info: dict[str, object] = {}
        new: tuple[object, ...] = ()

        def get(self, _model: object, value: object) -> object | None:
            return topology if value == topology_id else None

    logical_participant = SimpleNamespace(topology_id=topology_id, topology=topology)

    def participant(atom_maps: tuple[int, ...]) -> MappedReactionParticipant:
        return cast(
            MappedReactionParticipant,
            SimpleNamespace(
                side=LogicalReactionParticipantSide.REACTANT,
                template_index=0,
                concrete_topology_id=topology_id,
                logical_reaction_participant=logical_participant,
                logical_reaction_participant_id=UUID("00000000-0000-0000-0000-000000000002"),
                atom_map_numbers=list(atom_maps),
            ),
        )

    first = cast(
        MappedReaction,
        SimpleNamespace(id=UUID("00000000-0000-0000-0000-000000000003")),
    )
    second = cast(
        MappedReaction,
        SimpleNamespace(id=UUID("00000000-0000-0000-0000-000000000004")),
    )
    session = _Session()

    first_identity = mapped_reaction_concrete_identity(
        cast(Session, session),
        first,
        participants=(participant((1, 2, 3)),),
    )
    second_identity = mapped_reaction_concrete_identity(
        cast(Session, session),
        second,
        participants=(participant((2, 3, 1)),),
    )
    assert first_identity == second_identity


def test_concrete_identity_lookup_does_not_reuse_invalid_persisted_mapping(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    logical_reaction_id = UUID("00000000-0000-0000-0000-000000000011")
    project_id = UUID("00000000-0000-0000-0000-000000000012")
    candidate = cast(
        MappedReaction,
        SimpleNamespace(
            id=UUID("00000000-0000-0000-0000-000000000013"),
            logical_reaction_id=logical_reaction_id,
            project_id=project_id,
            mapping_hash="invalid-mapping",
            mapped_reaction_smiles="[CH3:1]>>[OH:1]",
        ),
    )

    class _Result:
        def first(self) -> object:
            return project_id

        def all(self) -> tuple[MappedReaction, ...]:
            return (candidate,)

    class _Session:
        info: dict[str, object] = {}
        new: tuple[object, ...] = ()

        def exec(self, _statement: object) -> _Result:
            return _Result()

    identity = (("reactant", 0, UUID("00000000-0000-0000-0000-000000000014"), "{}"),)
    session = _Session()
    monkeypatch.setattr(
        reaction_persistence,
        "mapped_reaction_concrete_identity",
        lambda *_args, **_kwargs: identity,
    )
    found = reaction_persistence.find_mapped_reaction_by_concrete_identity(
        cast(Session, session),
        logical_reaction_id,
        identity,
        project_id=project_id,
    )

    assert found is None


def test_invalid_mapping_is_not_used_as_a_concrete_topology_transfer_seed() -> None:
    mapped_reaction = cast(
        MappedReaction,
        SimpleNamespace(
            project_id=UUID("00000000-0000-0000-0000-000000000015"),
            logical_reaction_id=UUID("00000000-0000-0000-0000-000000000016"),
            mapped_reaction_smiles="[CH3:1]>>[OH:1]",
        ),
    )

    assert not mapping_resolution._complete_mapped_reaction(
        cast(Session, SimpleNamespace()),
        mapped_reaction,
        (),
    )


def test_canonical_mapped_topology_handles_highly_symmetric_topology() -> None:
    """Canonicalization must not enumerate every self-graph automorphism."""

    molecule = Chem.MolFromSmiles(".".join(["C"] * 12))
    assert molecule is not None
    topology = SimpleNamespace(
        id=UUID("00000000-0000-0000-0000-000000000005"),
        atom_count=12,
        mol=molecule,
    )

    class _Session:
        info: dict[str, object] = {}

    session = _Session()
    canonical = _canonical_mapped_topology_identity(
        cast(Session, session),
        topology,
        tuple(range(12, 0, -1)),
    )

    assert '"schema_version":"mapped-topology-symmetry-v1"' in canonical
    assert all(str(map_number) in canonical for map_number in range(1, 13))


def test_canonical_mapped_topology_collapses_meso_symmetric_centers() -> None:
    """Equivalent meso centers must not create a second mapping identity."""

    molecule = Chem.MolFromSmiles("C[C@H](Br)[C@@H](C)Br")
    assert molecule is not None
    topology = SimpleNamespace(
        id=UUID("00000000-0000-0000-0000-000000000007"),
        atom_count=molecule.GetNumAtoms(),
        mol=molecule,
    )

    class _Session:
        info: dict[str, object] = {}

    session = _Session()
    first = _canonical_mapped_topology_identity(
        cast(Session, session),
        topology,
        (1, 2, 3, 4, 5, 6),
    )
    second = _canonical_mapped_topology_identity(
        cast(Session, session),
        topology,
        (1, 4, 6, 2, 5, 3),
    )

    assert first == second


def test_canonical_mapped_topology_keeps_distinct_assignments_distinct() -> None:
    """Canonicalization must only collapse assignments related by an automorphism."""

    molecule = Chem.MolFromSmiles("CCC")
    assert molecule is not None
    topology = SimpleNamespace(
        id=UUID("00000000-0000-0000-0000-000000000006"),
        atom_count=3,
        mol=molecule,
    )

    class _Session:
        info: dict[str, object] = {}

    session = _Session()
    first = _canonical_mapped_topology_identity(
        cast(Session, session),
        topology,
        (1, 2, 3),
    )
    second = _canonical_mapped_topology_identity(
        cast(Session, session),
        topology,
        (1, 3, 2),
    )

    assert first != second


@pytest.mark.parametrize(
    ("source_smiles", "expected_stereo"),
    [
        ("C/C=C/C", Chem.BondStereo.STEREOE),
        ("C/C=C\\C", Chem.BondStereo.STEREOZ),
    ],
)
def test_mapped_smiles_restores_ez_after_database_round_trip(
    source_smiles: str,
    expected_stereo: Chem.BondStereo,
) -> None:
    """Mapped SMILES retain assigned E/Z when RDKit dropped BondDir flags."""

    molecule = Chem.AddHs(Chem.MolFromSmiles(source_smiles))
    for bond in molecule.GetBonds():
        bond.SetBondDir(Chem.BondDir.NONE)
    topology = SimpleNamespace(atom_count=molecule.GetNumAtoms(), mol=molecule)

    mapped_smiles = mapped_smiles_for_topology(
        topology,
        list(range(1, molecule.GetNumAtoms() + 1)),
    )
    reparsed = Chem.MolFromSmiles(mapped_smiles)
    assert reparsed is not None
    double_bond = next(
        bond for bond in reparsed.GetBonds() if bond.GetBondType() == Chem.BondType.DOUBLE
    )
    assert double_bond.GetStereo() == expected_stereo
    assert "/" in mapped_smiles or "\\" in mapped_smiles


def test_transition_state_mapping_smiles_can_omit_unrepresentable_metal_ez() -> None:
    """TS map identity remains serializable when E/Z uses a dative metal bond."""

    molecule = Chem.RWMol()
    for atomic_number, formal_charge in ((7, 0), (6, 0), (45, 3), (8, -1), (6, 0)):
        atom = Chem.Atom(atomic_number)
        atom.SetFormalCharge(formal_charge)
        molecule.AddAtom(atom)
    molecule.AddBond(0, 1, Chem.BondType.DOUBLE)
    molecule.AddBond(0, 2, Chem.BondType.DATIVE)
    molecule.AddBond(1, 3, Chem.BondType.SINGLE)
    molecule.AddBond(1, 4, Chem.BondType.SINGLE)
    topology_mol = molecule.GetMol()
    double_bond = topology_mol.GetBondBetweenAtoms(0, 1)
    assert double_bond is not None
    double_bond.SetStereoAtoms(2, 3)
    double_bond.SetStereo(Chem.BondStereo.STEREOE)
    topology = SimpleNamespace(atom_count=topology_mol.GetNumAtoms(), mol=topology_mol)

    with pytest.raises(ValueError, match="no SMILES traversal preserves"):
        mapped_smiles_for_topology(topology, range(1, topology.atom_count + 1))

    mapped_smiles = mapped_smiles_for_topology(
        topology,
        range(1, topology.atom_count + 1),
        include_stereochemistry=False,
    )
    parser = Chem.SmilesParserParams()
    parser.removeHs = False
    parsed = Chem.MolFromSmiles(mapped_smiles, parser)
    assert parsed is not None
    assert {atom.GetAtomMapNum() for atom in parsed.GetAtoms()} == {1, 2, 3, 4, 5}
    assert not any(
        bond.GetStereo() in {Chem.BondStereo.STEREOE, Chem.BondStereo.STEREOZ}
        for bond in parsed.GetBonds()
    )
    assert "/" not in mapped_smiles and "\\" not in mapped_smiles


def test_mapped_smiles_keeps_distinct_symmetric_diene_configurations() -> None:
    """Adding reaction maps must not collapse strict E/Z topologies."""

    parser = Chem.SmilesParserParams()
    parser.removeHs = False
    configurations = (
        "[H][N]([H])/[N]=[C]([C](=[N]\\[N]([H])[H])\\[C]([H])([H])[H])/[C]([H])([H])[H]",
        "[H][N]([H])/[N]=[C]([C](=[N]/[N]([H])[H])/[C]([H])([H])[H])\\[C]([H])([H])[H]",
        "[H][N]([H])/[N]=[C]([C](=[N]/[N]([H])[H])\\[C]([H])([H])[H])/[C]([H])([H])[H]",
    )
    mapped = []
    for smiles in configurations:
        molecule = Chem.MolFromSmiles(smiles, parser)
        assert molecule is not None
        topology = SimpleNamespace(
            atom_count=molecule.GetNumAtoms(),
            mol=molecule,
            canonical_isomeric_smiles=smiles,
        )
        mapped_smiles = mapped_smiles_for_topology(
            topology,
            list(range(1, molecule.GetNumAtoms() + 1)),
        )
        reparsed = Chem.MolFromSmiles(mapped_smiles, parser)
        assert reparsed is not None
        mapped.append(mapped_smiles)
        assert (
            sum(
                bond.GetStereo() in {Chem.BondStereo.STEREOE, Chem.BondStereo.STEREOZ}
                for bond in reparsed.GetBonds()
                if bond.GetBondType() == Chem.BondType.DOUBLE
            )
            == 2
        )

    assert len(set(mapped)) == 3


def test_mapped_smiles_uses_persisted_projection_for_complex_ez_after_round_trip() -> None:
    source = Chem.AddHs(Chem.MolFromSmiles("F/C=C(/[C@H](Cl)Br)I"))
    canonical_projection = Chem.MolToSmiles(
        source,
        canonical=True,
        isomericSmiles=True,
        allHsExplicit=True,
    )
    stored = Chem.Mol(source.ToBinary())
    for bond in stored.GetBonds():
        bond.SetBondDir(Chem.BondDir.NONE)
    topology = SimpleNamespace(
        atom_count=stored.GetNumAtoms(),
        mol=stored,
        canonical_isomeric_smiles=canonical_projection,
    )

    mapped_smiles = mapped_smiles_for_topology(
        topology,
        list(range(1, stored.GetNumAtoms() + 1)),
    )
    reparsed = Chem.MolFromSmiles(mapped_smiles)
    assert reparsed is not None
    double_bond = next(
        bond for bond in reparsed.GetBonds() if bond.GetBondType() == Chem.BondType.DOUBLE
    )

    assert double_bond.GetStereo() == Chem.BondStereo.STEREOZ
    assert "/" in mapped_smiles or "\\" in mapped_smiles


@pytest.mark.parametrize(
    ("source_smiles", "expected_chiral_tag"),
    [
        ("C[C@H](F)Cl", Chem.ChiralType.CHI_TETRAHEDRAL_CCW),
        ("C[C@@H](F)Cl", Chem.ChiralType.CHI_TETRAHEDRAL_CW),
        ("Cl[Pt@SP1](Cl)([NH3])[NH3]", Chem.ChiralType.CHI_SQUAREPLANAR),
        ("F[P@TB1](Cl)(Br)(I)N", Chem.ChiralType.CHI_TRIGONALBIPYRAMIDAL),
        ("N[Co@OH1](N)(N)(N)(N)N", Chem.ChiralType.CHI_OCTAHEDRAL),
    ],
)
def test_mapped_smiles_preserves_atom_stereo_after_database_round_trip(
    source_smiles: str,
    expected_chiral_tag: Chem.ChiralType,
) -> None:
    """Mapped SMILES retain tetrahedral and supported non-tetrahedral tags."""

    molecule = Chem.MolFromSmiles(source_smiles)
    assert molecule is not None
    # Simulate the PostgreSQL RDKit object boundary.  The test deliberately
    # does not call AssignStereochemistry after loading the molecule.
    molecule = Chem.Mol(molecule.ToBinary())
    topology = SimpleNamespace(atom_count=molecule.GetNumAtoms(), mol=molecule)

    mapped_smiles = mapped_smiles_for_topology(
        topology,
        list(range(1, molecule.GetNumAtoms() + 1)),
    )
    reparsed = Chem.MolFromSmiles(mapped_smiles)
    assert reparsed is not None
    chiral_tags = [
        atom.GetChiralTag()
        for atom in reparsed.GetAtoms()
        if atom.GetChiralTag() != Chem.ChiralType.CHI_UNSPECIFIED
    ]

    assert chiral_tags == [expected_chiral_tag]
    assert "@" in mapped_smiles


def test_mapping_assignment_preserves_molop_source_atom_order() -> None:
    """TS endpoint maps remain tied to the calculation-frame atom sequence."""

    source = Chem.RenumberAtoms(
        Chem.AddHs(Chem.MolFromSmiles("c1ccccc1")),
        [7, 4, 10, 1, 8, 2, 11, 0, 9, 3, 6, 5],
    )
    mapped_source = Chem.Mol(source)
    for atom_index, atom in enumerate(mapped_source.GetAtoms(), start=1):
        atom.SetAtomMapNum(atom_index)
    source_smiles = Chem.MolToSmiles(
        mapped_source,
        canonical=True,
        isomericSmiles=True,
        allHsExplicit=True,
    )
    reaction_smiles = _canonical_mapped_reaction_smiles(
        _mapped_reaction_from_smiles(f"{source_smiles}>>{source_smiles}")
    )
    template = _mapped_reaction_from_smiles(reaction_smiles).GetReactants()[0]
    normalized, _ = normalize_topology_with_mapping(
        source,
        add_hydrogens=False,
        reconstruction_method="molgr/test",
        reconstruction_version="test",
        reconstruction_metadata={"topology_source_trusted": True},
    )
    topology = SimpleNamespace(
        atom_count=normalized.topology.atom_count,
        identity_schema_version=normalized.topology.identity_schema_version,
        graph_hash=normalized.topology.graph_hash,
        mol=normalized.topology.mol,
    )

    atom_maps, mapped_smiles = _mapping_assignment_for_topology(
        template,
        topology,
        source_atom_map_numbers=list(range(1, topology.atom_count + 1)),
    )

    assert atom_maps == list(range(1, topology.atom_count + 1))
    expected = Chem.Mol(topology.mol)
    for atom_index, atom in enumerate(expected.GetAtoms(), start=1):
        atom.SetAtomMapNum(atom_index)
    assert mapped_smiles == Chem.MolToSmiles(
        expected,
        canonical=True,
        isomericSmiles=True,
        allHsExplicit=True,
    )


def test_mapped_participant_reuses_existing_concrete_topology_projection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_id = UUID("00000000-0000-0000-0000-000000000021")
    reaction_id = UUID("00000000-0000-0000-0000-000000000022")
    mapped_reaction = SimpleNamespace(
        id=UUID("00000000-0000-0000-0000-000000000023"),
        logical_reaction_id=reaction_id,
        project_id=project_id,
    )
    logical_reaction = SimpleNamespace(id=reaction_id, project_id=project_id)
    logical_participant = SimpleNamespace(
        id=UUID("00000000-0000-0000-0000-000000000024"),
        logical_reaction_id=reaction_id,
        logical_reaction=logical_reaction,
        side=LogicalReactionParticipantSide.REACTANT,
        topology=SimpleNamespace(project_id=project_id),
    )
    original_mol = Chem.MolFromSmiles("CO")
    assert original_mol is not None
    reordered_mol = Chem.RenumberAtoms(original_mol, [1, 0])
    original_topology = SimpleNamespace(
        id=UUID("00000000-0000-0000-0000-000000000025"),
        project_id=project_id,
        mol=original_mol,
        atom_count=original_mol.GetNumAtoms(),
        stereo_status=None,
    )
    reordered_topology = SimpleNamespace(
        id=UUID("00000000-0000-0000-0000-000000000026"),
        project_id=project_id,
        mol=reordered_mol,
        atom_count=reordered_mol.GetNumAtoms(),
        stereo_status=None,
    )
    original_maps = [1, 2]
    reordered_maps = [2, 1]
    mapped_smiles = mapped_smiles_for_topology(original_topology, original_maps)
    assert mapped_smiles_for_topology(reordered_topology, reordered_maps) == mapped_smiles
    existing_assignment = SimpleNamespace(
        side=LogicalReactionParticipantSide.REACTANT,
        template_index=0,
        concrete_topology=original_topology,
        concrete_topology_id=original_topology.id,
        atom_map_numbers=original_maps,
        mapped_smiles=mapped_smiles,
    )
    session = Session()
    added: list[object] = []
    monkeypatch.setattr(
        topology_membership,
        "persist_logical_participant_concrete_topology",
        lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(reaction_persistence, "_acquire_identity_locks", lambda *_args: None)
    monkeypatch.setattr(
        session,
        "exec",
        lambda _statement: SimpleNamespace(first=lambda: existing_assignment),
    )
    monkeypatch.setattr(session, "add", added.append)
    monkeypatch.setattr(session, "flush", lambda: None)

    reused = persist_mapped_reaction_participant(
        cast(Session, session),
        cast(MappedReaction, mapped_reaction),
        cast(LogicalReactionParticipant, logical_participant),
        template_index=0,
        atom_map_numbers=reordered_maps,
        mapped_smiles=mapped_smiles,
        concrete_topology=cast(MolecularTopology, reordered_topology),
    )

    assert reused is existing_assignment
    assert existing_assignment.concrete_topology_id == original_topology.id
    assert existing_assignment.atom_map_numbers == original_maps
    assert existing_assignment.mapped_smiles == mapped_smiles
    assert added == []


@pytest.mark.parametrize("element", ["As", "Se", "Te"])
def test_mapped_reaction_preserves_nonmetal_heavy_atom_stereo(element: str) -> None:
    at = f"[C:1][{element}@:2]([C:3])([C:4])[C:5]>>[C:1][{element}@:2]([C:3])([C:4])[C:5]"
    aat = at.replace(f"[{element}@:2]", f"[{element}@@:2]")

    canonical_at = _canonical_mapped_reaction_smiles(_mapped_reaction_from_smiles(at))
    canonical_aat = _canonical_mapped_reaction_smiles(_mapped_reaction_from_smiles(aat))

    assert canonical_at != canonical_aat
