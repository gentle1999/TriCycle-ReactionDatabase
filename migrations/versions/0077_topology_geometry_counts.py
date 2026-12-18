"""Maintain topology counts from visible geometry membership, not frame counts."""

from alembic import op

revision = "0077_topology_geometry_counts"
down_revision = "0076_frequency_evidence"
branch_labels = None
depends_on = None


def _catalog_trigger(event: str) -> None:
    references = []
    changes = []
    if event != "INSERT":
        references.append("OLD TABLE AS old_rows")
        changes.append(
            "SELECT project_id, geometry_id, -1 AS n, -has_thermodynamic_property::int AS t "
            "FROM old_rows"
        )
    if event != "DELETE":
        references.append("NEW TABLE AS new_rows")
        changes.append(
            "SELECT project_id, geometry_id, 1 AS n, has_thermodynamic_property::int AS t "
            "FROM new_rows"
        )
    name = "sync_topology_counts_" + event.lower()
    # Cancel unchanged membership before touching geometry. A new frame or
    # spectrum usually changes neither of the two counts. Lock in topology order.
    op.execute(
        f"""
        CREATE FUNCTION {name}() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE delta record;
        BEGIN
            FOR delta IN
                WITH changes AS ({" UNION ALL ".join(changes)}),
                affected AS (
                    SELECT project_id, geometry_id, sum(n) AS n, sum(t) AS t
                    FROM changes GROUP BY project_id, geometry_id
                    HAVING sum(n) <> 0 OR sum(t) <> 0
                )
                SELECT g.topology_id, sum(a.n)::bigint AS n, sum(a.t)::bigint AS t
                FROM affected a JOIN geometry g
                  ON g.project_id = a.project_id AND g.id = a.geometry_id
                GROUP BY g.topology_id ORDER BY g.topology_id
            LOOP
                PERFORM apply_topology_count_delta(delta.topology_id, delta.n, delta.t);
            END LOOP;
            RETURN NULL;
        END $$;
        """
    )
    op.execute(
        f"""
        CREATE TRIGGER {name} AFTER {event} ON project_geometry_catalog
        REFERENCING {" ".join(references)} FOR EACH STATEMENT EXECUTE FUNCTION {name}()
        """
    )


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(
        """
        CREATE TABLE topology_geometry_count (
            topology_id uuid PRIMARY KEY REFERENCES molecular_topology(id) ON DELETE CASCADE,
            geometry_count bigint NOT NULL,
            thermodynamic_geometry_count bigint NOT NULL,
            CONSTRAINT ck_topology_geometry_count_range
                CHECK (thermodynamic_geometry_count BETWEEN 0 AND geometry_count)
        )
        """
    )
    op.execute(
        """
        CREATE FUNCTION apply_topology_count_delta(k uuid, n bigint, t bigint)
        RETURNS void LANGUAGE plpgsql AS $$
        BEGIN
            IF n > 0 AND t >= 0 THEN
                INSERT INTO topology_geometry_count AS counts VALUES (k, n, t)
                ON CONFLICT (topology_id) DO UPDATE SET
                    geometry_count = counts.geometry_count + n,
                    thermodynamic_geometry_count = counts.thermodynamic_geometry_count + t;
            ELSIF n <> 0 OR t <> 0 THEN
                UPDATE topology_geometry_count
                SET geometry_count = geometry_count + n,
                    thermodynamic_geometry_count = thermodynamic_geometry_count + t
                WHERE topology_id = k;
                IF NOT FOUND THEN
                    RAISE EXCEPTION 'Missing topology geometry counts for %', k;
                END IF;
            END IF;
        END $$;
        """
    )
    # Geometry ownership is immutable. A reassignment within a project can
    # move an already-visible geometry without changing its catalog row.
    op.execute(
        """
        CREATE FUNCTION move_topology_geometry_count() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE thermal bigint;
        BEGIN
            IF TG_OP = 'UPDATE' AND OLD.topology_id = NEW.topology_id THEN
                RETURN NULL;
            END IF;
            SELECT has_thermodynamic_property::int INTO thermal
            FROM project_geometry_catalog
            WHERE project_id = OLD.project_id AND geometry_id = OLD.id;
            IF FOUND THEN
                PERFORM apply_topology_count_delta(OLD.topology_id, -1, -thermal);
                IF TG_OP = 'UPDATE' THEN
                    PERFORM apply_topology_count_delta(NEW.topology_id, 1, thermal);
                END IF;
            END IF;
            RETURN NULL;
        END $$;
        """
    )
    # CREATE TRIGGER holds a write-conflicting lock until commit. Install both
    # sides before taking the backfill snapshot so concurrent changes cannot slip in.
    op.execute(
        """
        CREATE TRIGGER move_topology_geometry_count
        AFTER UPDATE OF topology_id OR DELETE ON geometry
        FOR EACH ROW EXECUTE FUNCTION move_topology_geometry_count()
        """
    )
    for event in ("INSERT", "UPDATE", "DELETE"):
        _catalog_trigger(event)
    op.execute(
        """
        INSERT INTO topology_geometry_count
        SELECT g.topology_id, count(*), count(*) FILTER (WHERE c.has_thermodynamic_property)
        FROM project_geometry_catalog c
        JOIN geometry g ON g.id = c.geometry_id AND g.project_id = c.project_id
        GROUP BY g.topology_id
        """
    )
    op.execute("ANALYZE topology_geometry_count")


def downgrade() -> None:
    for event in ("insert", "update", "delete"):
        name = "sync_topology_counts_" + event
        op.execute(f"DROP TRIGGER {name} ON project_geometry_catalog")
        op.execute(f"DROP FUNCTION {name}()")
    op.execute("DROP TRIGGER move_topology_geometry_count ON geometry")
    op.execute("DROP FUNCTION move_topology_geometry_count()")
    op.execute("DROP FUNCTION apply_topology_count_delta(uuid, bigint, bigint)")
    op.drop_table("topology_geometry_count")
