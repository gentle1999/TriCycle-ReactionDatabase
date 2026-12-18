"""MolOP/MolGR transition-state endpoint inference.

The upload service still owns when inference is invoked and how its result is
persisted.  This module owns only the chemistry-specific transformation from
one reconstructed MolOP frame to signed pre/post endpoints and evidence.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import numpy as np
from molop.io.base_models.ChemFileFrame import BaseCalcFrame
from molop.structure.ts_analysis import infer_possible_ts_endpoints
from rdkit import Chem

from tricycle_reaction_db.core.units import ANGSTROM, CM_INVERSE, magnitude_in
from tricycle_reaction_db.ingestion import (
    infer_molgr_stereochemistry_from_3d,
    serialize_molecule_smiles,
)
from tricycle_reaction_db.ingestion.molop import reconstruct_in_source_axes

from .artifact_upload_types import _FailedInference, _Inference, _SuccessfulInference
from .da_reaction_center import _CHARGED_ALKYNE, _sulfur_alkynes, has_da_center
from .ts_endpoint_fallback import (
    ENDPOINT_PROVENANCE_PROP,
    endpoint_provenance,
    openbabel_endpoint,
    strict_side_endpoint,
)

EndpointStereoInference = Callable[[Chem.Mol], Chem.Mol]
SignedEndpointInference = Callable[
    [BaseCalcFrame[Any], int],
    tuple[Chem.Mol, Chem.Mol, float, float],
]
MappedReactionSmiles = Callable[[Chem.Mol, Chem.Mol], str]


def mapped_reaction_smiles(reactant: Chem.Mol, product: Chem.Mol) -> str:
    reactant_atoms = [
        atom.GetAtomicNum()
        for atom in reactant.GetAtoms()  # type: ignore[no-untyped-call]
    ]
    product_atoms = [
        atom.GetAtomicNum()
        for atom in product.GetAtoms()  # type: ignore[no-untyped-call]
    ]
    if reactant_atoms != product_atoms:
        raise ValueError("MolOP TS endpoints do not preserve source atom order")

    sides: list[str] = []
    for endpoint in (reactant, product):
        mapped = Chem.Mol(endpoint)
        # The endpoint has already been assigned from its 3D conformer by
        # ``infer_endpoint_stereochemistry_from_3d``. This function is only a
        # one-way projection of that frozen graph; it must never infer stereo
        # again or let a SMILES traversal become a new source of truth.
        for prop_name in ("_smilesAtomOutputOrder", "_smilesBondOutputOrder"):
            if mapped.HasProp(prop_name):
                mapped.ClearProp(prop_name)
        for atom_index, atom in enumerate(mapped.GetAtoms()):  # type: ignore[no-untyped-call]
            atom.SetAtomMapNum(atom_index + 1)
        # MolGR owns the endpoint graph.  Sanitizing fragments here can erase
        # radical/electronic annotations before topology persistence. Keep the
        # endpoint's one trusted conformer through fragment extraction: RDKit
        # may retain BondStereo/BondDir values whose local atom order is no
        # longer sufficient to reconstruct the physical E/Z state after a
        # disconnected fragment is isolated.
        fragments = Chem.GetMolFrags(mapped, asMols=True, sanitizeFrags=False)
        serialized_fragments: list[str] = []
        for fragment in fragments:
            # Split while the endpoint conformer is still available, then
            # discard it only after the projection has completed. A failure is
            # propagated as an explicit inference failure; emitting a
            # non-isomeric reaction would silently lose trusted 3D stereo.
            # A terminal alkene can carry direction-only flags from MolOP's
            # source traversal even though RDKit correctly reports no E/Z
            # assignment. Those flags are not stereochemical evidence and
            # would make the SMILES writer emit arbitrary slash markers.
            has_assigned_e_z = any(
                bond.GetStereo() in {Chem.BondStereo.STEREOE, Chem.BondStereo.STEREOZ}
                for bond in fragment.GetBonds()
            )
            projection = Chem.Mol(fragment)
            if not has_assigned_e_z:
                for bond in projection.GetBonds():  # type: ignore[no-untyped-call]
                    bond.SetBondDir(Chem.BondDir.NONE)
            projection.RemoveAllConformers()
            serialized_fragments.append(
                serialize_molecule_smiles(
                    projection,
                    preserve_atom_maps=True,
                    all_hs_explicit=True,
                )
            )
        sides.append(".".join(sorted(serialized_fragments)))
    # Fragment order is not stable across MolOP endpoint reconstruction. Each
    # fragment is safely serialized and the strings are sorted above, so this
    # mapped reaction does not need to pass a metal-rich graph through RDKit's
    # reaction-template canonicalizer before topology persistence.
    return f"{sides[0]}>>{sides[1]}"


def infer_endpoint_stereochemistry_from_3d(endpoint: Chem.Mol) -> Chem.Mol:
    """Infer an endpoint's stereochemistry from its displaced 3D geometry."""

    return infer_molgr_stereochemistry_from_3d(endpoint)


