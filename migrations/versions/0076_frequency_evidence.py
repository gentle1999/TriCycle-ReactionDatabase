"""Treat empty frequency arrays as missing evidence in geometry catalogs."""

from alembic import op

revision = "0076_frequency_evidence"
down_revision = "0075_project_visibility"
branch_labels = None
depends_on = None


def _change_frequency_test(previous: str, replacement: str) -> None:
    # Preserve the seven transition-table triggers and their different affected
    # row sets from 0012. Fail if the expected summary expression has drifted.
    op.execute("SET LOCAL lock_timeout = '3s'")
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
                IF strpos(definition, '{previous}') = 0 THEN
                    RAISE EXCEPTION 'Unexpected geometry summary function %', suffix;
                END IF;
                EXECUTE replace(definition, '{previous}', '{replacement}');
            END LOOP;
        END
        $migration$;
        """
    )
    # Only geometries with empty arrays and no nonempty spectrum can change.
    op.execute(
        f"""
        WITH affected AS (
            SELECT file.project_id, calculation_frame.geometry_id,
                   bool_or({replacement}) AS has_data
            FROM calculation_frame
            JOIN parse_revision ON parse_revision.id = calculation_frame.parse_revision_id
            JOIN artifact_file AS file ON file.id = parse_revision.artifact_file_id
            WHERE file.storage_status <> 'retired'
              AND calculation_frame.frequency_count IS NOT NULL
            GROUP BY file.project_id, calculation_frame.geometry_id
            HAVING max(calculation_frame.frequency_count) = 0
        )
        UPDATE project_geometry_catalog AS catalog
        SET has_frequency_data = affected.has_data
        FROM affected
        WHERE catalog.project_id = affected.project_id
          AND catalog.geometry_id = affected.geometry_id
          AND catalog.has_frequency_data IS DISTINCT FROM affected.has_data
        """
    )


def upgrade() -> None:
    _change_frequency_test(
        "calculation_frame.frequency_count IS NOT NULL", "calculation_frame.frequency_count > 0"
    )


def downgrade() -> None:
    _change_frequency_test(
        "calculation_frame.frequency_count > 0", "calculation_frame.frequency_count IS NOT NULL"
    )
