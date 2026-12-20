from __future__ import annotations

import pytest

from andaaz_common import DEFAULT_UNITS, ParsedQuantity, convert_to_ml_g, parse_andaaz


def parsed(text: str, **kwargs: object) -> ParsedQuantity:
    return parse_andaaz(text, **kwargs)  # type: ignore[arg-type]


# ───────────────────────────── numbers ─────────────────────────────


@pytest.mark.parametrize(
    ("text", "value", "unit"),
    [
        ("2 tsp", 2.0, "tsp"),
        ("1.5 cup", 1.5, "cup"),
        ("1/4 tsp", 0.25, "tsp"),
        ("1 1/2 tsp salt", 1.5, "tsp"),
        ("1-1/2 cup", 1.5, "cup"),
        ("½ cup", 0.5, "cup"),
        ("1½ cups", 1.5, "cup"),
        ("2¼ tbsp", 2.25, "tbsp"),
        ("¾ katori", 0.75, "katori"),
        ("⅓ cup", pytest.approx(1 / 3), "cup"),
        ("⅔ cup", pytest.approx(2 / 3), "cup"),
        ("⅛ tsp", 0.125, "tsp"),
        ("100g paneer", 100.0, "g"),
        ("250 ml milk", 250.0, "ml"),
        ("1.5l", 1.5, "l"),
        ("2 kg aata", 2.0, "kg"),
        ("one cup", 1.0, "cup"),
        ("half cup", 0.5, "cup"),
    ],
)
def test_ascii_and_unicode_numbers(text: str, value: float, unit: str) -> None:
    q = parsed(text)
    assert q.value == value
    assert q.unit_code == unit
    assert q.is_vague is False and q.is_relative is False


@pytest.mark.parametrize(
    ("text", "value", "unit", "remainder"),
    [
        ("२ चम्मच", 2.0, "chammach", ""),
        ("१ १/२ कटोरी", 1.5, "katori", ""),
        ("४ चम्मच चीनी", 4.0, "chammach", "चीनी"),
        ("१०० ग्राम", 100.0, "g", ""),
        ("आधा कटोरी", 0.5, "katori", ""),
        ("डेढ़ चम्मच", 1.5, "chammach", ""),
        ("ढाई कप", 2.5, "cup", ""),
        ("एक गिलास दूध", 1.0, "glass", "दूध"),
        ("२½ चम्मच", 2.5, "chammach", ""),
    ],
)
def test_devanagari_numerals_and_words(text: str, value: float, unit: str, remainder: str) -> None:
    q = parsed(text)
    assert (q.value, q.unit_code, q.remainder_text) == (value, unit, remainder)


def test_other_indic_digits_are_normalised() -> None:
    assert parsed("೩ ಚಮಚ").value == 3.0  # Kannada digit
    assert parsed("௫ கப்").value == 5.0  # Tamil digit


@pytest.mark.parametrize(
    ("text", "value", "unit"),
    [
        ("dedh chammach cheeni", 1.5, "chammach"),
        ("dhai katori", 2.5, "katori"),
        ("aadha cup", 0.5, "cup"),
        ("aadhi katori", 0.5, "katori"),
        ("adhe glass", 0.5, "glass"),
        ("pauna chammach", 0.75, "chammach"),
        ("paune do chammach", 1.75, "chammach"),
        ("paune teen katori", 2.75, "katori"),
        ("sawa chammach", 1.25, "chammach"),
        ("sawa do katori", 2.25, "katori"),
        ("sawa teen cup", 3.25, "cup"),
        ("sadhe teen katori", 3.5, "katori"),
        ("sadhe char chammach", 4.5, "chammach"),
        ("ek chammach", 1.0, "chammach"),
        ("do katori", 2.0, "katori"),
        ("teen glass", 3.0, "glass"),
        ("char tsp", 4.0, "tsp"),
        ("chaar tsp", 4.0, "tsp"),
        ("paanch tsp", 5.0, "tsp"),
        ("panch tsp", 5.0, "tsp"),
        ("chheh tsp", 6.0, "tsp"),
        ("saat tsp", 7.0, "tsp"),
        ("aath tsp", 8.0, "tsp"),
        ("nau tsp", 9.0, "tsp"),
        ("das tsp", 10.0, "tsp"),
        ("barah tsp", 12.0, "tsp"),
        ("aik chamacha", 1.0, "chammach"),
        ("ondu chamacha", 1.0, "chammach"),
        ("eradu chamacha", 2.0, "chammach"),
        ("oru kinnam", 1.0, "katori"),
        ("rendu spoon", 2.0, "chammach"),
        ("okati chencha", 1.0, "chammach"),
        ("don vati", 2.0, "katori"),
        ("ardha batlu", 0.5, "katori"),
        ("ardhi vati", 0.5, "katori"),
    ],
)
def test_hindi_hinglish_and_regional_number_words(text: str, value: float, unit: str) -> None:
    q = parsed(text)
    assert q.value == value, text
    assert q.unit_code == unit, text


