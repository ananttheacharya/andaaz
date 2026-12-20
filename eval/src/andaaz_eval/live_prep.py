"""Prepare live-mode replay scenarios: YouTube frames as the phone's camera would hand them over.

For each ``eval/live/<scenario>.yaml`` this writes ``eval/data/live/<scenario>/`` (gitignored):
- ``frames/<t_ms>.jpg``: the learner's clip at 4 fps, 480 px wide (``VisionAnalyzer``'s rate and size),
  named by the time in the video in milliseconds;
- ``mom_ref.jpg``: the frame whose pan colour is mom's "done" (it may come from another video);
- ``scenario.tsv``: the step, its check and the timed voice lines, read by ``LiveReplaySuite.kt``.

Then run the replay (``./gradlew :app:testDebugUnitTest --tests 'app.andaaz.eval.*'`` from android/)
and score it with ``uv run python -m andaaz_eval.live_score``.

uv run python -m andaaz_eval.live_prep            # every scenario whose videos are downloaded
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from typing import Any

import yaml

from .fetch import YOUTUBE_DIR, local_media
from .labels import MANIFEST_DIR

SCENARIO_DIR = MANIFEST_DIR.parent / "live"
LIVE_DATA = YOUTUBE_DIR.parent / "live"
FPS, WIDTH = 4, 480
SMOOTH_S = 8.0
STEP_KEYS = ("instruction", "ingredient", "check", "delta_e", "expected_s", "max_s", "heat", "extra_ingredient", "extra_amount",
             "done_visual", "target_ml", "amount")


def scenarios(only: set[str] | None = None) -> list[dict[str, Any]]:
    out = []
    for path in sorted(SCENARIO_DIR.glob("*.yaml")):
        sc = yaml.safe_load(path.read_text("utf-8"))
        if not only or sc["id"] in only:
            out.append(sc)
    return out


def _ffmpeg(*args: str) -> None:
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", *args], check=True)


def prepare(sc: dict[str, Any]) -> str:
    learner, _ = local_media(sc["learner"]["video"])
    ref = sc.get("mom_ref")
    ref_video = local_media(ref["video"])[0] if ref else None
    if learner is None or (ref and ref_video is None):
        return "videos not downloaded"
    if ref and ref["video"] == sc["learner"]["video"] and float(ref["t"]) > float(sc["learner"]["to_s"]) - SMOOTH_S:
        # DonenessTracker smooths ~5 one-second samples: a clip that ends right after mom's moment can't confirm it.
        print(f"  warning {sc['id']}: mom_ref.t is within {SMOOTH_S:g} s of the clip's end")
    out = LIVE_DATA / sc["id"]
    if out.exists():
        shutil.rmtree(out)
    frames = out / "frames"
    frames.mkdir(parents=True)
    t0, t1 = float(sc["learner"]["from_s"]), float(sc["learner"]["to_s"])
    _ffmpeg("-ss", f"{t0}", "-to", f"{t1}", "-i", str(learner), "-vf", f"fps={FPS},scale={WIDTH}:-2",
            "-q:v", "3", str(frames / "%06d.jpg"))
    for i, f in enumerate(sorted(frames.glob("*.jpg"))):
        f.rename(frames / f"{round(t0 * 1000 + i * 1000 / FPS):07d}.jpg")
    lines = [f"id\t{sc['id']}"]
    if ref:
        _ffmpeg("-ss", f"{ref['t']}", "-i", str(ref_video), "-frames:v", "1", "-vf", f"scale={WIDTH}:-2",
                str(out / "mom_ref.jpg"))
        lines.append("mom_ref_frame\tmom_ref.jpg")
    for key in STEP_KEYS:
        if sc["step"].get(key) is not None:
            lines.append(f"{key}\t{sc['step'][key]}")
    for v in sc.get("voice") or []:
        lines.append(f"voice\t{round(float(v['t']) * 1000)}\t{v['heard']}")
    (out / "scenario.tsv").write_text("\n".join(lines) + "\n", "utf-8")
    return f"{len(list(frames.glob('*.jpg')))} frames"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", help="comma-separated scenario ids")
    args = ap.parse_args(argv)
    found = scenarios(set(args.only.split(",")) if args.only else None)
    for sc in found:
        print(f"{sc['id']}: {prepare(sc)}")
    return 0 if found else 2


if __name__ == "__main__":
    sys.exit(main())
