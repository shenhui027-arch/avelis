"""Move every dashboard version's card display settings into its component layout."""

from alembic import op

revision = "0040_dashboard_surfaces"
down_revision = "0039_analysis_request_key"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Take the table lock before converting snapshots so an old worker cannot
    # append an old-format version while the upgrade is running.
    op.execute("""
        ALTER TABLE dashboard_version ADD CONSTRAINT ck_dashboard_version_component_layout
        CHECK (NOT jsonb_path_exists(cards, '$[*] ? (exists(@.kind) || exists(@.preference) || !exists(@.presentation.components))'))
        NOT VALID
    """)
    op.execute("""
        UPDATE dashboard_version SET cards = (
            SELECT jsonb_agg(
                CASE WHEN card ? 'kind' THEN (card - 'kind' - 'preference') || jsonb_build_object(
                    'presentation', jsonb_build_object('components', jsonb_build_array(card->'kind')) ||
                        CASE WHEN card->'preference' <> 'null'::jsonb
                            THEN jsonb_build_object('preference', card->'preference')
                            ELSE '{}'::jsonb END
                ) ELSE card END
                ORDER BY pos
            )
            FROM jsonb_array_elements(cards) WITH ORDINALITY AS items(card, pos)
        )
        WHERE jsonb_path_exists(cards, '$[*].kind')
    """)
    op.execute("ALTER TABLE dashboard_version VALIDATE CONSTRAINT ck_dashboard_version_component_layout")


def downgrade() -> None:
    op.execute("ALTER TABLE dashboard_version DROP CONSTRAINT ck_dashboard_version_component_layout")
    # Version 0039 cannot represent a multi-component layout or a show_ui chart
    # selection. Keep the whole transaction intact if any historical version uses one.
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (
                SELECT FROM dashboard_version CROSS JOIN LATERAL jsonb_array_elements(cards) AS items(card)
                WHERE (card->'presentation') - 'components' - 'preference' <> '{}'::jsonb
                    OR card->'presentation'->'components' NOT IN ('["chart"]','["kpi"]','["table"]','["text"]')
            ) THEN
                RAISE EXCEPTION 'Dashboard history contains component layouts that revision 0039 cannot represent. Restore the pre-upgrade backup to roll back.';
            END IF;
        END $$
    """)
    op.execute("""
        UPDATE dashboard_version SET cards = (
            SELECT jsonb_agg(
                (card - 'presentation') ||
                    jsonb_build_object('kind', card->'presentation'->'components'->0) ||
                    CASE WHEN card->'presentation'->'components' <> '["text"]'::jsonb
                        OR (card->'presentation') ? 'preference'
                        THEN jsonb_build_object('preference', card->'presentation'->'preference')
                        ELSE '{}'::jsonb END
                ORDER BY pos
            )
            FROM jsonb_array_elements(cards) WITH ORDINALITY AS items(card, pos)
        )
        WHERE jsonb_array_length(cards) > 0
    """)
