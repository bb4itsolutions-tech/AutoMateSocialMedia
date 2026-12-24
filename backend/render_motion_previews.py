"""Local review renders. No credentials, background services, queue writes or uploads.

Example from backend:
    python render_motion_previews.py my-reel.mp4 previews --refrain Khoye
"""
import argparse
import json
from pathlib import Path
import tempfile

import cv2

from app.services.fx_renderer import _render_fx_sync
from app.services.ig_techniques.motion_plan import PREVIEW_STYLES, STYLES, analyze_motion, design_plan
from app.services.media_tools import ensure_ffmpeg_on_path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--refrain", default="", help="Optional short word for the music and gallery edits")
    parser.add_argument("--style", choices=PREVIEW_STYLES, help="Choose auto_director or a manual look (default: all three manual looks)")
    args = parser.parse_args()
    if not args.source.is_file():
        parser.error("The source video is missing")
    if not ensure_ffmpeg_on_path():
        parser.error("FFmpeg is required for local previews")
    cv2.setNumThreads(3)
    args.destination.mkdir(parents=True, exist_ok=True)
    source = str(args.source.resolve())
    analysis = analyze_motion(source)
    plans = {}
    for style in ([args.style] if args.style else STYLES):
        target = args.destination / f"{args.source.stem}-{style}.mp4"
        plan = design_plan(analysis, style, args.refrain)
        print(f"Rendering {PREVIEW_STYLES[style]}...", flush=True)
        with tempfile.TemporaryDirectory(dir=args.destination) as staging:
            video = Path(staging) / "render.mp4"
            _render_fx_sync(source, str(video), plan)
            video.replace(target)
        plans[style] = {"file": target.name, "transitions": plan["beat_times"],
                        "selected": plan["ig_technique"], "reason": plan["ig_technique_reason"],
                        "scenes": plan["motion_design"].get("scenes", [])}
        print(f"Verified {target}", flush=True)
    report = {"analysis": analysis, "refrain": args.refrain[:10], "renders": plans}
    (args.destination / f"{args.source.stem}-motion.json").write_text(json.dumps(report, indent=2), encoding="utf8")


if __name__ == "__main__":
    main()
