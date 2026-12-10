"""Split saved multi-component surfaces into independent dashboard grid items."""

import json

import sqlalchemy as sa
from alembic import op

from avelis.dashboards.widget_layout import GRID_COLUMNS, flow_layout, split_card

revision = "0041_dashboard_widgets"
down_revision = "0040_dashboard_surfaces"
branch_labels = None
depends_on = None


def _find_space(widget, occupied, x, y):
    """Try the requested cell, then the free rows below or above it within the canvas."""
    width, height = widget["width"], widget["height"]
    lefts = sorted(range(GRID_COLUMNS - width + 1), key=lambda left: abs(x - left))
    rows = {min(y, 999), 0, *(card["y"] + card["height"] for card in occupied)}
    for top in sorted((row for row in rows if row <= 999), key=lambda row: (row < y, abs(row - y))):
        for left in lefts:
            if all(
                left + width <= other["x"] or other["x"] + other["width"] <= left
                or top + height <= other["y"] or other["y"] + other["height"] <= top
                for other in occupied
            ):
                return left, top
    raise ValueError("No free dashboard grid position for the saved component")


def _plan(cards):
    # Old versions can omit grid positions. Materialize their original visual
    # position before changing the number of cards driving the flow layout.
    positioned = [
        card if "x" in card and "y" in card else fallback
        for card, fallback in zip(cards, flow_layout(cards), strict=True)
    ]
    occupied = [card for card in positioned if len(card["presentation"]["components"]) == 1]
    changes, children = [], {}
    for original_index, card in enumerate(positioned):
        widgets = split_card(card)
        for widget in widgets:
            geometry = {key: widget[key] for key in ("x", "y")}
            dropped = []
            component = None
            if len(widgets) > 1:
                left, top = _find_space(widget, occupied, card["x"] + widget["x"], card["y"] + widget["y"])
                geometry = {key: widget[key] for key in ("id", "title", "width", "height")}
                geometry.update(x=left, y=top)
                occupied.append(geometry)
                component = widget["presentation"]["components"][0]
                dropped = sorted(card["presentation"].keys() - widget["presentation"].keys())
                if widget["id"] != card["id"]:
                    children[widget["id"]] = card["id"]
            changes.append({"idx": original_index, "geometry": geometry, "component": component, "dropped": dropped})
    changes.sort(key=lambda row: (row["geometry"]["y"], row["geometry"]["x"]))
    return changes, children


def upgrade() -> None:
    # Follow the application's dashboard -> version write order. Pre-upgrade
    # workers cannot insert another compound version after validation.
    op.execute("LOCK TABLE dashboard IN EXCLUSIVE MODE")
    op.execute("""
        ALTER TABLE dashboard_version ADD CONSTRAINT ck_dashboard_version_single_widget
        CHECK (NOT jsonb_path_exists(cards, '$[*] ? (@.presentation.components.size() != 1)')) NOT VALID
    """)
    conn = op.get_bind()
    versions = conn.execute(sa.text("""
        SELECT v.id, v.cards, v.dashboard_id, v.version = d.current_version AS current
        FROM dashboard_version v JOIN dashboard d ON d.id = v.dashboard_id
        WHERE jsonb_path_exists(v.cards, '$[*] ? (@.presentation.components.size() > 1)')
    """))
    for version in versions:
        plan, children = _plan(version.cards)
        # Merge only widget/layout fields in PostgreSQL. Query definitions,
        # preferences and other opaque JSON retain their exact numeric precision.
        conn.execute(sa.text("""
            UPDATE dashboard_version SET cards = (
                SELECT jsonb_agg(
                    src.card || item.geometry ||
                        CASE WHEN item.component IS NULL THEN '{}'::jsonb ELSE jsonb_build_object(
                            'presentation', ((src.card->'presentation') - item.dropped) ||
                                jsonb_build_object('components', jsonb_build_array(item.component))
                        ) END ORDER BY item.pos
                )
                FROM ROWS FROM (jsonb_to_recordset(CAST(:plan AS jsonb))
                    AS (idx int, geometry jsonb, component text, dropped text[]))
                    WITH ORDINALITY AS item(idx, geometry, component, dropped, pos)
                CROSS JOIN LATERAL (SELECT cards->item.idx AS card) src
            ) WHERE id = :version_id
        """), {"plan": json.dumps(plan), "version_id": version.id})
        if version.current:
            conn.execute(sa.text("""
                UPDATE dashboard SET refresh_state = refresh_state || (
                    SELECT coalesce(jsonb_object_agg(child, refresh_state->parent), '{}'::jsonb)
                    FROM jsonb_each_text(CAST(:children AS jsonb)) AS ids(child, parent)
                    WHERE refresh_state ? parent
                ) WHERE id = :dashboard_id
            """), {"children": json.dumps(children), "dashboard_id": version.dashboard_id})
    op.execute("ALTER TABLE dashboard_version VALIDATE CONSTRAINT ck_dashboard_version_single_widget")


def downgrade() -> None:
    # 0040 reads each single widget directly. Keep the independently editable
    # items and their identities, including any changes made since the split.
    op.execute("ALTER TABLE dashboard_version DROP CONSTRAINT ck_dashboard_version_single_widget")