def test_dedh_chammach_cheeni_is_cleanly_split() -> None:
    q = parsed("dedh chammach cheeni")
    assert (q.value, q.unit_code, q.remainder_text) == (1.5, "chammach", "cheeni")
    assert q.unit_raw == "chammach"
    assert q.ml_nominal == pytest.approx(15.0)


# ───────────────────────────── ranges ─────────────────────────────


@pytest.mark.parametrize(
    ("text", "lo", "hi"),
    [
        ("2-3 chammach", 2.0, 3.0),
        ("2 - 3 chammach", 2.0, 3.0),
        ("2–3 chammach", 2.0, 3.0),
        ("do se teen chammach", 2.0, 3.0),
        ("do-teen chammach", 2.0, 3.0),
        ("do teen chammach", 2.0, 3.0),
        ("ek-aad chammach", 1.0, 2.0),
        ("ek-aadh chammach", 1.0, 2.0),
        ("ek aad chammach", 1.0, 2.0),
        ("1 to 2 chammach", 1.0, 2.0),
        ("1 se 2 chammach", 1.0, 2.0),
        ("char se paanch chammach", 4.0, 5.0),
        ("paanch-das chammach", 5.0, 10.0),
    ],
)
def test_ranges(text: str, lo: float, hi: float) -> None:
    q = parsed(text)
    assert (q.value_lo, q.value_hi) == (lo, hi), text
    assert q.value == pytest.approx((lo + hi) / 2)
    assert q.unit_code == "chammach"


def test_ek_aad_nominal_is_one_and_a_half() -> None:
    assert parsed("ek-aad chammach").value == 1.5


def test_range_propagates_uncertainty_to_ml() -> None:
    q = parsed("do se teen katori")
    assert q.ml_lo == pytest.approx(2 * 100)
    assert q.ml_nominal == pytest.approx(2.5 * 150)
    assert q.ml_hi == pytest.approx(3 * 200)
    assert q.sigma_ml == pytest.approx((q.ml_hi - q.ml_lo) / 3.29)


def test_single_values_have_no_range_bounds() -> None:
    q = parsed("2 cups")
    assert q.value_lo is None and q.value_hi is None


# ───────────────────────────── modifiers ─────────────────────────────


@pytest.mark.parametrize(
    ("text", "modifier", "factor"),
    [
        ("1 katori bhar ke cheeni", "bhar_ke", 1.25),
        ("ek katori bhar cheeni", "bhar_ke", 1.25),
        ("1 cup heaped", "heaped", 1.25),
        ("heaped tsp", "heaped", 1.25),
        ("2 tbsp heaping", "heaped", 1.25),
        ("full katori", "full", 1.25),
        ("packed cup", "packed", 1.15),
        ("1 cup packed", "packed", 1.15),
        ("rounded tsp", "rounded", 1.15),
        ("level tbsp", "level", 1.0),
        ("sapaat chammach", "level", 1.0),
        ("scant cup", "scant", 0.8),
        ("halka sa chammach", "scant", 0.8),
        ("chhota katori", "chhota", 0.75),
        ("bada katori", "bada", 1.4),
        ("ek bada glass", "bada", 1.4),
        ("double katori", "double", 2.0),
        ("poori bhar ke katori", "bhar_ke", 1.25),
    ],
)
def test_modifiers(text: str, modifier: str, factor: float) -> None:
    q = parsed(text)
    assert q.modifier == modifier, text
    assert q.modifier_factor == pytest.approx(factor)


def test_modifier_scales_volume() -> None:
    plain = parsed("1 katori cheeni")
    heaped = parsed("1 katori bhar ke cheeni")
    assert heaped.remainder_text == "cheeni"
    assert heaped.ml_nominal == pytest.approx(plain.ml_nominal * 1.25)  # type: ignore[operator]
    assert heaped.value == 1.0


