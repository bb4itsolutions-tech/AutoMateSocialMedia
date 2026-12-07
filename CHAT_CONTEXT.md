# Insta2Tube — Chat Context & Implementation Summary

> **Date:** 2026-12-07  
> **Project root:** `C:\Users\pjamp\.gemini\antigravity\scratch\insta2tube`  
> **Related architecture doc:** `CONTEXT.md`

---

## 1. Channel Performance Review & Goals Discussed
Based on YouTube Studio analytics for the Telugu 2D/Ghibli Shorts channel (`youtube_2d`):
1. **Title & Description Language Mismatch:**
   - Videos narrated in Telugu previously received English titles/descriptions or generic Telugu clichés (e.g. *"పెళ్ళి సందడి మొదలైంది"* instead of *"స్నేహితుడి పెళ్లికి వెళ్లా"*), plus numbering prefixes (`1.`, `2.`) and repetitive `❤️` emojis.
   - **Decision:** Titles and descriptions for Telugu-narrated Shorts must be **100% in Telugu script** (no numbering, grounded in the actual video + full narration, and using varied scene-matched emojis). SEO `ai_tags` remain a mix of English, Tenglish, and Telugu search keywords.
2. **Script, Cultural Localization & Opening Hook (0–3s):**
   - Slow morning/alarm/window openings hurt early retention ("stayed to watch" rate).
   - Literal Hindi-to-Telugu food transliterations (e.g. *Kadhi* → `"కడి"`) and non-Telugu city references (e.g. Mumbai/Delhi) felt unnatural to Telugu viewers.
   - **Decision:** Keep full video duration (no auto-trimming, since post-render speed control handles pacing), keep the existing voice (`Leda` / `Aoede` / `Puck` + `te-IN-ShrutiNeural` fallback), ban slow routine openers, localize cities/destinations to **Hyderabad (హైదరాబాద్)** or **Vizag (వైజాగ్)**, and adapt North Indian dishes to natural Telugu comfort foods (*అన్నం, పప్పు, రసం, బజ్జీలు, పకోడీ, బిర్యానీ, కాఫీ/టీ*).
3. **Burned-In Video Banner & Caption Cleanliness:**
   - `libass` with `Nirmala UI` rendered emojis inside `hook_headline` / captions as monochrome yellow/black silhouettes.
   - **Decision:** Strip all emojis from burned-in video banners and captions while keeping color emojis in YouTube titles and descriptions.
4. **Voice Preservation & Post-Render Speed Control:**
   - Tightened internal render `tempo` in `narrator.py` so `Leda`'s cute voice is not over-stretched during render.
   - Added a **pre/post-render playback speed control** (`1.0x Original Voice`, `1.1x`, `1.2x`) that speeds up video, voiceover, and burned-in captions in sync without altering the render pipeline.
5. **Upload Spacing:**
   - Left `yt_per_day` in `scheduler.py` configurable as-is (user manages daily limit directly in settings).

---

## 2. Changes Implemented

### A. `backend/app/services/narrator.py`
- **`LANGUAGE_PROMPTS["telugu"]`:** Added strict cultural localization rules:
  - Always localize cities/destinations/commutes to **Hyderabad (హైదరాబాద్)** or **Vizag (వైజాగ్)** (never Mumbai/Delhi).
  - Never transliterate Hindi dishes like *Kadhi* (`"కడి"`); adapt to natural Telugu comfort food.
- **`generate_narrator_script()`:**
  - Strengthened Chapter 1 (0–3s) hook rules: banned slow routine openers (*"అలారం మోగింది"*, *"ఉదయాన్నే లేచా"*, *"Good morning"*) and required a punchy, under-8-word Telugu curiosity hook on the main event.
  - Replaced Hindi-in-Telugu-script curiosity loop examples with pure natural Telugu examples.
- **Emoji Stripping for `libass`:**
  - Added `_EMOJI_RE` and `_strip_emojis()` and applied them to `hook_headline`, `narration`, `caption_text`, and `_build_ass_subtitles()` so burned-in banners/captions render crisp text without ugly monochrome emoji outlines.
  - Updated the `Subscribe` ASS style in `_build_ass_subtitles()` to use `font_name` (`Nirmala UI` for Telugu/Hindi native script) instead of hardcoded `Arial`.
- **Voice Preservation (`render_narrated_video()`):**
  - Changed audio tempo adjustment from `max(0.90, min(1.22, voice_dur / target_dur))` to `tempo = 1.0` (only nudging up to `min(1.08, voice_dur / target_dur)` if `voice_dur > target_dur`) to preserve the cute `Leda` voice.

### B. `backend/app/services/ai_metadata.py`
- **Narration Language Detection & Provider Priority:**
  - Added `_NARRATION_LANG_RE`, `_TELUGU_CHAR_RE`, `_DEVANAGARI_CHAR_RE`, `_NUMBERED_TITLE_RE`, and `_detect_narration_language()`.
  - Added `narration_language: Optional[str] = None` parameter to `generate_metadata()`.
  - When `narration_language` is `"telugu"` or `"hindi"` and Gemini keys are available (with `METADATA_AI_PROVIDER=auto`), Gemini is prioritized first.
- **Telugu Title & Description Enforcement:**
  - Updated `_build_metadata_prompt()` with mandatory Telugu rules when `narration_language == "telugu"`:
    - `ai_title` in natural spoken Telugu script, strictly no numbers/part prefixes, grounded in the exact video + full narration.
    - `ai_description` 100% in Telugu script (story teaser, comment question, Subscribe CTA, plus `#Shorts #TeluguShorts #TeluguVlog`).
    - `ai_hook_text` in Telugu script with zero emojis.
  - Updated `_reject_reason()` to reject and retry titles with numbering (`1.`, `2.`, `Part 1`, `#2`) or titles/descriptions missing Telugu/Devanagari script when required.
