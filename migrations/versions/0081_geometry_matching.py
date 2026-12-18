"""Add a conditioned torsion prefilter for clients that verify Cartesian residuals."""

from alembic import op

revision = "0081_geometry_matching"
down_revision = "0080_verified_irc_evidence"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Keep the old predicate intact for workers still using it as a final decision.
    op.execute(
        """
        CREATE FUNCTION geometry_internal_coordinates_candidate_v5(
            d1 float8[], a1 float8[], t1 float8[], p1 smallint,
            d2 float8[], a2 float8[], t2 float8[], p2 smallint
        ) RETURNS boolean LANGUAGE plpgsql IMMUTABLE PARALLEL SAFE AS $$
        DECLARE
            n integer := cardinality(d1);
            tolerance float8 := CASE WHEN p1 IS NULL AND p2 IS NULL THEN 1e-6
                ELSE greatest(1e-8, 1.1 * power(10.0, -least(p1, p2))) END;
            shortest float8;
            angular float8;
            delta float8;
            linear_distance float8;
            previous_distance float8;
            plane_angle float8;
        BEGIN
            IF n IS NULL OR n = 0 OR array_ndims(d1) <> 1 OR array_lower(d1,1) <> 1
               OR array_dims(d1) IS DISTINCT FROM array_dims(d2)
               OR array_dims(d1) IS DISTINCT FROM array_dims(a1)
               OR array_dims(d1) IS DISTINCT FROM array_dims(a2)
               OR array_dims(d1) IS DISTINCT FROM array_dims(t1)
               OR array_dims(d1) IS DISTINCT FROM array_dims(t2) THEN
                RETURN false;
            END IF;
            FOR i IN 1..n LOOP
                IF (abs(d1[i] - d2[i]) <= 2.2 * tolerance) IS NOT TRUE THEN
                    RETURN false;
                END IF;
                IF d1[i] > 1e-8 THEN shortest := least(shortest, d1[i]); END IF;
                IF d2[i] > 1e-8 THEN shortest := least(shortest, d2[i]); END IF;
            END LOOP;
            angular := greatest(1e-6, degrees(4.0*tolerance/greatest(0.1, coalesce(shortest, 1))));
            FOR i IN 1..n LOOP
                IF (abs(a1[i] - a2[i]) <= angular AND
                    abs(t1[i] - t2[i]) < 'Infinity'::float8) IS NOT TRUE THEN
                    RETURN false;
                END IF;
                linear_distance := least(abs(a1[i]), abs(a2[i]),
                                         abs(180 - a1[i]), abs(180 - a2[i]));
                delta := t1[i] - t2[i];
                delta := abs(delta - 360.0 * floor((delta + 180.0)/360.0));
                IF delta > angular AND linear_distance > angular THEN
                    -- Only a real torsion (row 4 onward) has two defining planes.
                    plane_angle := least(previous_distance, linear_distance);
                    IF i < 4 OR plane_angle >= 30.0 OR
                       (plane_angle > angular AND delta * sin(radians(plane_angle)) > angular)
                    THEN
                        RETURN false;
                    END IF;
                END IF;
                previous_distance := linear_distance;
            END LOOP;
            RETURN true;
        END;
        $$;
        """
    )


def downgrade() -> None:
    op.execute(
        """DROP FUNCTION geometry_internal_coordinates_candidate_v5(
            float8[], float8[], float8[], smallint, float8[], float8[], float8[], smallint
        )"""
    )
