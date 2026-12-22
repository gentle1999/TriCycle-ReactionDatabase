from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID

import numpy as np
import pytest
from rdkit import Chem
from rdkit.Geometry import Point3D

from tests.config_helpers import copied_application_settings
from tricycle_reaction_db.application.services import units_ts_dataset_export as units_export
from tricycle_reaction_db.application.services.mapped_geometry_atom_order import (
    mapped_reaction_atom_elements,
    mapped_reaction_atom_signatures,
    molecule_in_atom_map_order,
    validate_geometry_atom_map_elements,
)
from tricycle_reaction_db.application.services.mapped_reaction_geometry_export import (
    _jsonl_record,
)
from tricycle_reaction_db.application.services.units_ts_dataset_export import (
    _make_multidatasetv2_raw_record,
    make_units_ts_sample,
    reaction_center_atom_maps,
)
from tricycle_reaction_db.core.config import get_settings

GEOMETRY_ID = UUID("00000000-0000-7000-8000-000000000101")
BINDING_ID = UUID("00000000-0000-7000-8000-000000000102")
REACTION_ID = UUID("00000000-0000-7000-8000-000000000103")


def _geometry() -> SimpleNamespace:
    molecule = Chem.MolFromSmiles("CO")
    assert molecule is not None
    conformer = Chem.Conformer(molecule.GetNumAtoms())
    conformer.Set3D(True)
    conformer.SetAtomPosition(0, Point3D(10.0, 1.0, 2.0))
    conformer.SetAtomPosition(1, Point3D(20.0, 3.0, 4.0))
    molecule.AddConformer(conformer, assignId=True)
    return SimpleNamespace(
        id=GEOMETRY_ID,
        geometry_hash="a" * 64,
        mol=molecule,
        charge=0,
        multiplicity=1,
    )


def _mapped_reaction() -> SimpleNamespace:
    return SimpleNamespace(
        id=REACTION_ID,
        mapped_reaction_smiles="[CH3:2][OH:1]>>[CH2:2]=[O:1]",
    )


@pytest.mark.asyncio
async def test_units_npy_streams_pages_and_preserves_the_six_field_contract(monkeypatch, tmp_path):
    mapping = SimpleNamespace(verified=True, geometry_atom_map_numbers=[2, 1])
    pages = [
        [(SimpleNamespace(id=BINDING_ID), _mapped_reaction(), _geometry(), None)],
        [
            (SimpleNamespace(id=UUID(int=i)), _mapped_reaction(), _geometry(), mapping)
            for i in range(1, 12)
        ],
        [(SimpleNamespace(id=UUID(int=12)), _mapped_reaction(), _geometry(), mapping)],
        [],
    ]
    read_page = AsyncMock(side_effect=pages)
    save = AsyncMock()
    monkeypatch.setattr(units_export, "_read_units_page", read_page)
    monkeypatch.setattr(units_export, "_save_job_progress", save)
    claimed = units_export.ClaimedUnitsDatasetExportJob(BINDING_ID, GEOMETRY_ID, REACTION_ID)
    destination = tmp_path / "units.npy"
    result = await units_export.build_units_ts_dataset_file(claimed, destination)
    assert result == (12, 1, {"missing_atom_mapping": 1})
    assert [c.args[1] for c in save.await_args_list] == [0, 11, 12]
    assert [c.args[1] for c in read_page.await_args_list] == [
        None,
        BINDING_ID,
        UUID(int=11),
        UUID(int=12),
    ]
    assert b"tricycle_reaction_db" not in destination.read_bytes()
    with destination.open("rb") as stream:
        assert np.lib.format.read_magic(stream) == (1, 0)
        assert np.lib.format.read_array_header_1_0(stream) == ((12,), False, np.dtype(object))
    dataset = np.load(destination, allow_pickle=True)
    assert dataset.shape == (12,) and dataset.dtype == object
    for record in dataset:
        assert type(record) is tuple and len(record) == 6
        atoms, coordinates, features, molecule, fragments, reactive = record
        np.testing.assert_array_equal(atoms, [8, 6])
        np.testing.assert_array_equal(coordinates, [[20, 3, 4], [10, 1, 2]])
        assert coordinates.dtype == np.float32
        assert len(features) == 6 and features[0].shape == (2, 10)
        assert [atom.GetAtomMapNum() for atom in molecule.GetAtoms()] == [1, 2]
        assert fragments == ((0, 1),)
        np.testing.assert_array_equal(reactive, [0, 1])


