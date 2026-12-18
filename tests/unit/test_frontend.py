from xml.etree import ElementTree

import pytest
from httpx import ASGITransport, AsyncClient
from rdkit import Chem

from tricycle_reaction_db.api.app import create_app
from tricycle_reaction_db.application.services.depictions import (
    draw_geometry_dof_svg,
    draw_geometry_sdf,
    draw_geometry_xyz,
    draw_molecule_molfile,
    draw_molecule_svg,
    draw_reaction_svg,
    draw_transition_state_mode_dof_svg,
)


def test_rdkit_depiction_returns_svg_without_mutating_molecule() -> None:
    molecule = Chem.MolFromSmiles("C1=CC=CC=C1")
    assert molecule is not None
    original_smiles = Chem.MolToSmiles(molecule)

    svg = draw_molecule_svg(molecule)

    assert svg.startswith("<?xml")
    assert "<svg" in svg
    assert "bond-" in svg
    assert Chem.MolToSmiles(molecule) == original_smiles


def test_topology_svg_preserves_bridgehead_nitrogen_wedges() -> None:
    # Keep the bridgehead tags as they are stored in the topology graph.
    molecule = Chem.MolFromSmiles("C1=C[N@@]2O[N@]1CC2", sanitize=False)
    molecule.UpdatePropertyCache()
    Chem.GetSymmSSSR(molecule)
    molecule = Chem.AddHs(molecule)

    svg = ElementTree.fromstring(draw_molecule_svg(molecule))
    paths = svg.findall("{*}path")
    for bond_index in range(molecule.GetNumBonds()):
        assert any(f"bond-{bond_index}" in p.get("class", "").split() for p in paths)
    # Each nitrogen must have a filled wedge, not just a plain line to carbon.
    for nitrogen in (2, 4):
        assert any(
            f"atom-{nitrogen}" in p.get("class", "").split()
            and "bond-" in p.get("class", "")
            and p.get("d", "").endswith("Z")
            and "fill:none" not in p.get("style", "")
            for p in paths
        )


def test_rdkit_molfile_has_2d_coordinates_without_mutating_molecule() -> None:
    molecule = Chem.MolFromSmiles("C1=CC=CC=C1")
    assert molecule is not None
    original_smiles = Chem.MolToSmiles(molecule)
    original_conformer_count = molecule.GetNumConformers()

    molfile = draw_molecule_molfile(molecule)
    rendered = Chem.MolFromMolBlock(molfile, removeHs=False)

    assert rendered is not None
    assert rendered.GetNumConformers() == 1
    assert any(
        abs(value) > 1e-6
        for atom_index in range(rendered.GetNumAtoms())
        for value in (
            rendered.GetConformer().GetAtomPosition(atom_index).x,
            rendered.GetConformer().GetAtomPosition(atom_index).y,
        )
    )
    assert Chem.MolToSmiles(molecule) == original_smiles
    assert molecule.GetNumConformers() == original_conformer_count


def test_rdkit_reaction_depiction_returns_stereo_aware_svg() -> None:
    reaction_smiles = "F/C([CH3:1])=[C:2](Cl)\\Br>>F/C([CH3:1])=[C:2](Cl)\\Br"

    svg = draw_reaction_svg(reaction_smiles)

    assert svg.startswith("<?xml")
    assert "<svg" in svg
    assert "bond-" in svg
    assert len(svg) > 1_000


def test_rdkit_reaction_depiction_keeps_explicit_reactant_hydrogens() -> None:
    explicit = "[C:1](=[C:2]([H:3])[H:4])([H:5])[H:6]>>[C:1]([H:5])([H:6])=[C:2]([H:3])[H:4]"
    implicit = "[CH2:1]=[CH2:2]>>[CH2:1]=[CH2:2]"

    explicit_svg = draw_reaction_svg(explicit)
    implicit_svg = draw_reaction_svg(implicit)

    assert explicit_svg.count("class='atom-") > implicit_svg.count("class='atom-")


