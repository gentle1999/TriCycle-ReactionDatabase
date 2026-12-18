"""Reaction identity must survive a simultaneous permutation of both endpoints."""

import base64
import json
import random
from pathlib import Path

import pytest
from rdkit import Chem

from tricycle_reaction_db.application.services.canonical_reaction_identity import (
    canonical_reaction_identity,
)
from tricycle_reaction_db.domain.enums import LogicalReactionParticipantSide as Side
from tricycle_reaction_db.domain.explicit_hydrogens import require_explicit_hydrogens


def identity(reactant, product, labels=None):
    labels = labels or list(range(1, reactant.GetNumAtoms() + 1))
    return canonical_reaction_identity(
        {
            Side.REACTANT: [(reactant, labels)],
            Side.PRODUCT: [(product, labels)],
        }
    )


def test_hydrogenation_is_invariant_to_source_atom_order():
    reactant = Chem.AddHs(Chem.MolFromSmiles("C=C.[H][H]"))
    product = Chem.RWMol(reactant)
    product.GetBondBetweenAtoms(0, 1).SetBondType(Chem.BondType.SINGLE)
    product.RemoveBond(2, 3)
    product.AddBond(0, 2, Chem.BondType.SINGLE)
    product.AddBond(1, 3, Chem.BondType.SINGLE)
    product = product.GetMol()
    Chem.SanitizeMol(product)
    expected = identity(reactant, product)
    generator = random.Random(71)
    for _ in range(50):
        order = list(range(reactant.GetNumAtoms()))
        generator.shuffle(order)
        observed = identity(Chem.RenumberAtoms(reactant, order), Chem.RenumberAtoms(product, order))
        assert observed.smiles == expected.smiles
        assert sorted(observed.source_map_to_canonical.values()) == list(range(1, len(order) + 1))
    assert observed.source_map_to_canonical != expected.source_map_to_canonical


@pytest.mark.parametrize("smiles", ["F[C@H](Cl)Br", "F/C=C/F", "CCO.CCO", "[2H]C([H])([H])[H]"])
def test_identity_preserves_stereo_isotope_and_disconnected_symmetry(smiles):
    molecule = Chem.AddHs(Chem.MolFromSmiles(smiles))
    expected = identity(molecule, molecule).smiles
    generator = random.Random(92)
    for _ in range(20):
        order = list(range(molecule.GetNumAtoms()))
        generator.shuffle(order)
        changed = Chem.RenumberAtoms(molecule, order)
        assert identity(changed, changed).smiles == expected


@pytest.mark.parametrize("smiles", ["C", "[CH4]", "[NH4+]", "c1ccccc1"])
def test_hydrogen_counts_are_not_atom_vertices(smiles):
    with pytest.raises(ValueError, match="atom vertex"):
        require_explicit_hydrogens(Chem.MolFromSmiles(smiles))
    require_explicit_hydrogens(Chem.AddHs(Chem.MolFromSmiles(smiles)))


def test_individually_symmetric_atom_classes_do_not_prove_joint_correspondence():
    from tricycle_reaction_db.application.services.canonical_atom_mapping import (
        canonical_reaction_atom_map_translation,
    )

    ring = Chem.MolFromSmiles("[C]1[C][C][C][C][C]1")
    labels = list(range(1, 7))
    source = {Side.REACTANT: [(ring, labels)], Side.PRODUCT: [(ring, labels)]}
    # All carbons have the same rooted identity on each side, but swapping
    # just two adjacent atoms is not an automorphism of the entire ring.
    target = {Side.REACTANT: [(ring, labels)], Side.PRODUCT: [(ring, [2, 1, 3, 4, 5, 6])]}
    assert canonical_reaction_atom_map_translation(source, target) is None


def test_database_mol_binding_rejects_hydrogen_loss_after_dto_validation():
    from sqlalchemy.dialects.postgresql import dialect

    from tricycle_reaction_db.db.types.annotated_mol import AnnotatedRdkitMol

    processor = AnnotatedRdkitMol(return_type="mol").bind_processor(dialect())
    molecule = Chem.AddHs(Chem.MolFromSmiles("CO"))
    restored = Chem.Mol(processor(molecule))
    assert restored.GetNumAtoms() == molecule.GetNumAtoms()
    with pytest.raises(ValueError, match="hydrogen explicitly"):
        processor(Chem.RemoveHs(molecule))


def test_cached_cip_annotations_do_not_change_reaction_identity():
    molecule = Chem.AddHs(Chem.MolFromSmiles("F[C@H](Cl)[C@@H](Br)I"))
    expected = identity(molecule, molecule).smiles
    copy = Chem.Mol(molecule)
    for atom in copy.GetAtoms():
        for name in ("_CIPCode", "_CIPRank"):
            if atom.HasProp(name):
                atom.ClearProp(name)
    assert identity(copy, copy).smiles == expected


