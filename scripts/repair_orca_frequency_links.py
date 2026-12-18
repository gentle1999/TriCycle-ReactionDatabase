"""Relink reviewed ORCA single points to Gaussian frequency frames, then refresh profiles.

Supply a JSON list of {"orca": "<SHA-256>", "gaussian": "<SHA-256>"} pairs from
the job receipts. By default the entire transaction is exercised and rolled back.
"""

import argparse
import json
from pathlib import Path
from typing import Any, cast
from uuid import UUID

from sqlalchemy import create_engine, text
from sqlalchemy.orm import undefer
from sqlmodel import Session, col, select

from tricycle_reaction_db.application.services.mapped_reaction_thermodynamics_persistence import (
    refresh_mapped_reactions_thermodynamics,
)
from tricycle_reaction_db.application.services.molecular_geometry import (
    _geometry_projection_from_entity,
    _internal_coordinate_arrays_equivalent,
    _internal_coordinate_projection,
    _topology_order_coordinates,
    _verified_alignment,
)
from tricycle_reaction_db.core.chemistry_config import GEOMETRY_MATCH_POLICY_VERSION
from tricycle_reaction_db.core.config import get_settings
from tricycle_reaction_db.db.models import CalculationFrame, Geometry, MappedReaction
from tricycle_reaction_db.domain.enums import GeometryAssignmentKind
from tricycle_reaction_db.domain.internal_coordinates import internal_coordinates_from_cartesian


def _frame(session: Session, project: UUID, digest: str, source: str) -> CalculationFrame:
    frame_id = (
        session.connection()
        .execute(
            text("""
        SELECT f.id FROM artifact_file a
        JOIN parse_revision p ON p.artifact_file_id = a.id
        JOIN calculation_frame f ON f.parse_revision_id = p.id
        WHERE a.project_id = :project AND a.content_sha256 = :digest
          AND a.storage_status = 'available' AND p.status = 'succeeded'
          AND p.source_format = :source
          AND (:source = 'orca_output' OR f.frequency_count > 0)
        FOR UPDATE OF f
    """),
            {"project": project, "digest": digest, "source": source},
        )
        .scalar_one()
    )
    return session.exec(
        select(CalculationFrame)
        .options(undefer(cast(Any, CalculationFrame.observed_coordinates)))
        .where(CalculationFrame.id == frame_id)
    ).one()


