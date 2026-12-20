"""Download the YouTube videos listed in eval/manifests/*.yaml (media stays in gitignored eval/data/).

Each video gets its own directory, ``eval/data/youtube/<id>/``: ``source.mp4``, any captions yt-dlp
found (``source.en.vtt``, ...) and ``fetch.json`` with the outcome. It uses the capture pipeline's own
yt-dlp call (``andaaz_capture.preprocess._download``), so the suites see what mom's "paste a link" gets.

uv run python -m andaaz_eval.fetch                          # every manifest with YouTube urls
uv run python -m andaaz_eval.fetch --manifest live_videos   # one manifest
uv run python -m andaaz_eval.fetch --only wild_poha_01,live_pov_tadka_01
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from typing import Any

import yaml

from andaaz_capture.preprocess import _download

from .labels import MANIFEST_DIR

YOUTUBE_DIR = MANIFEST_DIR.parent / "data" / "youtube"
PAUSE_S = 4.0  # between downloads; YouTube answers bursts with HTTP 429


def manifest_videos(names: list[str] | None = None) -> list[dict[str, Any]]:
    """YouTube entries of the named manifests (all manifests when None), in file order."""
    paths = [MANIFEST_DIR / f"{n}.yaml" for n in names] if names else sorted(MANIFEST_DIR.glob("*.yaml"))
    out: list[dict[str, Any]] = []
    for path in paths:
        for v in (yaml.safe_load(path.read_text("utf-8")) or {}).get("videos") or []:
            if "youtube.com" in str(v.get("url", "")) or "youtu.be" in str(v.get("url", "")):
                out.append({**v, "manifest": path.stem})
    return out


def local_media(video_id: str) -> tuple[Path | None, Path | None]:
    """(video, captions) for a downloaded manifest entry, or (None, None)."""
    d = YOUTUBE_DIR / video_id
    video = d / "source.mp4"
    if not video.exists():
        return None, None
    caps = sorted(d.glob("source.*.vtt"))
    en = [c for c in caps if ".en" in c.name]
    return video, (en or caps or [None])[0]


def fetch(entry: dict[str, Any], *, force: bool = False) -> dict[str, Any]:
    d = YOUTUBE_DIR / entry["id"]
    if not force and (d / "source.mp4").exists():
        return {"id": entry["id"], "status": "cached"}
    d.mkdir(parents=True, exist_ok=True)
    t = time.time()
    try:
        media, captions = _download(entry["url"], d)
        if media.name != "source.mp4":  # yt-dlp may merge to another container when no mp4 pair exists
            media = media.rename(d / "source.mp4")
        result = {"id": entry["id"], "status": "ok", "bytes": media.stat().st_size,
                  "captions": captions.name if captions else None, "seconds": round(time.time() - t, 1)}
    except Exception as err:  # one blocked video must not stop the rest
        result = {"id": entry["id"], "status": "error", "error": str(err)[:400]}
    (d / "fetch.json").write_text(json.dumps({**result, "url": entry["url"]}, indent=1), "utf-8")
    return result


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--manifest", action="append", help="manifest name without .yaml (repeatable)")
    ap.add_argument("--only", help="comma-separated video ids")
    ap.add_argument("--force", action="store_true", help="download again even when cached")
    args = ap.parse_args(argv)
    entries = manifest_videos(args.manifest)
    if args.only:
        wanted = set(args.only.split(","))
        entries = [e for e in entries if e["id"] in wanted]
    failed = 0
    for i, entry in enumerate(entries):
        r = fetch(entry, force=args.force)
        failed += r["status"] == "error"
        print(f"[{i + 1}/{len(entries)}] {r['id']}: {r['status']} {r.get('error') or r.get('captions') or ''}", flush=True)
        if r["status"] == "ok" and i < len(entries) - 1:
            time.sleep(PAUSE_S)
    print(f"{len(entries) - failed}/{len(entries)} available in {YOUTUBE_DIR}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
