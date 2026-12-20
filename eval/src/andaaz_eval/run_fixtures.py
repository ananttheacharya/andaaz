"""Rebuild each offline fixture with different witness sets and score it against its label (no AWS).

uv run python -m andaaz_eval                    # table: all witnesses, each alone, each left out
uv run python -m andaaz_eval --out report.json  # plus per-ingredient detail as JSON
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from andaaz_catalog import CatalogStore
from andaaz_common.config import REPO_ROOT, Settings

from .labels import load_label, load_manifest
from .score import Score, score_graph

SPEECH_WITNESSES = ("w6_transcribe", "w4_saaras", "w5_deepgram", "w0_captions")


@dataclass(frozen=True)
class Fixture:
    id: str
    data: dict[str, Any]
    label_path: Path


def offline_settings() -> Settings:
    """Mock-only settings: no Astra, no Jev, no optional Bedrock witnesses, local storage."""
    return Settings(
        _env_file=None,
        enable_astra=False,
        enable_jev=False,
        jev_api_key="",
        enable_pegasus=False,
        enable_marengo=False,
        storage_backend="local",
    )


def load_fixtures(manifest: str = "offline_fixtures.yaml") -> list[Fixture]:
    out = []
    for entry in load_manifest(manifest).get("fixtures", []):
        data = json.loads((REPO_ROOT / entry["fixture"]).read_text(encoding="utf-8"))
        out.append(Fixture(entry["id"], data, REPO_ROOT / entry["label"]))
    return out


def witness_configs(names: Iterable[str]) -> dict[str, list[str]]:
    names = sorted(names)
    configs = {"all": names}
    if len(names) > 1:
        configs |= {f"only_{n}": [n] for n in names}
        configs |= {f"minus_{n}": [m for m in names if m != n] for n in names}
    return configs


def transcript_of(witnesses: dict[str, Any]) -> str | None:
    for name in SPEECH_WITNESSES:
        env = witnesses.get(name)
        if env and env.get("items"):
            return " ".join(
                str((i.get("data") or {}).get("word", ""))
                for i in env["items"]
                if i.get("kind") == "word"
            )
    return None


def run_fixture(
    fx: Fixture, witnesses: list[str], *, catalog: CatalogStore, settings: Settings
) -> Score:
    from andaaz_orchestrator.orchestrator import build_recipe_graph

    subset = {k: v for k, v in fx.data["witnesses"].items() if k in witnesses}
    graph = build_recipe_graph(
        subset,
        catalog=catalog,
        settings=settings,
        dish_hint=fx.data.get("dish_hint"),
        servings_hint=fx.data.get("servings_hint"),
        languages=fx.data.get("languages"),
        modality=fx.data.get("modality"),
        offline=True,
    )
    return score_graph(graph, load_label(fx.label_path), transcript=transcript_of(subset))


def aggregate(scores: list[Score]) -> dict[str, Any]:
    def ratio(num: int, den: int) -> float | None:
        return round(num / den, 3) if den else None

    return {
        "n": len(scores),
        "dish_acc": ratio(sum(s.dish_ok for s in scores), len(scores)),
        "recall": ratio(sum(s.n_matched for s in scores), sum(s.n_label for s in scores)),
        "precision": ratio(sum(s.n_matched for s in scores), sum(s.n_predicted for s in scores)),
        "essential_recall": ratio(
            sum(s.n_essential_matched for s in scores), sum(s.n_essential for s in scores)
        ),
        "amount_acc": ratio(
            sum(s.n_amount_ok for s in scores), sum(s.n_amount_scored for s in scores)
        ),
        "question_recall": ratio(
            sum(s.n_questions_asked for s in scores), sum(s.n_questions_expected for s in scores)
        ),
        "open_questions": sum(s.n_open_questions for s in scores),
    }


def run_all(fixtures: list[Fixture] | None = None) -> dict[str, Any]:
    fixtures = fixtures if fixtures is not None else load_fixtures()
    catalog, settings = CatalogStore(), offline_settings()
    by_config: dict[str, list[Score]] = {}
    per_fixture: dict[str, dict[str, Any]] = {}
    for fx in fixtures:
        per_fixture[fx.id] = {}
        for config, names in witness_configs(fx.data["witnesses"]).items():
            score = run_fixture(fx, names, catalog=catalog, settings=settings)
            per_fixture[fx.id][config] = score.to_dict()
            group = "all" if config == "all" else config
            by_config.setdefault(group, []).append(score)
    return {"aggregate": {c: aggregate(s) for c, s in by_config.items()}, "fixtures": per_fixture}


def _fmt(value: Any) -> str:
    return "-" if value is None else (f"{value:.2f}" if isinstance(value, float) else str(value))


def print_table(report: dict[str, Any], out=sys.stdout) -> None:  # type: ignore[no-untyped-def]
    cols = (
        "n",
        "dish_acc",
        "recall",
        "precision",
        "essential_recall",
        "amount_acc",
        "question_recall",
        "open_questions",
    )
    rows = sorted(report["aggregate"].items(), key=lambda kv: (kv[0] != "all", kv[0]))
    width = max(len(c) for c, _ in rows)
    print(f"{'config':<{width}}  " + "  ".join(f"{c:>8.8}" for c in cols), file=out)
    for config, agg in rows:
        print(f"{config:<{width}}  " + "  ".join(f"{_fmt(agg[c]):>8}" for c in cols), file=out)
    print("\nper fixture, all witnesses:", file=out)
    for fx_id, configs in report["fixtures"].items():
        s = configs["all"]
        misses = [i["label"] for i in s["ingredients"] if not i["matched"]]
        wrong = [
            f"{i['label']}={_fmt(i['predicted'])}{i['unit'] or ''} want {i['expected']}"
            for i in s["ingredients"]
            if i["amount_scored"] and i["amount_ok"] is False
        ]
        print(
            f"  {fx_id}: recall {_fmt(s['recall'])}, amounts {_fmt(s['amount_accuracy'])}, "
            f"dish {'ok' if s['dish_ok'] else 'WRONG'}",
            file=out,
        )
        if misses:
            print(f"    missed: {', '.join(misses)}", file=out)
        if wrong:
            print(f"    off: {'; '.join(wrong)}", file=out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--out", type=Path, help="write the full report as JSON here")
    args = parser.parse_args(argv)
    report = run_all()
    print_table(report)
    if args.out:
        args.out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"\nwrote {args.out}")
    return 0