def test_size_words_do_not_apply_to_precise_units() -> None:
    q = parsed("bada tsp")
    assert q.modifier == "bada" and q.modifier_factor == 1.0


@pytest.mark.parametrize("text", ["mutthi bhar cheeni", "ek mutthi bhar cheeni", "mutthi bhar ke cheeni"])
def test_mutthi_bhar_is_one_fistful_not_heaped(text: str) -> None:
    q = parsed(text)
    assert q.unit_code == "mutthi"
    assert q.value == 1.0
    assert q.modifier_factor == 1.0 and q.modifier is None
    assert q.remainder_text == "cheeni"
    assert q.ml_nominal == pytest.approx(50.0)


def test_chutki_bhar_is_one_pinch_not_heaped() -> None:
    q = parsed("chutki bhar namak")
    assert (q.unit_code, q.value, q.modifier_factor, q.remainder_text) == ("chutki", 1.0, 1.0, "namak")
    assert parsed("2 chutki bhar namak").value == 2.0


def test_poori_bhar_ke_does_apply_the_factor_to_mutthi() -> None:
    q = parsed("mutthi poori bhar ke cheeni")
    assert q.unit_code == "mutthi" and q.modifier_factor == pytest.approx(1.25)
    assert q.ml_nominal == pytest.approx(62.5)


def test_masala_dabba_spoon_is_a_small_tsp() -> None:
    q = parsed("masala dabba spoon haldi")
    assert q.unit_code == "tsp" and q.unit_raw == "masala dabba spoon"
    assert q.modifier_factor == 0.5 and q.ml_nominal == pytest.approx(2.5)
    assert q.remainder_text == "haldi"


# ───────────────────────────── relative & vague ─────────────────────────────


@pytest.mark.parametrize(
    ("text", "kind", "factor"),
    [
        ("utna hi", "same_as_previous", 1.0),
        ("utna hi doodh", "same_as_previous", 1.0),
        ("barabar", "same_as_previous", 1.0),
        ("same amount", "same_as_previous", 1.0),
        ("उतना ही", "same_as_previous", 1.0),
        ("uska aadha", "half_of_previous", 0.5),
        ("half of that", "half_of_previous", 0.5),
        ("उसका आधा", "half_of_previous", 0.5),
        ("uska dugna", "double_of_previous", 2.0),
        ("double of that", "double_of_previous", 2.0),
    ],
)
def test_relative_references(text: str, kind: str, factor: float) -> None:
    q = parsed(text)
    assert q.is_relative is True
    assert q.relative_kind == kind
    assert q.relative_factor == factor
    assert q.value is None and q.is_vague is False


def test_relative_keeps_the_ingredient_name() -> None:
    assert parsed("utna hi doodh").remainder_text == "doodh"
    assert parsed("doodh utna hi").remainder_text == "doodh"


@pytest.mark.parametrize(
    "text",
    [
        "swaad anusaar",
        "thoda sa",
        "zara sa",
        "andaaz se",
        "to taste",
        "as needed",
        "swalpa",
        "konjam",
        "konchem",
        "chavinusar",
        "स्वादानुसार",
        "थोड़ा सा",
        "jitna chahiye",
    ],
)
def test_vague_expressions(text: str) -> None:
    q = parsed(text)
    assert q.is_vague is True
    assert q.unit_code == "to_taste"
    assert q.value is None and q.ml_nominal is None


def test_vague_with_ingredient_names() -> None:
    q = parsed("namak swaad anusaar")
    assert q.is_vague and q.remainder_text == "namak"
    q = parsed("thoda sa adrak kootke")
    assert q.is_vague and q.remainder_text == "adrak kootke"


def test_numeric_amount_wins_over_vague_words() -> None:
    q = parsed("andaaz se 2 chammach")
    assert q.is_vague is False and q.value == 2.0 and q.unit_code == "chammach"


# ───────────────────────────── units ─────────────────────────────