def test_geometry_sdf_preserves_stored_three_dimensional_conformer() -> None:
    molecule = Chem.AddHs(Chem.MolFromSmiles("CO"))
    conformer = Chem.Conformer(molecule.GetNumAtoms())
    conformer.Set3D(True)
    for atom_index in range(molecule.GetNumAtoms()):
        conformer.SetAtomPosition(
            atom_index,
            (float(atom_index), float(atom_index % 2), float(atom_index) / 3.0),
        )
    molecule.AddConformer(conformer)
    expected_positions = molecule.GetConformer().GetPositions().copy()

    sdf = draw_geometry_sdf(molecule)
    rendered = Chem.MolFromMolBlock(sdf.split("$$$$", maxsplit=1)[0], removeHs=False)

    assert sdf.rstrip().endswith("$$$$")
    assert rendered is not None
    assert rendered.GetConformer().Is3D()
    assert rendered.GetConformer().GetPositions() == pytest.approx(expected_positions, abs=1e-4)
    assert molecule.GetConformer().GetPositions() == pytest.approx(expected_positions)


def test_geometry_xyz_preserves_stored_three_dimensional_conformer() -> None:
    molecule = Chem.AddHs(Chem.MolFromSmiles("CO"))
    conformer = Chem.Conformer(molecule.GetNumAtoms())
    conformer.Set3D(True)
    for atom_index in range(molecule.GetNumAtoms()):
        conformer.SetAtomPosition(
            atom_index,
            (float(atom_index), float(atom_index % 2), float(atom_index) / 3.0),
        )
    molecule.AddConformer(conformer)
    expected_positions = molecule.GetConformer().GetPositions().copy()

    xyz = draw_geometry_xyz(molecule, charge=-1, multiplicity=2)
    lines = xyz.splitlines()
    rendered_coordinates = [
        (fields[0], tuple(float(value) for value in fields[1:]))
        for fields in (line.split() for line in lines[2:])
    ]

    assert lines[0] == str(molecule.GetNumAtoms())
    assert lines[1] == (
        "Geometry conformer; canonical topology atom order; coordinates in angstrom; "
        "total_charge=-1; spin_multiplicity=2; total_spin_S=0.5"
    )
    assert [element for element, _ in rendered_coordinates] == [
        atom.GetSymbol() for atom in molecule.GetAtoms()
    ]
    assert [coordinates for _, coordinates in rendered_coordinates] == pytest.approx(
        expected_positions
    )
    assert molecule.GetConformer().GetPositions() == pytest.approx(expected_positions)


def test_geometry_dof_svg_uses_stored_depth_without_mutating_molecule() -> None:
    molecule = Chem.AddHs(Chem.MolFromSmiles("CO"))
    conformer = Chem.Conformer(molecule.GetNumAtoms())
    conformer.Set3D(True)
    for atom_index in range(molecule.GetNumAtoms()):
        conformer.SetAtomPosition(
            atom_index,
            (float(atom_index), float(atom_index % 2), float(atom_index) / 3.0),
        )
    molecule.AddConformer(conformer)
    expected_positions = molecule.GetConformer().GetPositions().copy()

    svg = draw_geometry_dof_svg(molecule, width=320, height=210)

    assert svg.startswith("<?xml")
    assert "<svg" in svg
    assert "opacity" in svg
    assert molecule.GetConformer().GetPositions() == pytest.approx(expected_positions)


def test_transition_state_mode_dof_svg_uses_native_smil_animation() -> None:
    frames: list[Chem.Mol] = []
    for displacement in (-0.2, 0.0, 0.2):
        molecule = Chem.AddHs(Chem.MolFromSmiles("CO"))
        conformer = Chem.Conformer(molecule.GetNumAtoms())
        conformer.Set3D(True)
        for atom_index in range(molecule.GetNumAtoms()):
            conformer.SetAtomPosition(
                atom_index,
                (
                    float(atom_index) + displacement,
                    float(atom_index % 2),
                    float(atom_index) / 3.0,
                ),
            )
        molecule.AddConformer(conformer)
        frames.append(molecule)

    svg = draw_transition_state_mode_dof_svg(frames, width=320, height=210)

    assert "<svg" in svg
    assert "<animate " in svg
    assert 'repeatCount="indefinite"' in svg
    assert 'dur="0.42s"' in svg


@pytest.mark.asyncio
@pytest.mark.usefixtures("authenticated_http")
async def test_fastapi_does_not_serve_frontend_or_static_assets() -> None:
    transport = ASGITransport(app=create_app())
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        page = await client.get("/")
        asset = await client.get("/assets/index.js")

    assert page.status_code == 404
    assert asset.status_code == 404


