from uuid import uuid4

import pytest

from tricycle_reaction_db.application.services.geometry_energy import (
    GeometryEnergyCandidate,
    geometry_energy_composite,
    geometry_energy_composites,
    geometry_profile_composites,
    protocol_level_view,
)
from tricycle_reaction_db.application.services.queries import (
    _aggregate_primary_coordinates,
    _complete_sum,
)
from tricycle_reaction_db.db.models import (
    CalculationFrame,
    CalculationProtocol,
    ThermochemistryResult,
)


def _protocol(
    functional: str,
    basis_set: str,
    *,
    software: str,
) -> CalculationProtocol:
    return CalculationProtocol(
        id=uuid4(),
        protocol_hash=uuid4().hex + uuid4().hex,
        qm_software=software,
        qm_software_version="test",
        method_family="DFT",
        method="DFT",
        functional=functional,
        basis_set=basis_set,
    )


def _frame(geometry_id: object, energy: float) -> CalculationFrame:
    return CalculationFrame(
        id=uuid4(),
        geometry_id=geometry_id,
        selected_energy_hartree=energy,
        charge=0,
        multiplicity=1,
        electronic_state_kind="ground",
        electronic_state_index=0,
    )


def test_geometry_energy_prefers_higher_level_single_point_and_adds_thermal_correction() -> None:
    geometry_id = uuid4()
    gaussian_protocol = _protocol("B3LYP-GD3BJ", "def2-SVP", software="gaussian")
    orca_protocol = _protocol("wB97M-V", "def2-TZVPP", software="orca")
    gaussian_frame = _frame(geometry_id, -99.0)
    orca_frame = _frame(geometry_id, -100.0)
    thermochemistry = ThermochemistryResult(
        temperature_kelvin=298.15,
        pressure_atm=1.0,
        zpe_correction_hartree=0.08,
        thermal_energy_correction_hartree=0.07,
        thermal_enthalpy_correction_hartree=0.06,
        thermal_gibbs_correction_hartree=0.05,
        entropy_cal_mol_k=12.5,
    )

    composite = geometry_energy_composite(
        geometry_id,
        [
            GeometryEnergyCandidate(gaussian_frame, gaussian_protocol, thermochemistry),
            GeometryEnergyCandidate(orca_frame, orca_protocol, None),
        ],
    )

    assert composite.view.electronic_selection_status == "selected"
    assert composite.view.electronic_energy_hartree == -100.0
    assert composite.view.electronic_energy_source_frame_id == orca_frame.id
    assert composite.view.thermochemistry_source_frame_id == gaussian_frame.id
    assert composite.view.electronic_level == [
        "DFT",
        "DFT",
        None,
        "WB97M-V",
        "DEF2-TZVPP",
        None,
        None,
        None,
        None,
    ]
    assert composite.view.thermochemistry_level == [
        "DFT",
        "DFT",
        None,
        "B3LYP-GD3BJ",
        "DEF2-SVP",
        None,
        None,
        None,
        None,
    ]
    assert composite.view.gibbs_free_energy_hartree == pytest.approx(-99.95)
    assert composite.view.enthalpy_hartree == pytest.approx(-99.94)
    assert composite.view.entropy_cal_mol_k == pytest.approx(12.5)

    aggregate = _aggregate_primary_coordinates([composite, composite])
    assert aggregate is not None
    assert aggregate.component_count == 2
    assert aggregate.source_levels_compatible is True
    assert aggregate.electronic_energy_hartree == -200.0
    assert aggregate.gibbs_free_energy_hartree == pytest.approx(-199.9)


