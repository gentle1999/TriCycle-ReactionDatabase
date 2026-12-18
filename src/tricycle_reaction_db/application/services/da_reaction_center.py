"""Diels–Alder substructure matches with conserved atom correspondence across endpoints."""

from functools import lru_cache

from rdkit import Chem

# Traverse the newly formed ring from the dienophile to the diene termini.
_RINGS = (
    ("alkene", Chem.MolFromSmarts("[#6,#7]1-[#6,#7]-[#6,#7]-[#6,#7]=[#6,#7]-[#6,#7]-1")),
    ("alkyne", Chem.MolFromSmarts("[#6]1=[#6]-[#6,#7]-[#6,#7]=[#6,#7]-[#6,#7]-1")),
    # Fused aromatic rings can delocalize the diene flanks or the new ring itself.
    ("alkene", Chem.MolFromSmarts("[#6,#7]1-[#6,#7]-[#6,#7]:[#6,#7]=[#6,#7]:[#6,#7]-1")),
    ("alkyne", Chem.MolFromSmarts("[#6]1:[#6]:[#6,#7]-,:[#6,#7]:[#6,#7]-,:[#6,#7]:1")),
)
_CHARGED_ALKYNE = Chem.MolFromSmarts("[S+;D2]=[C-;D2]-[C-;D2]=[S+;D2]")
_NEUTRAL_ADDUCT = Chem.MolFromSmarts("[S+0;D2]-[C+0;D3]=[C+0;D3]-[S+0;D2]")


def _sulfur_alkynes(
    left: Chem.Mol, right: Chem.Mol, product_order: list[int]
) -> set[tuple[int, int]]:
    """Require the same four mapped atoms in both sulfur valence representations."""
    charged = set(left.GetSubstructMatches(_CHARGED_ALKYNE, uniquify=False, maxMatches=0))
    if not charged:
        return set()
    neutral = {
        tuple(product_order[i] for i in match)
        for match in right.GetSubstructMatches(_NEUTRAL_ADDUCT, uniquify=False, maxMatches=0)
    }
    return {(e, f) for _, e, f, _ in charged & neutral}


def _only_two_new_bonds(left: Chem.Mol, right: Chem.Mol, product_order: list[int]) -> bool:
    """Exclude additional bond formation or cleavage, including detached explicit H."""
    if right.GetNumBonds() != left.GetNumBonds() + 2:
        return False
    added = 0
    for index in range(right.GetNumBonds()):
        bond = right.GetBondWithIdx(index)
        i = product_order[bond.GetBeginAtomIdx()]
        j = product_order[bond.GetEndAtomIdx()]
        if left.GetBondBetweenAtoms(i, j) is None:
            added += 1
    return added == 2


@lru_cache(maxsize=8192)
def has_da_center(smiles: str) -> bool:
    parts = smiles.split(">>")
    if len(parts) != 2:
        return False
    parser = Chem.SmilesParserParams()
    parser.removeHs = False  # type: ignore[assignment]  # RDKit stub mistypes this boolean flag.
    left, right = (Chem.MolFromSmiles(part, parser) for part in parts)
    if left is None or right is None:
        return False
    atoms = {left.GetAtomWithIdx(i).GetAtomMapNum(): i for i in range(left.GetNumAtoms())}
    product_maps = [right.GetAtomWithIdx(i).GetAtomMapNum() for i in range(right.GetNumAtoms())]
    if (
        0 in atoms
        or len(atoms) != left.GetNumAtoms()
        or len(atoms) != len(product_maps)
        or atoms.keys() != set(product_maps)
    ):
        return False
    component = {i: n for n, frag in enumerate(Chem.GetMolFrags(left)) for i in frag}
    product_order = [atoms[number] for number in product_maps]
    sulfur_alkynes = _sulfur_alkynes(left, right, product_order)
    for branch, pattern in _RINGS:
        # Keep distinct traversals of symmetric rings; only the actual forming edges qualify.
        for ring in right.GetSubstructMatches(pattern, uniquify=False, maxMatches=0):
            e, f, a, b, c, d = (product_order[i] for i in ring)
            if component[e] == component[a] or component[f] != component[e]:
                continue
            if left.GetBondBetweenAtoms(f, a) or left.GetBondBetweenAtoms(d, e):
                continue
            pi = left.GetBondBetweenAtoms(e, f)
            if pi is None:
                continue
            order = pi.GetBondTypeAsDouble()
            if branch == "alkene" and order not in (1.5, 2.0):
                continue
            if branch == "alkyne" and order != 3.0 and (e, f) not in sulfur_alkynes:
                continue
            path = [left.GetBondBetweenAtoms(i, j) for i, j in ((a, b), (b, c), (c, d))]
            allowed_orders = ((1.5, 2.0), (1.0, 1.5), (1.5, 2.0))
            if all(
                bond is not None and bond.GetBondTypeAsDouble() in allowed
                for bond, allowed in zip(path, allowed_orders, strict=True)
            ):
                return _only_two_new_bonds(left, right, product_order)
    return False
