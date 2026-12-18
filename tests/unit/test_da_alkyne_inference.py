from rdkit import Chem

from tricycle_reaction_db.application.services.artifact_molop_inference import (
    _neutral_sulfur_alkyne,
)
from tricycle_reaction_db.application.services.ts_endpoint_fallback import endpoint_provenance


def test_alkyne_keeps_source_order_and_raw_projection():
    left = "[CH3:1][S+:2]=[C-:3][C-:4]=[S+:5][CH3:6].[CH2:7]=[CH:8][CH:9]=[CH2:10]"
    right = "[CH3:1][S:2][C:3]1=[C:4]([S:5][CH3:6])[CH2:7][CH:8]=[CH:9][CH2:10]1"
    a, b = Chem.MolFromSmiles(left), Chem.MolFromSmiles(right)
    original = left + ">>" + right
    corrected = _neutral_sulfur_alkyne(a, b, original)
    assert a.GetAtomWithIdx(1).GetFormalCharge() == 1
    assert corrected.GetBondBetweenAtoms(2, 3).GetBondTypeAsDouble() == 3.0
    assert [corrected.GetAtomWithIdx(i).GetAtomMapNum() for i in range(10)] == list(range(1, 11))
    assert all(corrected.GetAtomWithIdx(i).GetFormalCharge() == 0 for i in range(10))
    record = endpoint_provenance(corrected)["da_sulfur_alkyne"]
    assert record["original_mapped_reaction"] == original
    assert _neutral_sulfur_alkyne(a, a, left + ">>" + left) is a
    radical = Chem.Mol(a)
    radical.GetAtomWithIdx(2).SetNumRadicalElectrons(1)
    assert _neutral_sulfur_alkyne(radical, b, original) is radical