@pytest.mark.parametrize(
    ("text", "code", "raw"),
    [
        ("1 chai ka chammach", "tsp", "chai ka chammach"),
        ("1 chhota chammach", "tsp", "chhota chammach"),
        ("1 bada chammach", "tbsp", "bada chammach"),
        ("1 kai pidi", "mutthi", "kai pidi"),
        ("1 katori", "katori", "katori"),
        ("1 batlu", "katori", "batlu"),
        ("1 vati", "katori", "vati"),
        ("1 kinnam", "katori", "kinnam"),
        ("1 ginne", "katori", "ginne"),
        ("1 kalchul", "karchi", "kalchul"),
        ("1 sautu", "karchi", "sautu"),
        ("1 pali", "karchi", "pali"),
        ("1 gilaas", "glass", "gilaas"),
        ("1 lota", "glass", "lota"),
        ("1 tukda", "piece", "tukda"),
        ("1 dana", "piece", "dana"),
        ("2 pieces", "piece", "pieces"),
        ("3 seeti", "seeti", "seeti"),
        ("2 ubaal", "ubaal", "ubaal"),
        ("1 boond", "boond", "boond"),
        ("1 dhaar", "dhaar", "dhaar"),
        ("1 sprig", "sprig", "sprig"),
        ("1 bunch", "bunch", "bunch"),
        ("1 gaddi", "bunch", "gaddi"),
        ("2 cups", "cup", "cups"),
        ("2 tablespoons", "tbsp", "tablespoons"),
        ("5 min", "minute", "min"),
        ("1 inch", "inch", "inch"),
    ],
)
def test_units_match_longest_first(text: str, code: str, raw: str) -> None:
    q = parsed(text)
    assert (q.unit_code, q.unit_raw) == (code, raw)


def test_multi_word_unit_beats_its_parts() -> None:
    assert parsed("chhota chammach").unit_code == "tsp"
    assert parsed("chhota katori").unit_code == "katori"  # no multi-word unit: modifier + unit
    assert parsed("chai ka chammach").unit_code == "tsp"


def test_inch_ka_tukda_and_kali_mirch() -> None:
    q = parsed("1 inch ka tukda adrak")
    assert (q.unit_code, q.remainder_text) == ("inch", "adrak")
    q = parsed("do kali mirch")
    assert q.unit_code is None and q.count == 2.0 and q.remainder_text == "kali mirch"
    q = parsed("kali mirch 1 tsp")
    assert (q.unit_code, q.remainder_text) == ("tsp", "kali mirch")


def test_paav_is_a_quarter_kilo() -> None:
    for text in ("ek paav", "paav kilo", "paav"):
        q = parsed(text)
        assert (q.unit_code, q.value) == ("kg", 0.25), text
        assert q.g_nominal == 250.0
    assert parsed("do paav aloo").g_nominal == 500.0
    assert parsed("paav katori").unit_code == "katori" and parsed("paav katori").value == 0.25
    assert parsed("aadha kilo").g_nominal == 500.0
    assert parsed("sawa kilo").g_nominal == 1250.0


def test_ingredient_before_quantity_and_filler_words() -> None:
    assert parsed("namak 1 tsp").remainder_text == "namak"
    q = parsed("2 cups of water")
    assert (q.value, q.unit_code, q.remainder_text) == (2.0, "cup", "water")
    assert parsed("about 2 cups").value == 2.0


def test_number_without_unit_is_a_count() -> None:
    q = parsed("do elaichi")
    assert (q.value, q.unit_code, q.count, q.remainder_text) == (2.0, None, 2.0, "elaichi")


def test_unparseable_and_empty_text() -> None:
    assert parsed("").value is None and parsed("").remainder_text == ""
    q = parsed("xyz")
    assert q.value is None and q.unit_code is None and q.remainder_text == "xyz"
    assert q.raw == "xyz"


def test_catalog_unit_table_can_extend_the_parser() -> None:
    units = {
        "ladle": {"code": "ladle", "kind": "volume", "ml_lo": 80, "ml_nominal": 100, "ml_hi": 120,
                  "synonyms": {"hi": ["jhara"]}},
    }  # fmt: skip
    q = parsed("2 jhara dal", units=units)
    assert q.unit_code == "ladle" and q.ml_nominal == pytest.approx(200.0)
    assert parsed("2 katori", units=units).unit_code == "katori"  # built-ins remain available


# ───────────────────────────── conversion ─────────────────────────────


def test_volume_conversion_with_density() -> None:
    out = convert_to_ml_g(2, "tsp", density_g_per_ml=0.85)
    assert out["ml_lo"] == pytest.approx(8) and out["ml_nominal"] == pytest.approx(10)
    assert out["ml_hi"] == pytest.approx(12)
    assert out["g_nominal"] == pytest.approx(8.5)
    assert out["sigma_ml"] == pytest.approx(4 / 3.29)
    assert out["count"] is None


