"""Spike s2: Amazon Nova 2 native-video understanding (the W3 witness) on a real cooking clip.

Runs the production W3 code path (``converse`` + a video block + the strict JSON schema), so the
numbers here are the numbers the pipeline will see: latency per window, tokens, cost, and what
timeline Nova extracts. Short clips go inline (<= 20 MB); with ANDAAZ_STORAGE_BACKEND=s3 the video
is passed by S3 URI instead.

    uv run --no-sync python spikes/s2_nova_video.py --video eval/data/videos/cc_dosa_crispy.webm
    uv run --no-sync python spikes/s2_nova_video.py --model pro --dry-run
"""

from __future__ import annotations

import argparse
import json
import tempfile
from collections import Counter
from pathlib import Path

from _common import (
    banner,
    load_settings,
    make_bedrock,
    print_json_sample,
    print_ledger,
    resolve_video,
    run_spike,
    timed,
)
from andaaz_capture import preprocess_input
from andaaz_capture.witnesses import w3_nova_video as w3
from andaaz_capture.witnesses._context import WitnessContext
from andaaz_common import make_storage


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--video", help="local video (default: the sample cooking clip)")
    parser.add_argument("--model", choices=["lite", "pro"], default="lite", help="Nova 2 Lite (default) or Pro")
    parser.add_argument("--no-stabilize", action="store_true", help="skip vidstab (faster)")
    parser.add_argument("--dry-run", action="store_true", help="show the window plan and schema; no AWS calls")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    settings = load_settings()
    model = settings.model_nova_pro if args.model == "pro" else settings.model_nova_lite
    banner(f"s2 Nova video ({model})", settings)

    video = resolve_video(args.video)
    work = Path(tempfile.mkdtemp(prefix="s2_"))
    prep = preprocess_input(video, work, stabilize=not args.no_stabilize)
    windows = w3.plan_windows(prep.duration_s)
    print(f"clip: {video.name} {prep.duration_s:.1f}s ({prep.metadata.get('width')}x{prep.metadata.get('height')})")
    print(f"windows: {windows}")
    if args.dry_run:
        print_json_sample("response schema", w3.VIDEO_SCHEMA, 1500)
        print(f"\nprompt:\n{w3.SYSTEM}\n{w3.prompt_for(*windows[0])}")
        return 0

    bedrock, ledger = make_bedrock(settings)
    ctx = WitnessContext(
        settings=settings, storage=make_storage(settings), bedrock=bedrock, ledger=ledger, work_dir=work
    )
    envelope, secs = timed(lambda: w3.run(prep, ctx, model_id=model))
    print(f"\nstatus={envelope.status} model={envelope.model_id} wall={secs:.1f}s")
    if envelope.status != "done":
        print(f"skipped: {envelope.skip_reason}")
        return 1
    usage = envelope.usage
    print(
        f"tokens {usage.input_tokens} in / {usage.output_tokens} out, ${usage.cost_usd:.4f}, "
        f"{secs / max(len(windows), 1):.1f}s per window"
    )
    print("items by kind:", dict(Counter(i.kind for i in envelope.items)))
    for item in envelope.items[:8]:
        print(f"  t={item.t:6.1f} {item.kind:<17} {json.dumps(item.data, ensure_ascii=False)[:140]}")
    adds = [i for i in envelope.items if i.kind == "ingredient_add"]
    spoken = sum(1 for i in adds if i.data.get("amount_spoken"))
    print(f"\ningredient adds: {len(adds)}, with spoken amount: {spoken} (does Nova hear speech? {'yes' if spoken else 'unclear'})")
    print_ledger(ledger)
    return 0


if __name__ == "__main__":
    run_spike(main)
