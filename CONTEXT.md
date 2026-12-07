# Insta2Tube — Full Project Context & Conversation Memory

> **Last updated:** 2026-12-07  
> **Project root:** `C:\Users\pjamp\.gemini\antigravity\scratch\insta2tube`  
> **Purpose:** Automated pipeline to scrape/download Instagram Reels & videos, enhance them with AI-directed cinematic effects, editorial dual-font hooks, multi-language kinetic captions, and notification-style Subscribe CTAs, and upload or daily-schedule them to YouTube Shorts.

---

## 1. Tech Stack & Environment

| Layer | Stack | Location |
|---|---|---|
| **Frontend** | Next.js 14 (React 18, TypeScript, Tailwind CSS, Radix UI) | `frontend/` (`http://localhost:3000`) |
| **Backend** | FastAPI, SQLModel (SQLite), WebSockets, `asyncio` | `backend/` (`http://localhost:8000`) |
| **Video / AI** | `yt-dlp`, `playwright` (Chromium), `google-genai`, `opencv-python-headless`, `mediapipe` (`tasks` API), `pillow`, `ffmpeg` | `backend/app/services/` |
| **Startup** | `start-app.bat`, `start-backend.bat`, `start-frontend.bat` | Project root |

### Key Environment Details
- **Python:** `backend\.venv\Scripts\python.exe` (Python 3.10.4).
- **Node.js:** `C:\Program Files\nodejs` (`npm.cmd` / `tsc.cmd` in PowerShell).
- **Git:** Installed via `Git.MinGit`. Local repo initialized on branch `main` (`.gitignore` excludes `.venv/`, `node_modules/`, `.next/`, `.env`, `tokens/`, `data/`, `*.db`).
- **FFmpeg:** `C:\ProgramData\chocolatey\bin\ffmpeg.exe`. All `subprocess.run` FFmpeg calls use `stdin=subprocess.DEVNULL` to prevent hanging.
- **Offline Frontend Build:** Removed `next/font/google` from `frontend/app/layout.tsx` so production builds succeed without network access.
- **Active Gemini Models:** Legacy `gemini-2.5-flash` / `2.0-flash` / `1.5-flash` return `404 NOT_FOUND` on new API keys. Active `_GEMINI_MODELS` in `ai_metadata.py`, `ai_director.py`, and `caption_gen.py`:
  `("gemini-3-flash-preview", "gemini-flash-latest", "gemini-3.1-flash-lite", "gemini-2.5-flash-lite")`
- **Secrets (`backend/.env`):** `GEMINI_API_KEY`, `YOUTUBE_CLIENT_ID`, `YOUTUBE_CLIENT_SECRET`, `INSTAGRAM_SESSION_ID`, `YOUTUBE_REDIRECT_URI=http://localhost:8000/api/youtube/callback`.
- **YouTube OAuth:** Tokens saved to `backend/tokens/youtube_credentials.json` (`youtube.upload` + `youtube.readonly` scopes). Custom thumbnails (`youtube.thumbnails().set`) require YouTube Studio **Intermediate Features** (phone verification); `youtube_upload.py` logs a warning on `403` and still completes the upload.

---

## 2. Architecture & Implemented Features

### A. Instagram Downloaders & Account Scraper
- **Single-URL Download Fallback Chain (`backend/app/services/download/manager.py`):**
  1. `brightdata`, `fastdl`, `apify` (Phase 2 stubs raising `NotImplementedError`)
  2. `ytdlp` (`ytdlp.py`) — automatically passes `settings.INSTAGRAM_SESSION_ID` as a temporary Netscape cookiefile (and retries without cookies if needed). Fixed `empty media response` on Reels like `DfTWw5Py4rk`.
  3. `playwright` (`playwright_ig.py`) — headless Chromium fallback with `sessionid` cookie that intercepts the `.mp4` stream if `yt-dlp` fails.