def signed_ts_endpoints(
    frame: BaseCalcFrame[Any],
    vibration_position: int,
    *,
    infer_endpoint_stereochemistry: EndpointStereoInference = (
        infer_endpoint_stereochemistry_from_3d
    ),
    allow_openbabel_fallback: bool = False,
) -> tuple[Chem.Mol, Chem.Mol, float, float]:
    """Return MolOP's inferred pre/post-TS endpoints with signed displacements."""

    if frame.vibrations is None:
        raise ValueError("TS frame has no vibration mode")
    center = np.asarray(magnitude_in(frame.coords, ANGSTROM), dtype=np.float64)
    mode = np.asarray(
        magnitude_in(
            frame.vibrations[vibration_position].vibration_mode,
            ANGSTROM,
        ),
        dtype=np.float64,
    )
    mode_norm = float(np.sum(np.square(mode)))
    if (
        mode.shape != center.shape
        or center.shape != (len(frame.atoms), 3)
        or not np.isfinite(center).all()
        or not np.isfinite(mode).all()
        or mode_norm <= 0
    ):
        raise ValueError("TS imaginary mode does not match the source coordinates")

    def _signed_ratio(endpoint: Chem.Mol) -> float:
        if endpoint.GetNumConformers() != 1 or not endpoint.GetConformer().Is3D():
            raise ValueError("MolOP TS endpoint lost its 3D conformer")
        coordinates = np.asarray(
            endpoint.GetConformer().GetPositions(),
            dtype=np.float64,
        )
        if coordinates.shape != center.shape or not np.isfinite(coordinates).all():
            raise ValueError("MolOP TS endpoint coordinates are invalid")
        return float(np.sum((center - coordinates) * mode) / mode_norm)

    if allow_openbabel_fallback:
        endpoints = []
        ratios = []
        for direction in (-1, 1):
            try:
                endpoint = strict_side_endpoint(frame, direction)
                if (
                    endpoint.HasProp("_MolGRReconstructionStatus")
                    and endpoint.GetProp("_MolGRReconstructionStatus") == "suspicious_fallback"
                ):
                    raise ValueError("MolOP returned a suspicious fallback topology")
                if [
                    endpoint.GetAtomWithIdx(i).GetAtomicNum() for i in range(endpoint.GetNumAtoms())
                ] != list(frame.atoms):
                    raise ValueError("MolOP endpoint did not preserve source atom order")
                if sum(
                    endpoint.GetAtomWithIdx(i).GetFormalCharge()
                    for i in range(endpoint.GetNumAtoms())
                ) != int(frame.charge):
                    raise ValueError("MolOP endpoint formal charge differs from source charge")
                ratio = _signed_ratio(endpoint)
                if not np.isfinite(ratio) or ratio * direction <= 0:
                    raise ValueError("MolOP endpoint is on the wrong imaginary-mode side")
                endpoint = infer_endpoint_stereochemistry(endpoint)
            except (ValueError, RuntimeError) as error:
                endpoint = openbabel_endpoint(frame, center - direction * mode, strict_error=error)
                endpoint = infer_endpoint_stereochemistry(endpoint)
                ratio = float(direction)
            endpoints.append(endpoint)
            ratios.append(abs(ratio))
        return endpoints[0], endpoints[1], ratios[0], ratios[1]

    if isinstance(frame, BaseCalcFrame):

        def oriented_vibration(*, ratio: float, steps: int) -> list[Any]:
            candidates: list[Any] = frame.ts_vibration(ratio=ratio, steps=steps)
            for candidate in candidates:
                reconstruct_in_source_axes(candidate)
            return candidates

        reactant, product = infer_possible_ts_endpoints(
            frame, show_3D=True, vibration_runner=oriented_vibration
        )
    else:
        reactant, product = frame.possible_pre_post_ts(show_3D=True)

    negative_ratio = _signed_ratio(reactant)
    positive_ratio = _signed_ratio(product)
    if negative_ratio > positive_ratio:
        negative_ratio, positive_ratio = positive_ratio, negative_ratio
        reactant, product = product, reactant
    if negative_ratio >= 0 or positive_ratio <= 0:
        raise ValueError(
            "MolOP pre/post-TS endpoints do not bracket the TS center on the imaginary mode"
        )
    reactant = infer_endpoint_stereochemistry(reactant)
    product = infer_endpoint_stereochemistry(product)
    return reactant, product, abs(negative_ratio), positive_ratio


