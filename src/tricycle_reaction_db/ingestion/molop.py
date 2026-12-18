"""Stable adapter from public MolOP frame fields to ingestion DTOs."""

from importlib.metadata import version
from typing import Any, Literal

import numpy as np
from molgr.config import CONFIG as MOLGR_CONFIG
from molop.config import molopconfig
from molop.io.base_models.ChemFileFrame import BaseCalcFrame
from molop.io.base_models.Molecule import Molecule
from rdkit import Chem

from tricycle_reaction_db.application.dtos.chemistry import (
    NormalizedMoleculeRecord,
)
from tricycle_reaction_db.core.units import ANGSTROM, magnitude_in
from tricycle_reaction_db.ingestion.normalization import (
    normalize_molecule,
    normalize_molgr_stereochemistry,
)
from tricycle_reaction_db.ingestion.reconstruction_axes import (
    AXES_POLICY,
    reconstruction_coordinates,
)

MOLOP_VERSION = version("molop")
MOLGR_VERSION = version("molgr")
MOLECULAR_GRAPH_RECONSTRUCTION_FAILURE_POLICY: Literal["return_suspicious"] = "return_suspicious"


def configure_molecular_graph_reconstruction(*, allow_native_parallel: bool = False) -> None:
    """Keep calculation frames when MolGR can only return an untrusted topology.

    MolOP 0.2.9 reads the policy from its own process-global ``molopconfig`` and
    applies it to the shared MolGR config; set both so the ``suspicious_fallback``
    frames keep flowing into the TS inference gate.
    """

    # ProcessPoolExecutor pickles normalized records and endpoint MOLs. RDKit's
    # default pickle omits atom properties, including MolGR metal spin evidence.
    Chem.SetDefaultPickleProperties(Chem.PropertyPickleOptions.AllProps)
    molopconfig.reconstruction_failure_policy = MOLECULAR_GRAPH_RECONSTRUCTION_FAILURE_POLICY
    molopconfig.apply_molgr_reconstruction_policy()
    cpp_backend = MOLGR_CONFIG.cpp_backend
    if allow_native_parallel:
        # Parent-process prewarming is the outermost MolGR boundary. Let its
        # native batch scheduler flatten all frame reconstructions across cores.
        cpp_backend.max_threads = None
        cpp_backend.enable_target_bucket_parallelism = True
        cpp_backend.target_bucket_parallel_max_threads = None
    else:
        # MolGR may enter native OpenMP/thread pools from each MolOP worker. The
        # ingestion process already owns the outer process pool, so nested native
        # parallelism causes oversubscription and can crash with BrokenProcessPool.
        cpp_backend.max_threads = 1
        cpp_backend.enable_target_bucket_parallelism = False
        cpp_backend.target_bucket_parallel_max_threads = 1
    cpp_backend.enable_candidate_scoring_parallelism = False
    MOLGR_CONFIG.interface.reconstruction_failure_policy = (
        MOLECULAR_GRAPH_RECONSTRUCTION_FAILURE_POLICY
    )


def reconstruct_in_source_axes(frame: Molecule) -> Chem.Mol | None:
    """Infer a graph in canonical axes and return the original Cartesian conformer.

    Leave explicitly supplied bonds and failed reconstructions alone. Only the
    detached XYZ passed to MolGR changes. MolOP's result hook keeps its cache,
    electron labels, source permutation and reconstruction status consistent.
    """
    status = frame.topology_reconstruction_status
    if status in {"provided", "failed", "suspicious_fallback"} or (
        frame.bonds and status != "succeeded"
    ):
        supplied: Chem.Mol | None = frame.rdmol
        return supplied
    if status == "succeeded":
        cached: Chem.Mol | None = frame.rdmol
        if cached is not None and cached.HasProp("_tricycle_reconstruction_axes"):
            return cached
    original = np.asarray(magnitude_in(frame.coords, ANGSTROM), dtype=np.float64)
    local = Molecule.from_coords(
        frame.atom_symbols, reconstruction_coordinates(original), frame.charge, frame.multiplicity
    )
    local.topology_reconstruction_backend = frame.topology_reconstruction_backend
    local.topology_reconstruction_failure_policy = frame.topology_reconstruction_failure_policy
    local.topology_make_dative_bonds = frame.topology_make_dative_bonds
    local.topology_make_stereochemistry = frame.topology_make_stereochemistry
    graph: Chem.Mol | None = local.rdmol
    if graph is not None:
        if graph.GetNumConformers() != 1 or [
            atom.GetAtomicNum()
            for atom in graph.GetAtoms()  # type: ignore[no-untyped-call]
        ] != list(frame.atoms):
            raise ValueError("MolGR did not preserve the source atoms and conformer")
        graph.GetConformer().SetPositions(original)
        graph.SetProp("_tricycle_reconstruction_axes", AXES_POLICY)
    frame.topology_reconstruction_backend = local.topology_reconstruction_backend
    frame.topology_reconstruction_failure_policy = local.topology_reconstruction_failure_policy
    frame.topology_make_dative_bonds = local.topology_make_dative_bonds
    frame.topology_make_stereochemistry = local.topology_make_stereochemistry
    frame.topology_reconstruction_config_sha256 = local.topology_reconstruction_config_sha256
    frame.topology_reconstruction_diagnostics = local.topology_reconstruction_diagnostics
    frame._apply_reconstruction_result(graph)
    return graph


def normalize_molop_frame(frame: BaseCalcFrame[Any]) -> NormalizedMoleculeRecord:
    """Normalize a MolOP calculation frame while preserving observed coordinates."""

    rdmol = reconstruct_in_source_axes(frame)
    if not isinstance(rdmol, Chem.Mol):
        raise ValueError("MolOP frame does not provide a reconstructed RDKit molecule")
    if [atom.GetAtomicNum() for atom in rdmol.GetAtoms()] != list(frame.atoms):  # type: ignore[no-untyped-call]
        raise ValueError(
            "reconstructed graph must preserve the complete source atom inventory/order"
        )
    reconstruction_status = getattr(
        frame.topology_reconstruction_status,
        "value",
        frame.topology_reconstruction_status,
    )
    coordinates = magnitude_in(frame.coords, ANGSTROM)
    mol = normalize_molgr_stereochemistry(
        rdmol,
        trust_source_stereochemistry=reconstruction_status != "suspicious_fallback",
        source_coordinates=coordinates,
    )
    reconstruction_backend = frame.topology_reconstruction_backend or "unknown"
    return normalize_molecule(
        mol,
        coordinates,
        charge=frame.charge,
        multiplicity=frame.multiplicity,
        reconstruction_method=f"molgr/{reconstruction_backend}",
        reconstruction_version=MOLGR_VERSION,
        reconstruction_metadata={
            "molop_version": MOLOP_VERSION,
            "molgr_backend": reconstruction_backend,
            "molgr_config_sha256": frame.topology_reconstruction_config_sha256,
            "molgr_status": reconstruction_status,
            "reconstruction_axes": (
                AXES_POLICY if rdmol.HasProp("_tricycle_reconstruction_axes") else "source"
            ),
            "make_dative_bonds": frame.topology_make_dative_bonds,
            "qm_software": frame.qm_software,
            "qm_software_version": frame.qm_software_version,
        },
    )


__all__ = [
    "configure_molecular_graph_reconstruction",
    "MOLECULAR_GRAPH_RECONSTRUCTION_FAILURE_POLICY",
    "normalize_molop_frame",
    "reconstruct_in_source_axes",
]