def test_ts_composes_single_point_with_frequency_corrections() -> None:
    geometry_id = uuid4()
    gaussian = _protocol("B3LYP", "def2-SVP", software="gaussian")
    orca = _protocol("wB97M-V", "def2-TZVPP", software="orca")
    frequency = _frame(geometry_id, -99.0)
    single_point = _frame(geometry_id, -100.0)
    thermal = ThermochemistryResult(
        temperature_kelvin=298.15,
        pressure_atm=1.0,
        enthalpy_hartree=-98.94,
        gibbs_free_energy_hartree=-98.95,
        thermal_enthalpy_correction_hartree=0.06,
        thermal_gibbs_correction_hartree=0.05,
        entropy_cal_mol_k=12.5,
    )
    rows = [(frequency, gaussian, thermal), (single_point, orca, None)]
    result = geometry_energy_composites(
        [geometry_id], rows, thermodynamic_only_geometry_ids=[geometry_id]
    )[geometry_id]
    assert not result.thermodynamic_only
    assert result.view.electronic_energy_source_frame_id == single_point.id
    assert result.view.thermochemistry_source_frame_id == frequency.id
    assert result.view.enthalpy_hartree == pytest.approx(-99.94)
    assert result.view.gibbs_free_energy_hartree == pytest.approx(-99.95)

    for ts_ids in ([], [geometry_id]):
        profiles = geometry_profile_composites(
            [geometry_id], rows, thermodynamic_only_geometry_ids=ts_ids
        )[geometry_id]
        assert [p.view.electronic_energy_source_frame_id for p in profiles] == [
            single_point.id,
            frequency.id,
        ]
        assert [p.view.thermochemistry_source_frame_id for p in profiles] == [
            frequency.id,
            frequency.id,
        ]
        assert [p.view.gibbs_free_energy_hartree for p in profiles] == pytest.approx(
            [-99.95, -98.95]
        )

    pinned = geometry_profile_composites(
        [geometry_id],
        rows,
        source_frame_ids_by_geometry={geometry_id: (single_point.id, frequency.id)},
    )[geometry_id]
    assert len(pinned) == 1
    assert pinned[0].view.electronic_energy_source_frame_id == single_point.id

    single_point.multiplicity = 3
    fallback = geometry_energy_composites(
        [geometry_id], rows, thermodynamic_only_geometry_ids=[geometry_id]
    )[geometry_id]
    assert fallback.thermodynamic_only
    assert fallback.view.electronic_energy_source_frame_id == frequency.id
    assert fallback.view.gibbs_free_energy_hartree == pytest.approx(-98.95)


def test_same_protocol_single_point_and_frequency_frames_are_compatible() -> None:
    geometry_id = uuid4()
    protocol = _protocol("B3LYP-GD3BJ", "def2-SVP", software="gaussian")
    frequency_protocol = protocol.model_copy(
        update={"task_requests": ["freq"], "normalized_spec": {"route": "freq"}}
    )
    single_point_frame = _frame(geometry_id, -99.0)
    frequency_frame = _frame(geometry_id, -99.0)
    thermochemistry = ThermochemistryResult(
        temperature_kelvin=298.15,
        pressure_atm=1.0,
        thermal_enthalpy_correction_hartree=0.06,
        thermal_gibbs_correction_hartree=0.05,
        entropy_cal_mol_k=12.5,
    )

    composite = geometry_energy_composite(
        geometry_id,
        [
            GeometryEnergyCandidate(single_point_frame, protocol, None),
            GeometryEnergyCandidate(frequency_frame, frequency_protocol, thermochemistry),
        ],
    )

    assert composite.view.electronic_selection_status == "selected"
    assert composite.view.thermochemistry_selection_status == "selected"
    assert composite.view.electronic_energy_hartree == -99.0
    assert composite.view.gibbs_free_energy_hartree == pytest.approx(-98.95)
    assert composite.view.enthalpy_hartree == pytest.approx(-98.94)
    assert composite.view.entropy_cal_mol_k == pytest.approx(12.5)


def test_incomparable_protocols_produce_an_ambiguous_energy_view() -> None:
    geometry_id = uuid4()
    larger_basis = _protocol("B3LYP", "def2-TZVPP", software="gaussian")
    better_functional = _protocol("wB97M-V", "def2-SVP", software="orca")
    first_frame = _frame(geometry_id, -99.0)
    second_frame = _frame(geometry_id, -100.0)

    composite = geometry_energy_composite(
        geometry_id,
        [
            GeometryEnergyCandidate(first_frame, larger_basis, None),
            GeometryEnergyCandidate(second_frame, better_functional, None),
        ],
    )

    assert composite.view.electronic_selection_status == "ambiguous"
    assert composite.view.electronic_energy_hartree is None
    assert set(composite.view.electronic_candidate_frame_ids) == {
        first_frame.id,
        second_frame.id,
    }


def test_same_score_unknown_protocols_are_not_collapsed_to_first_frame() -> None:
    geometry_id = uuid4()
    first_protocol = _protocol("UNREGISTERED-FUNCTIONAL-A", "def2-SVP", software="gaussian")
    second_protocol = _protocol("UNREGISTERED-FUNCTIONAL-B", "def2-SVP", software="gaussian")
    first_frame = _frame(geometry_id, -100.0)
    second_frame = _frame(geometry_id, -101.0)

    composite = geometry_energy_composite(
        geometry_id,
        [
            GeometryEnergyCandidate(first_frame, first_protocol, None),
            GeometryEnergyCandidate(second_frame, second_protocol, None),
        ],
    )

    assert composite.view.electronic_selection_status == "ambiguous"
    assert composite.view.electronic_energy_hartree is None
    assert set(composite.view.electronic_candidate_frame_ids) == {
        first_frame.id,
        second_frame.id,
    }


