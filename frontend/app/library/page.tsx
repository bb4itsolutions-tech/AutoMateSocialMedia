"use client";

import * as React from "react";
import {
  Play,
  Square,
  RefreshCw,
  ArrowUp,
  ArrowDown,
  CheckCircle2,
  XCircle,
  AlertTriangle,
  Upload,
  FolderDown,
  Trash2,
  CalendarClock,
  ArrowUpDown,
  SlidersHorizontal,
  Sparkles,
  Eye,
  Archive,
  RotateCcw,
  Search,
  Send,
  ShieldAlert,
  Wrench,
} from "lucide-react";
import {
  API_BASE,
  activateLibraryItem,
  archiveLibraryItem,
  browseYouTubeVideos,
  cancelScheduledItem,
  deleteLibraryItem,
  downloadBatchToLibrary,
  getLibrary,
  getLibraryAccounts,
  getScheduleQueue,
  getSchedulerStatus,
  moveScheduledItem,
  previewEditLibraryItem,
  rescheduleItem,
  retryScheduledItem,
  runScheduledItemNow,
  runSchedulerNow,
  safetyCheckLibraryItem,
  safetyDecision,
  scrapeAccountVideos,
  sendLibraryToJob,
  sortWaitingParts,
  stopScheduler,
  updateSchedulerConfig,
  uploadLibraryNow,
  uploadLocalToLibrary,
  type LibraryItem,
  type ScheduleItem,
  type SchedulerStatus,
} from "@/lib/api";
import { useToast } from "@/hooks/use-toast";

