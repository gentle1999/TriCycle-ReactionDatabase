"""Ring constraints shared by concrete and logical stereo projection."""

from collections.abc import Iterable

from rdkit import Chem
from rdkit.Chem import rdqueries


def bridgehead_indices(mol: Chem.Mol, candidates: Iterable[int]) -> set[int]:
    """Return candidate atoms at the ends of bridges, excluding simple ring junctions."""
    indices = {index for index in candidates if mol.GetAtomWithIdx(index).GetDegree() >= 3}
    if not indices:
        return set()
    # FastFindRings on stored, unsanitized graphs does not give the ring
    # basis needed by RDKit's bridgehead predicate. Keep the source untouched.
    probe = Chem.Mol(mol)
    Chem.GetSymmSSSR(probe)
    bridgehead = rdqueries.IsBridgeheadQueryAtom()
    return {index for index in indices if bridgehead.Match(probe.GetAtomWithIdx(index))}