def repair(session: Session, project: UUID, pairs: list[dict[str, str]]) -> dict[str, object]:
    connection = session.connection()
    connection.execute(text("SET LOCAL lock_timeout = '5s'"))
    changes = []
    geometry_ids: set[UUID] = set()
    for pair in pairs:
        frame = _frame(session, project, pair["orca"], "orca_output")
        freq = _frame(session, project, pair["gaussian"], "gaussian_log")
        if frame.geometry_id == freq.geometry_id:
            continue
        old, target = (
            session.exec(
                select(Geometry)
                .where(Geometry.id == geometry_id, Geometry.project_id == project)
                .with_for_update()
            ).one()
            for geometry_id in (frame.geometry_id, freq.geometry_id)
        )
        if (
            old.topology_id != target.topology_id
            or old.canonicalization_version != target.canonicalization_version
            or len({(r.charge, r.multiplicity) for r in (old, target, frame, freq)}) != 1
            or frame.frequency_count
            or frame.selected_energy_hartree is None
            or frame.coordinate_decimal_places is None
            or frame.coordinate_decimal_places < 6
        ):
            raise ValueError(f"Unexpected single-point evidence for {frame.id}")
        evidence = connection.execute(
            text("""
            SELECT geometry_id, has_frequency_data FROM project_geometry_catalog
            WHERE project_id = :project AND geometry_id IN (:old, :target)
        """),
            {"project": project, "old": old.id, "target": target.id},
        )
        if dict(evidence.tuples().all()) != {old.id: False, target.id: True}:
            raise ValueError(f"Unexpected frequency evidence for {frame.id}")

        # Re-evaluate the observation, not its previous geometry representative.
        indices = frame.observed_to_geometry_atom_indices
        if sorted(indices) != list(range(target.atom_count)):
            raise ValueError(f"Invalid atom mapping for {frame.id}")
        xyz = _topology_order_coordinates(frame.observed_coordinates, indices)
        internal = internal_coordinates_from_cartesian(
            [atom.GetSymbol() for atom in target.mol.GetAtoms()],  # type: ignore[no-untyped-call]
            xyz,
        )
        projection = _geometry_projection_from_entity(target)
        if projection is None or not _internal_coordinate_arrays_equivalent(
            *projection,
            target.minimum_coordinate_decimal_places,
            *_internal_coordinate_projection(internal),
            frame.coordinate_decimal_places,
        ):
            raise ValueError(f"Internal coordinates differ for {frame.id}")
        alignment = _verified_alignment(xyz, target, frame.coordinate_decimal_places)
        if alignment is None:
            raise ValueError(f"Cartesian coordinates differ for {frame.id}")
        rmsd, maximum, transform = alignment
        changes.append(
            {
                "pair": pair,
                "frame_id": frame.id,
                "frequency_frame_id": freq.id,
                "previous_geometry_id": old.id,
                "geometry_id": target.id,
                "previous_kind": frame.geometry_assignment_kind,
                "previous_transform": frame.observed_to_geometry_transform,
                "previous_rmsd": frame.geometry_assignment_rmsd_angstrom,
                "previous_max_abs": frame.geometry_assignment_max_abs_angstrom,
                "previous_policy": frame.geometry_assignment_policy_version,
                "previous_minimum_places": target.minimum_coordinate_decimal_places,
                "rmsd_angstrom": rmsd,
                "max_abs_angstrom": maximum,
            }
        )
        geometry_ids.update((frame.geometry_id, freq.geometry_id))
        frame.geometry_id = freq.geometry_id
        frame.geometry_assignment_kind = GeometryAssignmentKind.MATCHED_EXISTING_GEOMETRY
        frame.geometry_assignment_policy_version = GEOMETRY_MATCH_POLICY_VERSION
        frame.geometry_assignment_rmsd_angstrom = rmsd
        frame.geometry_assignment_max_abs_angstrom = maximum
        frame.observed_to_geometry_transform = list(transform)
        target.minimum_coordinate_decimal_places = min(
            target.minimum_coordinate_decimal_places
            if target.minimum_coordinate_decimal_places is not None
            else 18,
            frame.coordinate_decimal_places,
        )
    session.flush()
    reaction_ids = (
        connection.execute(
            text("""
        SELECT DISTINCT n.mapped_reaction_id FROM mapped_reaction_node_geometry b
        JOIN mapped_reaction_node n ON n.id = b.mapped_reaction_node_id
        WHERE b.geometry_id = ANY(CAST(:ids AS uuid[]))
    """),
            {"ids": list(geometry_ids)},
        )
        .scalars()
        .all()
    )
    reactions = session.exec(
        select(MappedReaction)
        .where(col(MappedReaction.id).in_(reaction_ids), MappedReaction.project_id == project)
        .order_by(col(MappedReaction.id))
        .with_for_update()
    ).all()
    if len(reactions) != len(reaction_ids):
        raise ValueError("Cross-project reaction binding")
    results = refresh_mapped_reactions_thermodynamics(session, reactions)
    return {
        "project_id": project,
        "changes": changes,
        "reaction_ids": reaction_ids,
        "profiles": sum(len(r.profiles) for r in results),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-id", type=UUID, required=True)
    parser.add_argument("--pairs", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    pairs = json.loads(args.pairs.read_text())
    if not pairs or len({pair["orca"] for pair in pairs}) != len(pairs):
        parser.error("Provide distinct ORCA artefacts")
    engine = create_engine(get_settings().runtime.database_url)
    with Session(engine) as session:
        report = repair(session, args.project_id, pairs)
        with args.report.open("x") as output:
            json.dump(dict(report, apply=args.apply), output, default=str, indent=2)
        if args.apply:
            session.commit()
        else:
            session.rollback()
    print(f"{'Applied' if args.apply else 'Rolled back'} • {args.report}")


if __name__ == "__main__":
    main()
