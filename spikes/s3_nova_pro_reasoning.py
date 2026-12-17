"""Spike s3: Amazon Nova 2 Pro structured reasoning (the orchestrator's brain while Astra is on hold).

Feeds the ``chai_hinglish`` offline fixture's witnesses to Nova 2 Pro and asks it to resolve the
milk quantity ("utna hi doodh" = same as the water) as strict JSON, at each reasoning effort.
Reports latency, tokens, cost, whether the request fell back to Nova 2 Lite, and whether the JSON
answer is right (240 ml +/- 25%). GPT-6.3 Astra is never used.

    uv run --no-sync python spikes/s3_nova_pro_reasoning.py --efforts low,medium,high
    uv run --no-sync python spikes/s3_nova_pro_reasoning.py --dry-run
"""

from __future__ import annotations

import argparse
import json

from _common import (
    banner,
    die,
    load_settings,
    make_bedrock,
    print_json_sample,
    print_ledger,
    run_spike,
    timed,
)
from andaaz_common import REPO_ROOT

FIXTURE = REPO_ROOT / "eval" / "fixtures" / "chai_hinglish.json"
EXPECTED_ML = 240.0
TOLERANCE = 0.25

ANSWER_SCHEMA = {
    "type": "object",
    "properties": {
        "milk_ml": {"type": "number"},
        "water_ml": {"type": "number"},
        "relative_reference": {"type": "string", "description": "which ingredient the milk amount is relative to"},
        "reasoning": {"type": "string"},
        "confidence": {"type": "number"},
        "open_question": {"type": "string", "description": "empty if none"},
    },
    "required": ["milk_ml", "water_ml", "reasoning", "confidence"],
}
SYSTEM = (
    "You are the reasoning brain of a recipe-capture pipeline for Indian home cooking. Resolve "
    "quantities from independent witnesses (speech transcript, video observations, geometry). "
    "Prefer measured evidence over guesses, explain conflicts, and answer by calling the emit tool."
)


def build_prompt() -> str:
    if not FIXTURE.is_file():
        die(f"fixture missing: {FIXTURE}")
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    witnesses = data["witnesses"]
    words = " ".join(i["data"]["word"] for i in witnesses["w6_transcribe"]["items"])
    compact = {
        name: [
            {"t": i["t"], "kind": i["kind"], "data": i["data"]}
            for i in env["items"]
            if i["kind"] != "word"
        ]
        for name, env in witnesses.items()
        if name != "w6_transcribe"
    }
    return (
        f"Dish hint: {data['dish_hint']}. Servings: {data['servings_hint']}.\n"
        f"Transcript (Hinglish, word-timed): {words}\n\nWitness observations:\n"
        f"{json.dumps(compact, ensure_ascii=False)}\n\n"
        "How much water and how much milk (in ml) went into the chai? Note any relative phrases."
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--efforts", default="low,medium,high", help="comma list of reasoning efforts to try")
    parser.add_argument("--repeat", type=int, default=1, help="runs per effort (for latency spread)")
    parser.add_argument("--dry-run", action="store_true", help="print the prompt and schema; no AWS calls")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    settings = load_settings()
    banner(f"s3 Nova 2 Pro reasoning ({settings.model_nova_pro})", settings)
    efforts = [e.strip() for e in args.efforts.split(",") if e.strip()]
    bad = [e for e in efforts if e not in ("low", "medium", "high", "none")]
    if bad:
        die(f"unknown effort(s): {bad}")
    prompt = build_prompt()
    if args.dry_run:
        print(prompt[:1500])
        print_json_sample("schema", ANSWER_SCHEMA)
        return 0

    bedrock, ledger = make_bedrock(settings)
    rows: list[tuple[str, float, int, int, str, bool]] = []
    for effort in efforts:
        for _ in range(args.repeat):
            response, secs = timed(
                lambda effort=effort: bedrock.invoke_json(
                    prompt=prompt,
                    json_schema=ANSWER_SCHEMA,
                    system=SYSTEM,
                    model_id=settings.model_nova_pro,
                    purpose="s3_reasoning",
                    reasoning_effort=None if effort == "none" else effort,  # type: ignore[arg-type]
                    max_tokens=3000,
                )
            )
            data = response.data or {}
            milk = float(data.get("milk_ml", 0))
            ok = abs(milk - EXPECTED_ML) <= TOLERANCE * EXPECTED_ML
            rows.append((effort, secs, response.input_tokens, response.output_tokens, response.model_id, ok))
            print(f"\n[{effort}] {secs:.1f}s model={response.model_id} cost=${response.cost_usd:.4f} stop={response.stop_reason}")
            print(f"  milk={milk:g} ml water={data.get('water_ml')} conf={data.get('confidence')} correct={ok}")
            print(f"  why: {str(data.get('reasoning', ''))[:220]}")
            if response.reasoning:
                print(f"  (reasoning trace: {len(response.reasoning)} chars)")

    print("\neffort   latency  in/out tokens  model                         correct")
    for effort, secs, tin, tout, model, ok in rows:
        print(f"{effort:<8} {secs:6.1f}s  {tin:>5}/{tout:<6}   {model:<28} {ok}")
    if any("lite" in r[4] for r in rows):
        print("note: some requests ran on Nova 2 Lite (Pro unavailable -> ANDAAZ_NOVA_PRO_FALLBACK_TO_LITE)")
    print_ledger(ledger)
    return 0 if all(r[5] for r in rows) else 1


if __name__ == "__main__":
    run_spike(main)
