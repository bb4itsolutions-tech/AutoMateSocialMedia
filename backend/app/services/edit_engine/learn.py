"""Learn editing techniques from a reference Reel, using Gemini once per reference.
    python -m app.services.edit_engine.learn ref.mp4                 # find techniques, write code for them (saved as candidates)
    python -m app.services.edit_engine.learn --preview ID clip.mp4   # render one candidate on your clip
    python -m app.services.edit_engine.learn --approve ID            # let auto.py use it
    python -m app.services.edit_engine.learn --list
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any, Callable, Optional

try:
    from . import plugins
except ImportError:
    import plugins  # type: ignore[no-redef]

MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.6-flash")
_FALLBACK_MODELS = (
    "gemini-3.6-flash",
    "gemini-3.5-flash",
    "gemini-3.8-flash",
    "gemini-3.7-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
)
HERE = plugins.HERE

FIND = """Study the EDITING of this reference video: overlays, typography, motion, transitions, split screens, freezes, colour, masks.
Ignore who is in it. Return a JSON list of at most 4 distinct techniques that can be rebuilt with per-frame OpenCV and numpy.
Each: {"id": snake_case, "name": str, "start": seconds, "end": seconds,
"look": exact description: layout, sizes as fractions of the frame, colours, timing, easing, what moves and how,
"needs": subset of ["mask","face","history"],
"when": {"framing":"any"|"close"|"full", "motion":"any"|"calm"|"fast", "needs_face": bool, "min_len": seconds},
"length": seconds it should last, "not_possible": null or what OpenCV cannot reproduce}.
Only report what you can actually see."""

CODE = """Write Python defining render(frame, u, ctx) that applies this technique to ANY vertical clip.
frame: HxWx3 uint8 BGR. u: 0..1 progress. ctx: mask (HxWx1 float, 1 = person), face ([x0,y0,x1,y1] as fractions, or None),
t and dur (seconds), past (earlier frames), beat (0..1), params (dict).
Rules: import only cv2, numpy, math. No files, network or 'from' imports. Sizes relative to the frame.
Never copy words, names or quotes from the reference video: any text must come from ctx["params"].get("text", "") and draw nothing textual when it is empty.
Never cover the face with text or graphics. Ease in at the start and out at the end.
Return a uint8 image with the same shape. Reply with one ```python block only.
TECHNIQUE: """


def _win_kwargs() -> dict[str, Any]:
    if sys.platform == "win32":
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}
    return {}


def client() -> Any:
    from google import genai
    from google.genai import types

    return genai.Client(http_options=types.HttpOptions(retry_options=types.HttpRetryOptions(attempts=1)))


def upload(c: Any, path: str) -> Any:
    f = c.files.upload(file=path)
    while f.state.name == "PROCESSING":
        time.sleep(3)
        f = c.files.get(name=f.name)
    if f.state.name != "ACTIVE":
        raise RuntimeError("Gemini could not read the video")
    return f


def video_part(f: Any, fps: int) -> Any:
    from google.genai import types  # the default is 1 frame a second, far too few to see an edit

    return types.Part(
        file_data=types.FileData(file_uri=f.uri, mime_type=f.mime_type),
        video_metadata=types.VideoMetadata(fps=fps),
    )


def _model_candidates() -> list[str]:
    ordered = [MODEL, *_FALLBACK_MODELS]
    out: list[str] = []
    for m in ordered:
        m = (m or "").strip()
        if m and m not in out:
            out.append(m)
    return out


def ask(c: Any, parts: list[Any], as_json: bool = False) -> str:
    from google.genai import types

    cfg = types.GenerateContentConfig(response_mime_type="application/json") if as_json else None
    last_exc: Optional[Exception] = None
    for model_name in _model_candidates():
        try:
            res = c.models.generate_content(model=model_name, contents=parts, config=cfg)
            return res.text or ""
        except Exception as exc:
            last_exc = exc
            msg = str(exc).lower()
            if any(
                tok in msg
                for tok in (
                    "404",
                    "not found",
                    "not_found",
                    "unsupported",
                    "503",
                    "unavailable",
                    "overloaded",
                    "high demand",
                    "429",
                    "resource_exhausted",
                    "quota",
                )
            ):
                print(f"[learn] model {model_name} unavailable ({type(exc).__name__}: {str(exc)[:140]}), trying next model...", flush=True)
                continue
            raise
    assert last_exc is not None
    raise last_exc


def code_block(text: str) -> str:
    m = re.search(r"```(?:python)?\s*(.*?)```", text, re.S)
    return (m[1] if m else text).strip() + "\n"


def save(card: dict[str, Any], code: str) -> None:
    # auto.py offers windows of 2.2 to 2.6 s: a longer minimum means the technique is never used
    when = card.setdefault("when", {})
    when["min_len"] = min(2.0, float(when.get("min_len") or 1.0))
    card["length"] = min(2.4, float(card.get("length") or 2.0))
    os.makedirs(plugins.STORE, exist_ok=True)
    card_path, code_path = plugins.paths(card["id"])
    card.pop("approved_sha", None)
    with open(code_path, "w", encoding="utf-8") as f:
        f.write(code)
    with open(card_path, "w", encoding="utf-8") as f:
        json.dump(card, f, indent=1)


def build(card: dict[str, Any], write: Callable[[str], str], tries: int = 3) -> bool:
    """write(prompt) returns code. Errors from the test go back to the writer."""
    prompt = CODE + json.dumps(card)
    for attempt in range(1, tries + 1):
        code = code_block(write(prompt))
        save(card, code)
        try:
            plugins.check(code)
            plugins.smoke_test(card["id"])
            return True
        except (ValueError, KeyError, SyntaxError, subprocess.TimeoutExpired) as exc:
            print(f"[learn] {card['id']} attempt {attempt}/{tries} failed: {exc}", flush=True)
            prompt = f"{CODE}{json.dumps(card)}\nYour last code failed: {exc}\n```python\n{code}```"
    for p in plugins.paths(card["id"]):
        if os.path.exists(p):
            os.remove(p)
    return False


def _parse_cards(raw_text: str) -> list[dict[str, Any]]:
    data = json.loads(raw_text)
    if isinstance(data, dict):
        for key in ("techniques", "items", "cards", "effects"):
            if isinstance(data.get(key), list):
                return [item for item in data[key] if isinstance(item, dict)]
        return []
    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)]
    return []


def learn(ref: str) -> dict[str, Any]:
    c = client()
    uploaded = upload(c, ref)
    learned_ids: list[str] = []
    skipped_ids: list[str] = []
    failed_ids: list[str] = []
    errors: dict[str, str] = {}
    try:
        video = video_part(uploaded, 8)
        cards = _parse_cards(ask(c, [video, FIND], as_json=True))[:4]
        print(f"[learn] found {len(cards)} candidate technique(s): {[c.get('id') for c in cards]}", flush=True)
        for card in cards:
            card["id"] = re.sub(r"[^a-z0-9_]", "", str(card.get("id", "")).lower())[:40]
            if not card["id"] or os.path.exists(plugins.paths(card["id"])[0]):
                print("skipped (no id, or already learned):", card["id"], flush=True)
                if card["id"]:
                    skipped_ids.append(card["id"])
                continue
            if card.get("not_possible"):
                print(card["id"], "limit:", card["not_possible"], flush=True)
            try:
                ok = build(card, lambda prompt: ask(c, [video, prompt]))
            except Exception as exc:
                ok = False
                errors[card["id"]] = f"{type(exc).__name__}: {exc}"
                for p in plugins.paths(card["id"]):
                    if os.path.exists(p):
                        os.remove(p)
                print(card["id"], "ERROR:", errors[card["id"]], flush=True)
            if ok:
                learned_ids.append(card["id"])
            else:
                failed_ids.append(card["id"])
            print(card["id"], "saved as candidate" if ok else "FAILED its tests", flush=True)
    finally:
        try:
            if getattr(uploaded, "name", None):
                c.files.delete(name=uploaded.name)
        except Exception:
            pass
    return {"learned": learned_ids, "skipped": skipped_ids, "failed": failed_ids, "errors": errors}


def preview(card_id: str, clip: str, seconds: float = 4.0, out_path: Optional[str] = None) -> str:
    """Render the candidate on the first few seconds. Uses the same checks as a real render."""
    card_path, code_path = plugins.paths(card_id)
    with open(card_path, "r", encoding="utf-8") as f:
        card = json.load(f)
    out = out_path or f"preview_{card_id}.mp4"
    dur = max(1.0, min(float(seconds), float(card.get("length", 2.0)) + 0.6))
    plan = {
        "events": [
            {
                "type": "plugin",
                "id": card_id,
                "start": 0.2,
                "end": round(min(dur - 0.1, 0.2 + float(card.get("length", 2.0))), 2),
                "preview": True,
            }
        ],
        "beats": [],
        "cuts": [],
        "grade": {"contrast": 0.2, "warmth": 0.25, "vignette": 0.15},
    }
    ffmpeg_bin = shutil.which("ffmpeg") or "ffmpeg"
    with tempfile.TemporaryDirectory() as tmp:
        short = os.path.join(tmp, "short.mp4")
        subprocess.run(
            [
                ffmpeg_bin,
                "-v",
                "error",
                "-y",
                "-i",
                clip,
                "-t",
                str(seconds),
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-crf",
                "18",
                "-c:a",
                "copy",
                short,
            ],
            stdin=subprocess.DEVNULL,
            check=True,
            **_win_kwargs(),
        )
        try:
            from .engine import render_plan

            render_plan(short, plan, out, allow_preview=True)
        except ImportError:
            plan_file = os.path.join(tmp, "plan.json")
            with open(plan_file, "w", encoding="utf-8") as pf:
                json.dump(plan, pf)
            subprocess.run(
                [sys.executable, os.path.join(HERE, "engine.py"), short, plan_file, out, "--allow-preview"],
                stdin=subprocess.DEVNULL,
                check=True,
                **_win_kwargs(),
            )
    print("watch", out, "and read", code_path)
    return str(Path(out))


def approve(card_id: str) -> dict[str, Any]:
    card_path, code_path = plugins.paths(card_id)
    with open(code_path, "r", encoding="utf-8") as f:
        code = f.read()
    plugins.check(code)
    plugins.smoke_test(card_id)
    with open(card_path, "r", encoding="utf-8") as f:
        card = json.load(f)
    card["approved_sha"] = plugins.digest(code)
    with open(card_path, "w", encoding="utf-8") as f:
        json.dump(card, f, indent=1)
    print(card_id, "approved")
    return card


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("ref", nargs="?")
    ap.add_argument("--preview", nargs=2, metavar=("ID", "CLIP"))
    ap.add_argument("--approve")
    ap.add_argument("--list", action="store_true")
    a = ap.parse_args()
    if a.approve:
        approve(a.approve)
    elif a.preview:
        preview(*a.preview)
    elif a.list:
        ok = {c["id"] for c in plugins.approved()}
        for f in sorted(os.listdir(plugins.STORE)) if os.path.isdir(plugins.STORE) else []:
            if f.endswith(".json"):
                print(f[:-5], "approved" if f[:-5] in ok else "candidate")
    elif a.ref:
        learn(a.ref)
    else:
        ap.print_help()
