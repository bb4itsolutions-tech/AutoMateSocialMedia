"use client";

import * as React from "react";
import Link from "next/link";
import {
  ArrowDown,
  ArrowUp,
  ArrowUpDown,
  CheckCircle2,
  ExternalLink,
  Eye,
  Play,
  RefreshCw,
  ShieldAlert,
  SlidersHorizontal,
  Sparkles,
  Square,
  Trash2,
  XCircle,
} from "lucide-react";
import {
  API_BASE,
  cancelScheduledItem,
  creativePreviews,
  getJobs,
  getLibrary,
  getScheduleQueue,
  getSchedulerStatus,
  moveScheduledItem,
  previewEditLibraryItem,
  rescheduleItem,
  retryScheduledItem,
  runScheduledItemNow,
  runSchedulerNow,
  safetyDecision,
  sortWaitingParts,
  stopScheduler,
  updateSchedulerConfig,
  type Job,
  type LibraryItem,
  type ScheduleItem,
  type SchedulerStatus,
} from "@/lib/api";
import { StatusBadge } from "@/components/ui/status-badge";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { useToast } from "@/hooks/use-toast";
import PreviewPlayer, { type LibraryPreview } from "../library/PreviewPlayer";

type WorkspaceTab = "queues" | "review" | "failed";

function groupByDate<T extends { publish_at_local?: string }>(items: T[]): Array<[string, T[]]> {
  const map = new Map<string, T[]>();
  for (const item of items) {
    const day = (item.publish_at_local || "").split(" ")[0] || "Unscheduled";
    const list = map.get(day) || [];
    list.push(item);
    map.set(day, list);
  }
  return Array.from(map.entries());
}

