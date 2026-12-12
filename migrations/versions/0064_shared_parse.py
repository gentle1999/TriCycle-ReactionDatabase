"""Share immutable parse identities and NPY bytes while retaining project-owned references."""

import sqlalchemy as sa
from alembic import op

revision = "0064_shared_parse"
down_revision = "0063_molop_result_semantics"
branch_labels = None
depends_on = None

_ARRAY_REFERENCES = (("scientific_array", "data"), ("calculation_frame", "observed_coordinates"))


def _rewrite_array(table: str, column: str, expression: str) -> None:
    # PostgreSQL writes a new heap in physical order and bulk-builds its indexes.
    # Row-level UPDATEs would maintain every index and fire unrelated catalog triggers.
    op.execute(f"ALTER TABLE {table} ALTER COLUMN {column} TYPE bytea USING {expression}")


def upgrade() -> None:
    op.create_table(
        "shared_parse_snapshot",
        sa.Column("input_key", sa.String(64), primary_key=True),
        sa.Column("content_sha256", sa.String(64), nullable=False, index=True),
        sa.Column("payload", sa.LargeBinary(), nullable=False),
    )
    op.create_table(
        "shared_parse_claim",
        sa.Column("input_key", sa.String(64), primary_key=True),
        sa.Column("owner", sa.Uuid(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table("shared_parse_result", sa.Column("id", sa.String(64), primary_key=True))
    op.add_column("parse_revision", sa.Column("shared_result_id", sa.String(64)))
    op.create_foreign_key(
        "fk_parse_revision_shared_result",
        "parse_revision",
        "shared_parse_result",
        ["shared_result_id"],
        ["id"],
    )
    op.create_index("ix_parse_revision_shared_result_id", "parse_revision", ["shared_result_id"])
    op.execute("""
        CREATE FUNCTION tricycle_link_shared_parse() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE digest text;
        BEGIN
            NEW.shared_result_id := NULL;
            IF NEW.status = 'succeeded' AND NEW.parse_completeness <> 'partial'
                AND NEW.record_sha256 IS NOT NULL THEN
                SELECT encode(sha256(convert_to(jsonb_build_array(
                    a.content_sha256, NEW.export_schema_version, NEW.parser_provenance_hash,
                    NEW.parser_config_hash, NEW.reconstruction_config_hash, NEW.record_sha256
                )::text, 'UTF8')), 'hex') INTO STRICT digest
                FROM artifact_file a WHERE a.id = NEW.artifact_file_id;
                INSERT INTO shared_parse_result(id) VALUES (digest) ON CONFLICT DO NOTHING;
                NEW.shared_result_id := digest;
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER link_shared_parse BEFORE INSERT OR UPDATE ON parse_revision
        FOR EACH ROW EXECUTE FUNCTION tricycle_link_shared_parse();
        UPDATE parse_revision SET shared_result_id = NULL WHERE status = 'succeeded';
    """)
    op.create_table(
        "shared_parse_array",
        sa.Column("digest", sa.LargeBinary(), nullable=False),
        sa.Column("payload", sa.LargeBinary(), nullable=False),
    )
    # Protect both inputs until the digest references and their FKs are in place.
    op.execute("LOCK TABLE scientific_array, calculation_frame IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        INSERT INTO shared_parse_array(digest, payload)
        SELECT DISTINCT ON (digest) digest, payload
        FROM (
            SELECT sha256(data) AS digest, data AS payload
            FROM scientific_array WHERE data IS NOT NULL
            UNION ALL
            SELECT sha256(observed_coordinates), observed_coordinates
            FROM calculation_frame WHERE observed_coordinates IS NOT NULL
        ) AS arrays
        ORDER BY digest
    """)
    op.create_primary_key("shared_parse_array_pkey", "shared_parse_array", ["digest"])
    op.create_table(
        "shared_parse_snapshot_array",
        sa.Column(
            "input_key",
            sa.String(64),
            sa.ForeignKey("shared_parse_snapshot.input_key", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "digest",
            sa.LargeBinary(),
            sa.ForeignKey("shared_parse_array.digest"),
            primary_key=True,
            index=True,
        ),
    )
    op.execute("""
        CREATE FUNCTION tricycle_store_parse_array(value bytea) RETURNS bytea
        STRICT VOLATILE LANGUAGE plpgsql AS $$
        DECLARE key bytea := sha256(value);
        BEGIN
            INSERT INTO shared_parse_array(digest,payload) VALUES (key,value)
                ON CONFLICT DO NOTHING;
            RETURN key;
        END $$;
        CREATE FUNCTION tricycle_read_parse_array(key bytea) RETURNS bytea
        STRICT STABLE LANGUAGE sql AS $$
            SELECT payload FROM shared_parse_array WHERE digest = key
        $$;
    """)
    for table, column in _ARRAY_REFERENCES:
        _rewrite_array(table, column, f"sha256({column})")
        op.execute(f"""
            CREATE FUNCTION tricycle_intern_{table}() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                IF octet_length(NEW.{column}) <> 32 THEN
                    NEW.{column} := tricycle_store_parse_array(NEW.{column});
                END IF;
                RETURN NEW;
            END $$;
            CREATE TRIGGER intern_{table} BEFORE INSERT OR UPDATE OF {column} ON {table}
            FOR EACH ROW EXECUTE FUNCTION tricycle_intern_{table}();
        """)
        op.create_foreign_key(
            f"fk_{table}_shared_array", table, "shared_parse_array", [column], ["digest"]
        )


def downgrade() -> None:
    for table, column in _ARRAY_REFERENCES:
        op.execute(f"DROP TRIGGER IF EXISTS intern_{table} ON {table}")
        op.execute(f"DROP FUNCTION IF EXISTS tricycle_intern_{table}()")
        op.drop_constraint(f"fk_{table}_shared_array", table, type_="foreignkey")
        _rewrite_array(table, column, f"tricycle_read_parse_array({column})")
    op.execute("DROP FUNCTION tricycle_read_parse_array(bytea), tricycle_store_parse_array(bytea)")
    op.drop_table("shared_parse_snapshot_array")
    op.drop_table("shared_parse_array")
    op.execute("DROP TRIGGER link_shared_parse ON parse_revision")
    op.execute("DROP FUNCTION tricycle_link_shared_parse()")
    op.drop_column("parse_revision", "shared_result_id")
    op.execute("DROP TABLE IF EXISTS shared_parse_claim")
    op.drop_table("shared_parse_result")
    op.drop_table("shared_parse_snapshot")
