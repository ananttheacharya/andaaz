"""Spike s8: benchmark the Jev decision layer (J1 tier, J5 escalation, J6 ASR mix, J7 answer kind).

Loads ``eval/labels/jev_bench.yaml`` (52 hand-labelled cases), runs every case through the
``JevRouter`` and prints accuracy, calibration (ECE of the reported confidences) and p50/p95
latency per decision point, plus which provider answered.

Modes (all share the same cases so the numbers are comparable):
  default      Jev API -> Nova 2 Lite fallback -> static rules   (needs JEV_API_KEY and/or AWS)
  --nova-only  skip Jev, use Nova 2 Lite for every decision        (needs AWS)
  --offline    static rules only; no network at all (the baseline to beat)

    uv run --no-sync python spikes/s8_jev.py --offline
    uv run --no-sync python spikes/s8_jev.py --nova-only --points J1,J6
    uv run --no-sync python spikes/s8_jev.py --json /tmp/jev_results.json
"""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import yaml

from _common import banner, die, load_settings, make_bedrock, percentile, run_spike
from andaaz_common import REPO_ROOT, JevDecision, JevRouter

BENCH = REPO_ROOT / "eval" / "labels" / "jev_bench.yaml"
POINTS = ("J1", "J5", "J6", "J7")
ECE_BINS = 10


@dataclass
class CaseResult:
    case_id: str
    point: str
    expected: dict[str, Any]
    answers: dict[str, Any]
    confidences: dict[str, float]
    provider: str
    latency_ms: int
    correct: dict[str, bool] = field(default_factory=dict)


def state_for(case: dict[str, Any]) -> str:
    """The text a production caller would hand the router for this decision point."""
    data = case["input"]
    point = case["point"]
    if point == "J1":
        return (
            f"Task: choose a reasoning tier to assemble a recipe graph. Dish: {data['dish_hint']}. "
            f"Modality: {data['modality']}. Duration: {data['duration_s']} s. "
            f"Ingredient lines: {data['ingredient_lines']}. Vague quantities: {data['vague_quantities']}. "
            f"Witness conflicts: {data['witness_conflicts']}. Languages: {data['languages']}. "
            f"Dish in catalog: {'yes' if data['dish_in_catalog'] else 'no'}."
        )
    if point == "J5":
        return (
            f"Field: {data['field']}. Sigma gap between cues: {data['sigma_gap']}. "
            f"Witnesses agree: {'yes' if data['witness_agreement'] else 'no'}. "
            f"Observations: {data['observations']}"
        )
    if point == "J6":
        return f"{data['asr_text']}\n[catalog keyterm hits per 100 words: {data['keyterm_hits_per_100w']}]"
    return f"Question: {data['question']}\nReply: {data['answer_text']}"


def decide(router: JevRouter, case: dict[str, Any]) -> JevDecision:
    state = state_for(case)
    point = case["point"]
    if point == "J1":
        return router.route_tier(state, capture_id="s8")
    if point == "J5":
        return router.route_escalation(state, modality=case["input"]["modality"], capture_id="s8")
    if point == "J6":
        return router.route_asr_weights(state, capture_id="s8")
    return router.classify_answer(state, capture_id="s8")


def expected_ece(pairs: list[tuple[float, bool]], bins: int = ECE_BINS) -> float:
    """Expected calibration error: bin-weighted |accuracy - mean confidence|."""
    if not pairs:
        return 0.0
    total = len(pairs)
    error = 0.0
    for b in range(bins):
        lo, hi = b / bins, (b + 1) / bins
        members = [(c, ok) for c, ok in pairs if lo <= c < hi or (b == bins - 1 and c == 1.0)]
        if members:
            accuracy = sum(ok for _, ok in members) / len(members)
            confidence = sum(c for c, _ in members) / len(members)
            error += len(members) / total * abs(accuracy - confidence)
    return error


def score(result: CaseResult) -> None:
    for key, want in result.expected.items():
        got = result.answers.get(key)
        result.correct[key] = bool(got) == want if isinstance(want, bool) else got == want


def load_cases(points: set[str], limit: int | None) -> list[dict[str, Any]]:
    if not BENCH.is_file():
        die(f"benchmark not found: {BENCH}")
    cases = [c for c in yaml.safe_load(BENCH.read_text(encoding="utf-8"))["cases"] if c["point"] in points]
    return cases[:limit] if limit else cases