@pytest.mark.asyncio
async def test_geometry_only_export_does_not_load_scientific_arrays(monkeypatch) -> None:
    from tricycle_reaction_db.application.services import mapped_reaction_geometry_export as module

    binding = SimpleNamespace(id=BINDING_ID)
    mapping = SimpleNamespace(geometry_atom_map_numbers=[2, 1])
    rows = [(binding, _mapped_reaction(), _geometry(), mapping)]

    class Session:
        calls = 0

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def exec(self, statement):
            self.calls += 1
            assert self.calls == 1, "Geometry-only export must not query frames or arrays"
            return SimpleNamespace(all=lambda: rows)

    session = Session()
    monkeypatch.setattr(module, "session_factory", lambda: session)
    records = [
        json.loads(line)
        async for line in module.iter_mapped_reaction_geometry_export(
            REACTION_ID, max_records=1, include_calculations=False
        )
    ]
    assert len(records) == 1
    assert records[0]["value"]["calculations"] == []
    assert [atom["atom_map_number"] for atom in records[0]["value"]["geometry"]["atoms"]] == [1, 2]
    assert records[0]["value"]["geometry"]["geometry_binding_id"] == str(BINDING_ID)


def _atom_map_elements(smiles: str) -> dict[int, int]:
    molecule = Chem.MolFromSmiles(smiles)
    assert molecule is not None
    return {
        atom.GetAtomMapNum(): atom.GetAtomicNum()
        for atom in molecule.GetAtoms()
        if atom.GetAtomMapNum() > 0
    }


def test_mapped_reaction_parser_supports_dative_bonds_and_mapped_hydrogen() -> None:
    mapped_reaction = "[n:1]->[Pd+2:2]>>[n:1]->[Pd+2:2]"

    assert mapped_reaction_atom_elements(mapped_reaction) == {1: 7, 2: 46}
    assert mapped_reaction_atom_elements("[C:1][H:2]>>[C:1][H:2]") == {1: 6, 2: 1}
    assert mapped_reaction_atom_elements("[n:1]->[Pd+2:2]>[O:3]>[n:1]->[Pd+2:2]") == {1: 7, 2: 46}

    dative_bond_change = "[n:1]->[Pd+2:2]>>[n:1].[Pd+2:2]"
    assert reaction_center_atom_maps(dative_bond_change) == frozenset({1, 2})
    reversed_dative_direction = "[n:1]->[Pd+2:2]>>[n:1]<-[Pd+2:2]"
    assert reaction_center_atom_maps(reversed_dative_direction) == frozenset({1, 2})
    same_dative_direction = "[n:1]->[Pd+2:2]>>[Pd+2:2]<-[n:1]"
    assert reaction_center_atom_maps(same_dative_direction) == frozenset()
    dative_bond_change_with_quadruple = "[C:1]$[C:2].[n:3]->[Pd+2:4]>>[C:1]$[C:2].[n:3].[Pd+2:4]"
    assert reaction_center_atom_maps(dative_bond_change_with_quadruple) == frozenset({3, 4})


def test_mapped_reaction_conservation_rejects_element_and_isotope_changes() -> None:
    with pytest.raises(ValueError, match="change elements"):
        mapped_reaction_atom_signatures("[C:1][O:2]>>[O:1][C:2]")
    with pytest.raises(ValueError, match="change isotopes"):
        mapped_reaction_atom_signatures("[13C:1]>>[12C:1]")


def test_geometry_atom_validation_accepts_cached_reaction_elements() -> None:
    geometry = _geometry()
    reaction = _mapped_reaction()
    reaction_elements = mapped_reaction_atom_elements(reaction.mapped_reaction_smiles)

    validate_geometry_atom_map_elements(
        geometry.mol,
        [2, 1],
        reaction.mapped_reaction_smiles,
        reaction_elements=reaction_elements,
    )


def test_geometry_atom_validation_rejects_isotope_mismatch() -> None:
    geometry = _geometry()
    reaction = "[O:1][13C:2]>>[O:1][13C:2]"

    with pytest.raises(ValueError, match="isotope"):
        validate_geometry_atom_map_elements(
            geometry.mol,
            [2, 1],
            reaction,
        )


