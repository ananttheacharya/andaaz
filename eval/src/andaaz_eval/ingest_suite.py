"""Ingestion suite: every downloaded YouTube video through the real capture pipeline, scored.

Each video runs like mom's "paste a link" (its YouTube captions next to it, ``run_capture_pipeline``
with mock=False). Offline by default: captions (W0) + W7 geometry + the rule builder, no cloud call.
``--live`` uses whatever cloud witnesses the environment enables (Sarvam, Transcribe, Nova).

- Videos with a label (``eval/labels/<id>.recipe.yaml``) are scored with ``quick_score``: dish,
  ingredient recall / precision, amounts in range, add order, step count.
- Every video, labelled or not, gets the robustness checks mom never sees but the learner depends on:
  it finished, the graph validates, it has a title, ingredients and steps, at most 3 questions for mom
  and none with ml or g in them, no ingredient named like a filler word.

Each run writes ``eval/data/runs/<id>/graph.json`` and ``result.json``; the output suite reads those.

uv run python -m andaaz_eval.ingest_suite                 # all downloaded videos, 3 at a time
uv run python -m andaaz_eval.ingest_suite --only wild_poha_01 --jobs 1
uv run python -m andaaz_eval.ingest_suite --rescore       # score saved graphs again, no pipeline run
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from typing import Any

import yaml

from .fetch import YOUTUBE_DIR, local_media, manifest_videos
from .labels import LABEL_DIR

RUNS_DIR = YOUTUBE_DIR.parent / "runs"
MAX_MOM_QUESTIONS = 3
# Words that should never come out as an ingredient (YouTube outros, comparatives, the dish itself in plural).
FILLER = {"bell", "subscribe", "channel", "comment", "try", "thicker", "than", "plain", "like", "share", "video"}
METRIC = re.compile(r"\b\d+(?:\.\d+)?\s*(?:ml|g|gm|gram|grams|millilit(?:er|re)s?)\b", re.I)


def _label(video_id: str) -> dict[str, Any] | None:
    path = LABEL_DIR / f"{video_id}.recipe.yaml"
    return yaml.safe_load(path.read_text("utf-8")) if path.exists() else None


def robustness(graph: dict[str, Any], warnings: list[str]) -> list[str]:
    """Problems a learner or mom would hit with this graph; empty = fine."""
    problems: list[str] = []
    meta = graph.get("meta") or {}
    if not (meta.get("title") or "").strip() or meta.get("title") == "Untitled recipe":
        problems.append("no title")
    ings, steps = graph.get("ingredients") or [], graph.get("steps") or []
    if not ings:
        problems.append("no ingredients")
    if not steps:
        problems.append("no steps")
    for s in steps:
        if not (s.get("instruction") or "").strip():
            problems.append(f"step {s.get('index')} has no instruction")
        if re.search(r"\{[a-z_0-9]+\}|\bNone\b", s.get("instruction") or ""):
            problems.append(f"step {s.get('index')} shows a placeholder: {s['instruction'][:60]!r}")
    for i in ings:
        if (i.get("name") or "").strip().lower() in FILLER or i.get("id", "").split("_")[0] in FILLER:
            problems.append(f"filler word as ingredient: {i.get('name')}")
    open_q = [q for q in graph.get("open_questions") or [] if q.get("status", "open") == "open"]
    if len(open_q) > MAX_MOM_QUESTIONS:
        problems.append(f"{len(open_q)} questions for mom (max {MAX_MOM_QUESTIONS})")
    for q in open_q:
        text = q.get("question") or q.get("text") or ""
        if METRIC.search(text):
            problems.append(f"metric unit in mom's question: {text[:70]!r}")
    return problems


def _schema_errors(graph: dict[str, Any]) -> list[str]:
    import jsonschema

    from andaaz_common.config import REPO_ROOT

    schema = json.loads((REPO_ROOT / "schemas" / "recipe_graph.schema.json").read_text("utf-8"))
    errs = jsonschema.Draft202012Validator(schema).iter_errors(graph)
    return [f"{'/'.join(map(str, e.path))}: {e.message[:120]}" for e in errs][:5]


def run_one(entry: dict[str, Any], live: bool) -> dict[str, Any]:
    """One video through the pipeline (own process: the pipeline holds big frames in memory)."""
    from andaaz_orchestrator.pipeline import run_capture_pipeline

    video, captions = local_media(entry["id"])
    out = RUNS_DIR / entry["id"]
    out.mkdir(parents=True, exist_ok=True)
    t = time.time()
    try:
        r = run_capture_pipeline(video, out_dir=out / "bundle", mock=False, offline=not live)
        graph = r.graph.to_json_dict()
        result = {"status": "ok", "warnings": r.warnings, "cost": r.cost_summary,
                  "witnesses": {n: getattr(e, "status", "?") for n, e in r.witnesses.items()}}
        (out / "graph.json").write_text(json.dumps(graph, ensure_ascii=False, indent=1), "utf-8")
    except Exception as err:  # a crash is a finding, not a reason to stop the suite
        result = {"status": "crashed", "error": repr(err)[:500]}
    result.update(id=entry["id"], seconds=round(time.time() - t, 1), captions=captions.name if captions else None,
                  manifest=entry["manifest"], mode="live" if live else "offline")
    (out / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), "utf-8")
    return result


def evaluate(video_id: str) -> dict[str, Any]:
    """Score a saved run: label metrics when there is a label, robustness always."""
    from .quick_score import score

    out = RUNS_DIR / video_id
    result = json.loads((out / "result.json").read_text("utf-8"))
    row: dict[str, Any] = {"id": video_id, "status": result["status"], "seconds": result.get("seconds"),
                           "captions": bool(result.get("captions")), "label": None, "problems": []}
    if result["status"] != "ok":
        row["problems"] = [result.get("error", "crashed")]
        return row
    graph = json.loads((out / "graph.json").read_text("utf-8"))
    row["title"] = (graph.get("meta") or {}).get("title")
    row["counts"] = {"ingredients": len(graph.get("ingredients") or []), "steps": len(graph.get("steps") or []),
                     "questions": len(graph.get("open_questions") or [])}
    row["problems"] = _schema_errors(graph) + robustness(graph, result.get("warnings", []))
    row["warnings"] = [w[:120] for w in result.get("warnings", [])][:4]
    label = _label(video_id)
    if label:
        s = score(graph, label)
        row["label"] = {k: s[k] for k in ("dish", "recall", "precision", "quantity_hit_rate", "order_tau", "steps",
                                          "missing", "extra")}
        row["label"]["gt_status"] = label.get("gt_status")
    return row


def _table(rows: list[dict[str, Any]]) -> str:
    head = f"{'video':30} {'ok':3} {'caps':4} {'dish':5} {'recall':>6} {'prec':>5} {'qty':>5} {'tau':>5} {'steps':>7} {'probs':>5}"
    lines = [head, "-" * len(head)]
    for r in rows:
        lab = r.get("label") or {}
        dish = lab.get("dish") or {}
        dish_ok = "" if not lab else ("yes" if dish.get("want") and dish.get("want") == dish.get("got") else "no")

        def f(v: Any) -> str:
            return "" if v is None else f"{v:.2f}" if isinstance(v, float) else str(v)

        steps = f"{lab['steps']['got']}/{lab['steps']['want']}" if lab else str((r.get("counts") or {}).get("steps", ""))
        lines.append(f"{r['id'][:30]:30} {'y' if r['status'] == 'ok' else 'N':3} {'y' if r['captions'] else '-':4} "
                     f"{dish_ok:5} {f(lab.get('recall')):>6} {f(lab.get('precision')):>5} "
                     f"{f(lab.get('quantity_hit_rate')):>5} {f(lab.get('order_tau')):>5} {steps:>7} {len(r['problems']):>5}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", help="comma-separated video ids")
    ap.add_argument("--jobs", type=int, default=3)
    ap.add_argument("--live", action="store_true", help="allow the cloud witnesses the environment enables")
    ap.add_argument("--rescore", action="store_true", help="score saved runs without running the pipeline")
    ap.add_argument("--out", type=Path, default=RUNS_DIR / "ingest_report.json")
    args = ap.parse_args(argv)
    entries = [e for e in manifest_videos() if local_media(e["id"])[0] is not None]
    if args.only:
        entries = [e for e in entries if e["id"] in set(args.only.split(","))]
    if not entries:
        print("no downloaded videos: run `uv run python -m andaaz_eval.fetch` first")
        return 2
    if not args.rescore:
        with ProcessPoolExecutor(max_workers=max(1, args.jobs)) as pool:
            futures = {pool.submit(run_one, e, args.live): e["id"] for e in entries}
            for fut in as_completed(futures):
                r = fut.result()
                print(f"  {r['id']}: {r['status']} in {r['seconds']}s", flush=True)
    rows = [evaluate(e["id"]) for e in entries if (RUNS_DIR / e["id"] / "result.json").exists()]
    print(_table(rows))
    for r in rows:
        for p in r["problems"]:
            print(f"  ! {r['id']}: {p}")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(rows, ensure_ascii=False, indent=1), "utf-8")
    print(f"report: {args.out}")
    return 1 if any(r["status"] != "ok" for r in rows) else 0


if __name__ == "__main__":
    sys.exit(main())