@pytest.mark.parametrize("smiles", ["CCO.CCO", "F[C@H](Cl)Br", "F/C=C/F", "N->[Cu+2]<-N", "[2H]C"])
def test_canonical_index_survives_reaction_parser_roundtrip(smiles):
    from tricycle_reaction_db.application.services.mapped_geometry_atom_order import (
        parse_mapped_reaction_smiles,
    )

    molecule = Chem.AddHs(Chem.MolFromSmiles(smiles))
    expected = identity(molecule, molecule).smiles
    parsed = parse_mapped_reaction_smiles(expected)
    components = {
        side: [(mol, [atom.GetAtomMapNum() for atom in mol.GetAtoms()]) for mol in templates]
        for side, templates in (
            (Side.REACTANT, parsed.GetReactants()),
            (Side.PRODUCT, parsed.GetProducts()),
        )
    }
    assert canonical_reaction_identity(components).smiles == expected


def test_symmetric_ring_reaction_identity_survives_joint_atom_permutations():
    parser = Chem.SmilesParserParams()
    parser.removeHs = False
    reaction = (
        "[C:1]1([H:11])([H:12])[C:2]([H:13])([H:14])[C:3]([H:15])([H:16])[C:4]2=[C:5"
        "]([C:6]1([H:17])[H:18])[C:7]([H:19])([H:20])[C:8]([H:21])([H:22])[C:9]([H:2"
        "3])([H:24])[C:10]2([H:25])[H:26].[F:27][C:28]([F:29])=[C:30]([C:31](=[C:32]"
        "([F:33])[F:34])[H:36])[H:35]>>[C:1]1([H:11])([H:12])[C:2]([H:13])([H:14])[C"
        ":3]([H:15])([H:16])[C@:4]23[C@:5]([C:6]1([H:17])[H:18])([C:7]([H:19])([H:20"
        "])[C:8]([H:21])([H:22])[C:9]([H:23])([H:24])[C:10]2([H:25])[H:26])[C:28]([F"
        ":27])([F:29])[C:30]([H:35])=[C:31]([H:36])[C:32]3([F:33])[F:34]"
    )
    endpoints = [Chem.MolFromSmiles(side, parser) for side in reaction.split(">>")]
    endpoints = [
        Chem.RenumberAtoms(
            mol,
            sorted(
                range(mol.GetNumAtoms()),
                key=lambda index: mol.GetAtomWithIdx(index).GetAtomMapNum(),
            ),
        )
        for mol in endpoints
    ]
    expected = identity(*endpoints).smiles
    generator = random.Random(17)
    for _ in range(20):
        order = list(range(endpoints[0].GetNumAtoms()))
        generator.shuffle(order)
        assert identity(*(Chem.RenumberAtoms(mol, order) for mol in endpoints)).smiles == expected


@pytest.mark.parametrize("smiles", ["[CH4]", "[NH4+]", "c1ccccc1", "[C]", "[Fe+2]"])
def test_hydrogen_validation_preserves_unsanitized_source_graph(smiles):
    molecule = Chem.MolFromSmiles(smiles, sanitize=False)
    before = molecule.ToBinary()
    if smiles in {"[C]", "[Fe+2]"}:
        require_explicit_hydrogens(molecule)
    else:
        with pytest.raises(ValueError, match="atom vertex"):
            require_explicit_hydrogens(molecule)
    assert molecule.ToBinary() == before


def test_hydrogen_validation_cache_rechecks_mutated_graph():
    from tricycle_reaction_db.domain.explicit_hydrogens import (
        _require_explicit_hydrogens_from_graph,
    )

    _require_explicit_hydrogens_from_graph.cache_clear()
    molecule = Chem.AddHs(Chem.MolFromSmiles("CO"))
    require_explicit_hydrogens(molecule)
    require_explicit_hydrogens(Chem.Mol(molecule))
    assert _require_explicit_hydrogens_from_graph.cache_info().hits == 1
    original = molecule.ToBinary(Chem.PropertyPickleOptions.AllProps)
    require_explicit_hydrogens(molecule)
    assert molecule.ToBinary(Chem.PropertyPickleOptions.AllProps) == original
    molecule.GetAtomWithIdx(0).SetNumExplicitHs(1)
    with pytest.raises(ValueError, match="atom vertex"):
        require_explicit_hydrogens(molecule)
    # Failures must not be memoized or conceal a subsequent repair.
    molecule.GetAtomWithIdx(0).SetNumExplicitHs(0)
    require_explicit_hydrogens(molecule)


def test_hydrogen_validation_cache_rechecks_no_implicit_flag():
    molecule = Chem.MolFromSmiles("[C]")
    require_explicit_hydrogens(molecule)
    molecule.GetAtomWithIdx(0).SetNumRadicalElectrons(0)
    molecule.GetAtomWithIdx(0).SetNoImplicit(False)
    with pytest.raises(ValueError, match="atom vertex"):
        require_explicit_hydrogens(molecule)


