# Edit engine: integration guide for a coding model

You are integrating an existing video editor into AutoMateSocialMedia (Insta2Tube). The editing already works.
Your job is to **call it**, not to rewrite it. Read this whole file before changing anything.

## 0. Hard rules

1. Do not re-implement, "simplify" or "clean up" any file in `edit_engine/`. Call the scripts as subprocesses.
2. Change as few app files as possible. Show the diff before and after testing.
3. A failed render must raise. Never publish the raw video in its place.
4. Do not report "done" until section 5 passes and you (or the user) have looked at the contact sheet.
5. If something in this guide does not match the code you see, stop and say so. The code may have moved on.
6. Never print or commit API keys. The editor itself needs no Gemini key.

## 1. What is in the folder

Put it at `backend/app/services/edit_engine/`.

| File | Role |
|---|---|
| `auto.py` | Measures the video, chooses techniques, renders. **Default entry point.** |
| `engine.py` | Renders a JSON plan. Called by `auto.py`. |
| `moves.py` | 34 classic moves (breakout, freeze, phone_mockup ...). |
| `kinetic.py` | Word-by-word text style. For talking videos, or a script file. Separate from `auto.py`. |
| `matte.py`, `faces.py` | Person cut-out and face reading. |
| `plugins.py`, `learn.py` | Techniques learned from a reference with Gemini. Optional. |
| `check_edit.py` | Quality gate. |
| `fonts/` | Required. |

Also required in the same folder: `u2net_human_seg.onnx` (about 170 MB, from
https://github.com/danielgatis/rembg/releases/download/v0.0.0/u2net_human_seg.onnx) and `face_landmarker.task`
(the app has it at `backend/models/`).

Packages: `opencv-python numpy pillow onnxruntime mediapipe`, plus `sherpa-onnx` for `kinetic.py`. `ffmpeg` and
`ffprobe` on PATH. Use the backend's own Python environment.

## 2. Command contracts

```
python auto.py IN OUT [--title WORD] [--speech] [--plan-only]
python engine.py IN plan.json OUT
python kinetic.py IN OUT [--script lines.txt] [--brand NAME --tagline TEXT] [--accent "#FF9A00"]
```

- `auto.py` writes `OUT.plan.json` next to the output and keeps `edit_history.json` to vary later videos.
- `kinetic.py` without `--script` stops with an error when it hears under one word a second. Fall back to `auto.py`.
- Output length equals input length, except the `kinetic.py` end card (+2.6 s).
- CPU rendering is slow (minutes per clip). Use a timeout of at least 30 minutes and run one render at a time.

## 3. Wiring it into the app

Entry point: `_prepare_edited_assets()` in `backend/app/services/scheduler.py`. It builds an edit plan with
`generate_edit_plan()` and renders with `render_ai_effects()`.

Add two new `ig_edit_style` values, `smart_engine` and `kinetic_text`. Leave every existing style as it is.

For these two styles:
- skip `generate_edit_plan()` and the Gemini caption step (keep the default `edl`);
- set `edl["suppress_hook_banner"] = True`, so the app draws nothing over the engine's text;
- render with the helper below in place of `render_ai_effects()`. The code after it (file check, record,
  thumbnail, return values) stays.

Helper, in a new file `backend/app/services/edit_engine_runner.py`:

```python
import asyncio, subprocess, sys
from pathlib import Path

ENGINE = Path(__file__).parent / "edit_engine"
FLAGS = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if sys.platform == "win32" else {}
_one_at_a_time = asyncio.Lock()


def _run(script: str, *args: str) -> subprocess.CompletedProcess:
    python = sys.executable.replace("pythonw.exe", "python.exe")
    return subprocess.run([python, str(ENGINE / script), *args], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=1800, **FLAGS)


async def render_with_engine(src: str, out: str, style: str) -> None:
    src, out = str(Path(src).resolve()), str(Path(out).resolve())
    async with _one_at_a_time:
        if style == "kinetic_text":
            result = await asyncio.to_thread(_run, "kinetic.py", src, out)
            if result.returncode and "spoken words" in result.stderr:
                result = await asyncio.to_thread(_run, "auto.py", src, out)   # music only
        else:
            result = await asyncio.to_thread(_run, "auto.py", src, out)
    if result.returncode or not Path(out).is_file() or not Path(out).stat().st_size:
        raise RuntimeError("Edit engine failed: " + (result.stderr or result.stdout)[-800:])
```

Then find every place that lists or validates style names and add the two new ones:
`grep -rn "auto_director\|PREVIEW_STYLES\|ig_edit_style\|motionStyles" backend/app frontend/lib frontend/components`.
Preview and scheduled upload must both go through the same branch.

Known difference: the app's subscribe banner and mirror flip are drawn by `render_ai_effects`, so these two
styles do not have them. Tell the user; do not add them unasked.

## 4. Adding or changing a technique (only when asked)

One technique at a time, in `moves.py`:

1. Write `def name(f, mask, e, t, k)`. `f` is uint8 BGR, `mask` is HxWx1 float (1 = person) or None, `e` is the
   event (keep per-event state in `e["_..."]`), `t` is seconds in the video, `k` is a 0-1 ease in/out.
   Return uint8 of the same shape.
2. Add the name to `LOOKS`; to `NEEDS_MASK` if it reads the mask; to `TIME` if it changes which frame is shown.
3. In `auto.py` add: a score with a condition on what is in the picture, a limit of 1 in `limit`, its length in
   the `elif kind ...` chain, and, if it hides the face or reframes, its name in the camera-move exclusion list.
4. Run `python check_edit.py --moves CLIP` and look at the sheet.

Quality rules. Each one comes from a bug that really happened here:
- Text behind the person must stay readable. If the head covers much of it, move it in front, lower down.
- Never cover the face with text or graphics.
- Never copy words from a reference video into code. Text comes from speech, a script or a parameter.
- Anything attached to a face must follow it on every frame; shots change.
- Decide sides and positions once per event, or the graphic jumps from side to side.
- Sizes are relative to frame width and height, never fixed for one resolution.
- Pass plain `float` / `int` to Pillow and OpenCV, not numpy types.
- A learned technique must need 2.0 s or less, or `auto.py` can never pick it.
- Fewer, well-placed effects beat many. Do not raise the limits or force every move into every video.

## 5. Acceptance test (all of it)

```
cd backend/app/services/edit_engine
python check_edit.py --moves CLIP.mp4 --sheet moves.jpg
python auto.py CLIP.mp4 out.mp4
python check_edit.py CLIP.mp4 out.mp4 --sheet sheet.jpg
```

Then through the app: restart the backend (it runs without `--reload`), run a preview on a library clip with each
new style, and run `check_edit.py` on each result.

Test at least: a full-body walking clip, a close-up smiling clip, a talking clip, a music-only clip.

Open every contact sheet and answer yes or no:
1. Is the face clear in every tile?
2. Can every word be read?
3. Are cut-out edges clean, with no halo or missing hair?
4. Does each effect suit that moment?
5. Are there calm tiles between effects?

A "no" is a failure even when the script prints PASS. If you cannot view images, say so and ask the user to look.

## 6. Report back with

The files changed, the commands run with their real output, the contact sheets, render time per clip, and what
you did not test.

---

## Prompt to paste into your coding model

> Read `backend/app/services/edit_engine/INTEGRATION_GUIDE.md` fully. Then do only section 3 (wiring) followed by
> section 5 (acceptance test). Do not edit any file inside `edit_engine/`. Before writing code, list the app files
> you will change and why, and wait for my OK. When finished, report as section 6 says. If any step fails, show
> me the exact error; do not work around it by skipping the step.