def test_combined_app_exposes_core_rest_routes() -> None:
    routes = create_app().routes
    paths = {route.path for route in routes}

    assert "/api/logical-reactions" in paths
    assert "/api/artifacts/{artifact_id}/preview" in paths
    assert "/api/artifacts/{artifact_id}/download" in paths
    assert "/api/auth/me" in paths
    assert "/api/auth/mcp-tokens" in paths
    assert "/api/auth/mcp-tokens/{token_id}" in paths
    assert "/api/mapped-reactions/{mapped_reaction_id}" in paths
    assert "/api/mapped-reactions/thermodynamics/statistics" in paths
    assert "/api/mapped-reactions/thermodynamics/export.csv" in paths
    for analytics_path in (
        "/api/mapped-reactions/thermodynamics/statistics",
        "/api/mapped-reactions/thermodynamics/export.csv",
    ):
        methods = {
            method
            for route in routes
            if route.path == analytics_path
            for method in (route.methods or set())
        }
        assert {"GET", "POST"}.issubset(methods)
    assert "/api/calculation-frames" in paths
    assert "/api/depictions/geometry/{geometry_id}.sdf" in paths
    assert "/api/depictions/geometry/{geometry_id}.xyz" in paths
    assert "/api/depictions/geometry/{geometry_id}.svg" in paths
    assert "/api/depictions/reaction.svg" in paths
    assert "/api/artifacts" in paths
    assert "/api/artifacts/batch" in paths
    assert "/api/artifacts/validate" in paths
    assert "/voyager" in paths
    assert "/api/artifacts/{artifact_id}/reparse" in paths
    assert "/api/chemistry/reactions" in paths
    assert "/api/chemistry/reactions/validate" in paths


@pytest.mark.asyncio
async def test_chemistry_representation_conversion_round_trips_smiles_and_molfile() -> None:
    transport = ASGITransport(app=create_app())
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        smiles_response = await client.post(
            "/api/chemistry/representations",
            json={"smiles": "CCO"},
        )
        assert smiles_response.status_code == 200
        payload = smiles_response.json()
        assert payload["smiles"] == "CCO"
        assert "V2000" in payload["molfile"]

        molfile_response = await client.post(
            "/api/chemistry/representations",
            json={"molfile": payload["molfile"]},
        )

    assert molfile_response.status_code == 200
    assert molfile_response.json()["smiles"] == "CCO"


@pytest.mark.asyncio
async def test_reaction_representation_conversion_round_trips_reaction_smiles_and_rxn() -> None:
    transport = ASGITransport(app=create_app())
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        smiles_response = await client.post(
            "/api/chemistry/reactions",
            json={"reaction_smiles": "C=C>>CC"},
        )
        assert smiles_response.status_code == 200
        payload = smiles_response.json()
        assert payload["reaction_smiles"] == "C=C>>CC"
        assert payload["rxn"].startswith("$RXN")

        rxn_response = await client.post(
            "/api/chemistry/reactions",
            json={"rxn": payload["rxn"]},
        )

    assert rxn_response.status_code == 200
    assert rxn_response.json()["reaction_smiles"] == "C=C>>CC"


@pytest.mark.asyncio
async def test_reaction_depiction_endpoint_returns_svg() -> None:
    transport = ASGITransport(app=create_app())
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get(
            "/api/depictions/reaction.svg",
            params={"reaction_smiles": "F/C=C/F>>F/C=C/F"},
        )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("image/svg+xml")
    assert response.text.startswith("<?xml")
    assert response.headers["x-depiction-renderer"] == "rdkit-reaction"


@pytest.mark.asyncio
async def test_chemistry_validation_endpoint_covers_smiles_smarts_and_reaction_forms() -> None:
    transport = ASGITransport(app=create_app())
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        cases = [
            ("smiles", "CCO", True),
            ("smarts", "[C;H3][O;H1]", True),
            ("rxn_smiles", "C=C>>CC", True),
            ("rxn_smarts", "[C:1]=[C:2]>>[C:1]-[C:2]", True),
            ("smiles", "not a molecule", False),
            ("rxn_smarts", "C>>", False),
        ]
        for kind, value, expected in cases:
            response = await client.post(
                "/api/chemistry/reactions/validate",
                json={"kind": kind, "value": value},
            )
            assert response.status_code == 200
            assert response.json()["valid"] is expected
