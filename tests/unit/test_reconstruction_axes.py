import numpy as np
import pytest
from molop.io.base_models.Molecule import Molecule

from tricycle_reaction_db.ingestion.molop import reconstruct_in_source_axes
from tricycle_reaction_db.ingestion.reconstruction_axes import reconstruction_coordinates


def test_first_three_atoms_define_a_proper_rigid_frame() -> None:
    xyz = np.array([[2, 3, 4], [2, 5, 4], [2, 4, 7], [1, 3, 4]], dtype=float)
    fixed = reconstruction_coordinates(xyz)
    np.testing.assert_allclose(fixed, [[0, 0, 0], [2, 0, 0], [1, 3, 0], [0, 0, -1]])
    rotation, _ = np.linalg.qr(np.random.default_rng(0).normal(size=(3, 3)))
    assert np.linalg.det(rotation) > 0
    np.testing.assert_allclose(reconstruction_coordinates(xyz @ rotation + 43), fixed, atol=1e-12)
    assert reconstruction_coordinates(-xyz)[3, 2] == 1


@pytest.mark.parametrize(
    "points",
    [
        [[1, 1, 1]],
        [[1, 1, 1], [2, 2, 2]],
        [[1, 1, 1], [1, 1, 1], [2, 2, 2], [2, 3, 4]],
        [[0, 0, 0], [0, 1, 0], [0, 2, 0], [0, 0, 1], [1, 0, 0]],
    ],
)
def test_degenerate_anchors_preserve_pairwise_geometry(points: list[list[int]]) -> None:
    xyz = np.array(points, dtype=float)
    fixed = reconstruction_coordinates(xyz)
    assert np.isfinite(fixed).all()
    np.testing.assert_allclose(fixed[0], 0)
    np.testing.assert_allclose(fixed @ fixed.T, (xyz - xyz[0]) @ (xyz - xyz[0]).T, atol=1e-13)


def test_molop_cache_and_coordinates_stay_in_source_frame() -> None:
    xyz = np.array([[2.0, 1.0, 3.0], [2.0, 2.0, 3.0], [2.9, 0.87, 3.0]])
    frame = Molecule.from_coords(["O", "H", "H"], xyz)
    graph = reconstruct_in_source_axes(frame)
    assert graph is not None and graph.GetNumBonds() == 2
    np.testing.assert_array_equal(graph.GetConformer().GetPositions(), xyz)
    np.testing.assert_array_equal(frame.coords.m, xyz)
    cached = frame.rdmol
    assert cached is not None
    np.testing.assert_array_equal(cached.GetConformer().GetPositions(), xyz)
    assert frame.source_to_topology_atom_permutation == [0, 1, 2]


def test_invalid_coordinates_fail_closed() -> None:
    with pytest.raises(ValueError):
        reconstruction_coordinates([[0, 0, np.nan]])
