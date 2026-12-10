"""Finish migrating old dashboard layouts and analysis checkpoints."""

import json

import sqlalchemy as sa
from alembic import op

from avelis.dashboards.widget_layout import flow_layout

revision = "0042_dashboard_presentation"
down_revision = "0041_dashboard_widgets"
branch_labels = None
depends_on = None

_SECTIONS = "{snapshot,state,dashboard_spec,sections}"


def _rewrite_cards(predicate: str, card_sql: str) -> None:
    op.execute(f"""
        UPDATE analysis_run
        SET checkpoint = jsonb_set(checkpoint, '{_SECTIONS}', (
            SELECT jsonb_agg(section || jsonb_build_object('cards', (
                SELECT coalesce(jsonb_agg({card_sql} ORDER BY card_pos), '[]'::jsonb)
                FROM jsonb_array_elements(section->'cards') WITH ORDINALITY AS cards(card, card_pos)
            )) ORDER BY section_pos)
            FROM jsonb_array_elements(checkpoint #> '{_SECTIONS}') WITH ORDINALITY AS sections(section, section_pos)
        ), false)
        WHERE jsonb_path_exists(checkpoint, '$.snapshot.state.dashboard_spec.sections[*].cards[*].{predicate}')
    """)


def upgrade() -> None:
    op.execute("LOCK TABLE dashboard IN EXCLUSIVE MODE")
    op.execute("""
        ALTER TABLE dashboard_version ADD CONSTRAINT ck_dashboard_version_positioned
        CHECK (NOT jsonb_path_exists(cards, '$[*] ? (!exists(@.x) || !exists(@.y))')) NOT VALID
    """)
    conn = op.get_bind()
    versions = conn.execute(
        sa.text("""
        SELECT id, cards FROM dashboard_version
        WHERE jsonb_path_exists(cards, '$[*] ? (!exists(@.x) || !exists(@.y))')
    """)
    )
    for version in versions:
        placements = []
        for original, positioned in zip(version.cards, flow_layout(version.cards), strict=True):
            card = original if "x" in original and "y" in original else positioned
            placements.append({"x": card["x"], "y": card["y"]})
        conn.execute(
            sa.text("""
            UPDATE dashboard_version SET cards = (
                SELECT jsonb_agg(card || placement ORDER BY (placement->>'y')::int, (placement->>'x')::int, pos)
                FROM jsonb_array_elements(cards) WITH ORDINALITY AS items(card, pos)
                JOIN jsonb_array_elements(CAST(:placements AS jsonb)) WITH ORDINALITY AS layout(placement, idx)
                    ON pos = idx
            ) WHERE id = :id
        """),
            {"placements": json.dumps(placements), "id": version.id},
        )
    op.execute("ALTER TABLE dashboard_version VALIDATE CONSTRAINT ck_dashboard_version_positioned")
    _rewrite_cards(
        "kind",
        """CASE WHEN card ? 'kind' THEN
            (card - 'kind' - 'chart_kind') || jsonb_build_object(
                'presentation', jsonb_build_object(
                    'components', jsonb_build_array(card->'kind'), 'chart_kind', card->'chart_kind'
                )
            )
        ELSE card END""",
    )


def downgrade() -> None:
    op.execute("ALTER TABLE dashboard_version DROP CONSTRAINT ck_dashboard_version_positioned")
    _rewrite_cards(
        "presentation",
        """CASE WHEN card ? 'presentation' THEN
            (card - 'presentation') || jsonb_build_object(
                'kind', card->'presentation'->'components'->0,
                'chart_kind', card->'presentation'->'chart_kind'
            )
        ELSE card END""",
    )
