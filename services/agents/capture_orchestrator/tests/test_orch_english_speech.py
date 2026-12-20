"""Speech that a model rendered in English (Whisper turns Hinglish into English) must not invent ingredients."""

from __future__ import annotations

from andaaz_catalog import CatalogStore
from andaaz_orchestrator.resolver import get_resolver
from andaaz_orchestrator.speech_extractor import _is_dish_name, extract_speech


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


def test_plural_dish_name_is_still_recognized_as_the_dish(catalog: CatalogStore) -> None:
    # Reproduced live, 2026-12-20: "ye thi meri parathas" ("these were my parathas") left
    # "parathas" unresolved, and the old 95-point floor didn't recognize it as the dish name
    # (it scores 93.3 against "paratha"), so it became a garbage "Parathas" ingredient. A real
    # ingredient word stays well clear of this floor even at its closest dish match.
    assert _is_dish_name(catalog, "parathas")
    assert _is_dish_name(catalog, "pohas")
    assert not _is_dish_name(catalog, "aloo")
    assert not _is_dish_name(catalog, "wheat flour")


def test_comparative_filler_after_a_number_is_not_an_unseen_ingredient(catalog: CatalogStore) -> None:
    # Reproduced live, 2026-12-20: the "unseen ingredient introduced by an amount" heuristic
    # ("2 sabzi" -> an unknown ingredient "Sabzi") also fired on ordinary comparative filler
    # right after a number ("2 thicker than before" -> unknown "Thicker than"; "2 try it" ->
    # unknown "Try"), since neither word was in the stopword list. Confirmed this reproduces
    # against the pre-fix lexicon before adding them.
    def unknown_names(text: str) -> list[str]:
        return [m.name for m in extract_speech(text, catalog=catalog).mentions if m.unknown]

    assert unknown_names("cook for 2 thicker than before") == []
    assert unknown_names("add 2 try it") == []
    assert unknown_names("mix 1 thinner than normal") == []


def test_knead_rest_roll_clauses_get_their_technique(catalog: CatalogStore) -> None:
    # Reproduced live, 2026-12-20: these three steps were silently merging into the previous
    # "Add X" step's summary instead of becoming their own step. Root cause: db/seeds/techniques.yaml
    # already has goondhna/rest_dough/belna_roll with full synonym lists, but TECHNIQUE_STEMS in
    # lexicon.py never had stems pointing to them, so a clause with only a knead/rest/roll verb and
    # no add_verb/heat failed _speech_segments()'s "verbs" check and was treated as a fragment.
    text = ("knead the dough for 5 minutes then let it rest for 20 minutes "
            "then roll out the dough with a rolling pin")
    clauses = extract_speech(text, catalog=catalog).clauses
    techniques = [t for c in clauses for t in c.techniques]
    assert "goondhna" in techniques
    assert "rest_dough" in techniques
    assert "belna_roll" in techniques

    hindi = "atta gundho aur phir use dhak kar rakho phir belan se roti belna karo"
    hindi_techniques = [t for c in extract_speech(hindi, catalog=catalog).clauses for t in c.techniques]
    assert "goondhna" in hindi_techniques
    assert "rest_dough" in hindi_techniques
    assert "belna_roll" in hindi_techniques


def test_what_a_dish_is_served_with_is_not_an_ingredient(catalog: CatalogStore) -> None:
    # Reproduced live, 2026-12-20 (real paratha transcript): a closing "these go very very well
    # with any curries, dal, vegetables, curd or just a simple raita" resolved "curd" as a real
    # catalog ingredient (it is one) and added it to the recipe, even though nothing was added --
    # the clause has no add_verb and no measure_verb at all. The comma list after the trigger
    # phrase splits into its own one-word clauses, so the fix has to look past the clause that
    # matched, not just filter that one clause.
    def names(text: str) -> list[str]:
        return [m.name for m in extract_speech(text, catalog=catalog).mentions]

    text = ("these go very very well with any curries, dal, vegetables, curd or just a simple raita. "
            "But they taste even more delicious just by themselves as well.")
    assert names(text) == []

    # A real add right before or after a pairing mention must still survive.
    assert names("add 2 tsp of jeera to the dough; it goes well with curd.") == ["Cumin seeds"]
    assert names("this goes well with curd and raita. now add 2 tsp of turmeric and cook "
                 "for 5 minutes.") == ["Turmeric powder"]
    # "with" is common in genuine add instructions and must not be caught by this on its own.
    assert set(names("mix the flour with water and knead well.")) == {"Water"}
    assert set(names("add turmeric along with salt and stir.")) == {"Turmeric powder", "Salt"}
