"""The dashboard stores one component layout per card. Legacy API fields are projections."""


def presentation_for(kind: str, preference: dict | None = None) -> dict:
    layout = {"components": [kind]}
    if preference is not None:
        layout["preference"] = preference
    return layout


def card_kind(card: dict) -> str:
    components = card["presentation"]["components"]
    if len(components) == 1 and components[0] in {"kpi", "table", "text"}:
        return components[0]
    return "chart"


def card_preference(card: dict) -> dict | None:
    return card["presentation"].get("preference")