- **IG Downloader Tab (`frontend/app/library/page.tsx`, `backend/app/services/ig_account.py`, `backend/app/routers/library.py`):**
  - Located right below Dashboard in `sidebar-nav.tsx` (`IG Downloader` → `/library`).
  - **Scrape Instagram Account:** Uses Playwright + Chromium (`_scrape_with_playwright_sync` in `ig_account.py`) with `sessionid` cookie (because `yt-dlp` profile scraping is broken upstream and unauthenticated `web_profile_info` returns 404). Handles URLs with/without `https://`, query params, and `nstagram.com/` typos.
    - **12-Video Cap & Expired Session Fix:** Without a valid session, Instagram loads 12 Reels then opens a login modal (`div[role="dialog"]`) that locks scrolling; `_dismiss_dialogs()` closes the modal (Close button / `Escape`), scrolling uses `scrollIntoView` on the last Reel link + `window.scrollBy(0, 2000)` with scaled scroll attempts (`max(35, min(80, max_items))`), and `_scrape_with_playwright_sync` automatically falls back to an unauthenticated context if a saved `INSTAGRAM_SESSION_ID` is expired (redirecting to `/` or `/accounts/login/`). Verified on `@theeverydaysara` (`limit=50` → `50` videos). UI (`account-browser.tsx`) defaults to `24` with options for `50`, `100`, or `All (up to 200)`.
  - **Paste URLs:** Batch paste multiple Reel URLs (one per line) to download into `backend/data/library/`.
  - **Deduplication:** Tracks `shortcode` & `instagram_url`. Already-downloaded videos are marked **`Downloaded`** / **`Uploaded`**, unchecked by default, and skipped on `POST /api/library/download`.
  - **Account Filter:** Filter stored videos by account (`All Accounts`, `@username`, `Local PC Files`) and see **`Uploaded`** vs **`Not Uploaded`** status. Uploading is strictly on Dashboard.

### B. Dashboard, Local Uploads & Daily Quota-Safe Scheduler
- **Dashboard (`frontend/app/page.tsx`, `frontend/components/local-upload-scheduler.tsx`):**
  - Switch between **Paste Instagram URL** (`UploadForm`) and **Upload from Local & Schedule** (`LocalUploadScheduler`).
  - **Upload from Local:** Upload `.mp4/.mov/.webm/.mkv` files from PC (`POST /api/library/upload-file`) or select unuploaded videos from `data/library/` (filtered by account; `only_unuploaded=true`).
  - **Edit Now:** Sends a library video to Dashboard Review (`POST /api/library/{id}/to-job`) with AI metadata pre-generated.
  - **Daily Auto-Scheduler (`backend/app/services/scheduler.py`):**
    - Schedule up to 100+ videos at once (`1–6/day`, default `5/day`) across custom daily time slots (default `09:00, 12:30, 16:00, 19:00, 21:30`).
    - Saves queue to `data/schedule_queue.json`. `scheduler_background_loop()` in `main.py` checks every 60s and uploads due items (`upload_after_utc = publish_time - 12h`) as `private` + `publishAt` so you don't exceed YouTube API's 10,000 units/day (~6 uploads/day) quota.
    - Marks uploaded library items `uploaded_to_youtube: true` so they disappear from the Dashboard's unuploaded list and cannot be uploaded twice.
- **YouTube Channel Upload Limit Note:** `HttpError 400 uploadLimitExceeded` is YouTube's **channel-level 24h rolling cap** (lower on unverified/new channels; raised by enabling Intermediate & Advanced features in YouTube Studio), separate from the 10,000/day API `quotaExceeded` limit.

### C. AI Metadata, 26 Hook Formulas & YouTube Shorts Growth Rules
- **Data files:** `backend/app/data/hooks.json` (26 scored hook formulas) and `backend/app/data/slop.json` (AI buzzword replacements), adapted from `Jakeschincariol/instagram-agent-skill` (MIT).
- **`hook_formulas.py` & `ai_metadata.py`:**
  - Gemini watches the actual `.mp4` (`<= 20 MB`), applies the 26 hook formulas + `format_youtube_growth_rules()` (`<52 char` mobile-safe titles, front-loaded keywords, Value-Exchange Subscribe CTA, `#Shorts`), and runs `humanize_text()`.
  - Enforces **first-person creator voice** (`I`/`my`/`you`), forbids third-person narrator summaries (`"In this video, she shares..."`), and strips numeric IG user IDs (`@13494986156`).

### D. AI Cinematic Studio, Editorial Dual-Font Captions & Subscribe Card
- **Separate Review Buttons (`frontend/components/metadata-review.tsx`):**
  1. **`1. Render AI Effects`** (`POST /api/jobs/{id}/ai-edit`) — `ai_director.py` + `fx_renderer.py` + `thumbnail_gen.py`.
  2. **`2. Add Pro Captions`** (`POST /api/jobs/{id}/captions`) — `caption_gen.py` + `fx_renderer.py`.
  3. **`3. Add Subscribe`** (`POST /api/jobs/{id}/subscribe-cta`) — `fx_renderer.py`.
  4. **`Video Text Banner`** (`POST /api/jobs/{id}/overlay` + `Reset` to `original.mp4`).