export default function SchedulePage() {
  const { toast } = useToast();
  const [platform, setPlatform] = React.useState<"instagram" | "youtube">("instagram");
  const [activeTab, setActiveTab] = React.useState<WorkspaceTab>("queues");
  const [highlight, setHighlight] = React.useState("");
  const [showSettings, setShowSettings] = React.useState(false);
  const [schedPreview, setSchedPreview] = React.useState<LibraryPreview | null>(null);
  const [schedPreviewBusy, setSchedPreviewBusy] = React.useState<string | null>(null);

  const [queue, setQueue] = React.useState<ScheduleItem[]>([]);
  const [library, setLibrary] = React.useState<LibraryItem[]>([]);
  const [jobs, setJobs] = React.useState<Job[]>([]);
  const [status, setStatus] = React.useState<SchedulerStatus | null>(null);
  const [loading, setLoading] = React.useState(true);

  const [cancelTarget, setCancelTarget] = React.useState<ScheduleItem | null>(null);
  const [reschedOpenId, setReschedOpenId] = React.useState<string | null>(null);
  const [reschedValues, setReschedValues] = React.useState<Record<string, string>>({});
  const [timeSlotsText, setTimeSlotsText] = React.useState("");
  const [editingSlots, setEditingSlots] = React.useState(false);

  const load = React.useCallback(async () => {
    try {
      const [q, s, lib, j] = await Promise.all([
        getScheduleQueue().catch(() => [] as ScheduleItem[]),
        getSchedulerStatus().catch(() => null),
        getLibrary().catch(() => [] as LibraryItem[]),
        getJobs().catch(() => [] as Job[]),
      ]);
      setQueue(Array.isArray(q) ? q : []);
      setStatus(s);
      setLibrary(Array.isArray(lib) ? lib : []);
      setJobs(Array.isArray(j) ? j : []);
    } finally {
      setLoading(false);
    }
  }, []);

  React.useEffect(() => {
    load();
    const timer = setInterval(load, 8000);
    return () => clearInterval(timer);
  }, [load]);

  React.useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    if (params.get("platform")==="youtube") setPlatform("youtube");
    const tab = params.get("tab");
    if (tab==="review" || tab==="failed") setActiveTab(tab);
    if (params.get("panel")==="editing") setShowSettings(true);
    if (tab==="uploaded") setHighlight("uploaded");
    else if (params.has("item")) setHighlight("queue-"+params.get("item"));
  }, []);
  React.useEffect(() => {
    if (loading) return;
    if (highlight) document.getElementById(highlight)?.scrollIntoView({ block:"center" });
  }, [loading, highlight]);

  const isYt = platform === "youtube";
  const cfg = status?.config || {};
  const scheduleForTomorrow = Boolean(cfg.schedule_for_tomorrow ?? true);
  const autoEnabled = isYt
    ? Boolean(cfg.yt_autopilot_enabled)
    : Boolean(cfg.ig_autopilot_enabled);
  const uploadsToday = isYt ? (status?.yt_uploads_today ?? 0) : (status?.ig_uploads_today ?? 0);
  const dailyLimit = isYt ? (status?.yt_daily_limit ?? 5) : (status?.ig_daily_limit ?? 5);
  const todayOnYt = isYt ? (status?.yt_today_scheduled ?? 0) : (status?.ig_today_scheduled ?? 0);
  const tomorrowReady = isYt ? (status?.yt_tomorrow_scheduled ?? 0) : (status?.ig_tomorrow_scheduled ?? 0);
  const unitsUsed = isYt ? (status?.yt_units_used ?? uploadsToday * 1600) : (status?.ig_units_used ?? uploadsToday * 1600);
  const unitsLimit = isYt ? (status?.yt_units_limit ?? cfg?.yt_api_daily_units ?? 10000) : (status?.ig_units_limit ?? cfg?.yt_api_daily_units ?? 10000);
  const unitsLeft = Math.max(0, isYt ? (status?.yt_units_left ?? unitsLimit - unitsUsed) : (status?.ig_units_left ?? unitsLimit - unitsUsed));
  const extraPossible = Math.floor(unitsLeft / 1600);
  const todayDate = status?.today_date || "";
  const tomorrowDate = status?.tomorrow_date || "";

  const serverSlotsJoined = (cfg.time_slots || []).join(", ");
  React.useEffect(() => {
    if (!editingSlots) {
      setTimeSlotsText(serverSlotsJoined);
    }
  }, [serverSlotsJoined, editingSlots]);

  async function saveCfg(updates: Record<string, any>) {
    try {
      await updateSchedulerConfig(updates);
      load();
    } catch (err) {
      toast({
        title: "Update failed",
        description: err instanceof Error ? err.message : "Error",
        variant: "destructive",
      });
    }
  }

  async function commitTimeSlots(raw: string) {
    const parsed = raw
      .split(",")
      .map((s) => s.trim())
      .filter((s) => /^\d{1,2}:\d{2}$/.test(s));
    if (parsed.length > 0) {
      await saveCfg({ time_slots: parsed });
      toast({ title: "Time slots updated & schedule recalculated" });
    }
  }

  // Library lookup map for thumbnails / video previews / filenames
  const libById = React.useMemo(() => {
    const m = new Map<string, LibraryItem>();
    for (const item of library) {
      m.set(item.id, item);
    }
    return m;
  }, [library]);

  const platformQueue = React.useMemo(
    () => queue.filter((i) => (i.platform || "instagram") === platform),
    [queue, platform]
  );

  const waiting = React.useMemo(
    () =>
      platformQueue.filter((i) =>
        ["scheduled", "editing", "uploading", "safety_check"].includes(i.status)
      ),
    [platformQueue]
  );

  const scheduled = React.useMemo(
    () =>
      [...platformQueue.filter((i) => i.status === "uploaded_scheduled")].sort((a, b) =>
        (b.publish_at_local || "").localeCompare(a.publish_at_local || "")
      ),
    [platformQueue]
  );

  const failed = React.useMemo(
    () => platformQueue.filter((i) => i.status === "failed"),
    [platformQueue]
  );

  // Merge safety-flagged items from queue + library (deduplicated by library_item_id)
  const safetyReviewItems = React.useMemo(() => {
    const seen = new Set<string>();
    const out: Array<{
      libId: string;
      schedId?: string;
      title: string;
      reason: string;
      mediaUrl?: string;
      thumbUrl?: string;
    }> = [];

    for (const q of platformQueue) {
      if (q.status === "blocked_review") {
        const lid = q.library_item_id || q.id;
        if (seen.has(lid)) continue;
        seen.add(lid);
        const lib = libById.get(lid);
        out.push({
          libId: lid,
          schedId: q.id,
          title: q.title || lib?.title || lib?.filename || lid,
          reason: q.error || lib?.safety_reason || "Flagged by safety check",
          mediaUrl: lib?.media_url,
          thumbUrl: lib?.thumbnail_url,
        });
      }
    }

    for (const lib of library) {
      if (lib.uploaded_to_youtube || lib.safety_status !== "blocked") continue;
      const f = (lib.folder || "").toLowerCase();
      const p = (lib.video_path || "").toLowerCase();
      const libIsYt =
        f.startsWith("youtube") ||
        p.includes("\\youtube\\") ||
        p.includes("/youtube/") ||
        lib.platform === "youtube" ||
        lib.source === "youtube";
      if (libIsYt !== isYt) continue;
      if (seen.has(lib.id)) continue;
      seen.add(lib.id);
      out.push({
        libId: lib.id,
        title: lib.title || lib.filename || lib.id,
        reason: lib.safety_reason || "Flagged by safety check",
        mediaUrl: lib.media_url,
        thumbUrl: lib.thumbnail_url,
      });
    }
    return out;
  }, [platformQueue, library, libById, isYt]);

  const studioReviewJobs = React.useMemo(
    () => jobs.filter((j) => j.status === "reviewing"),
    [jobs]
  );

  const reviewTotal = safetyReviewItems.length + studioReviewJobs.length;
  const waitingGroups = React.useMemo(() => groupByDate(waiting), [waiting]);
  const scheduledGroups = React.useMemo(() => groupByDate(scheduled), [scheduled]);
  const activity = status?.activity;
  const isActiveRun = Boolean(activity?.state && activity.state !== "idle");

  function dayLabel(day: string): { text: string; tone: string } {
    if (todayDate && day === todayDate) {
      return { text: `Today · ${day}`, tone: "text-emerald-300" };
    }
    if (tomorrowDate && day === tomorrowDate) {
      return { text: `Tomorrow · ${day}`, tone: "text-purple-300" };
    }
    return { text: day, tone: "text-slate-300" };
  }

  return (
    <div className="w-full space-y-4">
      {/* Header + Platform Switcher + Controls */}
      <div className="glass-card rounded-2xl p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-2.5">
            <h1 className="page-title flex items-center gap-2">
              Schedule
            </h1>
            <span
              className={`rounded-full px-2.5 py-0.5 text-[11px] font-semibold border ${
                scheduleForTomorrow
                  ? "border-purple-400/35 bg-purple-500/15 text-purple-200"
                  : "border-white/15 bg-white/5 text-slate-300"
              }`}
            >
              {scheduleForTomorrow ? "Next-day mode" : "Same-day mode"}
            </span>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {/* Platform Switcher */}
            <div className="flex rounded-xl border border-white/10 bg-slate-950/70 p-0.5">
              <button
                type="button"
                onClick={() => setPlatform("instagram")}
                className={`rounded-lg px-3 py-1 text-xs font-semibold transition ${
                  !isYt ? "bg-white text-slate-950" : "text-slate-300 hover:text-white"
                }`}
              >
                Instagram Reels
              </button>
              <button
                type="button"
                onClick={() => setPlatform("youtube")}
                className={`rounded-lg px-3 py-1 text-xs font-semibold transition ${
                  isYt ? "bg-white text-slate-950" : "text-slate-300 hover:text-white"
                }`}
              >
                YouTube 2D Studio
              </button>
            </div>

            {/* Auto-Pilot Actions */}
            <button
              type="button"
              onClick={() =>
                saveCfg(isYt ? { yt_autopilot_enabled: !autoEnabled } : { ig_autopilot_enabled: !autoEnabled })
              }
              className={`rounded-full px-3.5 py-1.5 text-xs font-semibold transition ${
                autoEnabled ? "bg-emerald-500 text-slate-950 hover:bg-emerald-400" : "bg-white/10 text-slate-200 hover:bg-white/15"
              }`}
            >
              Auto-Pilot: {autoEnabled ? "ON" : "OFF"}
            </button>

            <button
              type="button"
              onClick={async () => {
                await runSchedulerNow(platform);
                toast({ title: `Started next ${isYt ? "YT 2D" : "IG"} upload` });
                load();
              }}
              className="inline-flex items-center gap-1 rounded-full bg-white px-3 py-1.5 text-xs font-semibold text-slate-950 hover:bg-slate-200"
            >
              <Play className="h-3 w-3" /> Run Now
            </button>

            {isActiveRun && (
              <button
                type="button"
                onClick={async () => {
                  await stopScheduler(platform);
                  toast({ title: "Stopped active processing" });
                  load();
                }}
                className="inline-flex items-center gap-1 rounded-full bg-rose-500/20 border border-rose-500/40 px-3 py-1.5 text-xs font-semibold text-rose-200 hover:bg-rose-500/30"
              >
                <Square className="h-3 w-3" /> Stop
              </button>
            )}

            {isYt && (
              <button
                type="button"
                onClick={async () => {
                  await sortWaitingParts("youtube");
                  toast({ title: "Sorted waiting videos by Part order" });
                  load();
                }}
                className="inline-flex items-center gap-1 rounded-full border border-white/15 bg-white/5 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-white/10"
              >
                <ArrowUpDown className="h-3 w-3" /> Sort Parts
              </button>
            )}

            <button
              type="button"
              onClick={() => setShowSettings((v) => !v)}
              className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-xs font-medium transition ${
                showSettings
                  ? "border-purple-400/40 bg-purple-500/20 text-purple-200"
                  : "border-white/15 bg-white/5 text-slate-200 hover:bg-white/10"
              }`}
            >
              <SlidersHorizontal className="h-3 w-3" />
              Settings
            </button>

            <button
              type="button"
              onClick={load}
              aria-label="Refresh schedule"
              className="rounded-full border border-white/15 bg-white/5 p-1.5 text-slate-300 hover:bg-white/10 hover:text-white"
            >
              <RefreshCw className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>

        {/* 4-Tile Full-Width KPI Strip */}
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-2.5">
          <div className="rounded-xl border border-white/10 bg-slate-950/60 px-3.5 py-2.5 flex flex-col items-start justify-between sm:flex-row sm:items-center">
            <div>
              <div className="text-[11px] text-slate-400">Uploaded Today (Quota)</div>
              <div className="text-lg font-bold font-mono text-white">
                {uploadsToday} / {dailyLimit}
              </div>
            </div>
            <span className="text-[10px] text-slate-400 font-mono">{todayDate || "Today"}</span>
          </div>

          <div className="rounded-xl border border-white/10 bg-slate-950/60 px-3.5 py-2.5 flex flex-col items-start justify-between sm:flex-row sm:items-center">
            <div>
              <div className="text-[11px] text-slate-400">Today on YouTube</div>
              <div className="text-lg font-bold font-mono text-white">
                {todayOnYt} / {dailyLimit}
              </div>
            </div>
            <span className="text-[10px] text-emerald-300">On calendar</span>
          </div>

          <div className="rounded-xl border border-purple-500/25 bg-purple-500/5 px-3.5 py-2.5 flex flex-col items-start justify-between sm:flex-row sm:items-center">
            <div>
              <div className="text-[11px] text-purple-200">Tomorrow Ready</div>
              <div
                className={`text-lg font-bold font-mono ${
                  tomorrowReady >= dailyLimit ? "text-emerald-300" : "text-purple-300"
                }`}
              >
                {tomorrowReady} / {dailyLimit}
              </div>
            </div>
            <span className="text-[10px] text-purple-300 font-mono">{tomorrowDate || "Next day"}</span>
          </div>

          <div className="rounded-xl border border-white/10 bg-slate-950/60 px-3.5 py-2.5 flex flex-col items-start justify-between sm:flex-row sm:items-center">
            <div>
              <div className="text-[11px] text-slate-400">API Units Left</div>
              <div
                className={`text-lg font-bold font-mono ${
                  unitsLeft >= 1600 ? "text-emerald-300" : "text-amber-300"
                }`}
              >
                {unitsLeft.toLocaleString()}
              </div>
            </div>
            <span className="text-[10px] text-slate-400 font-mono">
              {extraPossible} upload{extraPossible === 1 ? "" : "s"}
            </span>
          </div>
        </div>

        {/* Live Auto-Pilot Activity Bar */}
        {isActiveRun && (
          <div className="rounded-xl border border-blue-500/30 bg-blue-500/10 px-3.5 py-2 flex flex-wrap items-center justify-between gap-2 text-xs text-blue-100">
            <div className="flex items-center gap-2 min-w-0">
              <span className="h-2 w-2 shrink-0 rounded-full bg-blue-400 animate-pulse" />
              <span className="font-semibold">
                Step {activity?.step_index || 1}/{activity?.total_steps || 5}:
              </span>
              <span className="truncate">{activity?.step_label || activity?.state}</span>
              {activity?.filename && (
                <span className="text-blue-300/80 truncate hidden sm:inline">· {activity.filename}</span>
              )}
            </div>
            <button
              type="button"
              onClick={async () => {
                await stopScheduler(platform);
                toast({ title: "Stop requested" });
                load();
              }}
              className="rounded-full bg-rose-500/25 px-2.5 py-0.5 text-[11px] font-semibold text-rose-200 hover:bg-rose-500/40"
            >
              Stop Active
            </button>
          </div>
        )}

        {/* Collapsible Auto-Pilot Settings Drawer */}
        {showSettings && loading && <p role="status" className="p-3 text-sm text-slate-400">Loading current settings…</p>}
        {showSettings && status && (
          <div className="rounded-xl border border-white/10 bg-slate-950/75 p-3.5 space-y-3">
            <div className="flex items-center gap-2 text-xs font-semibold text-purple-300">
              <Sparkles className="h-3.5 w-3.5" />
              <span>{isYt ? "YouTube 2D Auto-Pilot Settings" : "Instagram Reels Auto-Pilot Settings"}</span>
            </div>

            {isYt ? (
              <div className="grid grid-cols-2 sm:grid-cols-3 2xl:grid-cols-6 gap-2.5">
                <label className="space-y-1 text-[11px] text-slate-400">
                  <span>Target Channel</span>
                  <select
                    value={cfg.yt_target_channel || "youtube_2d"}
                    onChange={(e) => saveCfg({ yt_target_channel: e.target.value })}
                    className="w-full h-8 rounded-lg border border-white/10 bg-slate-900 px-2 text-xs text-white"
                  >
                    <option value="youtube_2d">Channel 2 (2D Studio)</option>
                    <option value="ig">Channel 1 (IG)</option>
                  </select>
                </label>
                <label className="space-y-1 text-[11px] text-slate-400">
                  <span>Language</span>
                  <select
                    value={cfg.yt_language || "telugu"}
                    onChange={(e) => saveCfg({ yt_language: e.target.value })}
                    className="w-full h-8 rounded-lg border border-white/10 bg-slate-900 px-2 text-xs text-white"
                  >
                    <option value="telugu">Telugu</option>
                    <option value="hindi">Hindi</option>
                    <option value="english">English</option>
                  </select>
                </label>
                <label className="space-y-1 text-[11px] text-slate-400">
                  <span>Caption Script</span>
                  <select
                    value={cfg.yt_caption_script || "native"}
                    onChange={(e) => saveCfg({ yt_caption_script: e.target.value })}
                    className="w-full h-8 rounded-lg border border-white/10 bg-slate-900 px-2 text-xs text-white"
                  >
                    <option value="native">Native Script</option>
                    <option value="romanized">Romanized</option>
                  </select>
                </label>
                <label className="space-y-1 text-[11px] text-slate-400">
                  <span>Narrator Tone</span>
                  <select
                    value={cfg.yt_tone || "satire"}
                    onChange={(e) => saveCfg({ yt_tone: e.target.value })}
                    className="w-full h-8 rounded-lg border border-white/10 bg-slate-900 px-2 text-xs text-white"
                  >
                    <option value="satire">Satire / Fun</option>
                    <option value="emotional">Emotional Story</option>
                    <option value="dramatic">Dramatic</option>
                  </select>
                </label>
                <label className="space-y-1 text-[11px] text-slate-400">
                  <span>Voice Profile</span>
                  <select
                    value={cfg.yt_voice_profile || "cute_female"}
                    onChange={(e) => saveCfg({ yt_voice_profile: e.target.value })}
                    className="w-full h-8 rounded-lg border border-white/10 bg-slate-900 px-2 text-xs text-white"
                  >
                    <option value="cute_female">Cute Female</option>
                    <option value="warm_female">Warm Female</option>
                    <option value="male">Male</option>
                  </select>
                </label>
                <label className="space-y-1 text-[11px] text-slate-400">
                  <span>Per Day</span>
                  <input
                    type="number"
                    min={1}
                    max={20}
                    value={dailyLimit}
                    onChange={(e) => saveCfg({ yt_per_day: Math.max(1, Math.min(20, Number(e.target.value) || 5)) })}
                    className="w-full h-8 rounded-lg border border-white/10 bg-slate-900 px-2 text-xs text-white"
                  />
                </label>
              </div>
            ) : (
              <div className="grid grid-cols-2 sm:grid-cols-3 2xl:grid-cols-6 gap-2.5">
                <label className="space-y-1 text-[11px] text-slate-400">
                  <span>Target Channel</span>
                  <select
                    value={cfg.ig_target_channel || "ig"}
                    onChange={(e) => saveCfg({ ig_target_channel: e.target.value })}
                    className="w-full h-8 rounded-lg border border-white/10 bg-slate-900 px-2 text-xs text-white"
                  >
                    <option value="ig">Channel 1 (IG)</option>
                    <option value="youtube_2d">Channel 2 (2D Studio)</option>
                  </select>
                </label>
                <label className="space-y-1 text-[11px] text-slate-400">
                  <span>IG Edit Style</span>
                  <select
                    value={cfg.ig_edit_style || "auto"}
                    onChange={(e) => saveCfg({ ig_edit_style: e.target.value })}
                    className="w-full h-8 rounded-lg border border-white/10 bg-slate-900 px-2 text-xs text-white"
                  >
                    <option value="edit_engine">Smart Director (No Gemini)</option>
                    <option value="kinetic_text">Kinetic Typography (Speech)</option>
                    <option value="auto">Auto (Beat Sync)</option>
                    <option value="auto_director">Auto Director</option>
                    <option value="scrapbook_freeze">Scrapbook Freeze (#1)</option>
                    <option value="depth_lyrics_tunnel">3D Depth Lyrics (#2)</option>
                    <option value="clean_minimal">Clean Minimal Only</option>
                    <option value="luxury_fashion">Luxury Fashion</option>
                    <option value="orbit_3d">3D Gallery</option>
                    <option value="music_video">Music Video</option>
                  </select>
                </label>
                <label className="space-y-1 text-[11px] text-slate-400">
                  <span>AI Vibe</span>
                  <select
                    value={cfg.vibe || "auto"}
                    onChange={(e) => saveCfg({ vibe: e.target.value })}
                    className="w-full h-8 rounded-lg border border-white/10 bg-slate-900 px-2 text-xs text-white"
                  >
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
                  <select
                    value={cfg.caption_style || "auto"}
                    onChange={(e) => saveCfg({ caption_style: e.target.value })}
                    className="w-full h-8 rounded-lg border border-white/10 bg-slate-900 px-2 text-xs text-white"
                  >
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
                {Boolean(cfg.enable_captions) && (
                  <label className="space-y-1 text-[11px] text-slate-400">
                    <span>Caption Script</span>
                    <select
                      value={cfg.caption_mode || "english"}
                      onChange={(e) => saveCfg({ caption_mode: e.target.value })}
                      className="w-full h-8 rounded-lg border border-white/10 bg-slate-900 px-2 text-xs text-white"
                    >
                      <option value="english">English</option>
                      <option value="romanized">Romanized</option>
                      <option value="native">Native</option>
                    </select>
                  </label>
                )}
                <label className="space-y-1 text-[11px] text-slate-400">
                  <span>Per Day</span>
                  <input
                    type="number"
                    min={1}
                    max={20}
                    value={dailyLimit}
                    onChange={(e) => saveCfg({ ig_per_day: Math.max(1, Math.min(20, Number(e.target.value) || 5)) })}
                    className="w-full h-8 rounded-lg border border-white/10 bg-slate-900 px-2 text-xs text-white"
                  />
                </label>
                <label className="space-y-1 text-[11px] text-slate-400">
                  <span>API Daily Limit</span>
                  <input
                    type="number"
                    step={1600}
                    min={1600}
                    max={200000}
                    value={cfg.yt_api_daily_units ?? 10000}
                    onChange={(e) => saveCfg({ yt_api_daily_units: Number(e.target.value) || 10000 })}
                    className="w-full h-8 rounded-lg border border-white/10 bg-slate-900 px-2 text-xs text-white"
                  />
                </label>
              </div>
            )}

            <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5 pt-2 border-t border-white/10">
              <label className="space-y-1 text-[11px] text-slate-400">
                <span>Time slots · Press Enter to save</span>
                <input
                  type="text"
                  value={timeSlotsText}
                  onFocus={() => setEditingSlots(true)}
                  onChange={(e) => setTimeSlotsText(e.target.value)}
                  onBlur={() => {
                    setEditingSlots(false);
                    if (timeSlotsText.trim() !== serverSlotsJoined.trim()) {
                      commitTimeSlots(timeSlotsText);
                    }
                  }}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") {
                      e.preventDefault();
                      setEditingSlots(false);
                      commitTimeSlots(timeSlotsText);
                    }
                  }}
                  placeholder="06:00, 09:30, 13:00, 17:00, 20:30"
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
                <select
                  value={cfg.safety_strictness || "balanced"}
                  onChange={(e) => saveCfg({ safety_strictness: e.target.value })}
                  className="w-full h-8 rounded-lg border border-white/10 bg-slate-900 px-2 text-xs text-white"
                >
                  <option value="relaxed">Relaxed</option>
                  <option value="balanced">Balanced</option>
                  <option value="strict">Strict</option>
                </select>
              </label>
            </div>

            <div className="flex flex-wrap items-center gap-x-4 gap-y-2 pt-2 border-t border-white/10 text-xs text-slate-300">
              {!isYt && (
                <>
                  <label className="inline-flex items-center gap-1.5 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={cfg.enable_ai_fx ?? true}
                      onChange={(e) => saveCfg({ enable_ai_fx: e.target.checked })}
                    />
                    Beat sync (original music and length)
                  </label>
                  <label className="inline-flex items-center gap-1.5 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={cfg.enable_captions ?? false}
                      onChange={(e) => saveCfg({ enable_captions: e.target.checked })}
                    />
                    AI Captions
                  </label>
                  <label className="inline-flex items-center gap-1.5 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={cfg.subscribe_cta ?? true}
                      onChange={(e) => saveCfg({ subscribe_cta: e.target.checked })}
                    />
                    Subscribe CTA
                  </label>
                  <label className="inline-flex items-center gap-1.5 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={cfg.ig_mirror_flip ?? false}
                      onChange={(e) => saveCfg({ ig_mirror_flip: e.target.checked })}
                    />
                    Mirror Flip
                  </label>
                </>
              )}
              <label className="inline-flex items-center gap-1.5 cursor-pointer">
                <input
                  type="checkbox"
                  checked={cfg.enable_safety_filter ?? true}
                  onChange={(e) => saveCfg({ enable_safety_filter: e.target.checked })}
                />
                Safety Filter
              </label>
              <label
                className="inline-flex items-center gap-1.5 cursor-pointer text-purple-200 font-medium"
                title="Plan waiting videos starting with tomorrow’s configured time slots."
              >
                <input
                  type="checkbox"
                  checked={scheduleForTomorrow}
                  onChange={(e) => saveCfg({ schedule_for_tomorrow: e.target.checked })}
                />
                Schedule for Tomorrow (Next-Day Mode)
              </label>
              <label className="inline-flex items-center gap-1.5 cursor-pointer">
                <input
                  type="checkbox"
                  checked={Boolean(cfg.preupload_extra_on_quota ?? false)}
                  onChange={(e) => saveCfg({ preupload_extra_on_quota: e.target.checked })}
                />
                Use Extra Quota (+2 Ahead)
              </label>
            </div>
          </div>
        )}
      </div>

      {/* Unified Segmented Tabs: Queues | Needs Review | Failed */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="inline-flex rounded-xl border border-white/10 bg-slate-900/80 p-1 gap-1">
          <button
            type="button"
            onClick={() => setActiveTab("queues")}
            className={`rounded-lg px-3.5 py-1.5 text-xs font-semibold transition ${
              activeTab === "queues" ? "bg-white text-slate-950" : "text-slate-300 hover:text-white"
            }`}
          >
            Waiting ({waiting.length}) &amp; Scheduled ({scheduled.length})
          </button>
          <button
            type="button"
            onClick={() => setActiveTab("review")}
            className={`rounded-lg px-3.5 py-1.5 text-xs font-semibold transition ${
              activeTab === "review"
                ? "bg-amber-400 text-slate-950"
                : reviewTotal > 0
                ? "text-amber-300 hover:bg-amber-500/10"
                : "text-slate-300 hover:text-white"
            }`}
          >
            Needs Review ({reviewTotal})
          </button>
          <button
            type="button"
            onClick={() => setActiveTab("failed")}
            className={`rounded-lg px-3.5 py-1.5 text-xs font-semibold transition ${
              activeTab === "failed"
                ? "bg-rose-500 text-white"
                : failed.length > 0
                ? "text-rose-300 hover:bg-rose-500/10"
                : "text-slate-300 hover:text-white"
            }`}
          >
            Failed ({failed.length})
          </button>
        </div>

        <span className="text-[11px] text-slate-400">
          Slots: <span className="font-mono text-slate-200">{(cfg.time_slots || []).join(" · ")}</span>
        </span>
      </div>

      {/* Workspace Body */}
      {loading ? (
        <div className="glass-card rounded-2xl p-8 text-center text-xs text-slate-400">
          Loading schedule queue...
        </div>
      ) : activeTab === "queues" ? (
        <div className="grid grid-cols-1 xl:grid-cols-2 gap-4 items-start">
          {/* LEFT: WAITING QUEUE */}
          <section className="glass-card rounded-2xl p-4 space-y-3">
            <div className="flex items-center justify-between pb-2 border-b border-white/10">
              <h2 className="text-sm font-semibold text-white">
                Waiting Queue ({waiting.length})
              </h2>
              <span className="text-[11px] text-slate-400">Grouped by publish day</span>
            </div>

            {waiting.length === 0 ? (
              <div className="rounded-xl border border-dashed border-white/10 p-6 text-center space-y-1">
                <p className="text-xs font-medium text-slate-300">No waiting videos in queue</p>
                <p className="text-[11px] text-slate-500">
                  Import or scrape videos in Library and enable Auto-Pilot to auto-queue them here.
                </p>
              </div>
            ) : (
              <div className="space-y-3 max-h-[64vh] overflow-y-auto pr-1">
                {waitingGroups.map(([day, items]) => {
                  const lbl = dayLabel(day);
                  return (
                    <div key={day} className="space-y-1.5">
                      <div className="sticky top-0 z-10 flex items-center justify-between rounded-lg bg-slate-950/90 px-2.5 py-1 text-[11px] font-semibold backdrop-blur">
                        <span className={lbl.tone}>{lbl.text}</span>
                        <span className="font-mono text-slate-400">{items.length} video{items.length === 1 ? "" : "s"}</span>
                      </div>
                      {items.map((item) => {
                        const timePart = (item.publish_at_local || "").split(" ")[1] || "—";
                        const lib = libById.get(item.library_item_id);
                        return (
                          <div
                            key={item.id} id={"queue-"+item.id}
                            data-selected={highlight==="queue-"+item.id}
                            className="scroll-mt-24 data-[selected=true]:border-purple-400 data-[selected=true]:bg-purple-500/15 rounded-xl border border-white/10 bg-slate-950/60 px-3 py-2 flex items-center justify-between gap-2.5 hover:border-white/20 transition"
                          >
                            <div className="flex items-center gap-2.5 min-w-0">
                              <span className="shrink-0 rounded-md bg-purple-500/15 border border-purple-400/25 px-2 py-0.5 text-[11px] font-mono font-semibold text-purple-200">
                                {timePart}
                              </span>
                              {lib?.thumbnail_url && <img alt="" loading="lazy" src={API_BASE+lib.thumbnail_url} className="hidden h-12 w-9 shrink-0 rounded-md object-cover object-top sm:block"/>}
                              <div className="min-w-0">
                                <p className="text-xs font-medium text-white truncate">
                                  {item.title || lib?.title || (item.ig_username && (isYt ? item.ig_username : "@"+item.ig_username.replace(/^@/,""))) || lib?.filename || item.library_item_id}
                                </p>
                                <div className="flex flex-wrap items-center gap-1.5 mt-0.5">
                                  <StatusBadge status={item.status} />
                                  {(item.selected_edit || lib?.selected_edit)?.cut_title && (
                                    <span
                                      title={(item.selected_edit || lib?.selected_edit)?.cut_summary || ""}
                                      className="rounded-full border border-emerald-400/35 bg-emerald-500/15 px-2 py-0.5 text-[10px] font-semibold text-emerald-200 truncate max-w-[180px]"
                                    >
                                      ✓ {(item.selected_edit || lib?.selected_edit)?.cut_title}
                                    </span>
                                  )}
                                </div>
                              </div>
                            </div>

                            <div className="flex items-center gap-1 shrink-0">
                              <button
                                type="button"
                                onClick={async () => {
                                  await moveScheduledItem(item.id, "up");
                                  load();
                                }}
                                className="rounded-lg bg-white/5 p-1 text-slate-300 hover:bg-white/15"
                                aria-label="Move earlier"
                                title="Move earlier"
                              >
                                <ArrowUp className="h-3 w-3" />
                              </button>
                              <button
                                type="button"
                                onClick={async () => {
                                  await moveScheduledItem(item.id, "down");
                                  load();
                                }}
                                className="rounded-lg bg-white/5 p-1 text-slate-300 hover:bg-white/15"
                                aria-label="Move later"
                                title="Move later"
                              >
                                <ArrowDown className="h-3 w-3" />
                              </button>
                              {!isYt && lib && (
                                <>
                                  <button
                                    type="button"
                                    disabled={Boolean(schedPreviewBusy)}
                                    onClick={async () => {
                                      setSchedPreviewBusy(item.id);
                                      try {
                                        const res = await previewEditLibraryItem(lib.id);
                                        const url = res.preview_url + (res.preview_url.includes("?") ? "&" : "?") + "t=" + Date.now();
                                        setSchedPreview({ item: lib, response: res, url });
                                      } catch (error) {
                                        toast({
                                          title: "Preview failed",
                                          description: error instanceof Error ? error.message : "Could not render preview.",
                                          variant: "destructive",
                                        });
                                      } finally {
                                        setSchedPreviewBusy(null);
                                      }
                                    }}
                                    className="inline-flex items-center gap-1 rounded-full bg-white/10 px-2.5 py-1 text-[10px] font-medium text-slate-200 hover:bg-white/20 disabled:opacity-60"
                                    title="Preview exact scheduled edit"
                                  >
                                    <Eye className="h-3 w-3" />
                                    {schedPreviewBusy === item.id ? "Rendering..." : "Preview"}
                                  </button>
                                  <button
                                    type="button"
                                    disabled={Boolean(schedPreviewBusy)}
                                    onClick={async () => {
                                      setSchedPreviewBusy("3-" + item.id);
                                      try {
                                        const cuts = await creativePreviews(lib.id, true);
                                        if (!cuts.length) throw new Error("Could not generate 3 edits.");
                                        const lockedStyle = (item.selected_edit || lib.selected_edit)?.style;
                                        const idx = Math.max(0, cuts.findIndex((c) => c.applied_style === lockedStyle));
                                        setSchedPreview({ item: lib, response: cuts[idx], url: cuts[idx].preview_url, cuts, index: idx });
                                      } catch (error) {
                                        toast({
                                          title: "3 edits failed",
                                          description: error instanceof Error ? error.message : "Could not render 3 edits.",
                                          variant: "destructive",
                                        });
                                      } finally {
                                        setSchedPreviewBusy(null);
                                      }
                                    }}
                                    className="rounded-full bg-cyan-300/15 px-2.5 py-1 text-[10px] font-semibold text-cyan-100 hover:bg-cyan-300/25 disabled:opacity-60"
                                    title="Compare 3 tailored edits and lock one for this scheduled slot"
                                  >
                                    {schedPreviewBusy === "3-" + item.id ? "Preparing..." : "3 edits"}
                                  </button>
                                </>
                              )}
                              <button
                                type="button"
                                onClick={async () => {
                                  await runScheduledItemNow(item.id);
                                  toast({ title: "Upload started now" });
                                  load();
                                }}
                                className="rounded-full bg-white px-2.5 py-1 text-[10px] font-semibold text-slate-950 hover:bg-slate-200"
                              >
                                Upload Now
                              </button>
                              <button
                                type="button"
                                onClick={() => setCancelTarget(item)}
                                className="rounded-lg p-1 text-slate-400 hover:bg-rose-500/20 hover:text-rose-300"
                                aria-label="Remove item"
                                title="Delete from queue & disk"
                              >
                                <Trash2 className="h-3.5 w-3.5" />
                              </button>
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  );
                })}
              </div>
            )}
          </section>

          {/* RIGHT: SCHEDULED ON YOUTUBE */}
          <section id="uploaded" className="glass-card scroll-mt-24 rounded-2xl p-4 space-y-3">
            <div className="flex items-center justify-between pb-2 border-b border-white/10">
              <h2 className="text-sm font-semibold text-white">
                Scheduled on YouTube ({scheduled.length})
              </h2>
              <span className="text-[11px] text-emerald-300">Uploaded &amp; locked in</span>
            </div>

            {scheduled.length === 0 ? (
              <div className="rounded-xl border border-dashed border-white/10 p-6 text-center text-xs text-slate-400">
                No videos uploaded &amp; scheduled on YouTube yet.
              </div>
            ) : (
              <div className="space-y-3 max-h-[64vh] overflow-y-auto pr-1">
                {scheduledGroups.map(([day, items]) => {
                  const lbl = dayLabel(day);
                  const sortedItems = [...items].sort((a, b) =>
                    (a.publish_at_local || "").localeCompare(b.publish_at_local || "")
                  );
                  return (
                    <div key={day} className="space-y-1.5">
                      <div className="sticky top-0 z-10 flex items-center justify-between rounded-lg bg-slate-950/90 px-2.5 py-1 text-[11px] font-semibold backdrop-blur">
                        <span className={lbl.tone}>{lbl.text}</span>
                        <span className="font-mono text-slate-400">{sortedItems.length} scheduled</span>
                      </div>
                      {sortedItems.map((item) => {
                        const timePart = (item.publish_at_local || "").split(" ")[1] || "—";
                        const reschedOpen = reschedOpenId === item.id;
                        return (
                          <div
                            key={item.id}
                            className="rounded-xl border border-white/10 bg-slate-950/60 px-3 py-2 space-y-2 hover:border-white/20 transition"
                          >
                            <div className="flex items-center justify-between gap-2">
                              <div className="flex items-center gap-2.5 min-w-0">
                                <span className="shrink-0 rounded-md bg-emerald-500/15 border border-emerald-400/25 px-2 py-0.5 text-[11px] font-mono font-semibold text-emerald-200">
                                  {timePart}
                                </span>
                                <div className="min-w-0">
                                  <p className="text-xs font-medium text-white truncate">
                                    {item.title || item.library_item_id}
                                  </p>
                                  <p className="text-[10px] text-slate-400">
                                    {item.uploaded_at_local ? `Uploaded ${item.uploaded_at_local}` : "Scheduled"}
                                  </p>
                                </div>
                              </div>

                              <div className="flex items-center gap-1 shrink-0">
                                {item.youtube_url && (
                                  <a
                                    href={item.youtube_url}
                                    target="_blank"
                                    rel="noreferrer"
                                    className="rounded-lg bg-white/5 p-1 text-slate-300 hover:bg-white/15 hover:text-white"
                                    title="Open on YouTube"
                                  >
                                    <ExternalLink className="h-3.5 w-3.5" />
                                  </a>
                                )}
                                <button
                                  type="button"
                                  onClick={() =>
                                    setReschedOpenId(reschedOpen ? null : item.id)
                                  }
                                  className="rounded-full bg-white/10 px-2.5 py-1 text-[10px] font-medium text-slate-200 hover:bg-white/20"
                                >
                                  Reschedule
                                </button>
                                <button
                                  type="button"
                                  onClick={() => setCancelTarget(item)}
                                  className="rounded-lg p-1 text-slate-400 hover:bg-rose-500/20 hover:text-rose-300"
                                  aria-label="Delete item"
                                  title="Delete from queue & local disk"
                                >
                                  <Trash2 className="h-3.5 w-3.5" />
                                </button>
                              </div>
                            </div>

                            {reschedOpen && (
                              <div className="flex flex-wrap items-center gap-2 pt-1.5 border-t border-white/10">
                                <input
                                  type="datetime-local"
                                  value={reschedValues[item.id] || ""}
                                  onChange={(e) =>
                                    setReschedValues({ ...reschedValues, [item.id]: e.target.value })
                                  }
                                  className="rounded-lg border border-white/10 bg-slate-900 px-2 py-1 text-[11px] text-white"
                                />
                                <button
                                  type="button"
                                  onClick={async () => {
                                    if (!reschedValues[item.id]) return;
                                    try {
                                      await rescheduleItem(item.id, reschedValues[item.id]);
                                      toast({ title: "Rescheduled on YouTube" });
                                      setReschedOpenId(null);
                                      load();
                                    } catch (err) {
                                      toast({
                                        title: "Reschedule failed",
                                        description: err instanceof Error ? err.message : "Error",
                                        variant: "destructive",
                                      });
                                    }
                                  }}
                                  className="rounded-full bg-purple-600 px-3 py-1 text-[11px] font-semibold text-white hover:bg-purple-500"
                                >
                                  Save Time
                                </button>
                              </div>
                            )}
                          </div>
                        );
                      })}
                    </div>
                  );
                })}
              </div>
            )}
          </section>
        </div>
      ) : activeTab === "review" ? (
        <div className="space-y-4">
          {studioReviewJobs.length > 0 && (
            <section className="glass-card rounded-2xl p-4 space-y-2.5">
              <h2 className="text-sm font-semibold text-amber-300">
                Studio Drafts Ready for Approval ({studioReviewJobs.length})
              </h2>
              <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
                {studioReviewJobs.map((j) => (
                  <div
                    key={j.id}
                    className="rounded-xl border border-amber-500/20 bg-slate-950/60 px-3 py-2.5 flex items-center justify-between gap-2"
                  >
                    <p className="text-xs font-medium text-white truncate">
                      {j.metadata?.final_title || j.metadata?.ai_title || j.instagram_url}
                    </p>
                    <Link
                      href="/upload"
                      className="shrink-0 rounded-full bg-purple-600 px-3 py-1 text-[11px] font-semibold text-white hover:bg-purple-500"
                    >
                      Open Studio
                    </Link>
                  </div>
                ))}
              </div>
            </section>
          )}

          <section className="glass-card rounded-2xl p-4 space-y-3">
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-semibold text-white flex items-center gap-2">
                <ShieldAlert className="h-4 w-4 text-amber-400" />
                Safety Review ({safetyReviewItems.length})
              </h2>
              <span className="text-[11px] text-slate-400">
                Approve to re-queue into tomorrow&apos;s schedule, or reject to delete.
              </span>
            </div>

            {safetyReviewItems.length === 0 ? (
              <div className="rounded-xl border border-emerald-500/20 bg-emerald-500/5 p-6 text-center text-xs text-emerald-200">
                All clear — no videos flagged for safety review.
              </div>
            ) : (
              <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5 gap-3">
                {safetyReviewItems.map((item) => (
                  <div
                    key={item.libId}
                    className="rounded-xl border border-amber-500/25 bg-slate-950/70 p-2.5 flex flex-col gap-2"
                  >
                    {item.mediaUrl && (
                      <div className="w-full rounded-lg overflow-hidden bg-black aspect-[9/16]">
                        <video
                          src={`${API_BASE}${item.mediaUrl}`}
                          poster={item.thumbUrl ? `${API_BASE}${item.thumbUrl}` : undefined}
                          preload="metadata"
                          controls
                          playsInline
                          className="w-full h-full object-cover"
                        />
                      </div>
                    )}
                    <div className="min-w-0 space-y-0.5">
                      <p className="text-xs font-medium text-white truncate">{item.title}</p>
                      <p className="text-[10px] text-amber-300 line-clamp-2">{item.reason}</p>
                    </div>
                    <div className="flex items-center gap-1.5 pt-1 mt-auto">
                      <button
                        type="button"
                        onClick={async () => {
                          await safetyDecision(item.libId, "approve");
                          toast({ title: "Approved & re-queued" });
                          load();
                        }}
                        className="flex-1 inline-flex items-center justify-center gap-1 rounded-lg bg-emerald-500 py-1.5 text-[11px] font-semibold text-slate-950 hover:bg-emerald-400"
                      >
                        <CheckCircle2 className="h-3 w-3" /> Approve
                      </button>
                      <button
                        type="button"
                        onClick={async () => {
                          await safetyDecision(item.libId, "reject");
                          toast({ title: "Rejected & deleted" });
                          load();
                        }}
                        className="flex-1 inline-flex items-center justify-center gap-1 rounded-lg bg-rose-500/20 py-1.5 text-[11px] font-semibold text-rose-200 hover:bg-rose-500/30"
                      >
                        <XCircle className="h-3 w-3" /> Reject
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </section>
        </div>
      ) : (
        <section className="glass-card rounded-2xl p-4 space-y-3">
          <h2 className="text-sm font-semibold text-rose-300">Failed Uploads ({failed.length})</h2>
          {failed.length === 0 ? (
            <div className="rounded-xl border border-emerald-500/20 bg-emerald-500/5 p-6 text-center text-xs text-emerald-200">
              No failed scheduled uploads.
            </div>
          ) : (
            <div className="space-y-2">
              {failed.map((f) => (
                <div
                  key={f.id}
                  className="rounded-xl border border-rose-500/25 bg-slate-950/60 px-3.5 py-2.5 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2"
                >
                  <div className="min-w-0 space-y-0.5">
                    <p className="text-xs font-semibold text-white truncate">
                      {f.title || f.library_item_id || f.id}
                    </p>
                    <p className="text-[11px] text-rose-300">{f.error || "Upload failed"}</p>
                  </div>
                  <div className="flex items-center gap-2 shrink-0">
                    <button
                      type="button"
                      onClick={async () => {
                        await retryScheduledItem(f.id);
                        toast({ title: "Queued for retry" });
                        load();
                      }}
                      className="inline-flex items-center gap-1 rounded-full bg-amber-500/20 px-3 py-1 text-xs font-medium text-amber-200 hover:bg-amber-500/30"
                    >
                      <RefreshCw className="h-3 w-3" /> Retry
                    </button>
                    <button
                      type="button"
                      onClick={() => setCancelTarget(f)}
                      className="inline-flex items-center gap-1 rounded-full border border-white/15 px-3 py-1 text-xs text-slate-300 hover:bg-rose-500/15 hover:text-rose-200"
                    >
                      <Trash2 className="h-3 w-3" /> Delete
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </section>
      )}

      {schedPreview && (
        <PreviewPlayer
          preview={schedPreview}
          onClose={() => setSchedPreview(null)}
          onSelectEdit={() => {
            void load();
          }}
        />
      )}

      <ConfirmDialog
        open={Boolean(cancelTarget)}
        title="Remove from schedule?"
        description={`Remove "${cancelTarget?.title || cancelTarget?.library_item_id || ""}" from the queue and delete its local file?`}
        confirmLabel="Remove"
        destructive
        onCancel={() => setCancelTarget(null)}
        onConfirm={async () => {
          if (!cancelTarget) return;
          await cancelScheduledItem(cancelTarget.id);
          toast({ title: "Removed from schedule" });
          setCancelTarget(null);
          load();
        }}
      />
    </div>
  );
}
