"""Quick label score: a Recipe Graph against a verified label (eval/labels/*.recipe.yaml), one call.

The full harness with ablations and question recall is ``andaaz_eval.score`` (branch
``claude/focused-dirac-k4r373``); this one adds the add-order Kendall tau and step counts.

Metrics (docs/eval.md, the subset we need first):
- ingredient recall over the label's essential ingredients, and precision over the graph's ingredients
- quantity hit rate: share of stated amounts whose ml / count falls inside the label's accepted range,
  plus the median |log2(predicted / true)| (1.0 = off by a factor of two)
- order: Kendall tau between the label's add times and the graph's first use of each matched ingredient

Run:  uv run python -m andaaz_eval.quick_score <graph.json> <label.yaml>
"""

from __future__ import annotations

import json
import math
import re
import sys
from pathlib import Path
from statistics import median
from typing import Any

import yaml
from scipy.stats import kendalltau


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


def _same(label_ref: str, graph_ref: str | None) -> bool:
    """basmati_rice ~ rice, cumin ~ cumin_seeds: one id is a whole-word part of the other."""
    if not graph_ref:
        return False
    a, b = set(label_ref.split("_")), set(graph_ref.split("_"))
    return label_ref == graph_ref or a <= b or b <= a


def _first_use(graph: dict[str, Any], ing_id: str) -> float | None:
    times = [s["t"]["start"] for s in graph.get("steps", [])
             if (s.get("t") or {}).get("start") is not None
             and any(i.get("ref") == ing_id for i in s.get("inputs") or [])]
    if times:
        return min(times)
    ing = next((i for i in graph.get("ingredients", []) if i["id"] == ing_id), None)
    ev = [e["t"] for e in (ing or {}).get("evidence") or [] if e.get("t") is not None]
    return min(ev) if ev else None


def score(graph: dict[str, Any], label: dict[str, Any]) -> dict[str, Any]:
    # Labels taken from a video description may name an ingredient the catalog lacks: match those by name.
    wants = [{**w, "catalog_ref": w.get("catalog_ref") or _slug(w["name"])} for w in label["ingredients"]]
    ings = graph.get("ingredients", [])
    matched: dict[str, dict[str, Any]] = {}
    for want in wants:
        hit = next((g for g in ings if g["id"] not in {m["id"] for m in matched.values()}
                    and (_same(want["catalog_ref"], g.get("catalog_ref")) or _same(want["catalog_ref"], g["id"]))), None)
        if hit:
            matched[want["catalog_ref"]] = hit
    essential = [w for w in wants if w.get("essential", True)]
    missing = [w["catalog_ref"] for w in essential if w["catalog_ref"] not in matched]
    extra = [g["id"] for g in ings if g not in matched.values()]

    quantity: list[dict[str, Any]] = []
    for want in wants:
        if not want.get("amount_stated", True):
            continue
        got = matched.get(want["catalog_ref"])
        q = (got or {}).get("quantity") or {}
        if want.get("range_count"):
            pred, true, lo, hi = q.get("count"), want.get("count"), *want["range_count"]
        elif want.get("range_ml"):
            pred, true, lo, hi = q.get("ml"), want.get("ml"), *want["range_ml"]
        else:
            continue
        ok = pred is not None and lo <= pred <= hi
        err = abs(math.log2(pred / true)) if pred and true else None
        quantity.append({"ingredient": want["catalog_ref"], "true": true, "pred": pred, "ok": ok, "log2_err": err})

    pairs = [(w["t_added"], _first_use(graph, matched[w["catalog_ref"]]["id"]))
             for w in wants if w["catalog_ref"] in matched and w.get("t_added") is not None]
    pairs = [(a, b) for a, b in pairs if b is not None]
    tau = kendalltau([a for a, _ in pairs], [b for _, b in pairs]).statistic if len(pairs) >= 3 else None

    errs = [q["log2_err"] for q in quantity if q["log2_err"] is not None]
    return {
        "dish": {"want": label.get("dish_id"), "got": (graph.get("meta") or {}).get("dish_ref")},
        "recall": round((len(essential) - len(missing)) / len(essential), 3) if essential else None,
        "precision": round(len(matched) / len(ings), 3) if ings else 0.0,
        "missing": missing,
        "extra": extra,
        "quantity_hit_rate": round(sum(q["ok"] for q in quantity) / len(quantity), 3) if quantity else None,
        "median_log2_err": round(median(errs), 3) if errs else None,
        "quantities": quantity,
        "order_tau": None if tau is None or math.isnan(tau) else round(float(tau), 3),
        "steps": {"want": len(label.get("steps", [])), "got": len(graph.get("steps", []))},
    }


def main(argv: list[str]) -> None:
    graph = json.loads(Path(argv[0]).read_text("utf-8"))
    graph = graph.get("graph", graph)  # accept a GET /recipes/{id} body too
    label = yaml.safe_load(Path(argv[1]).read_text("utf-8"))
    print(json.dumps(score(graph, label), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main(sys.argv[1:])
