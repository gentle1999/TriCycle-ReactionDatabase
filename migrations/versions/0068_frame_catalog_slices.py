"""Precompute searchable frame groups and update only changed parse results."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY

revision = "0068_frame_catalog_slices"
down_revision = "0067_frame_catalog_epoch"
branch_labels = None
depends_on = None

# A slice contains positions with exactly the same ordered list of sources.
# A reader can therefore pick the first permitted bucket without regrouping
# frames. Do not assume that two partial sources cover the same positions.
_INSERT = """
    INSERT INTO frame_catalog_slice
        (result_key, first_position, positions, projects, buckets, labels, search_text)
    WITH sources AS (
        SELECT coalesce(r.shared_result_id, r.id::text) COLLATE "C" AS result_key,
               r.id AS revision_id, b.positions, b.bucket, a.project_id,
               lower(a.original_filename || ' · ') AS label
        FROM parse_revision r
        JOIN parse_revision_frame_bucket b ON b.parse_revision_id = r.id
        JOIN artifact_file a ON a.id = r.artifact_file_id
        JOIN artifact_ingestion i ON i.artifact_file_id = a.id
        WHERE r.status = 'succeeded' AND a.storage_status <> 'retired'
          AND (i.status = 'succeeded' OR (i.status = 'partial' AND b.complete))
          AND cardinality(b.positions) > 0
          {restriction}
    ), parts AS MATERIALIZED (
        SELECT *, count(*) OVER (PARTITION BY result_key) AS n FROM sources
    ), position_sources AS (
        SELECT result_key, p,
               array_agg(project_id ORDER BY bucket, revision_id) AS projects,
               array_agg(bucket ORDER BY bucket, revision_id) AS buckets,
               array_agg(label ORDER BY bucket, revision_id) AS labels
        FROM parts CROSS JOIN LATERAL unnest(positions) AS p
        WHERE n > 1 GROUP BY result_key, p
    ), slices AS (
        SELECT result_key, array_sort(positions) AS positions, ARRAY[project_id] AS projects,
               ARRAY[bucket] AS buckets, ARRAY[label] AS labels
        FROM parts WHERE n = 1
        UNION ALL
        SELECT result_key, array_agg(p ORDER BY p), projects, buckets, labels
        FROM position_sources GROUP BY result_key, projects, buckets, labels
    )
    SELECT result_key, positions[1], positions, projects, buckets, labels,
           result_key || '/' || chr(10) || array_to_string(labels, chr(10))
    FROM slices
