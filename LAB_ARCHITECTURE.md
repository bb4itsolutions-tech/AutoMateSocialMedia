# Lab Module Architecture (`AutoMateSocialMedia` / Insta2Tube)

This document explains how the **Lab** module looks, how it works internally, and how it connects to the rest of the application (**Library**, **Schedule / Auto-Pilot**, and **Dashboard**), so another model or engineer can understand the whole design without reading every source file.

---

## 1. High-Level Purpose
The **Lab** is the experimentation, learning, and quality-control hub for both channels:
1. **Scorecard & Experiments** — A/B test editing prompts/models, score renders with an automated judge + local CV metrics, compare runs side-by-side, and promote winning rules into production.
2. **YouTube & Drama Studio** — Prototype Telugu/Hindi/English 2D narrated Shorts and multi-scene cartoon dramas (`edge-tts`, Whisper chapter sync, procedural BGM, Gemini scripts) and queue them directly to YouTube.
3. **Instagram References** — Paste any Instagram Reel URL (or upload a reference clip), extract its **editing grammar** (timing, camera motion curves, wipe masks, framing, tempo — never the source video/audio), preview it against a library clip, and feed active profiles into **Auto Director**.

---

## 2. How It Looks (UI Layout)
Route: **`/lab`** (`frontend/app/lab/page.tsx`) — dark slate glassmorphism workspace with three tabs (supports `/lab?tab=instagram` deep-linking):

| Tab | Component | What the User Sees & Does |
| :--- | :--- | :--- |
| **1. Scorecard & experiments** (default) | `frontend/components/lab-evaluator.tsx` | Select sample videos, run baseline vs. candidate experiments, view per-metric scores (sharpness, pacing, audio sync, hook clarity), rate renders, compare two runs side-by-side, and **Promote** or **Rollback** rules. |
| **2. YouTube & drama** | `frontend/components/ai-lab-studio.tsx` | Generate scripts from a topic or YouTube URL, preview/pick `edge-tts` voices, synthesize mood BGM (`bgm_synth.py`), render narrated 2D Shorts or Drama episodes, and queue them straight to YouTube. |
| **3. Instagram references** | `frontend/components/instagram-lab.tsx` | Paste an IG Reel URL or upload a clip → **Learn** its motion/cut/wipe profile → toggle `active` on/off → click **Compare** against any Library video to preview `reference_montage` vs. original. |

Supporting shared UI files:
- `frontend/lib/api.ts` — typed API wrappers & `motionStyles` registry.
- `frontend/components/workspace.tsx` & `workspace-overview.tsx` — shared live status/queue context & channel capability overview.
- `frontend/components/director-art.tsx` — visual style/recipe cards.

---

## 3. How It Connects in the App

```text
  [Frontend /lab]
     ├── Tab 1: LabEvaluator ──► /api/lab/eval/*       ──► evaluator/{runner,judge,metrics}.py
     ├── Tab 2: AiLabStudio  ──► /api/lab/youtube/*    ──► lab_studio.py + narrator.py + bgm_synth.py
     └── Tab 3: InstagramLab ──► /api/reference-lab/*  ──► ig_techniques/reference_lab.py + learned_motion.py
                                                                   │
                                                                   ▼ (saves active JSON profiles)
                                                        data/ig_references/*.json
                                                                   │
                                                                   ▼ (read automatically when ig_edit_style = "auto_director")
  [Library Preview & Schedule Auto-Pilot]
     scheduler.py (_prepare_edited_assets)
        └── ai_director.py (generate_edit_plan)
               ├── auto_director.py + creative_director.py ──► scores built-in styles + matching active ig_references
               └── motion_design.py + runway.py            ──► renders Lookbook / Orbit 3D / Music Video / Reference Montage
```