def test_same_protocol_conflicting_values_are_ambiguous() -> None:
    geometry_id = uuid4()
    protocol = _protocol("B3LYP", "def2-SVP", software="gaussian")
    first_frame = _frame(geometry_id, -100.0)
    second_frame = _frame(geometry_id, -100.01)

    composite = geometry_energy_composite(
        geometry_id,
        [
            GeometryEnergyCandidate(first_frame, protocol, None),
            GeometryEnergyCandidate(second_frame, protocol, None),
        ],
    )

    assert composite.view.electronic_selection_status == "ambiguous"
    assert composite.view.electronic_energy_hartree is None


def test_ts_thermodynamic_only_composite_chooses_complete_lowest_gibbs_frame() -> None:
    geometry_id = uuid4()
    first_protocol = _protocol("B3LYP", "def2-SVP", software="gaussian")
    second_protocol = first_protocol.model_copy(update={"basis_set": "def2-TZVPP"})
    first_frame = _frame(geometry_id, -100.0)
    second_frame = _frame(geometry_id, -101.0)
    first_thermochemistry = ThermochemistryResult(
        temperature_kelvin=298.15,
        pressure_atm=1.0,
        enthalpy_hartree=-99.90,
        gibbs_free_energy_hartree=-99.95,
        entropy_cal_mol_k=10.0,
    )
    second_thermochemistry = ThermochemistryResult(
        temperature_kelvin=298.15,
        pressure_atm=1.0,
        enthalpy_hartree=-100.90,
        gibbs_free_energy_hartree=-100.95,
        entropy_cal_mol_k=11.0,
    )

    composite = geometry_energy_composites(
        [geometry_id],
        [
            (first_frame, first_protocol, first_thermochemistry),
            (second_frame, second_protocol, second_thermochemistry),
        ],
        thermodynamic_only_geometry_ids=[geometry_id],
    )[geometry_id]

    assert composite.thermodynamic_only is True
    assert composite.view.thermochemistry_selection_status == "selected"
    assert composite.view.thermochemistry_source_frame_id == second_frame.id
    assert composite.view.enthalpy_hartree == pytest.approx(-100.90)
    assert composite.view.gibbs_free_energy_hartree == pytest.approx(-100.95)
    assert composite.view.entropy_cal_mol_k == pytest.approx(11.0)


@pytest.mark.parametrize(
    "change",
    [
        {"entropy_model": "QRRHO"},
        {"entropy_model": None},
        {"frequency_scale_factor": 0.98},
        {"low_frequency_cutoff_cm1": 100.0},
        {"rotor_reference_frequency_cm1": 50.0},
        {"imaginary_frequency_cutoff_cm1": -20.0},
    ],
)
def test_thermal_assumptions_prevent_combining_and_minimizing_incompatible_results(change):
    geometry_id = uuid4()
    protocol = _protocol("B3LYP", "def2-SVP", software="gaussian")
    first = ThermochemistryResult(
        temperature_kelvin=298.15,
        pressure_atm=1.0,
        entropy_model="RRHO",
        frequency_scale_factor=1.0,
        enthalpy_hartree=-99.9,
        gibbs_free_energy_hartree=-99.95,
        thermal_enthalpy_correction_hartree=0.1,
        thermal_gibbs_correction_hartree=0.05,
        entropy_cal_mol_k=10.0,
    )
    second = first.model_copy(update=change)
    rows = [
        (_frame(geometry_id, -100.0), protocol, first),
        (_frame(geometry_id, -100.0), protocol, second),
    ]
    for ts_only in ((), (geometry_id,)):
        result = geometry_energy_composites(
            [geometry_id], rows, thermodynamic_only_geometry_ids=ts_only
        )[geometry_id]
        assert result.view.thermochemistry_selection_status == "ambiguous"
    separate = [
        geometry_energy_composite(geometry_id, [GeometryEnergyCandidate(*row)]) for row in rows
    ]
    assert separate[0].thermochemistry_level != separate[1].thermochemistry_level


def test_protocol_version_difference_is_equivalent_for_energy_selection() -> None:
    geometry_id = uuid4()
    first_protocol = _protocol("B3LYP", "def2-SVP", software="gaussian")
    second_protocol = first_protocol.model_copy(update={"qm_software_version": "different"})
    first_frame = _frame(geometry_id, -100.0)
    second_frame = _frame(geometry_id, -100.0)

    composite = geometry_energy_composite(
        geometry_id,
        [
            GeometryEnergyCandidate(first_frame, first_protocol, None),
            GeometryEnergyCandidate(second_frame, second_protocol, None),
        ],
    )

    assert composite.view.electronic_selection_status == "selected"
    assert composite.view.electronic_energy_hartree == pytest.approx(-100.0)


def test_derived_energies_are_quantized_after_float_arithmetic() -> None:
    assert _complete_sum([-78.123457, -0.000001]) == -78.123458


def test_protocol_level_view_is_empty_without_a_protocol() -> None:
    assert protocol_level_view(None) == []