def summarise(results: list[CaseResult]) -> None:
    by_point: dict[str, list[CaseResult]] = defaultdict(list)
    for r in results:
        by_point[r.point].append(r)
    print(f"\n{'point':<6}{'n':>3}  {'accuracy':>9}  {'ECE':>6}  {'mean conf':>9}  {'p50 ms':>7}  {'p95 ms':>7}  providers")
    total_ok = total_n = 0
    for point in POINTS:
        group = by_point.get(point)
        if not group:
            continue
        fields = sorted({k for r in group for k in r.correct})
        all_ok = sum(all(r.correct.values()) for r in group)
        pairs = [(r.confidences.get(k, 0.0), r.correct[k]) for r in group for k in r.correct]
        latencies = [float(r.latency_ms) for r in group]
        providers = ", ".join(f"{p}:{n}" for p, n in sorted(Counter(r.provider for r in group).items()))
        mean_conf = sum(c for c, _ in pairs) / max(len(pairs), 1)
        print(
            f"{point:<6}{len(group):>3}  {all_ok / len(group):>9.1%}  {expected_ece(pairs):>6.3f}  "
            f"{mean_conf:>9.2f}  {percentile(latencies, 50):>7.0f}  {percentile(latencies, 95):>7.0f}  {providers}"
        )
        if len(fields) > 1:
            for key in fields:
                hits = sum(r.correct.get(key, False) for r in group)
                print(f"      - {key}: {hits}/{len(group)} ({hits / len(group):.1%})")
        total_ok += all_ok
        total_n += len(group)
    if total_n:
        print(f"{'all':<6}{total_n:>3}  {total_ok / total_n:>9.1%}")
    misses = [r for r in results if not all(r.correct.values())]
    if misses:
        print(f"\nmisses ({len(misses)}):")
        for r in misses[:12]:
            print(f"  {r.case_id}: expected {r.expected} got { {k: r.answers.get(k) for k in r.expected} } via {r.provider}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--offline", action="store_true", help="static-rule baseline; no network")
    mode.add_argument("--nova-only", action="store_true", help="skip Jev; Nova 2 Lite answers every decision")
    parser.add_argument("--points", default=",".join(POINTS), help="comma list of decision points (default: all)")
    parser.add_argument("--limit", type=int, help="run only the first N matching cases")
    parser.add_argument("--json", help="write per-case results to this file")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    settings = load_settings()
    points = {p.strip().upper() for p in args.points.split(",") if p.strip()}
    if not points <= set(POINTS):
        die(f"unknown decision points: {sorted(points - set(POINTS))}")
    cases = load_cases(points, args.limit)

    mode = "offline static rules" if args.offline else "Nova 2 Lite only" if args.nova_only else "Jev -> Nova -> static"
    banner(f"s8 Jev benchmark [{mode}]", settings)
    if args.offline:
        router = JevRouter(settings.model_copy(update={"enable_jev": False}), bedrock=None)
    elif args.nova_only:
        bedrock, ledger = make_bedrock(settings)
        router = JevRouter(settings.model_copy(update={"enable_jev": False}), bedrock, ledger)
    else:
        if not settings.jev_api_key:
            print("note: no JEV_API_KEY set; decisions fall back to Nova 2 Lite (or static rules without AWS)")
        bedrock, ledger = make_bedrock(settings)
        router = JevRouter(settings, bedrock, ledger)
    print(f"{len(cases)} cases from {BENCH.relative_to(REPO_ROOT)}")

    results: list[CaseResult] = []
    with router:
        for case in cases:
            decision = decide(router, case)
            result = CaseResult(
                case_id=case["id"],
                point=case["point"],
                expected=case["expected"],
                answers=decision.answers,
                confidences=decision.confidences,
                provider=decision.provider,
                latency_ms=decision.latency_ms,
            )
            score(result)
            results.append(result)
    summarise(results)
    if args.json:
        Path(args.json).write_text(json.dumps([asdict(r) for r in results], ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\nwrote {args.json}")
    return 0


if __name__ == "__main__":
    run_spike(main)
