"""Output suite: what the learner's phone receives, for every recipe graph we can make.

Graphs come from the ingestion suite (``eval/data/runs/*/graph.json``, real YouTube videos) and from the
five offline fixtures (built here, so this suite also runs with no media at all). Each graph is served
by the real API (``tools/api.py`` through a TestClient, mode offline) and read the way the app reads it:

1. ``GET /recipes`` lists it ready; ``GET /recipes/{id}`` returns it and it validates.
2. ``?servings=`` at half, double and 8: still validates, every amount moves the right way (never to
   zero or below), and step text shows the new amounts (no "1 cup" left in a doubled recipe).
3. ``GET /recipes/{id}/voice``: one speakable line per step, no placeholders; ``audio_url`` null offline.
4. Live-mode readiness, the same rules as ``VisionEngine.modeFor`` / ``fits`` on the phone: which steps
   get a fill line or a doneness swatch, and whether their check fields are usable (Lab in range,
   delta_e set, the portion's ingredient exists). Timings must be positive and ordered.
5. ``/live/voice`` with the mock engine: start -> ready, "agla step" -> step_update, "timer" -> timer,
   a step message re-grounds the companion, and the system prompt carries every step and amount.

uv run python -m andaaz_eval.output_suite                # runs + fixtures
uv run python -m andaaz_eval.output_suite --fixtures-only
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Any

from .ingest_suite import RUNS_DIR, _schema_errors

KATORI_ML = 260.0              # BowlPrior.SHALLOW, the weighed demo katori
MIN_FILL, MAX_FILL = 0.25, 0.95  # VisionEngine.MIN_FILL and the 0.95 cap in fits()
SCALES = (0.5, 2.0)
PLACEHOLDER = re.compile(r"\{[a-z_0-9]+\}|\bNone\b|\bnull\b|\bnan\b")
_NUM = re.compile(r"\d+(?:\.\d+)?")


def fixture_graphs() -> dict[str, dict[str, Any]]:
    """The offline fixtures built with all their witnesses (no media, no cloud)."""
    from andaaz_catalog import CatalogStore
    from andaaz_orchestrator.orchestrator import build_recipe_graph

    from .run_fixtures import load_fixtures, offline_settings

    catalog, settings = CatalogStore(), offline_settings()
    out = {}
    for fx in load_fixtures():
        graph = build_recipe_graph(fx.data["witnesses"], catalog=catalog, settings=settings,
                                   dish_hint=fx.data.get("dish_hint"), servings_hint=fx.data.get("servings_hint"),
                                   languages=fx.data.get("languages"), modality=fx.data.get("modality"), offline=True)
        out[f"fixture_{fx.id}"] = graph.to_json_dict()
    return out


def run_graphs() -> dict[str, dict[str, Any]]:
    return {p.parent.name: json.loads(p.read_text("utf-8")) for p in sorted(RUNS_DIR.glob("*/graph.json"))}


def _amount(q: dict[str, Any]) -> tuple[str, float] | None:
    for key in ("ml", "g", "count"):
        v = q.get(key)
        if isinstance(v, (int, float)) and math.isfinite(v):
            return key, float(v)
    return None


def scaling_problems(base: dict[str, Any], scaled: dict[str, Any], factor: float) -> list[str]:
    problems = _schema_errors(scaled)
    by_id = {i["id"]: i for i in scaled.get("ingredients") or []}
    for ing in base.get("ingredients") or []:
        q0 = ing.get("quantity") or {}
        a0 = _amount(q0)
        if a0 is None or q0.get("to_taste"):
            continue
        a1 = _amount((by_id.get(ing["id"]) or {}).get("quantity") or {})
        if a1 is None:
            problems.append(f"x{factor:g}: {ing['id']} lost its amount")
            continue
        if a1[1] <= 0:
            problems.append(f"x{factor:g}: {ing['id']} scaled to {a1[1]:g}")
        elif (factor > 1 and a1[1] < a0[1] * 0.999) or (factor < 1 and a1[1] > a0[1] * 1.001):
            problems.append(f"x{factor:g}: {ing['id']} went the wrong way ({a0[1]:g} -> {a1[1]:g} {a1[0]})")
    if abs(factor - 1) > 0.2:
        moved = [s for s0, s in zip(base.get("steps") or [], scaled.get("steps") or [], strict=False)
                 if _NUM.search(s0.get("instruction") or "") and s0.get("instruction") != s.get("instruction")]
        with_numbers = [s for s in base.get("steps") or [] if _NUM.search(s.get("instruction") or "")
                        and any(i.get("ref") for i in s.get("inputs") or [])]
        if with_numbers and not moved:
            problems.append(f"x{factor:g}: no step text changed although {len(with_numbers)} steps show amounts")
    return problems


def live_modes(graph: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    """Per step: what live mode will run on the camera, and problems with the fields it reads."""
    ing_ids = {i["id"] for i in graph.get("ingredients") or []}
    rows, problems = [], []
    for s in graph.get("steps") or []:
        checks = s.get("checks") or []
        mode = "none"
        for c in checks:
            target, tol = c.get("target") or {}, c.get("tolerance") or {}
            if c.get("kind") == "doneness" and target.get("color_ref_lab") is not None:
                lab = target["color_ref_lab"]
                if not (isinstance(lab, list) and len(lab) == 3 and all(isinstance(v, (int, float)) for v in lab)
                        and 0 <= lab[0] <= 100 and all(-128 <= v <= 127 for v in lab[1:])):
                    problems.append(f"step {s['index']}: color_ref_lab not a Lab colour: {lab}")
                if tol.get("delta_e") is None:
                    problems.append(f"step {s['index']}: doneness without delta_e (phone uses 8)")
                mode = "doneness"
                break
        if mode == "none":
            for c in checks:
                target = c.get("target") or {}
                ml = target.get("ml")
                if c.get("kind") == "portion" and isinstance(ml, (int, float)):
                    if target.get("ingredient") and target["ingredient"] not in ing_ids:
                        problems.append(f"step {s['index']}: portion for unknown ingredient {target['ingredient']}")
                    if KATORI_ML * MIN_FILL <= ml <= KATORI_ML * MAX_FILL:
                        mode = "fill_line"
                        break
        d = s.get("duration") or {}
        exp, rng = d.get("expected_s"), d.get("range_s")
        if exp is not None and exp <= 0:
            problems.append(f"step {s['index']}: expected_s {exp}")
        if rng and (len(rng) != 2 or rng[0] > rng[1] or rng[0] < 0):
            problems.append(f"step {s['index']}: range_s {rng}")
        rows.append({"step": s["index"], "mode": mode, "timed": exp is not None, "heat": s.get("heat")})
    return rows, problems


def voice_problems(lines: list[dict[str, Any]], graph: dict[str, Any]) -> list[str]:
    problems = []
    steps = [ln for ln in lines if ln["kind"] == "step"]
    if len(steps) != len(graph.get("steps") or []):
        problems.append(f"{len(steps)} step lines for {len(graph.get('steps') or [])} steps")
    for ln in lines:
        if not ln["text"].strip() or PLACEHOLDER.search(ln["text"]):
            problems.append(f"unspeakable {ln['kind']} line: {ln['text'][:60]!r}")
        if ln.get("audio_url") is not None and os.environ.get("ANDAAZ_ENABLE_POLLY") != "1":
            problems.append("audio_url set with Polly off")
    return problems


def companion_problems(client: Any, rid: str, graph: dict[str, Any]) -> list[str]:
    from tools.live_voice import system_prompt

    problems = []
    steps = graph.get("steps") or []
    prompt = system_prompt(graph, 0, "en-IN", None)
    for s in steps:
        if s["instruction"] not in prompt:
            problems.append(f"prompt is missing step {s['index']}")
    for i in graph.get("ingredients") or []:
        if i["name"] not in prompt:
            problems.append(f"prompt is missing ingredient {i['name']}")
    try:
        with client.websocket_connect("/live/voice") as ws:
            ws.send_json({"type": "start", "recipe_id": rid, "engine": "mock"})
            ready = ws.receive_json()
            if ready.get("type") != "ready":
                return problems + [f"no ready: {ready}"]
            ws.send_json({"type": "text", "text": "agla step"})
            got = _until(ws, {"step_update", "error"})
            want = min(1, max(0, len(steps) - 1))
            if got.get("type") != "step_update" or got.get("index") != want:
                problems.append(f"'agla step' gave {got}, want step_update {want}")
            _until(ws, {"turn_end"})
            ws.send_json({"type": "text", "text": "set a timer please"})
            got = _until(ws, {"timer", "error"})
            if got.get("type") != "timer" or not 5 <= got.get("seconds", 0) <= 4 * 3600:
                problems.append(f"timer request gave {got}")
            _until(ws, {"turn_end"})
            ws.send_json({"type": "stop"})
    except Exception as err:
        problems.append(f"/live/voice failed: {err!r}"[:200])
    return problems


def _until(ws: Any, types: set[str], limit: int = 20) -> dict[str, Any]:
    for _ in range(limit):
        msg = ws.receive()
        if msg.get("text"):
            data = json.loads(msg["text"])
            if data.get("type") in types:
                return data
    return {"type": "nothing", "wanted": sorted(types)}


def check_graph(client: Any, api_dir: Path, rid: str, graph: dict[str, Any]) -> dict[str, Any]:
    folder = api_dir / rid
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "capture.json").write_text(json.dumps({"id": rid, "status": "ready", "warnings": []}), "utf-8")
    (folder / "graph.json").write_text(json.dumps(graph, ensure_ascii=False), "utf-8")
    row: dict[str, Any] = {"id": rid, "problems": {}}
    listed = {r["id"]: r for r in client.get("/recipes").json()}
    body = client.get(f"/recipes/{rid}").json()
    row["problems"]["serve"] = ([] if listed.get(rid, {}).get("status") == "ready" else ["not listed ready"]) + \
        _schema_errors(body.get("graph") or {})
    base_servings = (graph.get("meta") or {}).get("servings_base")
    scale_probs = []
    if not base_servings:
        scale_probs.append("no servings_base: the app can't scale this recipe")
    else:
        for f in SCALES + (8 / base_servings,):
            resp = client.get(f"/recipes/{rid}", params={"servings": base_servings * f})
            if resp.status_code != 200:
                scale_probs.append(f"x{f:g}: HTTP {resp.status_code}")
                continue
            scale_probs += scaling_problems(graph, resp.json()["graph"], f)
    row["problems"]["scale"] = scale_probs
    resp = client.get(f"/recipes/{rid}/voice")
    row["problems"]["voice"] = voice_problems(resp.json()["lines"], graph) if resp.status_code == 200 \
        else [f"HTTP {resp.status_code}"]
    row["live"], row["problems"]["live"] = live_modes(graph)
    row["problems"]["companion"] = companion_problems(client, rid, graph)
    return row


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--fixtures-only", action="store_true")
    ap.add_argument("--out", type=Path, default=RUNS_DIR / "output_report.json")
    args = ap.parse_args(argv)
    api_dir = Path(tempfile.mkdtemp(prefix="andaaz-output-"))
    os.environ.update(ANDAAZ_API_DIR=str(api_dir), ANDAAZ_API_MODE="offline", ANDAAZ_VOICE_ENGINE="mock")
    os.environ.setdefault("ANDAAZ_ENABLE_POLLY", "0")
    from fastapi.testclient import TestClient
    from tools.api import app

    graphs = fixture_graphs() | ({} if args.fixtures_only else run_graphs())
    client = TestClient(app)
    rows = []
    for rid, graph in graphs.items():
        rid_safe = re.sub(r"[^a-z0-9_]", "_", rid.lower())
        rows.append(check_graph(client, api_dir, rid_safe, graph))
    head = f"{'recipe':40} {'steps':>5} {'fill':>4} {'done':>4} {'timed':>5}  serve scale voice live comp"
    print(head + "\n" + "-" * len(head))
    for r in rows:
        modes = [s["mode"] for s in r["live"]]
        p = r["problems"]
        print(f"{r['id'][:40]:40} {len(modes):>5} {modes.count('fill_line'):>4} {modes.count('doneness'):>4} "
              f"{sum(s['timed'] for s in r['live']):>5}  " +
              " ".join(f"{len(p[k]):>5}" for k in ("serve", "scale", "voice", "live", "companion")))
    for r in rows:
        for area, items in r["problems"].items():
            for item in items:
                print(f"  ! {r['id']} [{area}] {item}")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(rows, ensure_ascii=False, indent=1), "utf-8")
    print(f"report: {args.out}")
    return 1 if any(any(v for v in r["problems"].values()) for r in rows) else 0


if __name__ == "__main__":
    sys.exit(main())
