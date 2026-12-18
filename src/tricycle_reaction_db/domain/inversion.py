"""Endpoint-local exceptions to the single-atom inversion rules."""

from collections.abc import Iterable

from rdkit import Chem

from .bridgeheads import bridgehead_indices


def is_sulfinyl_sulfur(atom: Chem.Atom) -> bool:
    """Recognize three-coordinate S=O and its charge-separated S(+)-O(-) form."""
    if atom.GetAtomicNum() != 16 or atom.GetDegree() != 3:
        return False
    for bond in atom.GetBonds():
        oxygen = bond.GetOtherAtom(atom)
        if oxygen.GetAtomicNum() != 8 or oxygen.GetDegree() != 1:
            continue
        if (atom.GetFormalCharge(), oxygen.GetFormalCharge(), bond.GetBondType()) in (
            (0, 0, Chem.BondType.DOUBLE),
            (1, -1, Chem.BondType.SINGLE),
        ):
            return True
    return False


def protected_stereo_indices(mol: Chem.Mol, candidates: Iterable[int]) -> set[int]:
    indices = set(candidates)
    return bridgehead_indices(mol, indices) | {
        i for i in indices if is_sulfinyl_sulfur(mol.GetAtomWithIdx(i))
    }