def test_volume_without_density_has_no_grams() -> None:
    out = convert_to_ml_g(1, "katori")
    assert out["ml_nominal"] == 150 and out["g_nominal"] is None


def test_mass_conversion_and_density() -> None:
    out = convert_to_ml_g(2, "kg")
    assert out["g_nominal"] == 2000 and out["ml_nominal"] is None
    out = convert_to_ml_g(500, "g", density_g_per_ml=0.5)
    assert out["ml_nominal"] == pytest.approx(1000)


def test_count_and_length_use_typical_piece_weight() -> None:
    assert convert_to_ml_g(3, "piece", typical_piece_g=50) == {
        "ml_lo": None, "ml_nominal": None, "ml_hi": None,
        "g_lo": 150, "g_nominal": 150, "g_hi": 150, "count": 3, "sigma_ml": None,
    }  # fmt: skip
    assert convert_to_ml_g(2, "inch", typical_piece_g=6)["g_nominal"] == 12
    assert convert_to_ml_g(3, "seeti")["count"] == 3
    assert convert_to_ml_g(3, "piece")["g_nominal"] is None


def test_modifier_factor_and_unknown_unit() -> None:
    assert convert_to_ml_g(1, "cup", modifier_factor=1.15)["ml_nominal"] == pytest.approx(276)
    assert all(v is None for v in convert_to_ml_g(1, "furlong").values())


def test_parse_applies_density_and_sigma() -> None:
    q = parsed("2 tbsp", density_g_per_ml=0.9)
    assert q.ml_nominal == pytest.approx(30) and q.g_nominal == pytest.approx(27)
    assert q.sigma_ml == pytest.approx((36 - 24) / 3.29)


def test_default_unit_table_agrees_with_the_seed_file() -> None:
    """The built-in table is a standalone subset of ``db/seeds/units.yaml``; shared codes must agree."""
    import yaml

    from andaaz_common import REPO_ROOT

    seed = yaml.safe_load((REPO_ROOT / "db" / "seeds" / "units.yaml").read_text(encoding="utf-8"))
    seeded = {u["code"]: u for u in seed["units"]}
    core = {"ml", "l", "g", "kg", "tsp", "chammach", "tbsp", "karchi", "katori", "cup", "glass",
            "chutki", "mutthi", "piece", "inch", "seeti", "minute", "to_taste"}  # fmt: skip
    assert core <= set(seeded) and core <= set(DEFAULT_UNITS)
    for code, built_in in DEFAULT_UNITS.items():
        if code not in seeded:
            continue
        assert built_in["kind"] == seeded[code]["kind"], code
        for key in ("ml_lo", "ml_nominal", "ml_hi", "g_nominal"):
            assert built_in.get(key) == seeded[code].get(key), (code, key)


def test_parser_works_with_the_full_catalog_unit_table() -> None:
    import yaml

    from andaaz_common import REPO_ROOT

    seed = yaml.safe_load((REPO_ROOT / "db" / "seeds" / "units.yaml").read_text(encoding="utf-8"))
    units = {u["code"]: u for u in seed["units"]}
    for text in (
        "dedh chammach cheeni",
        "1 katori bhar ke cheeni",
        "mutthi bhar cheeni",
        "chhota chammach",
        "do se teen katori",
        "do kali mirch",
        "thoda sa adrak",
    ):
        rich, builtin = parse_andaaz(text, units=units), parse_andaaz(text)
        assert (rich.value, rich.unit_code, rich.modifier_factor, rich.is_vague, rich.remainder_text) == (
            builtin.value, builtin.unit_code, builtin.modifier_factor, builtin.is_vague, builtin.remainder_text,
        ), text  # fmt: skip


def test_devanagari_spoon_names_and_marathi_numbers() -> None:
    from andaaz_common.quantities import parse_andaaz

    tbsp = parse_andaaz("दो टेबलस्पून घी")
    assert (tbsp.value, tbsp.unit_code, tbsp.remainder_text) == (2.0, "tbsp", "घी")
    assert parse_andaaz("एक टीस्पून नमक").unit_code == "tsp"
    assert parse_andaaz("दोन कटोरी पोहे").value == 2.0
