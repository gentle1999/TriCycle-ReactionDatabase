from uuid import uuid4

from tricycle_reaction_db.application.services.mapped_reaction_runtime import (
    MappingCpuTimes,
    profile_levels,
)


def test_profile_costs_union_only_required_protocols_and_deduplicate_stages_and_reparses() -> None:
    gaussian = ("DFT", "B3LYP", None, "B3LYP-GD3BJ", "DEF2SVP", None, "GD3BJ", None, None)
    orca = ("DFT", "DFT", None, "WB97M-V", "DEF2-TZVPP", "DEF2/J", None, None, None)
    thermal = (*gaussian, '{"thermal_assumptions_v1":["Gaussian","RRHO",null,null,null,null]}')
    precursor, second_precursor, ts_low, ts_high, product, single_point = [
        uuid4() for _ in range(6)
    ]
    costs = MappingCpuTimes()
    costs.by_level[gaussian] = [
        ("reactants", precursor, 1, 10.0),
        ("reactants", precursor, 2, 15.0),
        ("reactants", precursor, 2, 15.0),
        ("reactants", second_precursor, 1, 20.0),
        ("transition_state", ts_low, 1, 30.0),
        ("transition_state", ts_high, 1, 40.0),
        ("products", product, 1, 50.0),
        ("products", precursor, 2, 15.0),
    ]
    costs.by_level[orca] = [
        ("transition_state", single_point, 1, 180.0),
        ("products", product, 1, 50.0),  # Shared multi-segment log.
    ]
    costs.by_level[("unrelated",)] = [("products", uuid4(), 1, None)]
    native = costs.for_levels(profile_levels(gaussian, thermal))
    assert native.seconds() == {
        "reactants_running_time_seconds": 35.0,
        "transition_state_running_time_seconds": 70.0,
        "products_running_time_seconds": 65.0,
        "total_running_time_seconds": 155.0,
    }
    corrected = costs.for_levels(profile_levels(orca, thermal))
    assert corrected.seconds()["transition_state_running_time_seconds"] == 250.0
    assert corrected.seconds()["total_running_time_seconds"] == 335.0
    assert corrected.hours()["total_cpu_time_hours"] == 335 / 3600
    assert all(
        value is None
        for value in MappingCpuTimes().for_levels(profile_levels(orca, thermal)).seconds().values()
    )


def test_missing_cpu_time_only_affects_dependent_stages_and_profiles() -> None:
    precursor, unknown, ts = [uuid4() for _ in range(3)]
    costs = MappingCpuTimes()
    costs.by_level[("opt",)] = [
        ("reactants", precursor, 1, 10.0),
        ("transition_state", ts, 1, 30.0),
    ]
    costs.by_level[("sp",)] = [
        ("reactants", unknown, 1, 20.0),
        ("reactants", unknown, 2, None),
    ]
    assert (
        costs.for_levels(profile_levels(["opt"], ["opt"])).seconds()["total_running_time_seconds"]
        == 40.0
    )
    values = costs.for_levels(profile_levels(["sp"], ["opt"])).seconds()
    assert values["reactants_running_time_seconds"] is None
    assert values["total_running_time_seconds"] is None
    assert values["transition_state_running_time_seconds"] == 30.0
