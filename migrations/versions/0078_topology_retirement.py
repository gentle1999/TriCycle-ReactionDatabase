"""Allow the maintenance worker to retire unused project topologies reversibly."""

from alembic import op

revision = "0078_topology_retirement"
down_revision = "0077_topology_geometry_counts"
branch_labels = None
depends_on = None


# A graph can be reused by hash long after retirement. Wake it in the same
# transaction as new evidence, including bulk imports and artifact restoration.
_LINKS = {
    "topology_geometry_count": ("geometry_count", "NEW.geometry_count > 0"),
    "logical_reaction_participant": ("topology_id", None),
    "logical_participant_concrete_topology": ("concrete_topology_id", None),
    "mapped_reaction_participant": ("concrete_topology_id", "NEW.concrete_topology_id IS NOT NULL"),
    "mapped_reaction_node_geometry": ("geometry_id", None),
    "transition_state_endpoint": ("topology_id, calculation_frame_id", None),
    "transition_state_inference": ("status, calculation_frame_id", "NEW.status = 'succeeded'"),
}


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("ALTER TABLE molecular_topology ADD COLUMN retired_at timestamptz")
    op.execute(
        """
        CREATE FUNCTION reactivate_topology(k uuid) RETURNS void LANGUAGE plpgsql AS $$
        DECLARE retired timestamptz;
        BEGIN
            -- Serialize with the worker's FOR UPDATE, including indirect references
            -- that do not acquire a foreign-key lock on the topology themselves.
            SELECT retired_at INTO retired FROM molecular_topology WHERE id = k FOR KEY SHARE;
            IF retired IS NOT NULL THEN
                UPDATE molecular_topology SET retired_at = NULL
                WHERE id = k AND retired_at IS NOT NULL;
            END IF;
        END $$;
        """
    )
    op.execute(
        """
        CREATE FUNCTION reactivate_linked_topology() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            CASE TG_TABLE_NAME
            WHEN 'topology_geometry_count' THEN
                -- Changes to an already visible topology need no additional row lock.
                IF TG_OP = 'INSERT' OR OLD.geometry_count = 0 THEN
                    PERFORM reactivate_topology(NEW.topology_id);
                END IF;
            WHEN 'logical_participant_concrete_topology', 'mapped_reaction_participant' THEN
                PERFORM reactivate_topology(NEW.concrete_topology_id);
            WHEN 'mapped_reaction_node_geometry' THEN
                PERFORM reactivate_topology(g.topology_id) FROM geometry g
                WHERE g.id = NEW.geometry_id;
            WHEN 'geometry' THEN
                IF EXISTS (SELECT FROM mapped_reaction_node_geometry WHERE geometry_id = NEW.id)
                THEN PERFORM reactivate_topology(NEW.topology_id);
                END IF;
            WHEN 'transition_state_endpoint' THEN
                IF EXISTS (SELECT FROM transition_state_inference
                           WHERE calculation_frame_id = NEW.calculation_frame_id
                             AND status = 'succeeded')
                THEN PERFORM reactivate_topology(NEW.topology_id);
                END IF;
            WHEN 'transition_state_inference' THEN
                PERFORM reactivate_topology(e.topology_id) FROM transition_state_endpoint e
                WHERE e.calculation_frame_id = NEW.calculation_frame_id;
            ELSE
                PERFORM reactivate_topology(NEW.topology_id);
            END CASE;
            RETURN NULL;
        END $$;
        """
    )
    for table, (columns, condition) in _LINKS.items():
        when = f"WHEN ({condition})" if condition else ""
        op.execute(
            f"CREATE TRIGGER reactivate_linked_topology AFTER INSERT OR UPDATE OF {columns} "
            f"ON {table} FOR EACH ROW {when} EXECUTE FUNCTION reactivate_linked_topology()"
        )
    op.execute(
        """
        CREATE TRIGGER reactivate_linked_topology AFTER UPDATE OF topology_id ON geometry
        FOR EACH ROW WHEN (OLD.topology_id IS DISTINCT FROM NEW.topology_id)
        EXECUTE FUNCTION reactivate_linked_topology()
        """
    )


def downgrade() -> None:
    for table in (*_LINKS, "geometry"):
        op.execute(f"DROP TRIGGER reactivate_linked_topology ON {table}")
    op.execute("DROP FUNCTION reactivate_linked_topology()")
    op.execute("DROP FUNCTION reactivate_topology(uuid)")
    op.execute("ALTER TABLE molecular_topology DROP COLUMN retired_at")