export default function LibraryAndAutoPilotPage() {
  const { toast } = useToast();
  const [platform, setPlatform] = React.useState<"instagram" | "youtube">("instagram");
  const [status, setStatus] = React.useState<SchedulerStatus | null>(null);
  const [queue, setQueue] = React.useState<ScheduleItem[]>([]);
  const [library, setLibrary] = React.useState<LibraryItem[]>([]);
  const [accounts, setAccounts] = React.useState<string[]>([]);
  const [accountFilter, setAccountFilter] = React.useState<string>("all");
  const [dlUrls, setDlUrls] = React.useState("");
  const [dlBusy, setDlBusy] = React.useState(false);
  const [showSettings, setShowSettings] = React.useState(true);
  const [previewUrl, setPreviewUrl] = React.useState<string | null>(null);
  const [previewTitle, setPreviewTitle] = React.useState<string>("Video Preview");
  const [previewBusy, setPreviewBusy] = React.useState<string | null>(null);
  const [libTab, setLibTab] = React.useState<"active" | "flagged" | "archived" | "all">("active");
  const [reschedValues, setReschedValues] = React.useState<Record<string, string>>({});

  // Account / Channel Scraper Browser
  const [scrapeInput, setScrapeInput] = React.useState("");
  const [scrapeLimit, setScrapeLimit] = React.useState(24);
  const [ytContentType, setYtContentType] = React.useState<"shorts" | "videos" | "playlist">("shorts");
  const [scraping, setScraping] = React.useState(false);
  const [scrapedVideos, setScrapedVideos] = React.useState<any[]>([]);
  const [selectedScraped, setSelectedScraped] = React.useState<Record<string, boolean>>({});

  const load = React.useCallback(async () => {
    try {
      const [s, q, lib, accts] = await Promise.all([
        getSchedulerStatus().catch(() => null),
        getScheduleQueue().catch(() => []),
        getLibrary().catch(() => []),
        getLibraryAccounts().catch(() => []),
      ]);
      setStatus(s);
      setQueue(Array.isArray(q) ? q : []);
      setLibrary(Array.isArray(lib) ? lib : []);
      setAccounts(Array.isArray(accts) ? accts : []);
    } catch {
      // ignore
    }
  }, []);

  React.useEffect(() => {
    load();
    const timer = setInterval(load, 6000);
    return () => clearInterval(timer);
  }, [load]);

  async function saveCfg(updates: Record<string, any>) {
    await updateSchedulerConfig(updates);
    load();
  }

  async function handleScrape(e: React.FormEvent) {
    e.preventDefault();
    if (!scrapeInput.trim()) return;
    setScraping(true);
    try {
      const res = isYt
        ? await browseYouTubeVideos(scrapeInput.trim(), ytContentType, scrapeLimit)
        : await scrapeAccountVideos(scrapeInput.trim(), scrapeLimit);
      const vids = res.videos || [];
      setScrapedVideos(vids);
      const sel: Record<string, boolean> = {};
      vids.forEach((v: any) => {
        if (!v.already_downloaded && !v.already_uploaded && v.url) {
          sel[v.url] = true;
        }
      });
      setSelectedScraped(sel);
      toast({ title: `Found ${vids.length} video(s)` });
    } catch (err) {
      toast({ title: "Scrape failed", description: err instanceof Error ? err.message : "Error", variant: "destructive" });
    } finally {
      setScraping(false);
    }
  }

  async function handleDownloadSelectedScraped() {
    const urls = Object.entries(selectedScraped)
      .filter(([, checked]) => checked)
      .map(([u]) => u);
    if (!urls.length) return;
    setDlBusy(true);
    try {
      await downloadBatchToLibrary(urls, scrapeInput.trim() || undefined);
      toast({ title: `Queued/downloaded ${urls.length} video(s)` });
      setScrapedVideos([]);
      load();
    } catch (err) {
      toast({ title: "Download failed", description: err instanceof Error ? err.message : "Error", variant: "destructive" });
    } finally {
      setDlBusy(false);
    }
  }

  const isYt = platform === "youtube";
  const cfg = status?.config || {};
  const autoEnabled = isYt
    ? Boolean(cfg.yt_autopilot_enabled ?? cfg.autopilot_enabled)
    : Boolean(cfg.ig_autopilot_enabled ?? cfg.autopilot_enabled);
  const uploadsToday = isYt ? (status?.yt_uploads_today ?? 0) : (status?.ig_uploads_today ?? 0);
  const dailyLimit = isYt ? (status?.yt_daily_limit ?? 6) : (status?.ig_daily_limit ?? 6);
  const unitsUsed = isYt ? (status?.yt_units_used ?? uploadsToday * 1600) : (status?.ig_units_used ?? uploadsToday * 1600);
  const unitsLimit = isYt ? (status?.yt_units_limit ?? cfg?.yt_api_daily_units ?? 10000) : (status?.ig_units_limit ?? cfg?.yt_api_daily_units ?? 10000);
  const unitsLeft = Math.max(0, isYt ? (status?.yt_units_left ?? unitsLimit - unitsUsed) : (status?.ig_units_left ?? unitsLimit - unitsUsed));
  const extraPossible = Math.floor(unitsLeft / 1600);

  const filterPlatform = (items: any[] = []) => (items || []).filter((i) => (i.platform || "instagram") === platform);
  const platformQueue = filterPlatform(queue);
  const waiting = platformQueue.filter((i) => ["scheduled", "editing", "uploading", "safety_check"].includes(i.status));
  const scheduled = platformQueue.filter((i) => i.status === "uploaded_scheduled");
  const blocked = platformQueue.filter((i) => i.status === "blocked_review");
  const failed = platformQueue.filter((i) => i.status === "failed");

  const libFiltered = (library || []).filter((i) => {
    const f = (i.folder || "").toLowerCase();
    const p = (i.video_path || "").toLowerCase();
    const platOk = isYt
      ? f.startsWith("youtube") || p.includes("\\youtube\\") || p.includes("/youtube/") || i.platform === "youtube" || i.source === "youtube"
      : f === "instagram" || p.includes("\\instagram\\") || p.includes("/instagram/") || i.source === "instagram";
    if (!platOk) return false;
    if (accountFilter !== "all") {
      const acct = ((i as any).ig_username || "local").replace(/^@/, "").toLowerCase();
      return acct === accountFilter.toLowerCase();
    }
    return true;
  });
  const libActiveCount = libFiltered.filter((i) => !i.uploaded_to_youtube && i.safety_status !== "blocked").length;
  const libFlaggedCount = libFiltered.filter((i) => !i.uploaded_to_youtube && i.safety_status === "blocked").length;
  const libArchivedCount = libFiltered.filter((i) => Boolean(i.uploaded_to_youtube)).length;
  const libVisible = libFiltered.filter((i) => {
    if (libTab === "active") return !i.uploaded_to_youtube && i.safety_status !== "blocked";
    if (libTab === "flagged") return !i.uploaded_to_youtube && i.safety_status === "blocked";
    if (libTab === "archived") return Boolean(i.uploaded_to_youtube);
    return true;
  });

  return (
    <div className="space-y-6">
      {/* Header + Platform Tabs */}
      <div className="glass-card rounded-3xl p-6 space-y-5">
        <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
          <div>
            <h1 className="text-2xl font-bold text-white">Scraper &amp; Auto-Pilot Scheduler</h1>
            <p className="text-sm text-slate-400">
              Scrape Instagram/YouTube channels, preview local videos, manage Active/Archived library, and control Auto-Pilot.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => setShowSettings(!showSettings)}
              className="inline-flex items-center gap-1.5 rounded-xl border border-white/10 bg-white/5 px-3 py-2 text-xs font-semibold text-slate-200 hover:bg-white/10"
            >
              <SlidersHorizontal className="h-3.5 w-3.5" /> {showSettings ? "Hide Settings" : "Show Settings"}
            </button>
            <div className="flex rounded-2xl border border-white/10 bg-slate-950/70 p-1">
              <button
                type="button"
                onClick={() => setPlatform("instagram")}
                className={`rounded-xl px-4 py-2 text-xs font-semibold transition ${
                  !isYt ? "bg-white text-slate-950" : "text-slate-300 hover:text-white"
                }`}
              >
                Instagram Reels
              </button>
              <button
                type="button"
                onClick={() => setPlatform("youtube")}
                className={`rounded-xl px-4 py-2 text-xs font-semibold transition ${
                  isYt ? "bg-white text-slate-950" : "text-slate-300 hover:text-white"
                }`}
              >
                YouTube 2D Studio
              </button>
            </div>
          </div>
        </div>

        {/* Status Card + Action Buttons */}
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
          <div className="lg:col-span-5 rounded-2xl border border-white/10 bg-slate-950/60 p-4 space-y-2">
            <div className="flex items-center justify-between text-xs text-slate-300">
              <span>Today&apos;s Progress</span>
              <span className="font-mono font-bold text-white">{uploadsToday} / {dailyLimit}</span>
            </div>
            <p className="text-xs text-slate-400">
              {waiting.length} waiting · {scheduled.length} scheduled · {blocked.length} flagged
            </p>
            <div className="flex items-center justify-between text-[11px] text-slate-400 pt-2 border-t border-white/10">
              <span>{isYt ? "YT 2D Channel API Units Today" : "IG Channel API Units Today"}</span>
              <span className="font-mono text-slate-200">
                {unitsUsed.toLocaleString()} / {unitsLimit.toLocaleString()} · Left:{" "}
                <strong className={unitsLeft >= 1600 ? "text-emerald-300" : "text-amber-300"}>
                  {unitsLeft.toLocaleString()}
                </strong>{" "}
                ({extraPossible} upload{extraPossible === 1 ? "" : "s"})
              </span>
            </div>
          </div>

          <div className="lg:col-span-7 rounded-2xl border border-white/10 bg-slate-950/60 p-4 flex flex-wrap items-center gap-2.5">
            <button
              type="button"
              onClick={() => saveCfg(isYt ? { yt_autopilot_enabled: !autoEnabled } : { ig_autopilot_enabled: !autoEnabled })}
              className={`rounded-full px-4 py-1.5 text-xs font-semibold transition ${
                autoEnabled ? "bg-emerald-500 text-slate-950" : "bg-white/10 text-slate-200"
              }`}
            >
              Auto-Pilot: {autoEnabled ? "ON" : "OFF"}
            </button>

            <button
              type="button"
              onClick={async () => {
                await runSchedulerNow();
                toast({ title: "Scheduler tick triggered" });
                load();
              }}
              className="inline-flex items-center gap-1.5 rounded-full bg-white px-3.5 py-1.5 text-xs font-semibold text-slate-950"
            >
              <Play className="h-3 w-3" /> Run Now
            </button>

            <button
              type="button"
              onClick={async () => {
                await stopScheduler(platform);
                toast({ title: "Stopped current active processing" });
                load();
              }}
              className="inline-flex items-center gap-1.5 rounded-full bg-rose-500/20 border border-rose-500/40 px-3.5 py-1.5 text-xs font-semibold text-rose-200"
            >
              <Square className="h-3 w-3" /> Stop Active
            </button>

            {isYt && (
              <button
                type="button"
                onClick={async () => {
                  await sortWaitingParts("youtube");
                  toast({ title: "Sorted waiting videos by Part order" });
                  load();
                }}
                className="inline-flex items-center gap-1.5 rounded-full bg-white/10 px-3.5 py-1.5 text-xs font-semibold text-white"
              >
                <ArrowUpDown className="h-3 w-3" /> Sort by Part Order
              </button>
            )}
          </div>
        </div>

        {/* Full Platform Settings Grid */}
        {showSettings && (
          <div className="rounded-2xl border border-white/10 bg-slate-950/70 p-4 space-y-3">
            <div className="flex items-center gap-2 text-xs font-semibold text-purple-300">
              <Sparkles className="h-3.5 w-3.5" />
              <span>{isYt ? "YouTube 2D Studio Settings" : "Instagram Reels Auto-Pilot Settings"}</span>
            </div>

            {isYt ? (
              <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-2.5">
                <label className="space-y-1 text-[11px] text-slate-400">
                  <span>Target Channel</span>
                  <select value={cfg.yt_target_channel || "youtube_2d"} onChange={(e) => saveCfg({ yt_target_channel: e.target.value })} className="w-full h-8 rounded-lg border border-white/10 bg-slate-900 px-2 text-xs text-white">
                    <option value="youtube_2d">Channel 2 (2D Studio)</option>
                    <option value="ig">Channel 1 (IG)</option>
                  </select>
                </label>
                <label className="space-y-1 text-[11px] text-slate-400">
                  <span>Language</span>
                  <select value={cfg.yt_language || "telugu"} onChange={(e) => saveCfg({ yt_language: e.target.value })} className="w-full h-8 rounded-lg border border-white/10 bg-slate-900 px-2 text-xs text-white">
                    <option value="telugu">Telugu</option>
                    <option value="hindi">Hindi</option>
                    <option value="english">English</option>
                  </select>
                </label>
                <label className="space-y-1 text-[11px] text-slate-400">
                  <span>Caption Script</span>
                  <select value={cfg.yt_caption_script || "native"} onChange={(e) => saveCfg({ yt_caption_script: e.target.value })} className="w-full h-8 rounded-lg border border-white/10 bg-slate-900 px-2 text-xs text-white">
                    <option value="native">Native Script</option>
                    <option value="romanized">Romanized</option>
                  </select>
                </label>
                <label className="space-y-1 text-[11px] text-slate-400">
                  <span>Narrator Tone</span>
                  <select value={cfg.yt_tone || "satire"} onChange={(e) => saveCfg({ yt_tone: e.target.value })} className="w-full h-8 rounded-lg border border-white/10 bg-slate-900 px-2 text-xs text-white">
                    <option value="satire">Satire / Fun</option>
                    <option value="emotional">Emotional Story</option>
                    <option value="dramatic">Dramatic</option>
                  </select>
                </label>
                <label className="space-y-1 text-[11px] text-slate-400">
                  <span>Voice Profile</span>
                  <select value={cfg.yt_voice_profile || "cute_female"} onChange={(e) => saveCfg({ yt_voice_profile: e.target.value })} className="w-full h-8 rounded-lg border border-white/10 bg-slate-900 px-2 text-xs text-white">
                    <option value="cute_female">Cute Female</option>
                    <option value="warm_female">Warm Female</option>
                    <option value="male">Male</option>
                  </select>
                </label>
                <label className="space-y-1 text-[11px] text-slate-400">
                  <span>Per Day</span>
                  <input type="number" min={1} max={20} value={dailyLimit} onChange={(e) => saveCfg({ yt_per_day: Math.max(1, Math.min(20, Number(e.target.value) || 6)) })} className="w-full h-8 rounded-lg border border-white/10 bg-slate-900 px-2 text-xs text-white" />
                </label>
              </div>
            ) : (
              <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-2.5">
                <label className="space-y-1 text-[11px] text-slate-400">
                  <span>Target Channel</span>
                  <select value={cfg.ig_target_channel || "ig"} onChange={(e) => saveCfg({ ig_target_channel: e.target.value })} className="w-full h-8 rounded-lg border border-white/10 bg-slate-900 px-2 text-xs text-white">
                    <option value="ig">Channel 1 (IG)</option>
                    <option value="youtube_2d">Channel 2 (2D Studio)</option>
                  </select>
                </label>
                <label className="space-y-1 text-[11px] text-slate-400">
                  <span>AI Vibe</span>
                  <select value={cfg.vibe || "auto"} onChange={(e) => saveCfg({ vibe: e.target.value })} className="w-full h-8 rounded-lg border border-white/10 bg-slate-900 px-2 text-xs text-white">
                    <option value="auto">Auto (Face-Safe)</option>
                    <option value="ai_girl">AI Girl Aesthetic</option>
                    <option value="cinematic">Cinematic</option>
                    <option value="minimal">Minimal Clean</option>
                    <option value="hype">Hype Beat</option>
                    <option value="retro">Retro</option>
                  </select>
                </label>
                <label className="space-y-1 text-[11px] text-slate-400">
                  <span>Caption Style</span>
                  <select value={cfg.caption_style || "auto"} onChange={(e) => saveCfg({ caption_style: e.target.value })} className="w-full h-8 rounded-lg border border-white/10 bg-slate-900 px-2 text-xs text-white">
                    <option value="auto">Auto</option>
                    <option value="hormozi">Hormozi</option>
                    <option value="viral_box">Viral Box</option>
                    <option value="cyber_glow">Cyber Glow</option>
                    <option value="iman">Iman</option>
                    <option value="ali">Ali</option>
                    <option value="neon_pop">Neon Pop</option>
                    <option value="editorial">Editorial</option>
                  </select>
                </label>
                <label className="space-y-1 text-[11px] text-slate-400">
                  <span>Caption Script</span>
                  <select value={cfg.caption_mode || "romanized"} onChange={(e) => saveCfg({ caption_mode: e.target.value })} className="w-full h-8 rounded-lg border border-white/10 bg-slate-900 px-2 text-xs text-white">
                    <option value="romanized">Romanized</option>
                    <option value="english">English</option>
                    <option value="native">Native</option>
                  </select>
                </label>
                <label className="space-y-1 text-[11px] text-slate-400">
                  <span>Per Day</span>
                  <input type="number" min={1} max={20} value={dailyLimit} onChange={(e) => saveCfg({ ig_per_day: Math.max(1, Math.min(20, Number(e.target.value) || 6)) })} className="w-full h-8 rounded-lg border border-white/10 bg-slate-900 px-2 text-xs text-white" />
                </label>
                <label className="space-y-1 text-[11px] text-slate-400">
                  <span>API Daily Limit</span>
                  <input type="number" step={1600} min={1600} max={200000} value={cfg.yt_api_daily_units ?? 10000} onChange={(e) => saveCfg({ yt_api_daily_units: Number(e.target.value) || 10000 })} className="w-full h-8 rounded-lg border border-white/10 bg-slate-900 px-2 text-xs text-white" />
                </label>
              </div>
            )}

            {/* Time Slots, Subscribe Text & Safety Strictness */}
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5 pt-2 border-t border-white/10">
              <label className="space-y-1 text-[11px] text-slate-400">
                <span>Time Slots (comma-separated)</span>
                <input
                  type="text"
                  value={(cfg.time_slots || []).join(", ")}
                  onChange={(e) => saveCfg({ time_slots: e.target.value.split(",").map((s) => s.trim()).filter(Boolean) })}
                  placeholder="09:00, 12:30, 16:00, 19:00, 21:30"
                  className="w-full h-8 rounded-lg border border-white/10 bg-slate-900 px-2.5 text-xs text-white"
                />
              </label>
              <label className="space-y-1 text-[11px] text-slate-400">
                <span>Subscribe CTA Text</span>
                <input
                  type="text"
                  value={cfg.subscribe_text || "Subscribe for more"}
                  onChange={(e) => saveCfg({ subscribe_text: e.target.value })}
                  className="w-full h-8 rounded-lg border border-white/10 bg-slate-900 px-2.5 text-xs text-white"
                />
              </label>
              <label className="space-y-1 text-[11px] text-slate-400">
                <span>Safety Strictness</span>
                <select value={cfg.safety_strictness || "balanced"} onChange={(e) => saveCfg({ safety_strictness: e.target.value })} className="w-full h-8 rounded-lg border border-white/10 bg-slate-900 px-2 text-xs text-white">
                  <option value="relaxed">Relaxed</option>
                  <option value="balanced">Balanced</option>
                  <option value="strict">Strict</option>
                </select>
              </label>
            </div>

            <div className="flex flex-wrap items-center gap-4 pt-2 border-t border-white/10 text-xs text-slate-300">
              {!isYt && (
                <>
                  <label className="inline-flex items-center gap-1.5 cursor-pointer">
                    <input type="checkbox" checked={cfg.enable_ai_fx ?? true} onChange={(e) => saveCfg({ enable_ai_fx: e.target.checked })} />
                    AI Director FX
                  </label>
                  <label className="inline-flex items-center gap-1.5 cursor-pointer">
                    <input type="checkbox" checked={cfg.enable_captions ?? true} onChange={(e) => saveCfg({ enable_captions: e.target.checked })} />
                    AI Captions
                  </label>
                  <label className="inline-flex items-center gap-1.5 cursor-pointer">
                    <input type="checkbox" checked={cfg.subscribe_cta ?? true} onChange={(e) => saveCfg({ subscribe_cta: e.target.checked })} />
                    Subscribe CTA
                  </label>
                  <label className="inline-flex items-center gap-1.5 cursor-pointer">
                    <input type="checkbox" checked={cfg.ig_mirror_flip ?? false} onChange={(e) => saveCfg({ ig_mirror_flip: e.target.checked })} />
                    Mirror Flip
                  </label>
                </>
              )}
              <label className="inline-flex items-center gap-1.5 cursor-pointer">
                <input type="checkbox" checked={cfg.enable_safety_filter ?? true} onChange={(e) => saveCfg({ enable_safety_filter: e.target.checked })} />
                Safety Filter
              </label>
              <label className="inline-flex items-center gap-1.5 cursor-pointer">
                <input type="checkbox" checked={cfg.preupload_extra_on_quota ?? true} onChange={(e) => saveCfg({ preupload_extra_on_quota: e.target.checked })} />
                Use Extra Quota for Next Day
              </label>
            </div>
          </div>
        )}
      </div>

      {/* Account / Channel Scraper Browser */}
      <div className="glass-card rounded-3xl p-5 space-y-4">
        <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2">
          <div>
            <h2 className="text-sm font-semibold text-white">
              {isYt ? "Browse YouTube Channel / Playlist" : "Scrape Instagram Account Reels"}
            </h2>
            <p className="text-xs text-slate-400">
              {isYt
                ? "Enter a YouTube @handle, channel URL, or playlist URL to import videos."
                : "Enter an Instagram @username or profile URL (up to 200 Reels) and select videos to download."}
            </p>
          </div>
        </div>

        <form onSubmit={handleScrape} className="flex flex-wrap gap-2.5 items-center">
          <input
            type="text"
            value={scrapeInput}
            onChange={(e) => setScrapeInput(e.target.value)}
            placeholder={isYt ? "@channelhandle or playlist URL..." : "@username or instagram.com/username"}
            className="flex-1 min-w-[220px] h-10 rounded-full border border-white/10 bg-slate-950/70 px-4 text-xs text-white"
          />
          {isYt && (
            <select aria-label="YouTube content type" value={ytContentType} onChange={(e) => setYtContentType(e.target.value as any)} className="h-10 rounded-full border border-white/10 bg-slate-950 px-3 text-xs text-white">
              <option value="shorts">Shorts</option>
              <option value="videos">Videos</option>
              <option value="playlist">Playlist</option>
            </select>
          )}
          <select aria-label="Scrape limit" value={scrapeLimit} onChange={(e) => setScrapeLimit(Number(e.target.value))} className="h-10 rounded-full border border-white/10 bg-slate-950 px-3 text-xs text-white">
            <option value={24}>24 videos</option>
            <option value={50}>50 videos</option>
            <option value={100}>100 videos</option>
            <option value={200}>All (up to 200)</option>
          </select>
          <button type="submit" disabled={scraping} className="inline-flex items-center gap-1.5 rounded-full bg-white px-4 h-10 text-xs font-semibold text-slate-950">
            <Search className="h-3.5 w-3.5" /> {scraping ? "Scraping..." : "Fetch Videos"}
          </button>
        </form>

        {scrapedVideos.length > 0 && (
          <div className="space-y-3 pt-2 border-t border-white/10">
            <div className="flex items-center justify-between">
              <span className="text-xs text-slate-300">
                Selected: {Object.values(selectedScraped).filter(Boolean).length} / {scrapedVideos.length}
              </span>
              <button
                type="button"
                disabled={dlBusy}
                onClick={handleDownloadSelectedScraped}
                className="rounded-full bg-emerald-500 px-4 py-1.5 text-xs font-semibold text-slate-950"
              >
                {dlBusy ? "Downloading..." : "Download Selected to Library"}
              </button>
            </div>
            <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-6 gap-2.5 max-h-80 overflow-y-auto pr-1">
              {scrapedVideos.map((v: any, idx: number) => {
                const u = v.url || "";
                const checked = Boolean(selectedScraped[u]);
                return (
                  <label key={u || idx} className="rounded-xl border border-white/10 bg-slate-950/70 p-2 space-y-1.5 cursor-pointer">
                    {v.thumbnail && (
                      <img
                        src={`${API_BASE}/api/accounts/proxy-thumb?url=${encodeURIComponent(v.thumbnail)}`}
                        alt={v.title || "Reel"}
                        className="w-full aspect-[9/16] object-cover rounded-lg bg-black"
                      />
                    )}
                    <div className="flex items-center gap-1.5 text-[10px] text-white">
                      <input
                        type="checkbox"
                        checked={checked}
                        onChange={(e) => setSelectedScraped({ ...selectedScraped, [u]: e.target.checked })}
                      />
                      <span className="truncate">{v.title || v.id || "Reel"}</span>
                    </div>
                    {(v.already_uploaded || v.already_downloaded) && (
                      <span className="block text-[9px] text-amber-300">
                        {v.already_uploaded ? "Uploaded" : "Downloaded"}
                      </span>
                    )}
                  </label>
                );
              })}
            </div>
          </div>
        )}
      </div>

      {/* Batch Paste URLs + Local MP4 Upload */}
      <div className="glass-card rounded-3xl p-5 flex flex-col sm:flex-row gap-3 items-stretch sm:items-end">
        <form
          onSubmit={async (e) => {
            e.preventDefault();
            const urls = dlUrls.split(/\r?\n/).map((u) => u.trim()).filter(Boolean);
            if (!urls.length) return;
            setDlBusy(true);
            try {
              await downloadBatchToLibrary(urls);
              setDlUrls("");
              toast({ title: `Downloaded ${urls.length} URL(s) to library` });
              load();
            } catch (err) {
              toast({ title: "Download failed", description: err instanceof Error ? err.message : "Error", variant: "destructive" });
            } finally {
              setDlBusy(false);
            }
          }}
          className="flex flex-1 gap-2 items-end"
        >
          <textarea
            rows={2}
            value={dlUrls}
            onChange={(e) => setDlUrls(e.target.value)}
            placeholder={`Paste 1 or more URLs (one per line) to download into library...`}
            className="flex-1 rounded-2xl border border-white/10 bg-slate-950/70 p-3 text-xs text-white"
          />
          <button type="submit" disabled={dlBusy} className="rounded-full bg-white px-4 h-10 text-xs font-semibold text-slate-950">
            <FolderDown className="inline h-3.5 w-3.5 mr-1" /> {dlBusy ? "Saving..." : "Download URLs"}
          </button>
        </form>

        <label className="inline-flex cursor-pointer items-center justify-center gap-2 rounded-full border border-white/15 bg-white/5 px-4 h-10 text-xs font-semibold text-white hover:bg-white/10">
          <Upload className="h-3.5 w-3.5" /> Upload Local MP4
          <input
            type="file"
            accept="video/mp4,video/*"
            className="hidden"
            onChange={async (e) => {
              const file = e.target.files?.[0];
              if (!file) return;
              await uploadLocalToLibrary(file, platform);
              toast({ title: "Uploaded local video to library" });
              load();
            }}
          />
        </label>
      </div>

      {/* Preview Video Modal/Bar */}
      {previewUrl && (
        <div className="glass-card rounded-3xl p-5 space-y-3">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold text-white">{previewTitle}</span>
            <button type="button" onClick={() => setPreviewUrl(null)} className="text-xs text-slate-400 hover:text-white">Close</button>
          </div>
          <video key={previewUrl} src={`${API_BASE}${previewUrl}`} controls autoPlay className="w-full max-h-[420px] rounded-2xl bg-black object-contain" />
        </div>
      )}

      {/* Waiting & Scheduled Queues */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
        <div className="glass-card rounded-3xl p-5 space-y-3">
          <h2 className="text-sm font-semibold text-white">Waiting / Active Queue ({waiting.length})</h2>
          <div className="space-y-2 max-h-96 overflow-y-auto pr-1">
            {waiting.map((item) => (
              <div key={item.id} className="rounded-2xl border border-white/10 bg-slate-950/60 p-3 space-y-2">
                <div className="flex items-center justify-between gap-2">
                  <div className="text-xs font-semibold text-white truncate">{item.title || item.library_item_id}</div>
                  <span className="rounded-full bg-white/10 px-2 py-0.5 text-[10px] text-slate-200">{item.status}</span>
                </div>
                <div className="text-[11px] text-slate-400">Slot: {item.publish_at_local || "Pending"}</div>
                <div className="flex flex-wrap items-center gap-1.5">
                  <button type="button" onClick={async () => { await moveScheduledItem(item.id, "up"); load(); }} className="rounded-lg bg-white/5 p-1 text-slate-300 hover:bg-white/15" aria-label="Move up"><ArrowUp className="h-3 w-3" /></button>
                  <button type="button" onClick={async () => { await moveScheduledItem(item.id, "down"); load(); }} className="rounded-lg bg-white/5 p-1 text-slate-300 hover:bg-white/15" aria-label="Move down"><ArrowDown className="h-3 w-3" /></button>
                  <button type="button" onClick={async () => { await runScheduledItemNow(item.id); load(); }} className="rounded-full bg-white px-2.5 py-0.5 text-[10px] font-semibold text-slate-950">Upload Now</button>
                  <button
                    type="button"
                    onClick={async () => {
                      await cancelScheduledItem(item.id);
                      toast({ title: "Deleted from queue & local disk" });
                      load();
                    }}
                    className="ml-auto rounded-full bg-rose-500/20 px-2.5 py-0.5 text-[10px] text-rose-200"
                  >
                    Delete
                  </button>
                </div>
              </div>
            ))}
            {!waiting.length && <p className="text-xs text-slate-400">No waiting items.</p>}
          </div>
        </div>

        <div className="glass-card rounded-3xl p-5 space-y-3">
          <h2 className="text-sm font-semibold text-white">Scheduled on YouTube ({scheduled.length})</h2>
          <div className="space-y-2 max-h-96 overflow-y-auto pr-1">
            {scheduled.map((item) => (
              <div key={item.id} className="rounded-2xl border border-white/10 bg-slate-950/60 p-3 space-y-2">
                <div className="text-xs font-semibold text-white truncate">{item.title || item.library_item_id}</div>
                <div className="text-[11px] text-slate-400">
                  Publish: {item.publish_at_local} {item.runner_mode ? `· via ${item.runner_mode}` : ""}
                </div>
                <div className="flex items-center gap-2">
                  <input
                    type="datetime-local"
                    value={reschedValues[item.id] || ""}
                    onChange={(e) => setReschedValues({ ...reschedValues, [item.id]: e.target.value })}
                    className="rounded-lg border border-white/10 bg-slate-900 px-2 py-1 text-[11px] text-white"
                  />
                  <button
                    type="button"
                    onClick={async () => {
                      if (!reschedValues[item.id]) return;
                      await rescheduleItem(item.id, reschedValues[item.id]);
                      toast({ title: "Rescheduled" });
                      load();
                    }}
                    className="inline-flex items-center gap-1 rounded-full bg-white/10 px-3 py-1 text-[11px] text-white hover:bg-white/20"
                  >
                    <CalendarClock className="h-3 w-3" /> Reschedule
                  </button>
                  <button
                    type="button"
                    onClick={async () => {
                      await cancelScheduledItem(item.id);
                      toast({ title: "Deleted from queue & local disk" });
                      load();
                    }}
                    className="ml-auto rounded-lg p-1 text-slate-400 hover:bg-rose-500/20 hover:text-rose-300"
                    title="Delete from queue & local disk"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
              </div>
            ))}
            {!scheduled.length && <p className="text-xs text-slate-400">No scheduled items yet.</p>}
          </div>
        </div>
      </div>

      {/* Failed */}
      {failed.length > 0 && (
        <div className="glass-card rounded-3xl p-5 space-y-2">
          <h2 className="text-sm font-semibold text-rose-300">Failed ({failed.length})</h2>
          <div className="space-y-2 max-h-60 overflow-y-auto pr-1">
            {failed.map((f) => (
              <div key={f.id} className="rounded-xl border border-rose-500/20 bg-slate-950/60 p-3 flex items-center justify-between gap-2">
                <div className="text-xs text-slate-200 truncate">{f.title || f.id} — {f.error}</div>
                <div className="flex items-center gap-1.5 shrink-0">
                  <button
                    type="button"
                    onClick={async () => { await retryScheduledItem(f.id); load(); }}
                    className="inline-flex items-center gap-1 rounded-full bg-white/10 px-3 py-1 text-[11px] text-white"
                  >
                    <RefreshCw className="h-3 w-3" /> Retry
                  </button>
                  <button
                    type="button"
                    onClick={async () => {
                      await cancelScheduledItem(f.id);
                      toast({ title: "Deleted from queue & local disk" });
                      load();
                    }}
                    className="rounded-lg p-1 text-slate-400 hover:bg-rose-500/20 hover:text-rose-300"
                    title="Delete from queue & local disk"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Local Library with Video Preview + Account Filter + Active/Archive/Studio/UploadNow/Delete */}
      <div className="glass-card rounded-3xl p-5 space-y-4">
        <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
          <div className="flex items-center gap-3">
            <h2 className="text-sm font-semibold text-white">Local Library ({libVisible.length})</h2>
            <select
              aria-label="Filter by account"
              value={accountFilter}
              onChange={(e) => setAccountFilter(e.target.value)}
              className="rounded-lg border border-white/10 bg-slate-950 px-2.5 py-1 text-[11px] text-slate-200"
            >
              <option value="all">All Accounts</option>
              {accounts.map((a) => (
                <option key={a} value={a}>@{a}</option>
              ))}
            </select>
          </div>
          <div className="flex flex-wrap gap-1.5 rounded-xl border border-white/10 bg-slate-950/70 p-1">
            {[
              { id: "active" as const, label: `Active (${libActiveCount})` },
              { id: "flagged" as const, label: `Flagged for Review (${libFlaggedCount})` },
              { id: "archived" as const, label: `Archived / Uploaded (${libArchivedCount})` },
              { id: "all" as const, label: `All (${libFiltered.length})` },
            ].map((t) => (
              <button
                key={t.id}
                type="button"
                onClick={() => setLibTab(t.id)}
                className={`rounded-lg px-3 py-1 text-[11px] font-semibold transition ${
                  libTab === t.id
                    ? t.id === "flagged"
                      ? "bg-amber-400 text-slate-950"
                      : "bg-white text-slate-950"
                    : t.id === "flagged" && libFlaggedCount > 0
                    ? "text-amber-300 hover:text-amber-200"
                    : "text-slate-300 hover:text-white"
                }`}
              >
                {t.label}
              </button>
            ))}
          </div>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
          {libVisible.map((item) => {
            const isArchived = Boolean(item.uploaded_to_youtube);
            return (
              <div key={item.id} className="rounded-2xl border border-white/10 bg-slate-950/60 p-3 flex flex-col gap-3">
                {item.media_url && (
                  <div className="relative w-full rounded-xl overflow-hidden bg-black aspect-[9/16]">
                    <video
                      src={`${API_BASE}${item.media_url}`}
                      poster={item.thumbnail_url ? `${API_BASE}${item.thumbnail_url}` : undefined}
                      preload="metadata"
                      controls
                      playsInline
                      className="w-full h-full object-cover"
                    />
                  </div>
                )}

                <div className="min-w-0">
                  <div className="text-xs font-medium text-white truncate">{item.title || item.filename || item.id}</div>
                  <div className="text-[10px] text-slate-400 flex items-center gap-2 mt-0.5">
                    <span
                      className={
                        isArchived
                          ? "text-amber-300"
                          : item.safety_status === "blocked"
                          ? "text-rose-300"
                          : "text-emerald-300"
                      }
                    >
                      {isArchived ? "Archived / Uploaded" : item.safety_status === "blocked" ? "Flagged for Review" : "Active"}
                    </span>
                    {item.safety_reason && <span className="truncate">· {item.safety_reason}</span>}
                  </div>
                </div>

                <div className="flex flex-wrap items-center gap-1.5 pt-1 border-t border-white/5">
                  <button
                    type="button"
                    disabled={previewBusy === item.id}
                    onClick={async () => {
                      setPreviewBusy(item.id);
                      try {
                        const res = await previewEditLibraryItem(item.id);
                        setPreviewTitle(`AI Edit Preview: ${item.title || item.filename || item.id}`);
                        setPreviewUrl(res.preview_url);
                      } finally {
                        setPreviewBusy(null);
                      }
                    }}
                    className="inline-flex items-center gap-1 rounded-lg bg-white/5 px-2 py-1 text-[10px] font-medium text-slate-200 hover:bg-white/15"
                  >
                    <Eye className="h-3 w-3" /> AI Preview
                  </button>

                  <button
                    type="button"
                    onClick={async () => {
                      await sendLibraryToJob(item.id);
                      toast({ title: "Sent to Studio Upload" });
                    }}
                    className="inline-flex items-center gap-1 rounded-lg bg-white/5 px-2 py-1 text-[10px] font-medium text-slate-200 hover:bg-white/15"
                  >
                    <Wrench className="h-3 w-3" /> Studio
                  </button>

                  {!isArchived && (
                    <button
                      type="button"
                      onClick={async () => {
                        await uploadLibraryNow(item.id);
                        toast({ title: "Queued for immediate upload" });
                        load();
                      }}
                      className="inline-flex items-center gap-1 rounded-lg bg-white/10 px-2 py-1 text-[10px] font-medium text-white hover:bg-white/20"
                    >
                      <Send className="h-3 w-3" /> Upload Now
                    </button>
                  )}

                  <button
                    type="button"
                    onClick={async () => {
                      await safetyCheckLibraryItem(item.id);
                      toast({ title: "Safety check updated" });
                      load();
                    }}
                    className="inline-flex items-center gap-1 rounded-lg bg-white/5 px-2 py-1 text-[10px] font-medium text-slate-300 hover:bg-white/15"
                  >
                    <ShieldAlert className="h-3 w-3" /> Safety
                  </button>

                  {item.safety_status === "blocked" && !isArchived ? (
                    <>
                      <button
                        type="button"
                        onClick={async () => {
                          await safetyDecision(item.id, "approve");
                          toast({ title: "Approved & moved to Active" });
                          load();
                        }}
                        className="inline-flex items-center gap-1 rounded-lg bg-emerald-500 px-2.5 py-1 text-[10px] font-semibold text-slate-950 hover:bg-emerald-400"
                      >
                        <CheckCircle2 className="h-3 w-3" /> Approve
                      </button>
                      <button
                        type="button"
                        onClick={async () => {
                          await safetyDecision(item.id, "reject");
                          toast({ title: "Rejected" });
                          load();
                        }}
                        className="inline-flex items-center gap-1 rounded-lg bg-rose-500/20 px-2.5 py-1 text-[10px] font-semibold text-rose-200 hover:bg-rose-500/30"
                      >
                        <XCircle className="h-3 w-3" /> Reject
                      </button>
                    </>
                  ) : isArchived ? (
                    <button
                      type="button"
                      onClick={async () => {
                        await activateLibraryItem(item.id);
                        toast({ title: "Moved back to Active" });
                        load();
                      }}
                      className="inline-flex items-center gap-1 rounded-lg bg-emerald-500/20 px-2 py-1 text-[10px] font-semibold text-emerald-300 hover:bg-emerald-500/30"
                    >
                      <RotateCcw className="h-3 w-3" /> Active
                    </button>
                  ) : (
                    <button
                      type="button"
                      onClick={async () => {
                        await archiveLibraryItem(item.id);
                        toast({ title: "Moved to Archived" });
                        load();
                      }}
                      className="inline-flex items-center gap-1 rounded-lg bg-amber-500/20 px-2 py-1 text-[10px] font-semibold text-amber-200 hover:bg-amber-500/30"
                    >
                      <Archive className="h-3 w-3" /> Archive
                    </button>
                  )}

                  <button
                    type="button"
                    onClick={async () => {
                      await deleteLibraryItem(item.id);
                      toast({ title: "Deleted from library" });
                      load();
                    }}
                    className="ml-auto rounded-lg p-1 text-slate-400 hover:bg-rose-500/20 hover:text-rose-300"
                    aria-label="Delete library item"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
              </div>
            );
          })}
          {!libVisible.length && (
            <div className="sm:col-span-2 lg:col-span-3 rounded-2xl border border-dashed border-white/10 p-6 text-center text-xs text-slate-400">
              No videos in this view.
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