def _neutral_sulfur_alkyne(reactant: Chem.Mol, product: Chem.Mol, original: str) -> Chem.Mol:
    """Use the neutral alkyne only for the reacting, source-indexed DA center."""
    if "[S+:" not in original or "[C-:" not in original or not has_da_center(original):
        return reactant
    # Both endpoint arrays have already passed the source atom order check.
    pairs = _sulfur_alkynes(reactant, product, list(range(product.GetNumAtoms())))
    if not pairs:
        return reactant
    new_atoms = {
        i
        for bond in product.GetBonds()  # type: ignore[no-untyped-call]
        if reactant.GetBondBetweenAtoms(bond.GetBeginAtomIdx(), bond.GetEndAtomIdx()) is None
        for i in (bond.GetBeginAtomIdx(), bond.GetEndAtomIdx())
    }
    matches = [
        match
        for match in reactant.GetSubstructMatches(_CHARGED_ALKYNE)
        if match[1:3] in pairs and set(match[1:3]) <= new_atoms
    ]
    if len(matches) != 1:
        return reactant
    indices = matches[0]
    normalized = Chem.RWMol(reactant)
    for i in indices:
        atom = normalized.GetAtomWithIdx(i)
        if atom.GetNumRadicalElectrons() or atom.GetNumExplicitHs() or atom.GetIsAromatic():
            return reactant
        atom.SetFormalCharge(0)
    for i, j, order in zip(
        indices[:-1],
        indices[1:],
        (Chem.BondType.SINGLE, Chem.BondType.TRIPLE, Chem.BondType.SINGLE),
        strict=True,
    ):
        normalized.RemoveBond(i, j)
        normalized.AddBond(i, j, order)
    for i in (indices[0], indices[-1]):
        for bond in normalized.GetAtomWithIdx(i).GetBonds():
            if bond.GetBondDir() in (Chem.BondDir.ENDUPRIGHT, Chem.BondDir.ENDDOWNRIGHT):
                bond.SetBondDir(Chem.BondDir.NONE)
    normalized.UpdatePropertyCache(strict=False)
    Chem.GetSymmSSSR(normalized)
    provenance = endpoint_provenance(reactant)
    provenance["da_sulfur_alkyne"] = {
        "source_indices": list(indices),
        "original_mapped_reaction": original,
        "projection": "S-C#C-S",
    }
    normalized.SetProp(ENDPOINT_PROVENANCE_PROP, json.dumps(provenance))
    return normalized.GetMol()


