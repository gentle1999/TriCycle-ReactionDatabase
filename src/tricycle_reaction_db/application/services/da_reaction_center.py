"""Diels–Alder substructure matches with conserved atom correspondence across endpoints."""

from functools import lru_cache
from typing import Any

from rdkit import Chem
from sqlalchemy import select
from sqlmodel import col

from tricycle_reaction_db.db.models import MappedReaction

# Traverse the newly formed ring from the dienophile to the diene termini.
_RING = {
    "alkene": Chem.MolFromSmarts("[#6,#7]1-[#6,#7]-[#6,#7]-[#6,#7]=[#6,#7]-[#6,#7]-1"),
    "alkyne": Chem.MolFromSmarts("[#6]1=[#6]-[#6,#7]-[#6,#7]=[#6,#7]-[#6,#7]-1"),
}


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
    for branch, pattern in _RING.items():
        # Keep distinct traversals of symmetric rings; only the actual forming edges qualify.
        for ring in right.GetSubstructMatches(pattern, uniquify=False, maxMatches=0):
            e, f, a, b, c, d = (atoms[product_maps[i]] for i in ring)
            if component[e] == component[a] or component[f] != component[e]:
                continue
            if left.GetBondBetweenAtoms(f, a) or left.GetBondBetweenAtoms(d, e):
                continue
            pi = left.GetBondBetweenAtoms(e, f)
            if pi is None or pi.GetBondTypeAsDouble() not in (
                (1.5, 2.0) if branch == "alkene" else (3.0,)
            ):
                continue
            path = [left.GetBondBetweenAtoms(i, j) for i, j in ((a, b), (b, c), (c, d))]
            allowed_orders = ((1.5, 2.0), (1.0, 1.5), (1.5, 2.0))
            if all(
                bond is not None and bond.GetBondTypeAsDouble() in allowed
                for bond, allowed in zip(path, allowed_orders, strict=True)
            ):
                return True
    return False


async def da_center_predicate(session: Any, visibility: Any) -> Any:
    statement = select(col(MappedReaction.id), col(MappedReaction.mapped_reaction_smiles))
    rows = await session.stream(statement.where(visibility))
    ids = [rid async for rid, smiles in rows if smiles and has_da_center(smiles)]
    return col(MappedReaction.id).in_(ids)
