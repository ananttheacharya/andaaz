"""Score live-mode replays: what the phone said and showed on real footage, against eval/live/<id>.yaml.

Reads ``eval/data/live/<id>/events.tsv`` (written by ``LiveReplaySuite.kt``) and the scenario's
``expect`` block:

- ``mom_ref_found`` (default true): whether the phone could measure mom's colour on her frame.
- ``pan_found_min``: share of frames where the pan or katori rim was found.
- ``no_pan_windows``: ``[[from_s, to_s]]`` with no pan in the shot; at most 25 % of those frames may claim a rim.
- ``done_said``: ``{after_s, before_s}`` window for the first "That looks like mom's colour", or
  ``false`` when it must never be said (wrong pan, POV chaos, nothing cooking).
- ``past_done_said``: true / false for "It's getting darker than mom's".
- ``guidance``: framing lines that must be said at least once (``cant_see``, ``moving``, ``dark``,
  ``glare``, ``blurry``).
- ``answers``: ``[{t, contains}]`` a spoken answer within 3 s of the voice line at ``t``.
- ``step_after``: ``{t, index}`` the step index once the voice line at ``t`` was handled.
- ``max_lines_per_min`` (default 8): spoken lines other than step announcements, the chatter limit.

uv run python -m andaaz_eval.live_score          # every replayed scenario
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .live_prep import LIVE_DATA, scenarios

GUIDANCE = {"cant_see": "can't see", "moving": "keep the phone still", "dark": "too dark", "glare": "glare",
            "blurry": "blurry"}
DONE, PAST = "looks like mom's colour", "darker than mom's"


def read_events(path: Path) -> list[tuple[float, str, str]]:
    rows = []
    for line in path.read_text("utf-8").splitlines()[1:]:
        t, kind, value = (line.split("\t", 2) + [""])[:3]
        rows.append((int(t) / 1000, kind, value))
    return rows


def score(sc: dict[str, Any], events: list[tuple[float, str, str]]) -> dict[str, Any]:
    exp = sc.get("expect") or {}
    frame_rows = [e for e in events if e[1] == "frame"]
    frames = [v.split(",") for _, _, v in frame_rows]
    says = [(t, v) for t, k, v in events if k == "say"]
    lower = [(t, v.lower()) for t, v in says]
    checks: dict[str, bool] = {}
    found = sum(f[0] == "1" for f in frames) / len(frames) if frames else 0.0
    if "pan_found_min" in exp:
        checks["pan_found"] = found >= exp["pan_found_min"]
    for lo, hi in exp.get("no_pan_windows") or []:  # no pan in the shot: a rim here is made up
        inside = [f for (t, k, _), f in zip(frame_rows, frames, strict=True) if lo <= t <= hi]
        checks[f"no_pan@{lo}"] = not inside or sum(f[0] == "1" for f in inside) / len(inside) <= 0.25
    if (sc.get("step") or {}).get("check") == "doneness":  # no rim on mom's frame = no colour to compare with
        found_ref = next((v for _, k, v in events if k == "mom_lab"), "none") != "none"
        checks["mom_ref_found"] = found_ref == exp.get("mom_ref_found", True)
    first_done = next((t for t, v in lower if DONE in v), None)
    want = exp.get("done_said")
    if want is False:
        checks["no_false_done"] = first_done is None
    elif want:
        checks["done_in_window"] = first_done is not None and want["after_s"] <= first_done <= want["before_s"]
    past = any(PAST in v for _, v in lower)
    if "past_done_said" in exp:
        checks["past_done"] = past == bool(exp["past_done_said"])
    for g in exp.get("guidance") or []:
        checks[f"says_{g}"] = any(GUIDANCE[g] in v for _, v in lower)
    for a in exp.get("answers") or []:
        checks[f"answer@{a['t']}"] = any(a["t"] <= t <= a["t"] + 3 and a["contains"].lower() in v for t, v in lower)
    if exp.get("step_after"):
        t_cmd, index = exp["step_after"]["t"], exp["step_after"]["index"]
        steps = [(t, int(v)) for t, k, v in events if k == "step"]
        got = max((i for t, i in steps if t >= t_cmd), default=None) if steps else None
        checks["step_after"] = got == index
    chatter = [t for t, v in lower if not v.startswith("step ")]
    frame_t = [t for t, k, _ in events if k == "frame"]
    rate = len(chatter) / max((frame_t[-1] - frame_t[0]) / 60 if frame_t else 0, 1.0)
    checks["chatter"] = rate <= exp.get("max_lines_per_min", 8)
    return {
        "id": sc["id"], "frames": len(frames), "pan_found": round(found, 2), "first_done_s": first_done,
        "past_done": past, "lines_per_min": round(rate, 1),
        "issues": {k: sum(f[1] == k for f in frames) for k in ("Dark", "Glare", "Moving", "Blurry")},
        "mom_lab": next((v for _, k, v in events if k == "mom_lab"), None),
        "said": [f"{t:6.1f}s {v}" for t, v in says],
        "checks": checks, "passed": all(checks.values()),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--verbose", "-v", action="store_true", help="print every spoken line")
    ap.add_argument("--out", type=Path, default=LIVE_DATA / "live_report.json")
    args = ap.parse_args(argv)
    rows = []
    for sc in scenarios():
        path = LIVE_DATA / sc["id"] / "events.tsv"
        if path.exists():
            rows.append(score(sc, read_events(path)))
    if not rows:
        print("no replays yet: run andaaz_eval.live_prep, then the JVM LiveReplaySuite")
        return 2
    for r in rows:
        mark = "PASS" if r["passed"] else "FAIL"
        failed = [k for k, ok in r["checks"].items() if not ok]
        print(f"{mark} {r['id']:28} frames={r['frames']:4} pan={r['pan_found']:.2f} done@{r['first_done_s']} "
              f"past={r['past_done']} lines/min={r['lines_per_min']} mom_lab={r['mom_lab']} issues={r['issues']}"
              + (f"  failed: {failed}" if failed else ""))
        if args.verbose:
            for line in r["said"]:
                print("      ", line)
    args.out.write_text(json.dumps(rows, ensure_ascii=False, indent=1), "utf-8")
    print(f"{sum(r['passed'] for r in rows)}/{len(rows)} scenarios pass; report: {args.out}")
    return 0 if all(r["passed"] for r in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
