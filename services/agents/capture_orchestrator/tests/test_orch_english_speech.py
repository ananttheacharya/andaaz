"""Speech that a model rendered in English (Whisper turns Hinglish into English) must not invent ingredients."""

from __future__ import annotations

from andaaz_catalog import CatalogStore
from andaaz_orchestrator.resolver import get_resolver


def _ids(catalog: CatalogStore, text: str) -> list[str]:
    return [res.id for _, _, res in get_resolver(catalog).scan(text, allow_fuzzy=True)]


def test_everyday_english_words_are_not_fuzzy_ingredients(catalog: CatalogStore) -> None:
    assert _ids(catalog, "First, add 2 cups of water in a pan and turn the gas to high.") == ["water"]


def test_misheard_ingredient_still_fuzzy_matches(catalog: CatalogStore) -> None:
    assert get_resolver(catalog).resolve("namk") is not None


def test_tea_powder_is_tea_leaves(catalog: CatalogStore) -> None:
    assert _ids(catalog, "add 2 tsp of tea powder") == ["tea_leaves"]


def test_two_letter_devanagari_ingredient(catalog: CatalogStore) -> None:
    assert _ids(catalog, "दो टेबलस्पून घी डाल दो") == ["ghee"]


def test_devanagari_function_words_are_not_ingredients(catalog: CatalogStore) -> None:
    text = "पहले 1 पतीले में 2 cup पानी डालो और gas तेज कर दो अब 2 इलायची कुट के डालो"
    assert _ids(catalog, text) == ["water", "cardamom"]


def test_youtube_outro_boilerplate_is_not_an_ingredient(catalog: CatalogStore) -> None:
    # "bell" ~ jaggery's Kannada synonym "bella"; "plain" is a substring of breadcrumbs'
    # canonical name "Breadcrumbs (plain / panko)" -- neither is something a cook actually said.
    resolver = get_resolver(catalog)
    assert resolver.resolve("bell") is None
    assert resolver.resolve("plain") is None
    assert _ids(catalog, "please hit the bell icon and subscribe, comment below") == []
    # Real multi-word phrases containing those words still resolve.
    assert resolver.resolve("bell pepper") is not None
    assert resolver.resolve("plain flour") is not None