### Key Integration Points
- **Lab → Scheduler / Library (Instagram):**
  - Active profiles saved in `backend/data/ig_references/<id>.json` are automatically scanned by `matching_references()` in `reference_lab.py` whenever **Auto Director** runs.
  - A learned reference only applies if the target video isn't `clean_cinematic`/`dance`/`sit_or_stand`, scores `>= 0.80` (`MATCH_THRESHOLD`), and its events snap cleanly to the target clip's own beats & poses (`adapted_plan()`).
  - `edit_history.py` + `creative_director.py` (`_rotation()`) penalize recently used `reference_id`s over the last 12 uploads (`data/ig_director_history.json`) so the same reference never repeats on every video.
- **Lab → Production Rules (YouTube 2D & Scorecard):**
  - `lab.py` (`/sync-daily`, `/rules`, `/eval/promote`, `/eval/rollback`) updates learned rules/playbooks (`learned_playbook.json`, `niche_playbook.json`) that feed `narrator.py` and `lab_studio.py`.

---

## 4. Backend Architecture & File Map

### API Routers (`backend/app/routers/`)
- **`lab.py`** (`/api/lab/*`):
  - State & rules: `GET /state`, `POST /sync-daily`, `POST /rules`, `POST /analyze-url`, `POST /test-render`
  - Drama & YouTube Studio: `POST /drama/{script,render,queue-yt}`, `GET /voices`, `POST /voice/generate`, `POST /youtube/{script,upload-video,download-video,script-from-video,package,render}`, `GET /media/{kind}/{filename}`
  - Evaluator: `GET /eval/videos`, `POST /eval/run`, `GET /eval/runs`, `GET /eval/compare`, `POST /eval/rate`, `POST /eval/promote`, `POST /eval/rollback`, `GET /eval/video/{run_id}/{filename}`
- **`reference_lab.py`** (`/api/reference-lab/*`):
  - `GET ""` (list saved profiles), `POST /link` (download & learn IG Reel URL), `POST ""` (learn uploaded file), `PUT /{key}` (toggle active/rename/delete), `POST /{key}/compare/{item_id}` (side-by-side preview on a library clip), `GET /media/{filename}`.

### Core Services (`backend/app/services/`)
- **Instagram Analysis & Auto Director (`ig_techniques/`):**
  - `motion_plan.py` (`_inspect`, `design_plan`) — 8 fps scan, cut detection, NudeNet face tracking, portrait frame selection, and rhythm/beat grid fitting.
  - `performance_scan.py` (`Tracker`, `activity`, `song_character`) — MediaPipe pose/face activity (`walk`, `turn`, `dance`, `smile`, `seated`, `exercise`), movement peaks, and spectral song mood (`energetic`, `dramatic`, `playful`, `emotional`, `romantic`).
  - `auto_director.py` & `creative_director.py` — chooses base style (`luxury_fashion`, `portrait_film`, `music_video`, `orbit_3d`, `clean_cinematic`), builds beat-locked shot boundaries (`_boundaries`), mixes shot effects (`_mix`), avoids repeats (`_rotation`), and blends active Reference Lab profiles.
  - `motion_design.py`, `motion_canvas.py`, `runway.py`, `creative_cuts.py`, `scene_review.py` — renders perspective cards, cutouts, wipe transitions, and pre-render scene safety checks.
  - `reference_lab.py` & `learned_motion.py` — extracts motion curves & wipe masks (`MotionLearner`) from reference Reels and adapts them to new clips (`adapted_plan`).
  - `edit_history.py` — persists `ig_director_history.json` and computes YouTube Analytics retention bias.
- **Evaluator (`evaluator/`):**
  - `runner.py`, `judge.py`, `metrics.py` — runs batch render comparisons, computes objective video/audio metrics, and runs LLM/rubric scoring.
- **YouTube 2D & Audio (`services/`):**
  - `lab_studio.py`, `narrator.py`, `bgm_synth.py`, `beat_sync.py`, `creative_previews.py`, `hook_formulas.py`, `gemini_pool.py`.

---

## 5. Tests (`backend/tests/`)
- `test_reference_lab.py`, `test_reel_learning.py`, `test_auto_director.py`, `test_creative_director.py`, `test_creative_previews.py`, `test_motion_design.py`, `test_scene_review.py`, `test_evaluator_metrics.py`, `test_lab_sync.py`.