def test_units_ts_sample_and_raw_record_use_atom_map_order() -> None:
    geometry = _geometry()
    reaction = _mapped_reaction()
    geometry_maps = [2, 1]  # Geometry order is C(map 2), O(map 1).

    sample = make_units_ts_sample(
        geometry=geometry,  # type: ignore[arg-type]
        mapped_reaction=reaction,  # type: ignore[arg-type]
        geometry_atom_map_numbers=geometry_maps,
        binding_id=BINDING_ID,
    )

    assert sample["geometry_atom_map_numbers"].tolist() == [1, 2]
    assert sample["atom_symbols"] == ["O", "C"]
    assert sample["mol_atoms"].tolist() == [8, 6]
    reactants, products = reaction.mapped_reaction_smiles.split(">>")
    reaction_atom_elements = _atom_map_elements(reactants)
    assert reaction_atom_elements == _atom_map_elements(products) == {1: 8, 2: 6}
    assert (
        dict(
            zip(
                sample["geometry_atom_map_numbers"].tolist(),
                sample["mol_atoms"].tolist(),
                strict=True,
            )
        )
        == reaction_atom_elements
    )
    np.testing.assert_array_equal(
        sample["mol_coords"],
        np.asarray([[20.0, 3.0, 4.0], [10.0, 1.0, 2.0]], dtype=np.float32),
    )
    assert sample["reactive_atoms"].tolist() == [0, 1]
    assert set(zip(*sample["edge_index"].tolist(), strict=True)) == {
        (0, 1),
        (1, 0),
    }

    raw_record = _make_multidatasetv2_raw_record(
        sample,
        geometry=geometry,  # type: ignore[arg-type]
        mapped_reaction=reaction,  # type: ignore[arg-type]
        geometry_atom_map_numbers=geometry_maps,
        binding_id=BINDING_ID,
    )
    assert len(raw_record) == 6
    raw_molecule = raw_record[3]
    assert [atom.GetAtomMapNum() for atom in raw_molecule.GetAtoms()] == [1, 2]
    assert [atom.GetSymbol() for atom in raw_molecule.GetAtoms()] == ["O", "C"]
    assert {
        atom.GetAtomMapNum(): atom.GetAtomicNum() for atom in raw_molecule.GetAtoms()
    } == reaction_atom_elements
    np.testing.assert_array_equal(raw_record[1], sample["mol_coords"])
    assert raw_record[4] == ((0, 1),)

    # Export reordering never mutates the canonical database Geometry.
    assert [atom.GetSymbol() for atom in geometry.mol.GetAtoms()] == ["C", "O"]
    np.testing.assert_array_equal(
        geometry.mol.GetConformer().GetPositions(),
        np.asarray([[10.0, 1.0, 2.0], [20.0, 3.0, 4.0]]),
    )


