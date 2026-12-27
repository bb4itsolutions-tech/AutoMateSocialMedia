"""Library-only, on-demand comparison. Never queues, publishes or rewrites the source."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import tempfile
import threading
from urllib.parse import quote

from app.config import settings
from .fx_renderer import _render_fx_sync
from .ig_techniques.creative_cuts import CUTS, creative_plan
from .ig_techniques.motion_plan import analyze_motion
from .ig_techniques.scene_review import review

_VERSION = "print-1"
_render_lock = threading.Lock()


def directory(item):
    path = Path(item["video_path"])
    stat = path.stat()
    signature = repr((_VERSION, item["id"], str(path.resolve()), stat.st_mtime_ns, stat.st_size))
    fingerprint = hashlib.sha256(signature.encode()).hexdigest()[:32]
    return Path(settings.VIDEOS_DIR).resolve().parent / "previews" / "creative" / fingerprint


def saved(item):
    root = directory(item)
    try:
        data = json.loads((root / "cuts.json").read_text(encoding="utf-8"))
        if (isinstance(data, list) and len(data) == len(CUTS) and
                all(row["applied_style"] == key and (root / f"{key}.mp4").stat().st_size
                    for row, key in zip(data, CUTS))):
            return data
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def render_set(item):
    with _render_lock:
        cached = saved(item)
        if cached:
            return cached
        path = str(item["video_path"])
        root = directory(item)
        root.mkdir(parents=True, exist_ok=True)
        analysis = analyze_motion(path)
        review(path, analysis, is_preview=True)
        music = analysis["music"]
        bpm = music.get("bpm")
        tempo = f" · {bpm:g} BPM" if bpm else ""
        observed = [m["action"] for m in analysis.get("observations", [])]
        action = ", ".join(dict.fromkeys(observed)) or analysis["activity"]["primary"].replace("_"," ")
        summary = f"{action} · {music['mood']}{tempo}"
        results = []
        # Keep the manifest invisible until all three videos have passed timeline verification.
        with tempfile.TemporaryDirectory(dir=root) as folder:
            stage = Path(folder)
            for key, title in CUTS.items():
                plan = creative_plan(analysis, key)
                spec = plan["motion_design"]
                _render_fx_sync(path, str(stage / f"{key}.mp4"), plan)
                if spec.get("fallback_shots"):
                    raise RuntimeError("The preview lost a composition. Please try another clip.")
                item_id = quote(item["id"], safe="")
                results.append(dict(
                    item_id=item["id"], applied_style=key, cut_title=title,
                    preview_url=f"/api/library/{item_id}/creative-previews/{key}?v={root.name}",
                    review_status=analysis.get("review_status"), review_detail=analysis.get("review_detail"),
                    reason=summary, scenes=spec["scenes"], beat_times=spec["marks"][1:-1],
                ))
            if directory(item) != root:
                raise RuntimeError("The original changed during rendering. Please retry.")
            (stage / "cuts.json").write_text(json.dumps(results), encoding="utf-8")
            for key in CUTS:
                (stage / f"{key}.mp4").replace(root / f"{key}.mp4")
            (stage / "cuts.json").replace(root / "cuts.json")
        return results
