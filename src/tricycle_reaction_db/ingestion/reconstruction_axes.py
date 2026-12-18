"""Source-order rigid frame for geometry-only molecular graph reconstruction."""

import numpy as np
import numpy.typing as npt

AXES_POLICY = "first-three-right-handed-v1"
# Keep axes stable at the six-decimal precision of printed QM coordinates.
_MIN_AXIS_ANGSTROM = 1.0e-5


def reconstruction_coordinates(coordinates: npt.ArrayLike) -> npt.NDArray[np.float64]:
    """Place atom 1 at the origin, atom 2 on +X, atom 3 in the positive XY half-plane.

    For coincident or collinear anchors take the next usable atom in source order.
    Linear systems use the least aligned laboratory axis to complete the basis.
    Never reorder atoms, rescale distances, or reflect the source geometry.
    """
    xyz = np.asarray(coordinates, dtype=np.float64)
    if xyz.ndim != 2 or xyz.shape[1] != 3 or not len(xyz) or not np.isfinite(xyz).all():
        raise ValueError("Expected finite, nonempty N by 3 Cartesian coordinates")
    shifted: npt.NDArray[np.float64] = xyz - xyz[0]
    norms = np.linalg.norm(shifted, axis=1)
    nonzero = np.flatnonzero(norms > _MIN_AXIS_ANGSTROM)
    if not nonzero.size:
        return shifted
    second = int(nonzero[0])
    x = shifted[second] / norms[second]
    normals = np.cross(x, shifted)
    usable = np.flatnonzero(np.linalg.norm(normals, axis=1) > _MIN_AXIS_ANGSTROM)
    normal = normals[usable[0]] if usable.size else np.cross(x, np.eye(3)[np.argmin(np.abs(x))])
    z = normal / np.linalg.norm(normal)
    y = np.cross(z, x)
    result: npt.NDArray[np.float64] = shifted @ np.column_stack((x, y, z))
    result[second, 1:] = 0.0
    if usable.size:
        result[usable[0], 2] = 0.0
    return result
