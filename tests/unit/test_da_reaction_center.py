from tricycle_reaction_db.application.services.da_reaction_center import has_da_center


def test_both_partners_form_a_ring_at_the_same_six_mapped_atoms():
    diene = "[CH2:30]=[CH:40][CH:50]=[CH2:60]"
    for dienophile, edge in (
        ("[CH2:10]=[CH2:20]", "[CH2:10]1[CH2:20]"),
        ("[CH:10]#[CH:20]", "[CH:10]1=[CH:20]"),
    ):
        target = dienophile + "." + diene + ">>" + edge + "[CH2:30][CH:40]=[CH:50][CH2:60]1"
        assert has_da_center(target)
        assert not has_da_center(target.split(">>")[1] + ">>" + target.split(">>")[1])


def test_unchanged_spectator_ring_cannot_supply_the_product_match():
    system = (
        "[CH2:1]=[CH2:2].[CH2:3]=[CH:4][CH:5]=[CH2:6]."
        "[CH2:7]1[CH2:8][CH2:9][CH:10]=[CH:11][CH2:12]1"
    )
    assert not has_da_center(system + ">>" + system)