"""

# Only include fields that affect the directory. In particular an ingestion
# heartbeat or a change to file notes should not rewrite any index rows.
_FIELDS = {
    "artifact_file": "id, project_id, storage_status, original_filename",
    "artifact_ingestion": "artifact_file_id, status",
    "parse_revision": "id, artifact_file_id, status, shared_result_id",
    "parse_revision_frame_bucket": "parse_revision_id",
}
_EVENTS = {
    "insert": "NEW TABLE AS added",
    "update": "OLD TABLE AS removed NEW TABLE AS added",
    "delete": "OLD TABLE AS removed",
}


def _changes(table: str, event: str) -> str:
    fields = _FIELDS[table]
    old = f"SELECT {fields} FROM removed"
    new = f"SELECT {fields} FROM added"
    if event == "insert":
        return new
    if event == "delete":
        return old
    if table == "parse_revision_frame_bucket":
        return f"{old} UNION {new}"
    return f"({old} EXCEPT {new}) UNION ALL ({new} EXCEPT {old})"


def _trigger(table: str, event: str) -> None:
    files = "SELECT DISTINCT artifact_file_id FROM changes"
    keys = "NULL"
    if table == "artifact_file":
        files = "SELECT id FROM changes"
    elif table == "parse_revision":
        # Include keys that no longer belong to a current revision.
        keys = "ARRAY(SELECT coalesce(shared_result_id, id::text) FROM changes)"
    elif table == "parse_revision_frame_bucket":
        files = """
            SELECT DISTINCT r.artifact_file_id FROM changes c
            JOIN parse_revision r ON r.id = c.parse_revision_id
        """
    function = f"refresh_slices_{table}_{event}"
    op.execute(
        f"""
        CREATE FUNCTION {function}() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            PERFORM (WITH changes AS ({_changes(table, event)})
                     SELECT refresh_frame_catalog_slices(ARRAY({files}), {keys}));
            RETURN NULL;
        END
        $$
        """
    )
    op.execute(
        f"CREATE TRIGGER refresh_slices_{event} AFTER {event} ON {table} "
        f"REFERENCING {_EVENTS[event]} FOR EACH STATEMENT EXECUTE FUNCTION {function}()"
    )


def upgrade() -> None:
    op.create_table(
        "frame_catalog_slice",
        sa.Column("result_key", sa.Text(), primary_key=True),
        sa.Column("first_position", sa.Integer(), primary_key=True),
        sa.Column("positions", ARRAY(sa.Integer()), nullable=False),
        sa.Column("projects", ARRAY(sa.Uuid()), nullable=False),
        sa.Column("buckets", ARRAY(sa.BigInteger()), nullable=False),
        sa.Column("labels", ARRAY(sa.Text()), nullable=False),
        sa.Column("search_text", sa.Text(), nullable=False),
    )
    # Keep point updates on the existing shared-result and revision PK indexes.
    refresh = _INSERT.format(
        restriction="AND (r.shared_result_id = ANY(keys) OR r.id = ANY(unshared))"
    )
    op.execute(
        f"""
        CREATE FUNCTION refresh_frame_catalog_slices(files uuid[], old_keys text[])
        RETURNS void LANGUAGE plpgsql AS $$
        DECLARE keys text[]; unshared uuid[];
        BEGIN
            IF cardinality(files) = 0 THEN RETURN; END IF;
            -- Serialize status, filename and revision changes for a file, then
            -- synchronize writers of different files sharing the same result.
            PERFORM 1 FROM artifact_file WHERE id = ANY(files) ORDER BY id FOR NO KEY UPDATE;
            keys := ARRAY(
                SELECT coalesce(shared_result_id, id::text) FROM parse_revision
                WHERE artifact_file_id = ANY(files)
                UNION SELECT unnest(old_keys)
            );
            IF cardinality(keys) = 0 THEN RETURN; END IF;
            PERFORM 1 FROM shared_parse_result WHERE id = ANY(keys) ORDER BY id FOR NO KEY UPDATE;
            unshared := ARRAY(SELECT k::uuid FROM unnest(keys) k WHERE length(k) = 36);
            DELETE FROM frame_catalog_slice WHERE result_key = ANY(keys);
            {refresh};
        END
        $$
        """
    )
    op.execute("""
        CREATE FUNCTION clear_frame_catalog_slices() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            DELETE FROM frame_catalog_slice;
            RETURN NULL;
        END
        $$
    """)
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute(
        "LOCK TABLE artifact_file, artifact_ingestion, parse_revision, "
        "parse_revision_frame_bucket IN SHARE ROW EXCLUSIVE MODE"
    )
    op.execute(_INSERT.format(restriction=""))
    op.create_index(
        "ix_frame_catalog_slice_search",
        "frame_catalog_slice",
        ["search_text"],
        postgresql_using="gin",
        postgresql_ops={"search_text": "gin_trgm_ops"},
    )
    for table in _FIELDS:
        for event in _EVENTS:
            _trigger(table, event)
        op.execute(
            f"CREATE TRIGGER refresh_slices_truncate AFTER TRUNCATE ON {table} "
            "FOR EACH STATEMENT EXECUTE FUNCTION clear_frame_catalog_slices()"
        )
    op.execute("ANALYZE frame_catalog_slice")


def downgrade() -> None:
    for table in _FIELDS:
        for event in _EVENTS:
            op.execute(f"DROP TRIGGER refresh_slices_{event} ON {table}")
            op.execute(f"DROP FUNCTION refresh_slices_{table}_{event}()")
        op.execute(f"DROP TRIGGER refresh_slices_truncate ON {table}")
    op.execute("DROP FUNCTION clear_frame_catalog_slices()")
    op.execute("DROP FUNCTION refresh_frame_catalog_slices(uuid[], text[])")
    op.drop_table("frame_catalog_slice")