def test_units_ts_configured_capacities_preserve_mapped_atom_indices(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = copied_application_settings(
        get_settings(),
        mcp_export={
            "units_ts_max_reactive_atoms": 4,
            "units_ts_max_rc_bonds": 3,
            "units_ts_max_rc_angles": 2,
        },
    )
    monkeypatch.setattr(units_export, "get_settings", lambda: settings)

    sample = make_units_ts_sample(
        geometry=_geometry(),  # type: ignore[arg-type]
        mapped_reaction=_mapped_reaction(),  # type: ignore[arg-type]
        geometry_atom_map_numbers=[2, 1],
        binding_id=BINDING_ID,
    )

    assert sample["geometry_atom_map_numbers"].tolist() == [1, 2]
    assert sample["reactive_atoms"].tolist() == [0, 1]
    assert sample["reactive_atoms_padded"].tolist() == [0, 1, -1, -1]
    assert sample["rc_bond_indices"].shape == (3, 2)
    assert sample["rc_bond_indices"][0].tolist() == [0, 1]
    assert sample["rc_angle_indices"].shape == (2, 3)


def test_mapped_geometry_jsonl_reorders_atoms_and_molblock() -> None:
    geometry = _geometry()
    record_bytes = _jsonl_record(
        binding=SimpleNamespace(id=BINDING_ID),  # type: ignore[arg-type]
        mapped_reaction=_mapped_reaction(),  # type: ignore[arg-type]
        geometry=geometry,  # type: ignore[arg-type]
        mapping=SimpleNamespace(geometry_atom_map_numbers=[2, 1]),  # type: ignore[arg-type]
    )
    assert record_bytes is not None
    record = json.loads(record_bytes)

    assert record["schema"] == "mapped-reaction-ts-geometry-v3"
    reaction_smiles = _mapped_reaction().mapped_reaction_smiles
    assert record["key"] == reaction_smiles
    reactants, products = reaction_smiles.split(">>")
    reaction_atom_elements = _atom_map_elements(reactants)
    assert reaction_atom_elements == _atom_map_elements(products) == {1: 8, 2: 6}
    atoms = record["value"]["geometry"]["atoms"]
    assert [atom["atom_map_number"] for atom in atoms] == [1, 2]
    assert [atom["element"] for atom in atoms] == ["O", "C"]
    assert {
        int(atom["atom_map_number"]): int(atom["atomic_number"]) for atom in atoms
    } == reaction_atom_elements
    assert [atom["coordinates_angstrom"] for atom in atoms] == [
        [20.0, 3.0, 4.0],
        [10.0, 1.0, 2.0],
    ]

    molblock = Chem.MolFromMolBlock(
        record["value"]["rdkit_mol"]["value"],
        removeHs=False,
        sanitize=False,
    )
    assert molblock is not None
    assert [atom.GetAtomMapNum() for atom in molblock.GetAtoms()] == [1, 2]
    assert {
        atom.GetAtomMapNum(): atom.GetAtomicNum() for atom in molblock.GetAtoms()
    } == reaction_atom_elements
    np.testing.assert_allclose(
        molblock.GetConformer().GetPositions(),
        np.asarray([[20.0, 3.0, 4.0], [10.0, 1.0, 2.0]]),
        atol=1e-3,
    )


def test_mapped_geometry_jsonl_skips_atom_maps_that_change_elements() -> None:
    record_bytes = _jsonl_record(
        binding=SimpleNamespace(id=BINDING_ID),  # type: ignore[arg-type]
        mapped_reaction=SimpleNamespace(
            id=REACTION_ID,
            mapped_reaction_smiles="[C:1][O:2]>>[C:1][O:2]",
        ),  # type: ignore[arg-type]
        geometry=_geometry(),
        mapping=SimpleNamespace(geometry_atom_map_numbers=[2, 1]),  # type: ignore[arg-type]
    )

    assert record_bytes is None


def test_mapped_geometry_jsonl_preserves_maps_when_kekulization_fails() -> None:
    molecule = Chem.MolFromSmiles("c1cc1", sanitize=False)
    assert molecule is not None
    conformer = Chem.Conformer(molecule.GetNumAtoms())
    conformer.Set3D(True)
    conformer.SetAtomPosition(0, Point3D(10.0, 1.0, 2.0))
    conformer.SetAtomPosition(1, Point3D(20.0, 3.0, 4.0))
    conformer.SetAtomPosition(2, Point3D(30.0, 5.0, 6.0))
    molecule.AddConformer(conformer, assignId=True)
    geometry = SimpleNamespace(
        id=GEOMETRY_ID,
        geometry_hash="b" * 64,
        mol=molecule,
        charge=0,
        multiplicity=1,
    )
    reaction = SimpleNamespace(
        id=REACTION_ID,
        mapped_reaction_smiles="[C:3]1[C:1][C:2]1>>[C:3]1[C:1][C:2]1",
    )

    with pytest.raises(Chem.rdchem.KekulizeException):
        Chem.MolToMolBlock(molecule)

    record_bytes = _jsonl_record(
        binding=SimpleNamespace(id=BINDING_ID),  # type: ignore[arg-type]
        mapped_reaction=reaction,  # type: ignore[arg-type]
        geometry=geometry,  # type: ignore[arg-type]
        mapping=SimpleNamespace(geometry_atom_map_numbers=[3, 1, 2]),  # type: ignore[arg-type]
    )
    assert record_bytes is not None
    record = json.loads(record_bytes)
    assert record["key"] == reaction.mapped_reaction_smiles

    atoms = record["value"]["geometry"]["atoms"]
    assert [atom["atom_map_number"] for atom in atoms] == [1, 2, 3]
    assert [atom["coordinates_angstrom"] for atom in atoms] == [
        [20.0, 3.0, 4.0],
        [30.0, 5.0, 6.0],
        [10.0, 1.0, 2.0],
    ]
    assert {
        int(atom["atom_map_number"]): int(atom["atomic_number"]) for atom in atoms
    } == _atom_map_elements("[C:3]1[C:1][C:2]1")

    molblock = Chem.MolFromMolBlock(
        record["value"]["rdkit_mol"]["value"],
        removeHs=False,
        sanitize=False,
    )
    assert molblock is not None
    assert [atom.GetAtomMapNum() for atom in molblock.GetAtoms()] == [1, 2, 3]
    np.testing.assert_allclose(
        molblock.GetConformer().GetPositions(),
        np.asarray([[20.0, 3.0, 4.0], [30.0, 5.0, 6.0], [10.0, 1.0, 2.0]]),
        atol=1e-3,
    )


def test_atom_map_order_requires_a_complete_contiguous_map_domain() -> None:
    molecule = _geometry().mol

    with pytest.raises(ValueError, match="contiguous from 1"):
        molecule_in_atom_map_order(molecule, [1, 3])


def test_stereochemistry_only_reaction_change_marks_the_reactive_atoms() -> None:
    mapped_reaction = "[CH3:1]/[CH:2]=[CH:3]/[CH3:4]>>[CH3:1]/[CH:2]=[CH:3]\\[CH3:4]"

    assert reaction_center_atom_maps(mapped_reaction) == frozenset({2, 3, 4})
