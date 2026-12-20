"""Speech eval on real AWS: Polly reads each fixture's transcript, Whisper on SageMaker hears it.

For every offline fixture, the words of its speech witness are read aloud by Amazon Polly (Kajal), the
audio goes through the real pipeline with only W10 (Whisper on our SageMaker endpoint) and the offline
rule-based builder, and the recipe is scored against the fixture's label. The "perfect transcript" row
is the same fixture built from its exact words, so the gap between the rows is what speech recognition
costs. Polly's voice is clean studio speech, so these numbers are an upper bound for a real kitchen.

    ANDAAZ_MEDIA_BUCKET=... uv run python -m andaaz_eval.voice_eval --modes auto capture --out report.json

Needs the endpoint to be up (``python -m andaaz_capture.whisper_endpoint deploy``), Polly, and S3 for the
``capture``/language modes.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from andaaz_catalog import CatalogStore
from andaaz_common import Settings

from .labels import load_label
from .run_fixtures import (
    Fixture,
    aggregate,
    load_fixtures,
    offline_settings,
    run_fixture,
    transcript_of,
)
from .score import Score, score_graph

REGION = "ap-southeast-2"
# Hand-written Devanagari versions of the Indic fixtures' scripts, so Polly's Hindi voice reads natural
# Hindi/Marathi instead of its English voice reading romanized Hinglish.
DEVANAGARI_DIR = Path(__file__).resolve().parents[2] / "fixtures" / "devanagari"
POLLY_MAX_CHARS = 2900


def speech_witness(fx: Fixture) -> str | None:
    for name in ("w6_transcribe", "w5_deepgram", "w4_saaras", "w0_captions"):
        if (fx.data["witnesses"].get(name) or {}).get("items"):
            return name
    return None


def synthesize(polly: Any, text: str, out: Path) -> Path:
    """Kajal reads ``text`` (en-IN reads romanized Hinglish well; hi-IN for Devanagari) into ``out`` (mp3)."""
    language = "hi-IN" if any("\u0900" <= ch <= "\u097f" for ch in text) else "en-IN"
    parts, current = [], ""
    for word in text.split():
        if len(current) + len(word) + 1 > POLLY_MAX_CHARS:
            parts.append(current)
            current = ""
        current = f"{current} {word}".strip()
    parts.append(current)
    with out.open("wb") as fh:
        for part in parts:
            reply = polly.synthesize_speech(
                Text=part, VoiceId="Kajal", Engine="neural", LanguageCode=language, OutputFormat="mp3"
            )
            fh.write(reply["AudioStream"].read())
    return out


def mode_witnesses(mode: str) -> set[str]:
    """``sarvam``: W4 through Sarvam's API; ``sarvam+auto``: W4 and W10 fused; anything else: W10 alone."""
    parts = mode.split("+")
    out = {"w4_saaras"} if "sarvam" in parts else set()
    if any(p != "sarvam" for p in parts):
        out.add("w10_whisper")
    return out


def mode_settings(mode: str, work: Path) -> Settings:
    whisper = next((p for p in mode.split("+") if p != "sarvam"), "auto")
    return offline_settings().model_copy(
        update={
            "aws_region": REGION,
            "local_storage_dir": work / "store",
            "enable_whisper": True,
            "whisper_language": "" if whisper == "auto" else whisper,
            "enable_saaras": True,
            "saaras_backend": "api",
            "sarvam_api_key": os.environ.get("SARVAM_API_KEY", ""),
            "media_bucket": os.environ.get("ANDAAZ_MEDIA_BUCKET", ""),
        }
    )


def run_voice(
    fx: Fixture, audio: Path, settings: Settings, catalog: CatalogStore, witnesses: set[str]
) -> tuple[Score, str, float]:
    from andaaz_orchestrator.pipeline import run_capture_pipeline

    started = time.monotonic()
    result = run_capture_pipeline(
        audio,
        settings=settings,
        catalog=catalog,
        offline=True,
        verify=False,
        enabled_witnesses=witnesses,
        dish_hint=fx.data.get("dish_hint"),
        servings_hint=fx.data.get("servings_hint"),
        languages=fx.data.get("languages"),
        modality_override="audio_only",
    )
    heard_parts = []
    for name in sorted(witnesses):
        env = result.witnesses.get(name)
        if env is None or env.status != "done":
            heard_parts.append(f"[{name} {env.status if env else 'missing'}: {env.skip_reason if env else ''}]")
        else:
            heard_parts.append(f"{name}: " + " ".join(str(i.data.get("word", "")) for i in env.items))
    heard = " | ".join(heard_parts)
    return score_graph(result.graph, load_label(fx.label_path)), heard, time.monotonic() - started


def script_for(fx: Fixture, witness: str, script: str) -> str:
    roman = transcript_of({witness: fx.data["witnesses"][witness]}) or ""
    native = DEVANAGARI_DIR / f"{fx.id}.txt"
    if script == "devanagari" and native.exists():
        return " ".join(native.read_text(encoding="utf-8").split())
    return roman


def run_all(modes: list[str], work: Path, script: str = "devanagari") -> dict[str, Any]:
    import boto3

    polly = boto3.client("polly", region_name=REGION)
    catalog = CatalogStore()
    rows: dict[str, list[Score]] = {"perfect transcript": [], **{m: [] for m in modes}}
    per_fixture: dict[str, Any] = {}
    for fx in load_fixtures():
        witness = speech_witness(fx)
        if witness is None:
            continue
        text = script_for(fx, witness, script)
        audio = synthesize(polly, text, work / f"{fx.id}.{script}.mp3")
        perfect = run_fixture(fx, [witness], catalog=catalog, settings=offline_settings())
        rows["perfect transcript"].append(perfect)
        entry: dict[str, Any] = {"script": text, "perfect": perfect.to_dict()}
        for mode in modes:
            score, heard, seconds = run_voice(fx, audio, mode_settings(mode, work), catalog, mode_witnesses(mode))
            rows[mode].append(score)
            entry[mode] = {"heard": heard, "seconds": round(seconds, 1), "score": score.to_dict()}
            print(f"{fx.id:34} {mode:8} recall {score.recall:.2f}  {seconds:5.1f} s  {heard[:90]}", file=sys.stderr)
        per_fixture[fx.id] = entry
    return {"aggregate": {name: aggregate(scores) for name, scores in rows.items()}, "fixtures": per_fixture}


def print_table(report: dict[str, Any], out: Any = sys.stdout) -> None:
    cols = ["dish_acc", "recall", "precision", "essential_recall", "amount_acc"]
    print(f"{'':20}" + "".join(f"{c:>18}" for c in cols), file=out)
    for name, agg in report["aggregate"].items():
        cells = "".join(f"{'-' if agg[c] is None else format(agg[c], '.2f'):>18}" for c in cols)
        print(f"{name:20}{cells}", file=out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--modes", nargs="+", default=["auto", "capture"], help='"auto", "capture" or a Whisper language (W10); "sarvam" (W4 API); "sarvam+auto" (both)')
    parser.add_argument("--script", choices=["devanagari", "roman"], default="devanagari",
                        help="what Polly reads for the Indic fixtures")
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--work-dir", type=Path, default=None)
    args = parser.parse_args(argv)
    with tempfile.TemporaryDirectory() as tmp:
        work = args.work_dir or Path(tmp)
        work.mkdir(parents=True, exist_ok=True)
        report = run_all(args.modes, work, args.script)
    print_table(report)
    if args.out:
        args.out.write_text(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