- **Studio Fonts (`backend/app/fonts/`):** `Montserrat-ExtraBold.ttf`, `Montserrat-Medium.ttf`, `PlayfairDisplay-Italic.ttf`, `DancingScript-Bold.ttf`, plus `C:\Windows\Fonts\Nirmala.ttc` for Hindi Devanagari & Telugu.
- **Visual FX (`fx_renderer.py`):**
  - Subject segmentation via `mediapipe` Tasks API (`backend/models/selfie_segmenter.tflite`): `scribble_outline`, `clone_echo`.
  - Camera & stylize (incorporating `vargHQ/skills` FFmpeg/effect recipes): `zoom_in`, `zoom_out`, `punch_in`, `shake`, `teal_orange`, `moody_film`, `vibrant_pop`, `warm_golden`, `vignette`, `bloom` (film halation), `crt` (scanlines), `rgb_split`, `dither`, neon `doodle`s (`heart`, `sparkles`, `arrow`, `crown`, `lightning`, `circle`).
  - Audio normalized to `-14 LUFS` (`loudnorm=I=-14:TP=-1:LRA=11`).
  - 9:16 YouTube Shorts safe-zone positioning (`y = 70–76%`).
- **Pro Kinetic Captions (`caption_gen.py`, `fx_renderer.py`):**
  - **Spoken-voice-only:** Transcribes Hindi, Telugu, and English speech and **ignores background music/singing**.
  - **3 script modes:** `romanized` (Hinglish/Tenglish), `english` (translation), `native` (Devanagari/Telugu).
  - **5 visual styles:** `editorial` (Dual-Font Pairing: `Montserrat-ExtraBold` + `PlayfairDisplay-Italic` learned from user's reference Reels via FFmpeg contact sheets), `hormozi` (zero-shift locked bbox, yellow active word), `iman`, `ali`, `neon_pop`, plus `auto`.
- **Subscribe Card (`_draw_subscribe_cta`):** 2× supersampled frosted white notification-style card with red `Subscribe` button inside (last 2.5s of video).
- **Preview Framing (`video-preview.tsx`):** `aspect-[9/16]` with `object-contain bg-black` + `key={resolvedVideo}` so edited videos reload immediately without cropping edges.

### E. Self-Learning Agent Memory (`learning_memory.py`)
- Tracks user edits (`final_title` vs `ai_title`), editing vibes, effects, caption styles (`data/edit_preferences.json`), synced YouTube stats & comments (`POST /api/learning/sync` → `data/yt_performance.json`), and external viral Shorts (`POST /api/learning/niche` → `data/niche_playbook.json`).
- **Session Findings (2026-12-01):** Inspected `17` synced uploads (`50,936` total views, top outlier `4l0cDQWvgnI` with `32,005` views / `613` likes). Fixed `build_learning_context()` to scan `100` jobs instead of `12` and filter out old `"Follow for more"` filler titles.
- **Growth Note:** Views are coming in, but mixing unrelated niches (lip-sync/lifestyle vs. font-editing Reels) and passive hooks limits subscriber conversion. Focusing each channel on 1 consistent niche + series hooks + **Learn Viral Shorts** benchmarking is recommended.

---

## 3. Key API Endpoints

- `GET /health`
- `POST /api/jobs`, `GET /api/jobs`, `GET /api/jobs/{id}`, `DELETE /api/jobs/{id}`, `POST /api/jobs/batch`, `PUT /api/jobs/{id}/confirm`
- `POST /api/jobs/{id}/overlay`, `POST /api/jobs/{id}/suggest-hook`, `POST /api/jobs/{id}/ai-edit`, `POST /api/jobs/{id}/captions`, `POST /api/jobs/{id}/subscribe-cta`
- `POST /api/accounts/videos`, `GET /api/accounts/proxy-thumb`
- `GET /api/library`, `GET /api/library/accounts`, `POST /api/library/download`, `POST /api/library/upload-file`, `POST /api/library/{id}/to-job`, `DELETE /api/library/{id}`
- `GET /api/library/schedule`, `POST /api/library/schedule`, `DELETE /api/library/schedule/{id}`
- `GET /api/learning/summary`, `POST /api/learning/sync`, `POST /api/learning/niche`
- `GET /api/providers`, `GET /api/settings`, `PUT /api/settings`
- `GET /api/youtube/auth`, `GET /api/youtube/callback`, `GET /api/youtube/status`
- `WS /ws/jobs/{id}`

---

## 4. Parked / Future Roadmap
- **Cloud Hosting (Parked):** Options evaluated: Cloudflare Tunnel (free, residential IP), Oracle Cloud Always Free VPS, or Vercel + Hugging Face Spaces.
- **Future Enhancements:**
  - `edge-tts` AI voiceover hook/commentary mixing
  - Auto-bump missed `publishAt` timestamps (`now + 15m`) in `scheduler.py` if PC was off past a scheduled slot
  - Push local Git `main` branch to GitHub remote
