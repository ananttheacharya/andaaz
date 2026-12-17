"""Spike s1: can we call TwelveLabs Pegasus 1.5 on Bedrock the way W1/W2 need?

Checks, against the live account:
  1. ``time_based_metadata`` with our SEGMENT_DEFINITIONS (no inputPrompt) returns timestamped segments.
  2. ``general`` mode with a JSON schema returns a JSON *string* in ``message``.
  3. (--probe-speech) whether Pegasus hears speech at all (audio use is undocumented).

Needs ANDAAZ_ENABLE_PEGASUS=true, ANDAAZ_STORAGE_BACKEND=s3 and a us-east-1 bucket. The video is
a 720p proxy made by the capture preprocessor and uploaded under ``spikes/``.

    uv run --no-sync python spikes/s1_pegasus.py --video eval/data/videos/cc_dosa_crispy.webm
    uv run --no-sync python spikes/s1_pegasus.py --dry-run
"""

from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path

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
from andaaz_capture.witnesses import w1_pegasus_segments as w1
from andaaz_capture.witnesses import w2_pegasus_recipe as w2
from andaaz_capture.witnesses._context import WitnessContext
from andaaz_capture.witnesses._pegasus import parse_json_message
from andaaz_common import estimate_cost_usd, make_storage

SPEECH_PROMPT = (
    "Does this video contain speech? If so, quote the first sentence you can hear verbatim and name "
    "the language. If you can only see the video, say 'no audio understanding'."
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--video", help="local video (default: the sample cooking clip)")
    parser.add_argument("--s3-uri", help="use a video already in S3 instead of uploading one")
    parser.add_argument("--mode", choices=["segments", "general", "both"], default="both")
    parser.add_argument("--probe-speech", action="store_true", help="also ask whether Pegasus hears speech")
    parser.add_argument("--dry-run", action="store_true", help="print the request bodies; no AWS calls")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    settings = load_settings()
    banner("s1 Pegasus 1.5", settings)
    ctx = WitnessContext(settings=settings, storage=make_storage(settings) if settings.storage_backend == "s3" else None)  # type: ignore[arg-type]
    ctx.video_s3_uri = args.s3_uri or "s3://<bucket>/spikes/s1/video.mp4"

    if args.dry_run:
        print(f"model: {settings.model_pegasus}  enabled: {settings.enable_pegasus}")
        print_json_sample("segments body (inputPrompt omitted)", w1.build_body(ctx), 1800)
        print_json_sample("general body", w2.build_body(ctx), 1200)
        return 0
    if not settings.enable_pegasus:
        die("Pegasus is off: set ANDAAZ_ENABLE_PEGASUS=true (Marketplace subscription required)")
    require_s3(settings, "Pegasus")

    bedrock, ledger = make_bedrock(settings)
    storage = make_storage(settings)
    ctx = WitnessContext(settings=settings, storage=storage, bedrock=bedrock, ledger=ledger)
    work = Path(tempfile.mkdtemp(prefix="s1_"))
    media_seconds = 0.0
    if args.s3_uri:
        ctx.video_s3_uri = args.s3_uri
    else:
        prep = preprocess_input(resolve_video(args.video), work, stabilize=False)
        media_seconds = prep.duration_s
        assert prep.stab_video_path is not None
        ctx.video_s3_uri = storage.put_file(f"spikes/s1/{prep.sha256[:12]}.mp4", prep.stab_video_path)
        print(f"uploaded {prep.stab_video_path.name} ({media_seconds:.1f}s) -> {ctx.video_s3_uri}")
    cost_per_run = estimate_cost_usd(settings.model_pegasus, media_seconds=media_seconds)

    if args.mode in ("segments", "both"):
        raw, secs = timed(
            lambda: bedrock.invoke_pegasus(body=w1.build_body(ctx), purpose="s1_segments", media_seconds=media_seconds)
        )
        items = w1.parse_segments(raw)
        print(f"\n[segments] {secs:.1f}s, {len(items)} segments, ~${cost_per_run:.3f}")
        print("kinds:", sorted({i.kind for i in items}))
        for item in items[:3]:
            print(f"  t={item.t:.1f}-{item.t_end} {item.kind} {json.dumps(item.data, ensure_ascii=False)}")
        if not items:
            print_json_sample("raw reply (no segments parsed)", raw)

    if args.mode in ("general", "both"):
        raw, secs = timed(
            lambda: bedrock.invoke_pegasus(body=w2.build_body(ctx), purpose="s1_general", media_seconds=media_seconds)
        )
        recipe = parse_json_message(raw)
        print(f"\n[general] {secs:.1f}s, ~${cost_per_run:.3f}, keys={sorted(recipe)}")
        print_json_sample("recipe hypothesis", recipe, 900)

    if args.probe_speech:
        body = {
            "analysis_mode": "general",
            "inputPrompt": SPEECH_PROMPT,
            "mediaSource": w1.pegasus_media_source(ctx),
            "temperature": 0,
            "maxOutputTokens": 512,
        }
        raw, secs = timed(lambda: bedrock.invoke_pegasus(body=body, purpose="s1_speech", media_seconds=media_seconds))
        print(f"\n[speech probe] {secs:.1f}s -> {str(raw.get('message', raw))[:400]}")

    print_ledger(ledger)
    return 0


if __name__ == "__main__":
    run_spike(main)
