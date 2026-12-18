"""Reconcile project topology lifecycle with visible conformers and reaction links."""

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session


@dataclass(frozen=True)
class TopologyRetirementAudit:
    scanned: int
    retired: int
    restored: int
    next_cursor: UUID | None


# 0036 enforces project ownership on the FK paths below. Include both abstract
# and concrete participants, either TS endpoint, and every bound path node.
# Keep these probes correlated: hashing an entire reaction table per small
# page would make the maintenance cost depend on the whole database.
_IN_USE = """
    EXISTS (SELECT FROM topology_geometry_count c
            WHERE c.topology_id = t.id AND c.geometry_count > 0 OFFSET 0)
    OR EXISTS (SELECT FROM logical_reaction_participant p
               WHERE p.topology_id = t.id OFFSET 0)
    OR EXISTS (SELECT FROM logical_participant_concrete_topology c
               WHERE c.concrete_topology_id = t.id OFFSET 0)
    OR EXISTS (SELECT FROM mapped_reaction_participant m
               WHERE m.concrete_topology_id = t.id OFFSET 0)
    OR EXISTS (SELECT FROM transition_state_endpoint e
               JOIN transition_state_inference i USING (calculation_frame_id)
               WHERE e.topology_id = t.id AND i.status = 'succeeded' OFFSET 0)
    OR EXISTS (SELECT FROM geometry g
               JOIN mapped_reaction_node_geometry b ON b.geometry_id = g.id
               WHERE g.topology_id = t.id OFFSET 0)
"""


def reconcile_topology_retirement(
    session: Session,
    *,
    after_id: UUID | None = None,
    batch_size: int = 512,
    grace_seconds: int = 60,
) -> TopologyRetirementAudit:
    """Check one UUID page, leaving commit and cursor advancement to the caller."""
    if batch_size < 1 or grace_seconds < 0:
        raise ValueError("batch_size must be positive and grace_seconds nonnegative")
    cursor = "AND t.id > :after_id" if after_id is not None else ""
    page = session.execute(
        text(f"""
            SELECT t.id, t.retired_at IS NOT NULL AS retired, ({_IN_USE}) AS in_use
            FROM molecular_topology t
            WHERE t.project_id IS NOT NULL {cursor}
              AND (t.retired_at IS NOT NULL
                   OR t.created_at <= statement_timestamp() - make_interval(secs => :grace))
            ORDER BY t.id LIMIT :batch_size
        """),
        {"after_id": after_id, "grace": grace_seconds, "batch_size": batch_size},
    ).all()
    next_cursor = page[-1].id if len(page) == batch_size else None
    # Leave healthy topologies unlocked. Skip rows held by imports or another
    # worker; any skipped records will be revisited on the next pass.
    candidates = [row.id for row in page if row.retired == row.in_use]
    if not candidates:
        return TopologyRetirementAudit(len(page), 0, 0, next_cursor)
    locked = (
        session.execute(
            text("""
            SELECT id FROM molecular_topology WHERE id = ANY(:ids)
            ORDER BY id FOR UPDATE SKIP LOCKED
        """),
            {"ids": candidates},
        )
        .scalars()
        .all()
    )
    if not locked:
        return TopologyRetirementAudit(len(page), 0, 0, next_cursor)
    # A fresh READ COMMITTED snapshot after locking sees newly committed links.
    # Future links take KEY SHARE in 0078 and reactivate before their commit.
    changes = (
        session.execute(
            text(f"""
            UPDATE molecular_topology t
            SET retired_at = CASE WHEN t.retired_at IS NULL THEN statement_timestamp() END
            WHERE t.id = ANY(:ids) AND (t.retired_at IS NOT NULL) = ({_IN_USE})
            RETURNING t.retired_at IS NOT NULL
        """),
            {"ids": list(locked)},
        )
        .scalars()
        .all()
    )
    retired = sum(changes)
    return TopologyRetirementAudit(len(page), retired, len(changes) - retired, next_cursor)
