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


def test_fused_aromatic_diene_flanks_after_alkene_addition():
    reaction = (
        "[CH2:1]=[CH2:2].[N:3]1=[C:4]([C:5]2=[N:6][c:7]3[cH:8][cH:9][cH:10]"
        "[c:11]4[cH:12][cH:13][cH:14][c:15]([c:16]34)[NH:17]2)[NH:18][c:19]2"
        "[cH:20][cH:21][cH:22][c:23]3[cH:24][cH:25][cH:26][c:27]1[c:28]23>>"
        "[CH2:1]1[CH2:2][n:6]2[c:5]([nH:17][c:15]3[cH:14][cH:13][cH:12][c:11]4"
        "[cH:10][cH:9][cH:8][c:7]2[c:16]43)=[c:4]2[n:3]1[c:27]1[cH:26][cH:25]"
        "[cH:24][c:23]3[cH:22][cH:21][cH:20][c:19]([nH:18]2)[c:28]31"
    )
    assert has_da_center(reaction)


def test_aromatic_alkyne_adduct_with_fused_single_bond():
    reaction = (
        "[CH:1]#[CH:2].[CH3:3][N:4]=[N:5][C:6]1=[N:7][NH:8][C:9](=[O:10])[C:11]1=[O:12]>>"
        "[cH:1]1[cH:2][n:7]2[nH:8][c:9](=[O:10])[c:11](=[O:12])[c:6]-2[n:5][n:4]1[CH3:3]"
    )
    assert has_da_center(reaction)
    assert not has_da_center(reaction.replace("[CH:1]#[CH:2]", "[CH2:1]=[CH2:2]"))


def test_charge_separated_alkyne_requires_the_same_sulfur_neighbors():
    charged = "[CH3:1][S+:2]=[C-:3][C-:4]=[S+:5][CH3:6]"
    diene = "[CH2:7]=[CH:8][CH:9]=[CH2:10]"
    adduct = "[CH3:1][S:2][C:3]1=[C:4]([S:5][CH3:6])[CH2:7][CH:8]=[CH:9][CH2:10]1"
    reaction = charged + "." + diene + ">>" + adduct
    assert has_da_center(reaction)
    assert not has_da_center(reaction.replace(charged, "[CH3:1][S:2][CH2:3][CH2:4][S:5][CH3:6]"))
    assert not has_da_center(reaction.replace("[S:2]", "[S:5]", 1).replace("([S:5]", "([S:2]"))


def test_two_new_bonds_with_additional_ch_cleavage_are_rejected():
    reaction = (
        "[H:1][CH:2]=[CH2:3].[CH2:4]=[CH:5][CH:6]=[CH2:7]>>"
        "[H-:1].[CH+:2]1[CH2:3][CH2:4][CH:5]=[CH:6][CH2:7]1"
    )
    assert not has_da_center(reaction)
