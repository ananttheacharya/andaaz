from __future__ import annotations

from pathlib import Path

import yaml

from andaaz_eval.quick_score import score

LABEL = yaml.safe_load((Path(__file__).resolve().parents[1] / "labels/wild_jeera_rice_01.recipe.yaml").read_text("utf-8"))


def _ing(id_: str, ml: float | None = None, count: float | None = None, t: float | None = None) -> dict:
    return {"id": id_, "catalog_ref": id_, "name": id_, "quantity": {"ml": ml, "count": count},
            "evidence": [{"t": t}] if t is not None else []}


def test_perfect_graph_scores_full_marks():
    ings = [_ing(w["catalog_ref"], w.get("ml"), w.get("count"), w["t_added"]) for w in LABEL["ingredients"]]
    s = score({"ingredients": ings, "steps": [], "meta": {"dish_ref": "jeera_rice"}}, LABEL)
    assert s["recall"] == 1.0 and s["precision"] == 1.0 and s["quantity_hit_rate"] == 1.0
    assert s["order_tau"] == 1.0 and s["median_log2_err"] == 0.0


def test_missing_wrong_and_extra_are_reported():
    ings = [_ing("rice", ml=960, t=30), _ing("cumin", ml=15, t=18), _ing("sugar", ml=5, t=40)]
    s = score({"ingredients": ings, "steps": []}, LABEL)
    assert "oil" in s["missing"] and s["extra"] == ["sugar"]
    rice = next(q for q in s["quantities"] if q["ingredient"] == "basmati_rice")
    assert rice["ok"] is False and rice["log2_err"] == 1.0  # "rice" matches basmati_rice, double the amount
