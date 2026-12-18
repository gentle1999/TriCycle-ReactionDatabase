"""Index thermal geometries with consistent, nonempty frequency evidence."""

from alembic import op

revision = "0079_conformer_candidates"
down_revision = "0078_topology_retirement"
branch_labels = None
depends_on = None


def _update_summaries(*, upgrade: bool) -> None:
    # As in 0076, preserve the different transition tables of the seven summary
    # triggers. Consume the same non-retired frames in their existing aggregate.
    changes = (
        (
            "geometry_created_at = geometry.created_at,",
            """geometry_created_at = geometry.created_at,
                conformer_candidate_topology_id = CASE
                    WHEN summary.has_thermodynamic_property AND summary.has_frequency_data
                     AND (NOT summary.has_imaginary_frequency OR summary.all_single_imaginary)
                    THEN geometry.topology_id END,""",
        ),
        (
            "AS has_imaginary_frequency,",
            """AS has_imaginary_frequency,
                    bool_and(calculation_frame.negative_frequency_count = 1)
                        FILTER (WHERE calculation_frame.frequency_count > 0)
                        AS all_single_imaginary,""",
        ),
    )
    for before, after in changes:
        old, new = (before, after) if upgrade else (after, before)
        op.execute(
            f"""
            DO $migration$
            DECLARE
                suffix text;
                definition text;
            BEGIN
                FOREACH suffix IN ARRAY ARRAY[
                    'frame_insert', 'frame_delete', 'frame_update',
                    'thermochemistry_insert', 'thermochemistry_delete',
                    'thermochemistry_update', 'artifact'
                ] LOOP
                    definition := pg_get_functiondef(
                        ('refresh_project_geometry_catalog_summary_from_'
                         || suffix || '()')::regprocedure
                    );
                    IF strpos(definition, '{old}') = 0 THEN
                        RAISE EXCEPTION 'Unexpected geometry summary function %', suffix;
                    END IF;
                    EXECUTE replace(definition, '{old}', '{new}');
                END LOOP;
            END
            $migration$
            """
        )


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(
        "ALTER TABLE project_geometry_catalog ADD COLUMN conformer_candidate_topology_id uuid"
    )
    _update_summaries(upgrade=True)
    # A topology reassignment need not change any frame. Node bindings, on the
    # other hand, are checked live so adding or removing a TS needs no refresh.
    op.execute(
        """
        CREATE FUNCTION move_conformer_candidate() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            UPDATE project_geometry_catalog
            SET conformer_candidate_topology_id = NEW.topology_id
            WHERE project_id = NEW.project_id AND geometry_id = NEW.id
              AND conformer_candidate_topology_id IS NOT NULL;
            RETURN NULL;
        END $$;
        """
    )
    op.execute(
        """
        CREATE TRIGGER move_conformer_candidate AFTER UPDATE OF topology_id ON geometry
        FOR EACH ROW WHEN (OLD.topology_id IS DISTINCT FROM NEW.topology_id)
        EXECUTE FUNCTION move_conformer_candidate()
        """
    )
    op.execute(
        """
        UPDATE project_geometry_catalog c SET conformer_candidate_topology_id = g.topology_id
        FROM geometry g
        WHERE c.project_id = g.project_id AND c.geometry_id = g.id
          AND c.has_thermodynamic_property AND c.has_frequency_data
          AND (NOT c.has_imaginary_frequency OR NOT EXISTS (
              SELECT FROM calculation_frame f
              JOIN parse_revision r ON r.id = f.parse_revision_id
              JOIN artifact_file a ON a.id = r.artifact_file_id
              WHERE f.geometry_id = c.geometry_id AND a.project_id = c.project_id
                AND a.storage_status <> 'retired' AND f.frequency_count > 0
                AND f.negative_frequency_count IS DISTINCT FROM 1
          ))
        """
    )
    op.execute(
        """
        CREATE INDEX ix_catalog_conformer_candidates
        ON project_geometry_catalog (conformer_candidate_topology_id)
        INCLUDE (geometry_id, has_imaginary_frequency)
        WHERE conformer_candidate_topology_id IS NOT NULL
        """
    )
    op.execute("ANALYZE project_geometry_catalog")


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("DROP TRIGGER move_conformer_candidate ON geometry")
    op.execute("DROP FUNCTION move_conformer_candidate()")
    _update_summaries(upgrade=False)
    op.execute("ALTER TABLE project_geometry_catalog DROP COLUMN conformer_candidate_topology_id")