def infer_ts_frame(
    frame: BaseCalcFrame[Any],
    fallback_index: int,
    *,
    signed_endpoints: SignedEndpointInference = signed_ts_endpoints,
    mapped_smiles: MappedReactionSmiles = mapped_reaction_smiles,
) -> _Inference | None:
    """Validate and infer one TS frame after its topology was reconstructed."""

    if frame.is_TS is not True:
        return None
    file_frame_index = frame.file_frame_index
    if file_frame_index is None:
        file_frame_index = fallback_index
    vibrations = frame.vibrations
    if vibrations is None or len(vibrations.imaginary_idxs) != 1:
        return None
    imaginary_position = vibrations.imaginary_idxs[0]
    imaginary_mode_index = (
        vibrations.mode_indices[imaginary_position]
        if vibrations.mode_indices
        else imaginary_position
    )
    frequency = vibrations[imaginary_position].frequency
    if frequency is None:
        return None
    frequency_cm1 = float(magnitude_in(frequency, CM_INVERSE))
    try:
        (
            negative_endpoint,
            positive_endpoint,
            negative_displacement_ratio,
            positive_displacement_ratio,
        ) = signed_endpoints(frame, imaginary_position)
        if any(
            endpoint.HasProp("_MolGRReconstructionStatus")
            and endpoint.GetProp("_MolGRReconstructionStatus") == "suspicious_fallback"
            for endpoint in (negative_endpoint, positive_endpoint)
        ):
            return _FailedInference(
                file_frame_index=file_frame_index,
                imaginary_mode_index=imaginary_mode_index,
                imaginary_frequency_cm1=frequency_cm1,
                error_code="ts_topology_untrusted",
                error_message=("MolOP returned a suspicious fallback topology for a TS endpoint"),
            )
        reactant, product = sorted(
            (negative_endpoint, positive_endpoint),
            key=lambda endpoint: len(Chem.GetMolFrags(endpoint)),
            reverse=True,
        )
        for endpoint in (negative_endpoint, positive_endpoint, reactant, product):
            endpoint_atoms = [
                atom.GetAtomicNum()
                for atom in endpoint.GetAtoms()  # type: ignore[no-untyped-call]
            ]
            if endpoint_atoms != frame.atoms:
                raise ValueError("MolOP TS endpoint atom order differs from the TS source frame")
        smiles = mapped_smiles(reactant, product)
        neutral = _neutral_sulfur_alkyne(reactant, product, smiles)
        if neutral is not reactant:
            smiles = mapped_smiles(neutral, product)
            if reactant is negative_endpoint:
                negative_endpoint = neutral
            else:
                positive_endpoint = neutral
        return _SuccessfulInference(
            file_frame_index=file_frame_index,
            imaginary_mode_index=imaginary_mode_index,
            imaginary_frequency_cm1=frequency_cm1,
            reaction_smiles=smiles,
            negative_endpoint=negative_endpoint,
            positive_endpoint=positive_endpoint,
            negative_displacement_ratio=negative_displacement_ratio,
            positive_displacement_ratio=positive_displacement_ratio,
            charge=int(frame.charge),
            multiplicity=int(frame.multiplicity),
        )
    except Exception as error:
        error_code = getattr(error, "error_code", "ts_endpoint_inference_failed")
        error_metadata = None
        evidence = getattr(error, "evidence", None)
        if callable(evidence):
            candidate = evidence()
            if isinstance(candidate, dict):
                error_metadata = candidate
        return _FailedInference(
            file_frame_index=file_frame_index,
            imaginary_mode_index=imaginary_mode_index,
            imaginary_frequency_cm1=frequency_cm1,
            error_code=error_code,
            error_message=str(error) or type(error).__name__,
            error_metadata=error_metadata,
        )


__all__ = [
    "infer_endpoint_stereochemistry_from_3d",
    "infer_ts_frame",
    "mapped_reaction_smiles",
    "signed_ts_endpoints",
]