- **Learned Channel Style Examples & Emoji Rules:**
  - Synced 50 videos from `youtube_2d` (`backend/data/yt_performance.json`) and fetched the user's manually updated Telugu titles from YouTube.
  - Embedded real channel Telugu title examples into `_build_metadata_prompt()` (e.g., `అమ్మ ఫోన్ కాల్.. మనసు నిండా జ్ఞాపకాలు 🌸`, `అమ్మ కోసం ఆ పట్టు చీర సెలెక్ట్ చేశా 🌸`, `అనుకోకుండా నాన్న ఇచ్చిన సర్ప్రైజ్ 🚗✨`, `వానలో కాఫీ తాగితే ఆ కిక్కే వేరబ్బా! 🥰`, `స్నేహితుడి పెళ్లికి వెళ్లా 🎊`).
  - Expanded `_SCENE_EMOJI_RULES` and `_CUTE_FALLBACK_EMOJIS` with Telugu/scene keywords (wedding, scooter, food, rain, saree, office, twist).

### C. `backend/app/services/scheduler.py`
- Updated `youtube_2d` metadata call in the scheduler loop to pass the full `Story Voiceover` (up to 1,200 chars), `Story Theme`, and `narration_language=cfg.get("yt_language", "telugu")` to `generate_metadata()`.

### D. `backend/app/routers/jobs.py`
- Added `SpeedAdjustRequest` and `POST /api/jobs/{job_id}/speed` (`adjust_job_video_speed()`):
  - Supports `1.0` (restore `speed_base` original voice/video), `1.1`, and `1.2` (clamped `0.5–2.0`).
  - Snapshots `speed_base` before the first speed change so switching `1.1x` ↔ `1.2x` ↔ `1.0x` never compounds speed or degrades quality.
  - Runs FFmpeg `setpts=PTS/{speed}` + `atempo={speed}` so video, voiceover, and burned-in captions stay synced.
- Updated `narrate_job_video()` and `overlay` reset to clear stale `speed_base*` files, and updated `narrate_job_video()` to store `[Narration Language: ...]` + `Story Voiceover` in `job.job_metadata.ig_caption` so `regenerate-metadata` respects the narration language.

### E. `frontend/lib/api.ts` & `frontend/components/metadata-review.tsx`
- Added `adjustJobSpeed(jobId, speed)` in `frontend/lib/api.ts`.
- Added **`Video + Voice Speed`** controls (**`1.0x Original Voice`**, **`1.1x`**, **`1.2x`**) in `frontend/components/metadata-review.tsx`.

---

## 3. Post-Verification Fix (2026-12-07 — Cute `Leda` Voice & Scene Sync Restored)
- **Root Causes Found:**
  1. `narrator.py` had been calling `gemini-2.5-flash-preview-tts` once *per beat* (15–20 calls per video), immediately exhausting the Free Tier 10 requests/day limit on `gemini-2.5-flash-preview-tts` and falling back to Microsoft `edge-tts` (`te-IN-ShrutiNeural` robotic voice) while compressing beats up to `1.38x`.
  2. Telugu word budget (`1.65 words/sec`) plus long poetic compound sentences generated ~45% more Telugu syllables than `Leda`'s cute unhurried pace could fit per scene, pushing voice and captions behind the video scenes.
- **Fixes Applied in `backend/app/services/narrator.py`:**
  1. **Restored Single-Pass Continuous Cute `Leda` TTS + Multi-Model Rotation:** Generates the entire story in **1 continuous pass** (`a very cute, gentle, warm, unhurried, smiling young female storyteller voice`) and automatically rotates across `_GEMINI_TTS_MODELS = ("gemini-2.5-flash-preview-tts", "gemini-3.1-flash-tts-preview", "gemini-3.8-flash-tts", "gemini-3.8-flash-lite-tts")` across active keys before ever touching `edge-tts`.
  2. **Calibrated Telugu Word Budget & Sentence Trim Guard:** Lowered `WORDS_PER_SEC_BY_LANG["telugu"]` to `1.10` (with short, simple everyday spoken Telugu sentences and `_trim_beat_to_word_budget()` safety cap) and `min_scene_sec = 4.5`.
  3. **Scene-Locked Pause Slicing & Caption Sync (`_align_voice_and_captions_to_beats()`):** Slices the single-pass `Leda` audio at natural paragraph breath pauses using character-length weights + silence-valley detection, locks each beat to its scene `[start_sec, end_sec]` (gentle max speedup capped at `1.15x`), and locks captions strictly to each beat's actual spoken waveform timestamps.
  4. **Restarted Silent Background Server (`background_launcher.py`):** Restarted `pythonw.exe` on port `8000` so the updated `narrator.py` is active immediately.

---

## 4. Verification Performed
- **YouTube Sync:** `sync_youtube_performance` synced 50 videos to `backend/data/yt_performance.json`.
- **Backend Syntax:** `python -m py_compile` passed (`exit code 0`) on `narrator.py`, `ai_metadata.py`, `scheduler.py`, and `jobs.py`.
- **Live 2-Scene Telugu `Leda` Render Test:** Verified `render_narrated_video()` automatically rotated past exhausted `gemini-2.5-flash-preview-tts` to `Leda (Gemini Cute Expressive · gemini-3.1-flash-tts-preview)` (`tts_engine: gemini_tts`) and locked both Telugu beats + captions cleanly inside a 14.0s test video (`voice_duration_sec: 11.1`).
- **Frontend Build:** `npm.cmd run build` (`next build`) compiled, type-checked, and generated all 9 routes (`exit code 0`).
