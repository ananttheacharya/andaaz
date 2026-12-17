"""Spike s5: Amazon Transcribe on Hinglish / Kannada kitchen audio (the W6 witness).

Runs the production W6 path -- upload to S3, batch job (multi-language ID for hi/en/ta/te, a single
LanguageCode for kn/mr), poll, parse words -- and reports latency, word count, confidence and,
with --reference, WER. ``--parse-only FILE`` parses a transcript JSON you already have (no AWS).

    uv run --no-sync python spikes/s5_transcribe.py --audio note.m4a --languages hi-IN,en-IN
    uv run --no-sync python spikes/s5_transcribe.py --video clip.mp4 --languages kn-IN --reference "do chammach ..."
    uv run --no-sync python spikes/s5_transcribe.py --dry-run --languages kn-IN
"""

from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path

from rapidfuzz.distance import Levenshtein

from _common import (
    banner,
    die,
    load_settings,
    make_bedrock,
    print_json_sample,
    print_ledger,
    require_s3,
    resolve_video,
    run_spike,
    timed,
)
from andaaz_capture import preprocess_input
from andaaz_capture.witnesses import w6_transcribe as w6
from andaaz_capture.witnesses._context import WitnessContext
from andaaz_common import make_storage


def wer(reference: str, hypothesis: str) -> float:
    ref, hyp = reference.casefold().split(), hypothesis.casefold().split()
    return Levenshtein.distance(ref, hyp) / max(len(ref), 1)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--audio", help="voice note (m4a/mp3/wav/ogg/flac)")
    source.add_argument("--video", help="video whose audio track is transcribed (default: sample clip)")
    source.add_argument("--parse-only", help="parse an existing Transcribe result JSON; no AWS")
    parser.add_argument("--languages", default="hi-IN,en-IN", help="comma list, e.g. hi-IN,en-IN or kn-IN")
    parser.add_argument("--reference", help="ground-truth text to compute WER against")
    parser.add_argument("--timeout", type=float, default=900.0, help="seconds to wait for the job")
    parser.add_argument("--dry-run", action="store_true", help="show the job parameters; no AWS calls")
    return parser


def report(items: list, reference: str | None) -> None:  # type: ignore[type-arg]
    words = [i.data["word"] for i in items]
    confidences = [i.confidence for i in items if i.confidence is not None]
    print(f"words: {len(words)}  mean confidence: {sum(confidences) / max(len(confidences), 1):.2f}")
    print("sample:", " ".join(words[:40]))
    if reference:
        print(f"WER vs reference: {wer(reference, ' '.join(words)):.1%}")


def main() -> int:
    args = build_parser().parse_args()
    settings = load_settings()
    banner("s5 Amazon Transcribe", settings)
    languages = [lang.strip() for lang in args.languages.split(",") if lang.strip()]
    plan = w6.plan_language(languages)
    print_json_sample("language plan", plan)

    if args.parse_only:
        path = Path(args.parse_only)
        if not path.is_file():
            die(f"not a file: {path}")
        report(w6.parse_transcript(json.loads(path.read_text(encoding="utf-8"))), args.reference)
        return 0
    if args.dry_run:
        print("would upload audio.flac to S3, start a batch job with the plan above, poll, parse words")
        return 0
    require_s3(settings, "Amazon Transcribe")

    work = Path(tempfile.mkdtemp(prefix="s5_"))
    source = Path(args.audio) if args.audio else resolve_video(args.video)
    if not source.is_file():
        die(f"not a file: {source}")
    prep = preprocess_input(source, work, stabilize=False)
    if prep.audio_path is None:
        die("the input has no audio track")
    print(f"input: {source.name} ({prep.modality}, {prep.duration_s:.1f}s)")

    _, ledger = make_bedrock(settings)
    ctx = WitnessContext(
        settings=settings, storage=make_storage(settings), ledger=ledger, languages=languages, work_dir=work
    )
    envelope, secs = timed(lambda: w6.run(prep, ctx, timeout_s=args.timeout))
    print(f"\nstatus={envelope.status} wall={secs:.1f}s ({secs / max(prep.duration_s, 1):.1f}x realtime)")
    if envelope.status != "done":
        print(f"skipped: {envelope.skip_reason}")
        return 1
    print(f"job: {envelope.input.get('job')}  cost: ${envelope.usage.cost_usd:.4f}")
    report(envelope.items, args.reference)
    print_ledger(ledger)
    return 0


if __name__ == "__main__":
    run_spike(main)
