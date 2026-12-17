"""Idempotent Aurora PostgreSQL (and SQLite-testable) SQL seed generator for db/migrations/0001_init.sql."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Literal

from andaaz_catalog.store import CatalogStore


@dataclass(slots=True, frozen=True)
class SeedStatement:
    """Parameterized idempotent INSERT ... ON CONFLICT DO UPDATE statement."""

    table: str
    sql: str
    params: dict[str, Any]


def _pg_text_array_literal(items: list[str]) -> str:
    """Format a Python list[str] as a PostgreSQL text[] literal ('{"a","b"}')."""
    if not items:
        return "{}"
    escaped: list[str] = []
    for item in items:
        s = str(item).replace("\\", "\\\\").replace('"', '\\"')
        escaped.append(f'"{s}"')
    return "{" + ",".join(escaped) + "}"


def _sql_literal(val: Any, *, is_jsonb: bool = False, is_text_array: bool = False) -> str:
    if val is None:
        return "NULL"
    if is_jsonb:
        raw = val if isinstance(val, str) else json.dumps(val, ensure_ascii=False)
        return "'" + raw.replace("'", "''") + "'::jsonb"
    if is_text_array:
        arr_lit = val if isinstance(val, str) else _pg_text_array_literal(list(val))
        return "'" + arr_lit.replace("'", "''") + "'::text[]"
    if isinstance(val, bool):
        return "TRUE" if val else "FALSE"
    if isinstance(val, (int, float)):
        return str(val)
    return "'" + str(val).replace("'", "''") + "'"


def generate_seed_statements(
    store: CatalogStore | None = None,
    *,
    dialect: Literal["postgres", "sqlite"] = "postgres",
) -> list[SeedStatement]:
    """Generate FK-ordered parameterized INSERT ... ON CONFLICT DO UPDATE statements.

    Matches exact table and column definitions in db/migrations/0001_init.sql:
      1. units
      2. ingredients_catalog (FK -> units.code)
      3. utensils_catalog
      4. techniques_catalog
      5. dishes_catalog
    """
    cat = store if store is not None else CatalogStore()
    is_pg = dialect == "postgres"
    json_expr = "CAST(:{col} AS jsonb)" if is_pg else ":{col}"
    arr_expr = "CAST(:{col} AS text[])" if is_pg else ":{col}"

    stmts: list[SeedStatement] = []

    # 1. units
    unit_sql = (
        "INSERT INTO units (code, kind, ml_lo, ml_nominal, ml_hi, g_nominal, synonyms, notes) "
        f"VALUES (:code, :kind, :ml_lo, :ml_nominal, :ml_hi, :g_nominal, {json_expr.format(col='synonyms')}, :notes) "
        "ON CONFLICT (code) DO UPDATE SET "
        "kind = EXCLUDED.kind, "
        "ml_lo = EXCLUDED.ml_lo, "
        "ml_nominal = EXCLUDED.ml_nominal, "
        "ml_hi = EXCLUDED.ml_hi, "
        "g_nominal = EXCLUDED.g_nominal, "
        "synonyms = EXCLUDED.synonyms, "
        "notes = EXCLUDED.notes"
    )
    for code, u in cat.all_units_map().items():
        stmts.append(
            SeedStatement(
                table="units",
                sql=unit_sql,
                params={
                    "code": code,
                    "kind": u["kind"],
                    "ml_lo": u.get("ml_lo"),
                    "ml_nominal": u.get("ml_nominal"),
                    "ml_hi": u.get("ml_hi"),
                    "g_nominal": u.get("g_nominal"),
                    "synonyms": json.dumps(u.get("synonyms") or {}, ensure_ascii=False),
                    "notes": u.get("notes"),
                },
            )
        )

    # 2. ingredients_catalog
    ing_sql = (
        "INSERT INTO ingredients_catalog "
        "(id, canonical_name, category, density_g_per_ml, sensitivity, default_unit, synonyms, notes) "
        "VALUES (:id, :canonical_name, :category, :density_g_per_ml, :sensitivity, :default_unit, "
        f"{json_expr.format(col='synonyms')}, :notes) "
        "ON CONFLICT (id) DO UPDATE SET "
        "canonical_name = EXCLUDED.canonical_name, "
        "category = EXCLUDED.category, "
        "density_g_per_ml = EXCLUDED.density_g_per_ml, "
        "sensitivity = EXCLUDED.sensitivity, "
        "default_unit = EXCLUDED.default_unit, "
        "synonyms = EXCLUDED.synonyms, "
        "notes = EXCLUDED.notes"
    )
    for iid, ing in cat.ingredient_meta_map().items():
        stmts.append(
            SeedStatement(
                table="ingredients_catalog",
                sql=ing_sql,
                params={
                    "id": iid,
                    "canonical_name": ing["canonical_name"],
                    "category": ing["category"],
                    "density_g_per_ml": ing.get("density_g_per_ml"),
                    "sensitivity": ing.get("sensitivity", "medium"),
                    "default_unit": ing.get("default_unit"),
                    "synonyms": json.dumps(ing.get("synonyms") or {}, ensure_ascii=False),
                    "notes": ing.get("notes"),
                },
            )
        )

    # 3. utensils_catalog
    ut_sql = (
        "INSERT INTO utensils_catalog "
        "(id, name, shape, nominal_capacity_ml, nominal_diameter_cm, nominal_depth_cm, base_ratio, synonyms, notes) "
        "VALUES (:id, :name, :shape, :nominal_capacity_ml, :nominal_diameter_cm, :nominal_depth_cm, :base_ratio, "
        f"{json_expr.format(col='synonyms')}, :notes) "
        "ON CONFLICT (id) DO UPDATE SET "
        "name = EXCLUDED.name, "
        "shape = EXCLUDED.shape, "
        "nominal_capacity_ml = EXCLUDED.nominal_capacity_ml, "
        "nominal_diameter_cm = EXCLUDED.nominal_diameter_cm, "
        "nominal_depth_cm = EXCLUDED.nominal_depth_cm, "
        "base_ratio = EXCLUDED.base_ratio, "
        "synonyms = EXCLUDED.synonyms, "
        "notes = EXCLUDED.notes"
    )
    for uid, ut in cat._records["utensil"].items():
        stmts.append(
            SeedStatement(
                table="utensils_catalog",
                sql=ut_sql,
                params={
                    "id": uid,
                    "name": ut["name"],
                    "shape": ut["shape"],
                    "nominal_capacity_ml": ut.get("nominal_capacity_ml"),
                    "nominal_diameter_cm": ut.get("nominal_diameter_cm"),
                    "nominal_depth_cm": ut.get("nominal_depth_cm"),
                    "base_ratio": ut.get("base_ratio"),
                    "synonyms": json.dumps(ut.get("synonyms") or {}, ensure_ascii=False),
                    "notes": ut.get("notes"),
                },
            )
        )

    # 4. techniques_catalog
    tc_sql = (
        "INSERT INTO techniques_catalog "
        "(id, name, description, visual_cues, audio_cues, synonyms) "
        f"VALUES (:id, :name, :description, {arr_expr.format(col='visual_cues')}, "
        f"{arr_expr.format(col='audio_cues')}, {json_expr.format(col='synonyms')}) "
        "ON CONFLICT (id) DO UPDATE SET "
        "name = EXCLUDED.name, "
        "description = EXCLUDED.description, "
        "visual_cues = EXCLUDED.visual_cues, "
        "audio_cues = EXCLUDED.audio_cues, "
        "synonyms = EXCLUDED.synonyms"
    )
    for tid, tc in cat._records["technique"].items():
        vc = tc.get("visual_cues") or []
        ac = tc.get("audio_cues") or []
        stmts.append(
            SeedStatement(
                table="techniques_catalog",
                sql=tc_sql,
                params={
                    "id": tid,
                    "name": tc["name"],
                    "description": tc["description"],
                    "visual_cues": (
                        _pg_text_array_literal(vc)
                        if is_pg
                        else json.dumps(vc, ensure_ascii=False)
                    ),
                    "audio_cues": (
                        _pg_text_array_literal(ac)
                        if is_pg
                        else json.dumps(ac, ensure_ascii=False)
                    ),
                    "synonyms": json.dumps(tc.get("synonyms") or {}, ensure_ascii=False),
                },
            )
        )

    # 5. dishes_catalog
    dish_sql = (
        "INSERT INTO dishes_catalog "
        "(id, name, region, festival_tags, typical_ratios, synonyms, notes) "
        f"VALUES (:id, :name, :region, {arr_expr.format(col='festival_tags')}, "
        f"{json_expr.format(col='typical_ratios')}, {json_expr.format(col='synonyms')}, :notes) "
        "ON CONFLICT (id) DO UPDATE SET "
        "name = EXCLUDED.name, "
        "region = EXCLUDED.region, "
        "festival_tags = EXCLUDED.festival_tags, "
        "typical_ratios = EXCLUDED.typical_ratios, "
        "synonyms = EXCLUDED.synonyms, "
        "notes = EXCLUDED.notes"
    )
    for did, d in cat._records["dish"].items():
        ft = d.get("festival_tags") or []
        stmts.append(
            SeedStatement(
                table="dishes_catalog",
                sql=dish_sql,
                params={
                    "id": did,
                    "name": d["name"],
                    "region": d.get("region"),
                    "festival_tags": (
                        _pg_text_array_literal(ft)
                        if is_pg
                        else json.dumps(ft, ensure_ascii=False)
                    ),
                    "typical_ratios": json.dumps(
                        d.get("typical_ratios") or {}, ensure_ascii=False
                    ),
                    "synonyms": json.dumps(d.get("synonyms") or {}, ensure_ascii=False),
                    "notes": d.get("notes"),
                },
            )
        )

    return stmts


def to_rds_data_parameters(
    params: dict[str, Any],
    *,
    json_fields: frozenset[str] = frozenset({"synonyms", "typical_ratios"}),
) -> list[dict[str, Any]]:
    """Format a SeedStatement params dict into AWS RDS Data APISqlParameter objects."""
    out: list[dict[str, Any]] = []
    for name, val in params.items():
        if val is None:
            out.append({"name": name, "value": {"isNull": True}})
        elif isinstance(val, bool):
            out.append({"name": name, "value": {"booleanValue": val}})
        elif isinstance(val, int):
            out.append({"name": name, "value": {"longValue": val}})
        elif isinstance(val, float):
            out.append({"name": name, "value": {"doubleValue": val}})
        else:
            entry: dict[str, Any] = {
                "name": name,
                "value": {"stringValue": str(val)},
            }
            if name in json_fields:
                entry["typeHint"] = "JSON"
            out.append(entry)
    return out


def render_seed_sql(store: CatalogStore | None = None) -> str:
    """Render a standalone idempotent PostgreSQL seed script compatible with 0001_init.sql."""
    stmts = generate_seed_statements(store, dialect="postgres")
    lines = [
        "-- Auto-generated idempotent catalog seed SQL for Aurora PostgreSQL (0001_init.sql)",
        "BEGIN;",
    ]
    json_cols = {"synonyms", "typical_ratios"}
    arr_cols = {"visual_cues", "audio_cues", "festival_tags"}

    for st in stmts:
        rendered = st.sql
        # Replace longer parameter names first so :ml_lo doesn't collide with any prefix
        for col in sorted(st.params, key=len, reverse=True):
            val = st.params[col]
            if col in json_cols:
                rendered = rendered.replace(
                    f"CAST(:{col} AS jsonb)", _sql_literal(val, is_jsonb=True)
                )
            elif col in arr_cols:
                rendered = rendered.replace(
                    f"CAST(:{col} AS text[])", _sql_literal(val, is_text_array=True)
                )
            else:
                rendered = rendered.replace(f":{col}", _sql_literal(val))
        lines.append(rendered + ";")

    lines.append("COMMIT;")
    return "\n".join(lines) + "\n"
