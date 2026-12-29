# Video-driven editor (no Gemini)

Setup
1. `pip install opencv-python pillow numpy onnxruntime mediapipe` and have `ffmpeg` on PATH.
2. Download https://github.com/danielgatis/rembg/releases/download/v0.0.0/u2net_human_seg.onnx into this folder (about 170 MB).
3. Copy your app's `backend/models/face_landmarker.task` into this folder.

Use

    python auto.py input.mp4 edited.mp4                 # analyse, plan, render
    python auto.py input.mp4 edited.mp4 --title SUNSET  # choose the first title yourself
    python auto.py input.mp4 edited.mp4 --speech        # caption spoken/sung words (pip install faster-whisper)
    python auto.py input.mp4 edited.mp4 --plan-only     # write the plan, edit it, then run engine.py

Hook into the app: in `_prepare_edited_assets`, replace the `generate_edit_plan` + `render_ai_effects`
calls with a subprocess call to auto.py.

How it decides
1. Reads face position, smile, eyes, head turn and mouth movement about 4 times a second.
2. Reads cuts, motion, sound hits, body cutout, brightness and outfit colour.
3. Splits the clip into short windows and scores every technique for each one.
4. Keeps the best, limits repeats, leaves some windows clean and keeps titles off the face.
5. `edit_history.json` lowers the score of looks used on recent videos.

Techniques: title behind her, colour wipe, freeze-frame card, colour pop, background blur, sticker outline,
motion echo, stacked split screen, sparkles, light leak, letterbox, push/pull camera, punch-in, transitions, captions.

To tune: edit the scores and `limit` table in `direct()` in auto.py.

Limits
- Runs on CPU. The sample 20 s clip took about 5 minutes on 2 cores.
- It cannot recognise places or activities (beach, gym). Titles come from the word list in auto.py.
- Speech captions (needs faster-whisper) have not been run. They switch on when talking is detected.
- Tested on one 1080x1920 beach clip and two short pieces of it.

## Learning from reference Reels (new)

Install into your app
1. Put `edit_engine/` in `backend/` and `technique_lab.py` in `backend/app/routers/`.
2. `pip install google-genai opencv-python pillow numpy onnxruntime mediapipe`
3. In `backend/app/routers/reference_lab.py`, below `router = APIRouter(...)`, add:

       from app.routers.technique_lab import router as technique_router
       router.include_router(technique_router)

Command line (set GEMINI_API_KEY first), run inside edit_engine

    python learn.py reference.mp4            # Gemini lists techniques and writes code for each
    python learn.py --preview ID clip.mp4    # try one on your clip
    python learn.py --approve ID             # auto.py may now use it
    python learn.py --list

API: GET and POST /api/lab/instagram/techniques, GET .../{id}/code, POST .../{id}/approve, DELETE .../{id}

Status
- Tested with hand-written code standing in for Gemini. No real Gemini call or real reference has been run.
- The code check is a filter, not a secure sandbox. Read each file before approving it.
- At most two learned looks are used per video. A learned look fills one window; it does not stack with another.
- The Lab web page has no buttons for this yet.
- Pick another model with the GEMINI_MODEL environment variable.

## Classic moves (moves.py)
breakout, freeze, speed_ramp, rewind, clone, spotlight, magnify, grid, shake, rgb_glitch, plus a "spin" transition.
auto.py picks them from what it measures in the video (full body, smile, movement, mood). Not every video gets every move.
freeze, speed_ramp and rewind change which frame is shown; the length and the audio stay the same.
In a plan file: {"type": "freeze", "start": 3.2, "end": 4.4, "label": "YOUR TEXT"}

More moves: bg_swap (add "image": "file.jpg" in a plan for your own backdrop), parallax, face_tag (needs a label; auto.py adds it when you pass --title),
neon, double_exposure, comic, duotone, vhs, old_film, particles ("kind": petals, snow or bokeh), mirror, tilt_shift, iris, tile_flip,
before_after, boomerang, stutter.
Added from the "17 effects" list: phone_mockup, headline_wall, cover_story (cover lines: "lines": [...] in a plan), glass_type,
doodle_boil, paper_cut, pull_back, and the "through" transition. headline_wall, cover_story and glass_type show words,
so auto.py uses them only with --title.
