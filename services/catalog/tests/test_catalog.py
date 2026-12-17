"""Comprehensive test suite for andaaz_catalog and db/seeds/*.yaml."""

from __future__ import annotations

import json
import re
import shutil
import sqlite3
import time
from pathlib import Path

import pytest
import yaml

from andaaz_catalog import (
    CatalogStore,
    LookupHit,
    generate_seed_statements,
    normalize_indic_roman,
    phonetic_key,
    render_seed_sql,
    to_rds_data_parameters,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
SEEDS_DIR = REPO_ROOT / "db" / "seeds"
_YAML_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


def _read_yaml(path: Path) -> dict:
    return yaml.load(path.read_text(encoding="utf-8"), Loader=_YAML_LOADER)


@pytest.fixture(scope="module")
def store() -> CatalogStore:
    return CatalogStore(seeds_dir=SEEDS_DIR)


# ── 1. Seed validation, counts & schema invariants ──────────────────────────


def test_validate_seeds_zero_errors(store: CatalogStore) -> None:
    assert store.validate_seeds() == []


def test_minimum_catalog_counts(store: CatalogStore) -> None:
    st = store.stats()
    assert st["units"] >= 45, f"Expected >=45 units, got {st['units']}"
    assert st["ingredients"] >= 320, f"Expected >=320 ingredients, got {st['ingredients']}"
    assert st["utensils"] >= 40, f"Expected >=40 utensils, got {st['utensils']}"
    assert st["techniques"] >= 45, f"Expected >=45 techniques, got {st['techniques']}"
    assert st["dishes"] >= 220, f"Expected >=220 dishes, got {st['dishes']}"
    assert (
        st["dishes_with_ratios"] >= 120
    ), f"Expected >=120 dishes with typical_ratios, got {st['dishes_with_ratios']}"
    assert st["aliases"] >= 5000


def test_all_original_starter_ids_preserved() -> None:
    units_raw = _read_yaml(SEEDS_DIR / "units.yaml")["units"]
    ings_raw = _read_yaml(SEEDS_DIR / "ingredients.yaml")["ingredients"]
    uts_raw = _read_yaml(SEEDS_DIR / "utensils.yaml")["utensils"]
    techs_raw = _read_yaml(SEEDS_DIR / "techniques.yaml")["techniques"]
    dishes_raw = _read_yaml(SEEDS_DIR / "dishes.yaml")["dishes"]

    orig_units = {
        "ml", "l", "g", "kg", "tsp", "chammach", "tbsp", "karchi", "katori",
        "cup", "glass", "chutki", "mutthi", "piece", "inch", "seeti", "minute", "to_taste",
    }
    orig_ingredients = {
        "salt", "sugar", "jaggery", "ghee", "oil", "milk", "khoya", "water",
        "tea_leaves", "carrot", "onion", "tomato", "green_chilli", "ginger",
        "garlic", "turmeric", "red_chilli_powder", "garam_masala", "cumin",
        "mustard_seeds", "asafoetida", "cardamom", "cloves", "cinnamon",
        "curry_leaves", "coriander_leaves", "cashew", "raisins", "sesame",
        "peanuts", "dry_coconut", "rice", "wheat_flour", "besan", "moong_dal",
        "mustard_greens",
    }
    orig_utensils = {
        "katori", "bowl_large", "kadhai", "patila", "tawa", "pressure_cooker_3l",
        "pressure_cooker_5l", "glass_steel", "measuring_cup", "spoon_tea",
        "spoon_dinner", "spoon_table", "karchi", "tea_strainer", "grater", "masala_dabba",
    }
    orig_techniques = {
        "bhunna", "tadka", "ubaalna", "kadhna", "dheemi_aanch", "kaddukas",
        "kaatna", "kootna", "goondhna", "talna", "pressure_cook",
    }
    orig_dishes = {
        "gajar_ka_halwa", "masala_chai", "sarson_ka_saag", "makki_ki_roti",
        "pinni", "gajak", "til_gul", "ellu_bella", "sakkarai_pongal",
        "ven_pongal", "undhiyu", "gond_ke_ladoo", "methi_thepla", "plum_cake", "kulkuls",
    }

    assert orig_units <= {u["code"] for u in units_raw}
    assert orig_ingredients <= {i["id"] for i in ings_raw}
    assert orig_utensils <= {u["id"] for u in uts_raw}
    assert orig_techniques <= {t["id"] for t in techs_raw}
    assert orig_dishes <= {d["id"] for d in dishes_raw}


def test_no_duplicate_ids_and_full_fk_and_physics_bounds() -> None:
    slug_re = re.compile(r"^[a-z0-9_]+$")

    units = _read_yaml(SEEDS_DIR / "units.yaml")["units"]
    unit_codes = [u["code"] for u in units]
    assert len(unit_codes) == len(set(unit_codes))
    unit_set = set(unit_codes)
    for u in units:
        assert slug_re.match(u["code"])
        assert u["kind"] in {"volume", "mass", "count", "length", "event_count", "time", "vague"}

    ings = _read_yaml(SEEDS_DIR / "ingredients.yaml")["ingredients"]
    ing_ids = [i["id"] for i in ings]
    assert len(ing_ids) == len(set(ing_ids))
    ing_set = set(ing_ids)
    for ing in ings:
        assert slug_re.match(ing["id"])
        assert ing["sensitivity"] in {"high", "medium", "low"}
        assert ing["default_unit"] in unit_set, f"{ing['id']} has unknown unit {ing['default_unit']}"
        d = ing.get("density_g_per_ml")
        assert d is not None and 0.05 <= d <= 2.5
        for fk, fv in (ing.get("form_densities") or {}).items():
            assert 0.05 <= fv <= 2.5, f"{ing['id']}.{fk} density {fv} out of bounds"

    uts = _read_yaml(SEEDS_DIR / "utensils.yaml")["utensils"]
    ut_ids = [u["id"] for u in uts]
    assert len(ut_ids) == len(set(ut_ids))
    for ut in uts:
        assert slug_re.match(ut["id"])
        assert ut["shape"] in {"frustum", "spherical_cap", "cylinder", "flat", "other"}

    techs = _read_yaml(SEEDS_DIR / "techniques.yaml")["techniques"]
    tc_ids = [t["id"] for t in techs]
    assert len(tc_ids) == len(set(tc_ids))
    for tc in techs:
        assert slug_re.match(tc["id"])

    dishes = _read_yaml(SEEDS_DIR / "dishes.yaml")["dishes"]
    dish_ids = [d["id"] for d in dishes]
    assert len(dish_ids) == len(set(dish_ids))
    for d in dishes:
        assert slug_re.match(d["id"])
        tr = d.get("typical_ratios")
        if tr:
            assert isinstance(tr.get("basis"), str) and tr["basis"].strip()
            for k, v in tr.items():
                if k == "basis":
                    continue
                assert k.endswith(("_g", "_ml", "_count"))
                base_ing = re.sub(r"_(g|ml|count)$", "", k)
                assert base_ing in ing_set
                assert isinstance(v, list) and len(v) == 2
                assert 0 <= v[0] <= v[1] and v[1] > 0


def test_sources_md_exists() -> None:
    sources_md = SEEDS_DIR / "SOURCES.md"
    assert sources_md.is_file()
    content = sources_md.read_text(encoding="utf-8")
    assert "IFCT" in content
    assert "USDA" in content


# ── 2. Transliteration & phonetic folding ───────────────────────────────────


@pytest.mark.parametrize(
    ("variant_a", "variant_b"),
    [
        ("zeera", "jeera"),
        ("Pyaaz", "pyaz"),
        ("dhaniya", "dhania"),
        ("chhota chammach", "chota chamach"),
        ("kadhai", "kadai"),
        ("bhunna", "buna"),
        ("phulka", "fulka"),
        ("ghee", "ghi"),
        ("shakkar", "shakar"),
        ("qeema", "keema"),
        ("chhole", "chole"),
        ("gajjar", "gajar"),
        ("haldee", "haldi"),
        ("sabzi", "sabji"),
        ("mutthi", "muthi"),
    ],
)
def test_phonetic_key_equivalences(variant_a: str, variant_b: str) -> None:
    assert phonetic_key(variant_a) == phonetic_key(variant_b)


def test_native_scripts_preserved_in_transliterate() -> None:
    for native in ("चीनी", "जीरा", "ಉಪ್ಪು", "ಸಕ್ಕರೆ", "பால்", "ఉప్పు", "সর্ষে"):
        assert normalize_indic_roman(native) == native
        assert phonetic_key(native) == native


# ── 3. Multilingual, phonetic, native-script, typo & unseen lookups (40+) ───


@pytest.mark.parametrize(
    ("kind", "query", "lang", "expected_id"),
    [
        # Romanized Hindi & Hinglish phonetic variants
        ("ingredient", "zeera", None, "cumin"),
        ("ingredient", "pyaz", None, "onion"),
        ("ingredient", "dhania", "hi", "coriander_leaves"),
        ("ingredient", "sabut dhaniya", "hi", "coriander_seeds"),
        ("ingredient", "haldee", "hi", "turmeric"),
        ("ingredient", "gajjar", "hi", "carrot"),
        ("ingredient", "chhole", "hi", "kabuli_chana"),
        ("ingredient", "hing", "hi", "asafoetida"),
        ("ingredient", "elaichi", "hi", "cardamom"),
        ("ingredient", "sendha namak", "hi", "rock_salt"),
        # Marathi Romanized & Devanagari
        ("ingredient", "kanda", "mr", "onion"),
        ("ingredient", "kothimbir", "mr", "coriander_leaves"),
        ("ingredient", "शेंगदाणा", "mr", "peanuts"),
        ("ingredient", "मीठ", "mr", "salt"),
        ("technique", "फोडणी", "mr", "tadka"),
        ("unit", "वाटी", "mr", "katori"),
        # Hindi Devanagari native script
        ("ingredient", "चीनी", "hi", "sugar"),
        ("ingredient", "जीरा", "hi", "cumin"),
        ("ingredient", "लहसुन", "hi", "garlic"),
        ("ingredient", "हल्दी", "hi", "turmeric"),
        ("dish", "गाजर का हलवा", "hi", "gajar_ka_halwa"),
        ("unit", "चुटकी भर", "hi", "chutki"),
        # Kannada Romanized & native script
        ("ingredient", "ಉಪ್ಪು", "kn", "salt"),
        ("ingredient", "ಸಕ್ಕರೆ", "kn", "sugar"),
        ("ingredient", "ಬೆಲ್ಲ", "kn", "jaggery"),
        ("ingredient", "eerulli", "kn", "onion"),
        ("ingredient", "togari bele", "kn", "toor_dal"),
        ("technique", "oggarane", "kn", "tadka"),
        ("dish", "ಎಳ್ಳು ಬೆಲ್ಲ", "kn", "ellu_bella"),
        # Tamil Romanized & native script
        ("ingredient", "பால்", "ta", "milk"),
        ("ingredient", "உப்பு", "ta", "salt"),
        ("ingredient", "வெங்காயம்", "ta", "onion"),
        ("ingredient", "karuveppilai", "ta", "curry_leaves"),
        ("ingredient", "thuvaram paruppu", "ta", "toor_dal"),
        ("utensil", "anjarai petti", "ta", "masala_dabba"),
        ("dish", "சர்க்கரை பொங்கல்", "ta", "sakkarai_pongal"),
        # Telugu Romanized & native script
        ("ingredient", "ఉప్పు", "te", "salt"),
        ("ingredient", "పంచదార", "te", "sugar"),
        ("ingredient", "నెయ్యి", "te", "ghee"),
        ("ingredient", "jeelakarra", "te", "cumin"),
        ("unit", "గుప్పెడు", "te", "mutthi"),
        # Household units & utensils & techniques
        ("unit", "mutthi bhar", "hi", "mutthi"),
        ("unit", "masala dabba spoon", "en", "masala_dabba_spoon"),
        ("unit", "chai ka cup", "hi", "chai_cup"),
        ("unit", "ek pao", "hi", "pao"),
        ("utensil", "masala dabba", None, "masala_dabba"),
        ("utensil", "kadai", None, "kadhai"),
        ("utensil", "appachatti", "ml", "appam_pan"),
        ("dish", "gajrela", "hi", "gajar_ka_halwa"),
        # Typos & fuzzy misspellings
        ("ingredient", "turmric", None, "turmeric"),
        ("ingredient", "corriander powder", None, "coriander_powder"),
        ("ingredient", "cinamon", None, "cinnamon"),
        ("dish", "masla dosa", None, "masala_dosa"),
        ("dish", "panner butter masala", None, "paneer_butter_masala"),
        ("utensil", "presure cooker 3l", None, "pressure_cooker_3l"),
        ("technique", "bhuna", "hi", "bhunna"),
    ],
)
def test_multilingual_and_fuzzy_lookups(
    store: CatalogStore,
    kind: str,
    query: str,
    lang: str | None,
    expected_id: str,
) -> None:
    lookup_fn = getattr(store, f"lookup_{kind}")
    hits: list[LookupHit] = lookup_fn(query, lang=lang, limit=5)
    assert hits, f"Expected match for {kind}={query!r} (lang={lang}), got []"
    assert (
        hits[0].id == expected_id
    ), f"For {kind}={query!r}, expected {expected_id!r}, got {[(h.id, h.score) for h in hits]}"
    assert 60.0 <= hits[0].score <= 100.0


@pytest.mark.parametrize(
    ("kind", "unseen_query"),
    [
        ("ingredient", "quantum carburetor"),
        ("ingredient", "unobtainium crystal 99"),
        ("dish", "martian plutonium casserole"),
        ("unit", "xylophone"),
        ("unit", "megaparsec"),
        ("utensil", "hydraulic excavator"),
        ("technique", "nuclear fusion welding"),
        ("ingredient", ""),
        ("dish", "   "),
    ],
)
def test_unseen_queries_return_empty(
    store: CatalogStore, kind: str, unseen_query: str
) -> None:
    lookup_fn = getattr(store, f"lookup_{kind}")
    hits = lookup_fn(unseen_query)
    assert hits == []


# ── 4. Densities, getters & keyterm export ──────────────────────────────────


def test_get_density_with_forms(store: CatalogStore) -> None:
    assert store.get_density("carrot") == pytest.approx(0.45)
    assert store.get_density("carrot", form="grated") == pytest.approx(0.45)
    assert store.get_density("carrot", form="chopped") == pytest.approx(0.55)
    assert store.get_density("carrot", form="whole") == pytest.approx(0.65)

    assert store.get_density("onion", form="finely_chopped") == pytest.approx(0.62)
    assert store.get_density("onion", form="paste") == pytest.approx(0.98)
    assert store.get_density("sugar", form="granulated") == pytest.approx(0.85)
    assert store.get_density("sugar", form="powder") == pytest.approx(0.56)
    assert store.get_density("sugar", form="powdered") == pytest.approx(0.56)
    assert store.get_density("paneer", form="cubed") == pytest.approx(0.65)
    assert store.get_density("paneer", form="crumbled") == pytest.approx(0.48)
    assert store.get_density("paneer", form="unknown_form") == pytest.approx(0.65)
    assert store.get_density("nonexistent_ingredient") is None


def test_getters_maps_and_keyterms(store: CatalogStore) -> None:
    assert store.get_ingredient("turmeric")["canonical_name"] == "Turmeric powder"
    assert store.get_dish("gajar_ka_halwa")["typical_ratios"]["basis"] == "1 kg carrot"
    assert store.get_unit("chai_cup")["ml_nominal"] == 150
    assert store.get_ingredient("does_not_exist") is None

    units_map = store.all_units_map()
    assert "katori" in units_map and "masala_dabba_spoon" in units_map

    ing_map = store.ingredient_meta_map()
    assert ing_map["basmati_rice"]["typical_grain_mm"] == pytest.approx(7.2)
    assert ing_map["onion"]["typical_piece_g"] == pytest.approx(110.0)

    kt_hi = store.export_keyterms(langs=["hi-IN", "en"], limit=120)
    assert len(kt_hi) == 120
    assert len({k.lower() for k in kt_hi}) == 120


# ── 5. SQLite cache persistence, auto-rebuild & negative seed validation ────


def test_sqlite_cache_persistence_and_auto_rebuild(tmp_path: Path) -> None:
    tmp_seeds = tmp_path / "seeds"
    shutil.copytree(SEEDS_DIR, tmp_seeds)
    db_file = tmp_path / "cache" / "catalog.sqlite"

    # 1. Cold build populates SQLite + FTS5
    s1 = CatalogStore(seeds_dir=tmp_seeds, db_path=db_file)
    assert db_file.is_file()
    assert s1.cache_rebuilt is True
    sha1 = s1.seeds_sha256
    s1.close()

    # 2. Warm open reuses SQLite cache without rebuilding
    s2 = CatalogStore(seeds_dir=tmp_seeds, db_path=db_file)
    assert s2.cache_rebuilt is False
    assert s2.seeds_sha256 == sha1
    assert s2.lookup_ingredient("zeera")[0].id == "cumin"

    # 3. Mutating YAML triggers automatic cache rebuild
    time.sleep(0.01)
    ing_path = tmp_seeds / "ingredients.yaml"
    extra_yaml = (
        "\n  - id: heirloom_pahadi_jakhiya\n"
        "    canonical_name: Pahadi Jakhiya Seeds\n"
        "    category: spice\n"
        "    density_g_per_ml: 0.58\n"
        "    sensitivity: medium\n"
        "    default_unit: tsp\n"
        "    scale_class: spice\n"
        "    synonyms:\n"
        "      hi: [jakhiya, जखिया]\n"
    )
    ing_path.write_text(ing_path.read_text(encoding="utf-8") + extra_yaml, encoding="utf-8")

    # Live open instance detects file change and rebuilds on next lookup
    hits_live = s2.lookup_ingredient("जखिया", lang="hi")
    assert hits_live and hits_live[0].id == "heirloom_pahadi_jakhiya"
    assert s2.seeds_sha256 != sha1
    s2.close()

    # Fresh instance sees matching updated digest in SQLite cache
    s3 = CatalogStore(seeds_dir=tmp_seeds, db_path=db_file)
    assert s3.cache_rebuilt is False
    assert s3.get_ingredient("heirloom_pahadi_jakhiya") is not None
    s3.close()


def test_validate_seeds_catches_invalid_records(tmp_path: Path) -> None:
    tmp_seeds = tmp_path / "bad_seeds"
    shutil.copytree(SEEDS_DIR, tmp_seeds)
    ing_path = tmp_seeds / "ingredients.yaml"
    bad_entry = (
        "\n  - id: broken_item\n"
        "    canonical_name: Broken Item\n"
        "    category: spice\n"
        "    density_g_per_ml: 9.99\n"
        "    sensitivity: extreme\n"
        "    default_unit: nonexistent_unit\n"
    )
    ing_path.write_text(ing_path.read_text(encoding="utf-8") + bad_entry, encoding="utf-8")

    bad_store = CatalogStore(seeds_dir=tmp_seeds)
    errs = bad_store.validate_seeds()
    assert len(errs) >= 3
    joined = "\n".join(errs)
    assert "density_g_per_ml" in joined
    assert "sensitivity" in joined
    assert "nonexistent_unit" in joined


# ── 6. Aurora idempotent SQL seed generation ────────────────────────────────


def test_aurora_seed_statements_and_sqlite_execution(store: CatalogStore) -> None:
    pg_stmts = generate_seed_statements(store, dialect="postgres")
    st = store.stats()
    expected_total = (
        st["units"] + st["ingredients"] + st["utensils"] + st["techniques"] + st["dishes"]
    )
    assert len(pg_stmts) == expected_total

    # Verify FK-safe ordering (all units come before ingredients_catalog)
    tables_order = [s.table for s in pg_stmts]
    last_unit_idx = max(i for i, t in enumerate(tables_order) if t == "units")
    first_ing_idx = min(i for i, t in enumerate(tables_order) if t == "ingredients_catalog")
    assert last_unit_idx < first_ing_idx

    for s in pg_stmts[:10]:
        assert "INSERT INTO" in s.sql
        assert "ON CONFLICT" in s.sql
        assert "DO UPDATE SET" in s.sql
        rds_params = to_rds_data_parameters(s.params)
        assert len(rds_params) == len(s.params)
        syn_param = next(p for p in rds_params if p["name"] == "synonyms")
        assert syn_param["typeHint"] == "JSON"
        json.loads(syn_param["value"]["stringValue"])

    rendered_sql = render_seed_sql(store)
    assert rendered_sql.startswith("-- Auto-generated")
    assert "BEGIN;" in rendered_sql and rendered_sql.strip().endswith("COMMIT;")
    assert "'::jsonb" in rendered_sql

    # Execute every parameterized statement twice in an in-memory SQLite mirror of 0001_init.sql
    # with FOREIGN KEY and CHECK constraints enforced to verify idempotency and constraint safety!
    conn = sqlite3.connect(":memory:")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(
        """
        CREATE TABLE units (
            code        TEXT PRIMARY KEY,
            kind        TEXT NOT NULL CHECK (kind IN ('volume', 'mass', 'count', 'length', 'event_count', 'time', 'vague')),
            ml_lo       NUMERIC,
            ml_nominal  NUMERIC,
            ml_hi       NUMERIC,
            g_nominal   NUMERIC,
            synonyms    TEXT NOT NULL DEFAULT '{}',
            notes       TEXT
        );
        CREATE TABLE ingredients_catalog (
            id                TEXT PRIMARY KEY,
            canonical_name    TEXT NOT NULL,
            category          TEXT NOT NULL,
            density_g_per_ml  NUMERIC,
            sensitivity       TEXT NOT NULL DEFAULT 'medium' CHECK (sensitivity IN ('high', 'medium', 'low')),
            default_unit      TEXT REFERENCES units(code),
            synonyms          TEXT NOT NULL DEFAULT '{}',
            notes             TEXT
        );
        CREATE TABLE utensils_catalog (
            id                   TEXT PRIMARY KEY,
            name                 TEXT NOT NULL,
            shape                TEXT NOT NULL CHECK (shape IN ('frustum', 'spherical_cap', 'cylinder', 'flat', 'other')),
            nominal_capacity_ml  NUMERIC,
            nominal_diameter_cm  NUMERIC,
            nominal_depth_cm     NUMERIC,
            base_ratio           NUMERIC,
            synonyms             TEXT NOT NULL DEFAULT '{}',
            notes                TEXT
        );
        CREATE TABLE techniques_catalog (
            id           TEXT PRIMARY KEY,
            name         TEXT NOT NULL,
            description  TEXT NOT NULL,
            visual_cues  TEXT NOT NULL DEFAULT '[]',
            audio_cues   TEXT NOT NULL DEFAULT '[]',
            synonyms     TEXT NOT NULL DEFAULT '{}'
        );
        CREATE TABLE dishes_catalog (
            id              TEXT PRIMARY KEY,
            name            TEXT NOT NULL,
            region          TEXT,
            festival_tags   TEXT NOT NULL DEFAULT '[]',
            typical_ratios  TEXT NOT NULL DEFAULT '{}',
            synonyms        TEXT NOT NULL DEFAULT '{}',
            notes           TEXT
        );
        """
    )

    sqlite_stmts = generate_seed_statements(store, dialect="sqlite")
    # Pass 1: initial insert
    with conn:
        for stmt in sqlite_stmts:
            conn.execute(stmt.sql, stmt.params)
    # Pass 2: idempotent upsert (ON CONFLICT DO UPDATE)
    with conn:
        for stmt in sqlite_stmts:
            conn.execute(stmt.sql, stmt.params)

    assert conn.execute("SELECT COUNT(*) FROM units").fetchone()[0] == st["units"]
    assert (
        conn.execute("SELECT COUNT(*) FROM ingredients_catalog").fetchone()[0]
        == st["ingredients"]
    )
    assert (
        conn.execute("SELECT COUNT(*) FROM utensils_catalog").fetchone()[0] == st["utensils"]
    )
    assert (
        conn.execute("SELECT COUNT(*) FROM techniques_catalog").fetchone()[0]
        == st["techniques"]
    )
    assert conn.execute("SELECT COUNT(*) FROM dishes_catalog").fetchone()[0] == st["dishes"]
    conn.close()
