"""Read a dashboard card's component and chart settings from its presentation."""


def card_component(card: dict) -> str:
    return card["presentation"]["components"][0]


def chart_preference(card: dict) -> dict | None:
    presentation = card["presentation"]
    preference = presentation.get("preference")
    if kind := presentation.get("chart_kind"):
        return {**(preference or {}), "kind": kind}
    return preference