def test_stored_symmetric_reactions_share_identity_across_stereo_representations():
    fixture = json.loads(
        (
            Path(__file__).parents[1] / "fixtures/reaction_normalization/symmetric_stereo.json"
        ).read_text()
    )
    topologies = {
        row["id"]: Chem.Mol(base64.b64decode(row["mol"])) for row in fixture["topologies"]
    }
    before = {
        key: mol.ToBinary(Chem.PropertyPickleOptions.AllProps) for key, mol in topologies.items()
    }
    reactions = {}
    for row in fixture["participants"]:
        components = reactions.setdefault(row["mapped_reaction_id"], {})
        components.setdefault(Side(row["side"]), []).append(
            (topologies[row["concrete_topology_id"]], row["atom_map_numbers"])
        )
    expected = canonical_reaction_identity(next(iter(reactions.values()))).smiles
    generator = random.Random(43)
    parser = Chem.SmilesParserParams()
    parser.removeHs = False
    for components in reactions.values():
        assert canonical_reaction_identity(components).smiles == expected
        for _ in range(10):
            permuted = {}
            for side, entries in components.items():
                permuted[side] = []
                for molecule, labels in entries:
                    order = list(range(molecule.GetNumAtoms()))
                    generator.shuffle(order)
                    permuted[side].append(
                        (Chem.RenumberAtoms(molecule, order), [labels[index] for index in order])
                    )
            assert canonical_reaction_identity(permuted).smiles == expected
        parsed = [Chem.MolFromSmiles(side, parser) for side in expected.split(">>")]
        assert (
            canonical_reaction_identity(
                {
                    side: [(mol, [atom.GetAtomMapNum() for atom in mol.GetAtoms()])]
                    for side, mol in zip((Side.REACTANT, Side.PRODUCT), parsed, strict=True)
                }
            ).smiles
            == expected
        )
    assert before == {
        key: mol.ToBinary(Chem.PropertyPickleOptions.AllProps) for key, mol in topologies.items()
    }


def test_legacy_symmetric_ez_topologies_normalize_to_one_identity():
    from tricycle_reaction_db.ingestion.normalization import normalize_topology

    fixture = json.loads(
        (
            Path(__file__).parents[1] / "fixtures/reaction_normalization/symmetric_stereo.json"
        ).read_text()
    )
    ids = {"01a0f21c-b04c-7add-a4db-f86839cd0ae4", "01a10b82-42cf-72cd-95d1-11c7d73140a7"}
    records = [
        normalize_topology(
            Chem.Mol(base64.b64decode(row["mol"])),
            add_hydrogens=False,
            reconstruction_method="molgr/regression",
            reconstruction_version="test",
        ).topology
        for row in fixture["topologies"]
        if row["id"] in ids
    ]
    assert len(records) == 2
    assert records[0].graph_hash == records[1].graph_hash
    assert records[0].canonical_isomeric_smiles == records[1].canonical_isomeric_smiles


def test_joint_ranking_preserves_bridgehead_nitrogen_and_sulfinyl_stereo():
    from tricycle_reaction_db.application.services.canonical_reaction_identity import (
        serialize_reaction_components,
    )
    from tricycle_reaction_db.application.services.mapped_geometry_atom_order import (
        parse_mapped_reaction_smiles,
    )

    # Two traversals of the same symmetric adduct. The bridgehead tags and
    # sulfur tag reverse together when both halves of the skeleton exchange.
    reaction = (
        "[H:1]/[C:2]([F:3])=[C:4](/[H:5])[F:6]."
        "[H:7][C:8]([H:9])([H:10])[O:11][c:12]1[n:13][s+:14]([O-:15])[n:16][c:17]1"
        "[O:18][C:19]([H:20])([H:21])[H:22]>>"
        "[H:1][C@:2]1([F:3])[C@:4]([H:5])([F:6])[N@@:16]2[S@@+:14]([O-:15])[N@:13]1"
        "[C:12]([O:11][C:8]([H:7])([H:9])[H:10])=[C:17]2[O:18][C:19]([H:20])([H:21])[H:22]"
    )
    equivalent = (
        reaction.replace("N@@:16", "N@:16").replace("N@:13", "N@@:13").replace("S@@+", "S@+")
    )
    rng = random.Random(45)

    def shuffled_identity(smiles):
        parsed = parse_mapped_reaction_smiles(smiles)
        components = {Side.REACTANT: [], Side.PRODUCT: []}
        for side, templates in (
            (Side.REACTANT, parsed.GetReactants()),
            (Side.PRODUCT, parsed.GetProducts()),
        ):
            for mol in templates:
                order = list(range(mol.GetNumAtoms()))
                rng.shuffle(order)
                shuffled = Chem.RenumberAtoms(mol, order)
                components[side].append(
                    (shuffled, [a.GetAtomMapNum() for a in shuffled.GetAtoms()])
                )
            rng.shuffle(components[side])
        result = canonical_reaction_identity(components)
        translated = {
            side: [(mol, [result.source_map_to_canonical[n] for n in maps]) for mol, maps in parts]
            for side, parts in components.items()
        }
        assert serialize_reaction_components(translated) == result.smiles
        return result.smiles

    expected = shuffled_identity(reaction)
    for _ in range(10):
        assert shuffled_identity(reaction) == shuffled_identity(equivalent) == expected
    assert shuffled_identity(reaction.replace("S@@+", "S@+")) != expected
    assert shuffled_identity(reaction.replace("N@@:16", "N@:16")) != expected
