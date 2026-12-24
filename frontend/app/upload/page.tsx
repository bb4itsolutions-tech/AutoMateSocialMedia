"use client";

import * as React from "react";
import {
  Upload,
  CheckCircle2,
  Trash2,
  ExternalLink,
  Wand2,
  Subtitles,
  Mic2,
  RefreshCw,
  Gauge,
  Type,
  Sparkles,
  Bell,
  Square,
  RotateCcw,
  Instagram,
  Youtube,
  FileText,
} from "lucide-react";
import {
  API_BASE,
  aiEditJob,
  getSchedulerStatus,
  batchCreateJobs,
  captionsJob,
  confirmJob,
  createJob,
  deleteJob,
  getGeminiQuota,
  getJobs,
  narrateJob,
  narrateScriptJob,
  overlayJob,
  regenerateJobMetadata,
  reopenJob,
  sendLibraryToJob,
  speedJob,
  stopJob,
  subscribeCtaJob,
  suggestHookJob,
  uploadLocalToLibrary,
  type GeminiQuotaStatus,
  type Job,
} from "@/lib/api";
import { GeminiQuotaCard } from "@/components/gemini-quota-card";
import { useToast } from "@/hooks/use-toast";

export default function UploadStudioPage() {
  const { toast } = useToast();
  const [tab, setTab] = React.useState<"ig" | "youtube_2d">("ig");
  const [urlText, setUrlText] = React.useState("");
  const [jobs, setJobs] = React.useState<Job[]>([]);
  const [busy, setBusy] = React.useState(false);
  const [uploadingLocal, setUploadingLocal] = React.useState(false);
  const [busyLabel, setBusyLabel] = React.useState<Record<string, string>>({});
  const actionBusy = Object.keys(busyLabel).find((k) => busyLabel[k]) || null;

  // Per-job metadata drafts
  const [drafts, setDrafts] = React.useState<
    Record<string, { title: string; description: string; tags: string; banner: string; subscribeText: string }>
  >({});

  // IG-specific controls
  const [igVibe, setIgVibe] = React.useState("auto");
  const [director, setDirector] = React.useState(false);
  React.useEffect(() => {
    getSchedulerStatus().then(({config}) => setDirector(config.ig_edit_style === "auto_director" && config.enable_ai_fx)).catch(() => {});
  }, []);
  const [igCapMode, setIgCapMode] = React.useState("romanized");
  const [igCapStyle, setIgCapStyle] = React.useState("hormozi");

  // YouTube 2D (Ghibli Telugu) controls
  const [ytLang, setYtLang] = React.useState("telugu");
  const [geminiQuota, setGeminiQuota] = React.useState<GeminiQuotaStatus | null>(null);
  const [refreshingQuota, setRefreshingQuota] = React.useState(false);

  const refreshGeminiQuota = React.useCallback(async (clearCooldowns = false) => {
    if (clearCooldowns) setRefreshingQuota(true);
    try {
      const q = await getGeminiQuota(clearCooldowns);
      setGeminiQuota(q);
    } catch {
      // ignore transient quota load errors
    } finally {
      if (clearCooldowns) setRefreshingQuota(false);
    }
  }, []);

  React.useEffect(() => {
    void refreshGeminiQuota();
    const onFocus = () => void refreshGeminiQuota();
    window.addEventListener("focus", onFocus);
    return () => window.removeEventListener("focus", onFocus);
  }, [refreshGeminiQuota, tab]);
  const [ytCapScript, setYtCapScript] = React.useState("native");
  const [ytTone, setYtTone] = React.useState("satire");
  const [ytVoice, setYtVoice] = React.useState("cute_female");
  const [ytShowProgress, setYtShowProgress] = React.useState(true);
  const [ytIncludeCaps, setYtIncludeCaps] = React.useState(true);
  const [ytIncludeSub, setYtIncludeSub] = React.useState(true);
  const [ytRate, setYtRate] = React.useState(5);
  const [ytPitch, setYtPitch] = React.useState(2);
  const [ytVolumeDb, setYtVolumeDb] = React.useState(3);
  const [ytCuteness, setYtCuteness] = React.useState(20);
  const [ytAllowEdgeFallback, setYtAllowEdgeFallback] = React.useState(false);
  const [ytUseWhisperSync, setYtUseWhisperSync] = React.useState(true);
  const [igShowCaptions, setIgShowCaptions] = React.useState(false);
  const [scriptsByJob, setScriptsByJob] = React.useState<Record<string, any[]>>({});
  const [scriptMetaByJob, setScriptMetaByJob] = React.useState<Record<string, { duration?: number; music_mood?: string; music_bpm?: number; thumbnail_timestamp?: number; series_context?: string }>>({});
  const [jobTabMap, setJobTabMap] = React.useState<Record<string, "ig" | "youtube_2d">>({});

  React.useEffect(() => {
    try {
      const saved = localStorage.getItem("insta2tube_studio_job_tabs");
      if (saved) setJobTabMap(JSON.parse(saved));
    } catch {
      // ignore
    }
  }, []);

  const assignJobsToTab = (ids: string[], targetTab: "ig" | "youtube_2d") => {
    setJobTabMap((prev) => {
      const next = { ...prev };
      for (const id of ids) next[id] = targetTab;
      try {
        localStorage.setItem("insta2tube_studio_job_tabs", JSON.stringify(next));
      } catch {
        // ignore
      }
      return next;
    });
  };

  const getJobTab = (j: Job): "ig" | "youtube_2d" => {
    if (jobTabMap[j.id]) return jobTabMap[j.id];
    const url = (j.instagram_url || "").toLowerCase();
    const cap = (j.metadata?.ig_caption || "").toLowerCase();
    if (
      url.includes("youtube.com") ||
      url.includes("youtu.be") ||
      cap.includes("[narration language:") ||
      cap.includes("[2d narrated")
    ) {
      return "youtube_2d";
    }
    return "ig";
  };

  const statusPct = (status: string): number => {
    const map: Record<string, number> = {
      queued: 10,
      downloading: 35,
      generating: 65,
      generating_metadata: 65,
      reviewing: 85,
      awaiting_confirmation: 85,
      uploading: 95,
      completed: 100,
    };
    return map[status] ?? 0;
  };

  const load = React.useCallback(async () => {
    try {
      const list = await getJobs();
      setJobs(list);
      setDrafts((prev) => {
        const next = { ...prev };
        for (const j of list) {
          const jTitle = j.metadata?.final_title || j.metadata?.ai_title || j.ai_title || "";
          const jDesc = j.metadata?.final_description || j.metadata?.ai_description || j.ai_description || "";
          const rawTags = j.metadata?.final_tags || j.metadata?.ai_tags || (Array.isArray(j.ai_tags) ? j.ai_tags.join(", ") : "");
          if (!next[j.id]) {
            next[j.id] = {
              title: jTitle,
              description: jDesc,
              tags: rawTags,
              banner: "",
              subscribeText: "Subscribe for more",
            };
          } else {
            if (!next[j.id].title && jTitle) next[j.id].title = jTitle;
            if (!next[j.id].description && jDesc) next[j.id].description = jDesc;
            if (!next[j.id].tags && rawTags) next[j.id].tags = rawTags;
          }
        }
        return next;
      });
    } catch {
      // ignore
    }
  }, []);

  React.useEffect(() => {
    load();
    const timer = setInterval(load, 4000);
    return () => clearInterval(timer);
  }, [load]);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    const lines = urlText.split(/\r?\n/).map((u) => u.trim()).filter(Boolean);
    if (!lines.length) return;
    setBusy(true);
    try {
      if (lines.length === 1) {
        const created = await createJob(lines[0]);
        if (created?.id) assignJobsToTab([created.id], tab);
      } else {
        const createdList = await batchCreateJobs(lines);
        assignJobsToTab(
          (createdList || []).map((c) => c.id).filter(Boolean),
          tab
        );
      }
      setUrlText("");
      toast({
        title: lines.length === 1 ? "Download & AI Generation Started" : `${lines.length} Videos Queued`,
      });
      load();
    } catch (err) {
      toast({ title: "Failed", description: err instanceof Error ? err.message : "Error", variant: "destructive" });
    } finally {
      setBusy(false);
    }
  }

  async function runAction(jobId: string, label: string, fn: () => Promise<any>) {
    setBusyLabel((prev) => ({ ...prev, [jobId]: `${label}...` }));
    try {
      await fn();
      toast({ title: label });
      await load();
    } catch (err) {
      toast({ title: `${label} failed`, description: err instanceof Error ? err.message : "Error", variant: "destructive" });
    } finally {
      setBusyLabel((prev) => {
        const next = { ...prev };
        delete next[jobId];
        return next;
      });
    }
  }

  async function handleRegenerate(jobId: string, langOverride?: string) {
    setBusyLabel((prev) => ({ ...prev, [jobId]: langOverride ? `Generating ${langOverride} metadata...` : "Regenerating metadata..." }));
    try {
      const res = await regenerateJobMetadata(jobId, langOverride);
      const updated = res?.job;
      const meta = updated?.metadata;
      if (meta) {
        setDrafts((prev) => ({
          ...prev,
          [jobId]: {
            ...(prev[jobId] || { banner: "", subscribeText: "Subscribe for more" }),
            title: meta.ai_title || prev[jobId]?.title || "",
            description: meta.ai_description || prev[jobId]?.description || "",
            tags: meta.ai_tags || prev[jobId]?.tags || "",
            banner: res.hook_text || prev[jobId]?.banner || "",
          },
        }));
      }
      toast({ title: langOverride ? `${langOverride} metadata generated!` : "Metadata regenerated!" });
      await load();
    } catch (err) {
      toast({ title: "Metadata regeneration failed", description: err instanceof Error ? err.message : "Error", variant: "destructive" });
    } finally {
      setBusyLabel((prev) => {
        const next = { ...prev };
        delete next[jobId];
        return next;
      });
    }
  }

  const tabJobs = jobs.filter((j) => getJobTab(j) === tab);
  const activeJobs = tabJobs.filter((j) => j.status !== "completed");
  const uploadedJobs = tabJobs.filter((j) => j.status === "completed");
  const isYtTab = tab === "youtube_2d";

  const handleLocalUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    setUploadingLocal(true);
    try {
      const item = (await uploadLocalToLibrary(file, isYtTab ? "youtube" : "instagram")) as { id: string; filename?: string };
      const job = await sendLibraryToJob(item.id, isYtTab);
      assignJobsToTab([job.id], tab);
      toast({
        title: "Local video ready in Studio",
        description: item.filename || file.name,
      });
      await load();
    } catch (err) {
      toast({
        title: "Local upload failed",
        description: err instanceof Error ? err.message : "Could not upload video",
        variant: "destructive",
      });
    } finally {
      setUploadingLocal(false);
    }
  };

  return (
    <div className="w-full space-y-6">
      {/* Header + Separate IG / YouTube Tabs */}
      <div className="glass-card rounded-3xl p-6 space-y-4">
        <div className="flex flex-col lg:flex-row lg:items-center lg:justify-between gap-4">
          <div>
            <h1 className="page-title">Studio</h1>
            <p className="text-sm text-slate-400">
              {isYtTab
                ? "Create narrated stories with voice, captions and graphics for Channel 2."
                : "Edit Instagram Reels and prepare Shorts for Channel 1."}
            </p>
          </div>

          <div className="flex shrink-0 rounded-xl border border-white/10 bg-slate-950/70 p-1 self-start lg:self-auto">
            <button
              type="button"
              onClick={() => setTab("ig")}
              className={`inline-flex items-center gap-2 rounded-lg px-2.5 py-2 text-xs font-semibold transition ${
                !isYtTab ? "bg-white text-slate-950" : "text-slate-300 hover:text-white"
              }`}
            >
              <Instagram className="h-3.5 w-3.5 text-pink-500" /> Instagram Reels
            </button>
            <button
              type="button"
              onClick={() => setTab("youtube_2d")}
              className={`inline-flex items-center gap-2 rounded-lg px-2.5 py-2 text-xs font-semibold transition ${
                isYtTab ? "bg-white text-slate-950" : "text-slate-300 hover:text-white"
              }`}
            >
              <Youtube className="h-3.5 w-3.5 text-red-500" /> YouTube 2D
            </button>
          </div>
        </div>

        {/* Download & Generate Form */}
        <form onSubmit={handleSubmit} className="flex flex-col sm:flex-row gap-3 items-stretch sm:items-end">
          <textarea
            rows={2}
            value={urlText}
            onChange={(e) => setUrlText(e.target.value)}
            placeholder={
              isYtTab
                ? "Paste Reel/Video link(s) to download & edit for YouTube 2D (Telugu Ghibli)..."
                : "Paste Instagram Reel link(s) to download & generate metadata..."
            }
            className="flex-1 rounded-2xl border border-white/10 bg-slate-950/70 p-3 text-xs text-white"
            required
          />
          <div className="flex flex-wrap gap-2">
            <button
              type="submit"
              disabled={busy || uploadingLocal}
              className="inline-flex items-center justify-center gap-2 rounded-full bg-white px-6 h-10 text-xs font-semibold text-slate-950 hover:bg-slate-200 disabled:opacity-50"
            >
              <Upload className="h-3.5 w-3.5" /> {busy ? "Starting..." : "Download & Generate"}
            </button>
            <label className="inline-flex cursor-pointer items-center justify-center gap-2 rounded-full border border-white/15 bg-white/5 px-5 h-10 text-xs font-semibold text-white hover:bg-white/10">
              <Upload className="h-3.5 w-3.5 text-sky-400" />
              {uploadingLocal ? "Uploading..." : "Upload from Local"}
              <input
                type="file"
                accept="video/*"
                disabled={uploadingLocal || busy}
                onChange={handleLocalUpload}
                className="hidden"
              />
            </label>
          </div>
        </form>
      </div>

      {/* Active Studio Workspace */}
      <div className="space-y-4">
        {activeJobs.map((job) => {
          const videoName = job.video_path ? job.video_path.split(/[\\/]/).pop() : null;
          const videoSrc = videoName ? `${API_BASE}/videos/${job.id}/${videoName}` : null;
          const d = drafts[job.id] || {
            title: job.ai_title || "",
            description: job.ai_description || "",
            tags: (job.ai_tags || []).join(", "),
            banner: "",
            subscribeText: "Subscribe for more",
          };
          const updateDraft = (patch: Partial<typeof d>) =>
            setDrafts((prev) => ({ ...prev, [job.id]: { ...d, ...patch } }));
          const beats = scriptsByJob[job.id] || [];

          return (
            <div key={job.id} className="glass-card rounded-3xl p-6 space-y-5">
              {/* Top Progress Header */}
              <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3 pb-3 border-b border-white/10">
                <div className="min-w-0 flex-1 space-y-1">
                  <div className="text-sm font-semibold text-white truncate">
                    {d.title || job.instagram_url}
                  </div>
                  <div className="flex items-center gap-3 text-xs text-slate-400">
                    <span className="uppercase font-semibold text-purple-300">
                      {busyLabel[job.id] ? `EDITING · ${busyLabel[job.id]}` : job.status.replace(/_/g, " ")}
                    </span>
                    <span>{busyLabel[job.id] ? "Working..." : `${statusPct(job.status)}%`}</span>
                    {job.error_message && <span className="text-rose-300 truncate">· {job.error_message}</span>}
                  </div>
                  <div className="h-1.5 w-full rounded-full bg-slate-800 overflow-hidden">
                    <div
                      className={`h-full transition-all ${
                        busyLabel[job.id]
                          ? "w-full animate-pulse bg-gradient-to-r from-amber-400 via-purple-500 to-pink-500"
                          : "bg-gradient-to-r from-purple-500 to-emerald-400"
                      }`}
                      style={busyLabel[job.id] ? undefined : { width: `${Math.max(4, statusPct(job.status))}%` }}
                    />
                  </div>
                </div>

                <div className="flex items-center gap-2 shrink-0">
                  {["queued", "downloading", "generating_metadata", "uploading"].includes(job.status) && (
                    <button type="button" onClick={() => runAction(job.id, "Stopped", () => stopJob(job.id))} className="rounded-full bg-rose-500/20 px-3 py-1 text-xs text-rose-200">
                      <Square className="inline h-3 w-3 mr-1" /> Stop
                    </button>
                  )}
                  {["failed", "stopped"].includes(job.status) && (
                    <button type="button" onClick={() => runAction(job.id, "Reopened", () => reopenJob(job.id))} className="rounded-full bg-white/10 px-3 py-1 text-xs text-white">
                      <RotateCcw className="inline h-3 w-3 mr-1" /> Reopen
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={async () => { await deleteJob(job.id); load(); }}
                    className="rounded-lg p-1.5 text-slate-400 hover:bg-rose-500/20 hover:text-rose-300"
                    title="Delete job"
                  >
                    <Trash2 className="h-4 w-4" />
                  </button>
                </div>
              </div>

              {/* 4-Step Visual Pipeline Progress Card */}
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5">
                {[
                  {
                    step: 1,
                    label: "1. Download Video",
                    done: Boolean(job.video_path),
                    active: job.status === "queued" || job.status === "downloading",
                  },
                  {
                    step: 2,
                    label: isYtTab ? "2. Telugu Metadata" : "2. AI Metadata",
                    done: Boolean(d.title),
                    active: job.status === "generating" || job.status === "generating_metadata" || Boolean(busyLabel[job.id]?.includes("metadata")),
                  },
                  {
                    step: 3,
                    label: isYtTab ? "3. Script, Voice & Edits" : "3. AI FX & Captions",
                    done: Boolean(job.video_path && job.video_path.includes("edited_")),
                    active: Boolean(busyLabel[job.id] && !busyLabel[job.id].includes("metadata")),
                  },
                  {
                    step: 4,
                    label: isYtTab ? "4. Upload Channel 2" : "4. Upload Channel 1",
                    done: job.status === "completed",
                    active: job.status === "uploading",
                  },
                ].map((st) => (
                  <div
                    key={st.step}
                    className={`rounded-2xl border px-3.5 py-2.5 flex items-center justify-between gap-2 text-xs ${
                      st.active
                        ? "border-purple-400/50 bg-purple-500/15 text-purple-200 animate-pulse"
                        : st.done
                        ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-200"
                        : "border-white/10 bg-slate-950/50 text-slate-400"
                    }`}
                  >
                    <span className="font-semibold truncate">{st.label}</span>
                    <span className="text-[10px] font-bold shrink-0">
                      {st.active ? "RUNNING" : st.done ? "DONE ✓" : "READY"}
                    </span>
                  </div>
                ))}
              </div>

              {/* Video Preview + Full Studio Controls */}
              <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
                {videoSrc && (
                  <div className="lg:col-span-3">
                    <div className="aspect-[9/16] w-full rounded-2xl overflow-hidden bg-black border border-white/10">
                      <video key={job.video_path} src={videoSrc} controls className="w-full h-full object-contain" />
                    </div>
                  </div>
                )}

                <div className={`${videoSrc ? "lg:col-span-9" : "lg:col-span-12"} space-y-5`}>
                  {/* 1. Separate AI Edits Section */}
                  {job.video_path && !isYtTab && (
                    <div className="rounded-2xl border border-white/10 bg-slate-950/60 p-4 space-y-3">
                      {director ? (
                        <div className="space-y-3">
                          <p className="text-xs text-slate-300">Auto Director edits Instagram uploads from the original clip. It keeps the song and duration. Preview here to use the reviewed render.</p>
                          <button type="button" disabled={actionBusy === job.id}
                            onClick={() => runAction(job.id, "Auto Director edit ready", () => aiEditJob(job.id, {vibe:"auto",generate_thumbnail:true}))}
                            className="rounded-full bg-purple-600 px-4 py-2 text-xs font-semibold text-white">
                            Preview Auto Director
                          </button>
                        </div>
                      ) : <>
                      <div className="text-xs font-semibold text-pink-300">IG AI Edits (Effects, Captions, Banner, Subscribe)</div>
                      <div className="flex flex-wrap items-center gap-2">
                        <select aria-label="IG Vibe" value={igVibe} onChange={(e) => setIgVibe(e.target.value)} className="rounded-lg border border-white/10 bg-slate-900 px-2.5 py-1.5 text-xs text-white">
                          <option value="auto">Vibe: Auto</option>
                          <option value="ai_girl">AI Girl</option>
                          <option value="cinematic">Cinematic</option>
                          <option value="hype">Hype</option>
                          <option value="retro">Retro</option>
                          <option value="minimal">Minimal</option>
                        </select>
                        <button
                          type="button"
                          disabled={actionBusy === job.id}
                          onClick={() =>
                            runAction(job.id, "Beat-synced edit applied with original audio", () =>
                              aiEditJob(job.id, {
                                vibe: igVibe,
                                generate_thumbnail: true,
                                hook_text_override: d.banner?.trim() || undefined,
                                render_hook_banner: true,
                                subscribe_cta: true,
                                subscribe_text: d.subscribeText || "Subscribe for more",
                              })
                            )
                          }
                          className="inline-flex items-center gap-1.5 rounded-full bg-gradient-to-r from-purple-500 to-pink-500 px-4 py-1.5 text-xs font-semibold text-white hover:opacity-95 disabled:opacity-60"
                        >
                          <Wand2 className="h-3.5 w-3.5" /> Beat Sync + Banner + Subscribe
                        </button>

                        <label className="inline-flex items-center gap-1.5 text-[11px] text-slate-400 cursor-pointer">
                          <input
                            type="checkbox"
                            checked={igShowCaptions}
                            onChange={(e) => setIgShowCaptions(e.target.checked)}
                          />
                          Optional Captions
                        </label>
                      </div>

                      {igShowCaptions && (
                        <div className="flex flex-wrap items-center gap-2">
                          <select aria-label="IG Caption Mode" value={igCapMode} onChange={(e) => setIgCapMode(e.target.value)} className="rounded-lg border border-white/10 bg-slate-900 px-2.5 py-1.5 text-xs text-white">
                            <option value="english">English</option>
                            <option value="romanized">Romanized</option>
                            <option value="native">Native</option>
                          </select>
                          <select aria-label="IG Caption Style" value={igCapStyle} onChange={(e) => setIgCapStyle(e.target.value)} className="rounded-lg border border-white/10 bg-slate-900 px-2.5 py-1.5 text-xs text-white">
                            <option value="hormozi">Hormozi</option>
                            <option value="editorial">Editorial</option>
                            <option value="viral_box">Viral Box</option>
                            <option value="cyber_glow">Cyber Glow</option>
                            <option value="neon_pop">Neon Pop</option>
                          </select>
                          <button
                            type="button"
                            disabled={actionBusy === job.id}
                            onClick={() => runAction(job.id, "Pro Captions added", () => captionsJob(job.id, { caption_mode: igCapMode, caption_style: igCapStyle }))}
                            className="inline-flex items-center gap-1.5 rounded-full bg-white/10 px-3.5 py-1.5 text-xs font-semibold text-white"
                          >
                            <Subtitles className="h-3.5 w-3.5" /> Add Pro Captions
                          </button>
                        </div>
                      )}

                      <div className="flex flex-wrap items-center gap-2">
                        <input
                          type="text"
                          value={d.banner}
                          onChange={(e) => updateDraft({ banner: e.target.value })}
                          placeholder="Video Banner text (auto-generated if empty)..."
                          className="flex-1 min-w-[180px] rounded-full border border-white/10 bg-slate-900 px-3 py-1.5 text-xs text-white"
                        />
                        <button
                          type="button"
                          onClick={async () => {
                            const res = await suggestHookJob(job.id);
                            updateDraft({ banner: res.hook_text || "" });
                          }}
                          className="inline-flex items-center gap-1 rounded-full bg-white/10 px-3 py-1.5 text-xs text-white"
                        >
                          <Sparkles className="h-3 w-3" /> Suggest Hook
                        </button>
                        <input
                          type="text"
                          value={d.subscribeText}
                          onChange={(e) => updateDraft({ subscribeText: e.target.value })}
                          placeholder="Subscribe caption..."
                          className="w-44 rounded-full border border-white/10 bg-slate-900 px-3 py-1.5 text-xs text-white"
                        />
                      </div>
                      </>}
                    </div>
                  )}

                  {job.video_path && isYtTab && (
                    <div className="rounded-2xl border border-purple-500/25 bg-slate-950/75 p-4 space-y-3">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="text-xs font-semibold text-purple-300">
                          Scene-Locked AI Narrator ({ytLang.charAt(0).toUpperCase() + ytLang.slice(1)} • Script, Emotion Voice, Synced Captions, Banner)
                        </div>
                        {scriptMetaByJob[job.id]?.duration ? (
                          <span className="rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2.5 py-0.5 text-[11px] font-medium text-emerald-300">
                            {scriptMetaByJob[job.id].duration?.toFixed(1)}s • {beats.length} Scenes • Mood: {scriptMetaByJob[job.id].music_mood || "cozy_lofi"}
                          </span>
                        ) : null}
                      </div>
                      <GeminiQuotaCard
                        quota={geminiQuota}
                        refreshing={refreshingQuota}
                        onRefresh={() => refreshGeminiQuota(true)}
                      />
                      <div className="flex flex-wrap items-center gap-2">
                        <select aria-label="Language" value={ytLang} onChange={(e) => setYtLang(e.target.value)} className="rounded-lg border border-white/10 bg-slate-900 px-2.5 py-1.5 text-xs text-white">
                          <option value="telugu">Language: Telugu</option>
                          <option value="hindi">Language: Hindi</option>
                          <option value="english">Language: English</option>
                        </select>
                        <select aria-label="Voice" value={ytVoice} onChange={(e) => setYtVoice(e.target.value)} className="rounded-lg border border-white/10 bg-slate-900 px-2.5 py-1.5 text-xs text-white">
                          <option value="cute_female">Voice: Cute Female</option>
                          <option value="warm_female">Voice: Warm Female</option>
                          <option value="male">Voice: Male</option>
                        </select>
                        <select aria-label="Tone" value={ytTone} onChange={(e) => setYtTone(e.target.value)} className="rounded-lg border border-white/10 bg-slate-900 px-2.5 py-1.5 text-xs text-white">
                          <option value="satire">Tone: Satire / Fun</option>
                          <option value="storytelling">Tone: Storytelling</option>
                          <option value="energetic">Tone: Energetic</option>
                        </select>
                        <select aria-label="Caption Script" value={ytCapScript} onChange={(e) => setYtCapScript(e.target.value)} className="rounded-lg border border-white/10 bg-slate-900 px-2.5 py-1.5 text-xs text-white">
                          <option value="native">Captions: Native Script</option>
                          <option value="romanized">Captions: Romanized (Tenglish/Hinglish)</option>
                        </select>

                        <button
                          type="button"
                          disabled={Boolean(busyLabel[job.id])}
                          onClick={async () => {
                            setBusyLabel((prev) => ({ ...prev, [job.id]: "Generating Script + Voice + Edits..." }));
                            try {
                              const sMeta = scriptMetaByJob[job.id] || {};
                              const renderRes = await narrateJob(job.id, {
                                language: ytLang,
                                caption_script: ytCapScript,
                                tone: ytTone,
                                voice_profile: ytVoice,
                                include_captions: ytIncludeCaps,
                                clean_2d_hook: true,
                                show_progress_bar: ytShowProgress,
                                include_subscribe_cta: ytIncludeSub,
                                subscribe_text: d.subscribeText,
                                hook_headline: d.banner || undefined,
                                series_context: sMeta.series_context || undefined,
                                music_mood: sMeta.music_mood || undefined,
                                music_bpm: sMeta.music_bpm || undefined,
                                thumbnail_timestamp: sMeta.thumbnail_timestamp || undefined,
                                rate: ytRate,
                                pitch: ytPitch,
                                volume_db: ytVolumeDb,
                                cuteness: ytCuteness,
                                allow_edge_fallback: ytAllowEdgeFallback,
                                use_whisper_sync: ytUseWhisperSync,
                                custom_beats: beats.length ? beats : undefined,
                              });
                              setBusyLabel((prev) => ({ ...prev, [job.id]: `Updating ${ytLang} Metadata...` }));
                              await handleRegenerate(job.id, ytLang);
                              void refreshGeminiQuota();
                              toast({
                                title: "Render Complete!",
                                description: `${renderRes?.voice || "Cute Voice"} • Voice ${renderRes?.voice_duration_sec ?? "?"}s / Video ${renderRes?.video_duration_sec ?? "?"}s`,
                              });
                            } catch (err) {
                              toast({
                                title: "1-Click render failed",
                                description: err instanceof Error ? err.message : "Error",
                                variant: "destructive",
                              });
                            } finally {
                              setBusyLabel((prev) => {
                                const next = { ...prev };
                                delete next[job.id];
                                return next;
                              });
                              void refreshGeminiQuota();
                            }
                          }}
                          className="inline-flex items-center gap-1.5 rounded-full bg-gradient-to-r from-purple-500 to-pink-500 px-4 py-1.5 text-xs font-semibold text-white hover:opacity-95 disabled:opacity-60"
                        >
                          <Mic2 className="h-3.5 w-3.5" />
                          {busyLabel[job.id] ? busyLabel[job.id] : beats.length ? "Render Edited Script" : "1-Click: Script + Voice + Edits"}
                        </button>

                        <button
                          type="button"
                          disabled={Boolean(busyLabel[job.id])}
                          onClick={async () => {
                            setBusyLabel((prev) => ({ ...prev, [job.id]: "Analyzing scenes & writing synced script..." }));
                            try {
                              const res = await narrateScriptJob(job.id, {
                                language: ytLang,
                                caption_script: ytCapScript,
                                tone: ytTone,
                              });
                              setScriptsByJob((prev) => ({ ...prev, [job.id]: res.beats || [] }));
                              setScriptMetaByJob((prev) => ({
                                ...prev,
                                [job.id]: {
                                  duration: res.duration,
                                  music_mood: res.music_mood,
                                  music_bpm: res.music_bpm,
                                  thumbnail_timestamp: res.thumbnail_timestamp,
                                  series_context: res.series_context,
                                },
                              }));
                              if (res.suggested_voice_profile) setYtVoice(res.suggested_voice_profile);
                              if (res.hook_headline) updateDraft({ banner: res.hook_headline });
                              void refreshGeminiQuota();
                              toast({
                                title: `Loaded ${res.beats?.length || 0} beats (${res.model || "Gemini"})`,
                                description: res.short_warning || undefined,
                              });
                            } catch (err) {
                              toast({ title: "Script failed", description: err instanceof Error ? err.message : "Error", variant: "destructive" });
                            } finally {
                              setBusyLabel((prev) => {
                                const next = { ...prev };
                                delete next[job.id];
                                return next;
                              });
                            }
                          }}
                          className="inline-flex items-center gap-1.5 rounded-full bg-white/10 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-white/20"
                        >
                          <FileText className="h-3.5 w-3.5" /> Edit Script First
                        </button>

                        {beats.length > 0 && (
                          <button
                            type="button"
                            onClick={() => {
                              setScriptsByJob((prev) => { const n = { ...prev }; delete n[job.id]; return n; });
                              setScriptMetaByJob((prev) => { const n = { ...prev }; delete n[job.id]; return n; });
                            }}
                            className="inline-flex items-center gap-1 rounded-full border border-white/15 px-3 py-1.5 text-xs text-slate-400 hover:text-white"
                          >
                            Clear Script
                          </button>
                        )}
                      </div>

                      {/* Editable Scene-Locked Script Beats with Visual, Characters, Emotion & Word Budget */}
                      {beats.length > 0 && (
                        <div className="space-y-2.5 max-h-80 overflow-y-auto pr-1">
                          {beats.map((b, idx) => {
                            const slotSec = Math.max(1, Number((b.end_sec - b.start_sec).toFixed(1)));
                            const wps = ytLang === "telugu" ? 1.65 : ytLang === "hindi" ? 1.9 : 2.2;
                            const maxWords = Math.max(5, Math.round(slotSec * wps * 1.15));
                            const curWords = (b.narration || "").trim().split(/\s+/).filter(Boolean).length;
                            const isOver = curWords > maxWords;
                            return (
                              <div key={idx} className="rounded-xl border border-white/10 bg-slate-900/90 p-3 space-y-2">
                                <div className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
                                  <div className="flex flex-wrap items-center gap-2">
                                    <span className="rounded-md bg-purple-500/20 px-2 py-0.5 font-semibold text-purple-200">
                                      Beat {b.beat} • {b.start_sec}s–{b.end_sec}s ({slotSec}s)
                                    </span>
                                    {b.characters && (
                                      <span className="rounded-md bg-cyan-500/15 px-2 py-0.5 text-cyan-200">
                                        {b.characters}
                                      </span>
                                    )}
                                    <span className={`rounded-md px-2 py-0.5 font-medium ${isOver ? "bg-amber-500/20 text-amber-300" : "bg-emerald-500/15 text-emerald-300"}`}>
                                      {curWords}/{maxWords} words {isOver ? "(auto-fit)" : "✓"}
                                    </span>
                                  </div>
                                  <select
                                    aria-label={`Emotion for beat ${b.beat}`}
                                    value={b.emotion || "warm"}
                                    onChange={(e) => {
                                      const next = [...beats];
                                      next[idx] = { ...b, emotion: e.target.value };
                                      setScriptsByJob((prev) => ({ ...prev, [job.id]: next }));
                                    }}
                                    className="rounded-md border border-white/10 bg-slate-950 px-2 py-0.5 text-[11px] text-slate-200"
                                  >
                                    <option value="warm">Emotion: Warm</option>
                                    <option value="excited">Emotion: Excited</option>
                                    <option value="funny">Emotion: Funny</option>
                                    <option value="surprised">Emotion: Surprised</option>
                                    <option value="emotional">Emotion: Emotional</option>
                                    <option value="suspense">Emotion: Suspense</option>
                                    <option value="calm">Emotion: Calm</option>
                                  </select>
                                </div>
                                {b.visual && (
                                  <div className="text-[11px] text-slate-400">
                                    On-screen: <span className="text-slate-300">{b.visual}</span>
                                  </div>
                                )}
                                <textarea
                                  rows={2}
                                  value={b.narration}
                                  onChange={(e) => {
                                    const next = [...beats];
                                    next[idx] = {
                                      ...b,
                                      narration: e.target.value,
                                      caption_text: ytCapScript === "native" ? e.target.value : (b.caption_text || e.target.value),
                                    };
                                    setScriptsByJob((prev) => ({ ...prev, [job.id]: next }));
                                  }}
                                  className="w-full rounded-lg border border-white/10 bg-slate-950 px-2.5 py-1.5 text-xs text-white focus:border-purple-400 focus:outline-none"
                                />
                              </div>
                            );
                          })}
                        </div>
                      )}

                      <div className="rounded-xl border border-white/10 bg-slate-900/70 p-3 space-y-2.5">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <span className="text-[11px] font-semibold text-purple-200">
                            Leda Cute Voice & Sync Settings (Lab Matched)
                          </span>
                          <div className="flex flex-wrap items-center gap-1.5">
                            {[
                              { label: "Sweet Cute", rate: 5, pitch: 2, vol: 3, cute: 20 },
                              { label: "Extra Bubbly", rate: 10, pitch: 4, vol: 3.5, cute: 40 },
                              { label: "Soft Cozy", rate: 0, pitch: 1, vol: 2, cute: 15 },
                              { label: "Natural 1x", rate: 0, pitch: 0, vol: 0, cute: 0 },
                            ].map((p) => {
                              const active = ytRate === p.rate && ytPitch === p.pitch && ytVolumeDb === p.vol && ytCuteness === p.cute;
                              return (
                                <button
                                  key={p.label}
                                  type="button"
                                  onClick={() => {
                                    setYtRate(p.rate);
                                    setYtPitch(p.pitch);
                                    setYtVolumeDb(p.vol);
                                    setYtCuteness(p.cute);
                                  }}
                                  className={`rounded-full px-2.5 py-0.5 text-[11px] font-medium border transition ${
                                    active
                                      ? "border-pink-400 bg-pink-500/20 text-pink-200"
                                      : "border-white/10 bg-slate-950 text-slate-300 hover:border-white/25"
                                  }`}
                                >
                                  {p.label}
                                </button>
                              );
                            })}
                          </div>
                        </div>

                        <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5 text-[11px] text-slate-300">
                          <label className="space-y-1">
                            <div className="flex justify-between">
                              <span>Speed</span>
                              <span className="text-purple-300">{ytRate > 0 ? `+${ytRate}%` : `${ytRate}%`}</span>
                            </div>
                            <input
                              type="range"
                              min={-20}
                              max={30}
                              step={1}
                              value={ytRate}
                              onChange={(e) => setYtRate(Number(e.target.value))}
                              className="w-full accent-purple-500"
                            />
                          </label>
                          <label className="space-y-1">
                            <div className="flex justify-between">
                              <span>Pitch</span>
                              <span className="text-purple-300">{ytPitch > 0 ? `+${ytPitch} Hz` : `${ytPitch} Hz`}</span>
                            </div>
                            <input
                              type="range"
                              min={-6}
                              max={8}
                              step={1}
                              value={ytPitch}
                              onChange={(e) => setYtPitch(Number(e.target.value))}
                              className="w-full accent-purple-500"
                            />
                          </label>
                          <label className="space-y-1">
                            <div className="flex justify-between">
                              <span>Volume</span>
                              <span className="text-purple-300">{ytVolumeDb > 0 ? `+${ytVolumeDb} dB` : `${ytVolumeDb} dB`}</span>
                            </div>
                            <input
                              type="range"
                              min={-6}
                              max={8}
                              step={0.5}
                              value={ytVolumeDb}
                              onChange={(e) => setYtVolumeDb(Number(e.target.value))}
                              className="w-full accent-purple-500"
                            />
                          </label>
                          <label className="space-y-1">
                            <div className="flex justify-between">
                              <span>Cuteness</span>
                              <span className="text-pink-300">{ytCuteness}%</span>
                            </div>
                            <input
                              type="range"
                              min={0}
                              max={60}
                              step={5}
                              value={ytCuteness}
                              onChange={(e) => setYtCuteness(Number(e.target.value))}
                              className="w-full accent-pink-500"
                            />
                          </label>
                        </div>

                        <div className="flex flex-wrap items-center gap-4 text-[11px] text-slate-300 pt-0.5">
                          <label className="inline-flex items-center gap-1.5 cursor-pointer">
                            <input
                              type="checkbox"
                              checked={ytUseWhisperSync}
                              onChange={(e) => setYtUseWhisperSync(e.target.checked)}
                            />
                            Whisper Exact Sync (Split & Align)
                          </label>
                          <label className="inline-flex items-center gap-1.5 cursor-pointer text-amber-200/90">
                            <input
                              type="checkbox"
                              checked={ytAllowEdgeFallback}
                              onChange={(e) => setYtAllowEdgeFallback(e.target.checked)}
                            />
                            Allow Edge TTS Fallback (Off = Strict Gemini Leda)
                          </label>
                        </div>
                      </div>

                      <div className="flex flex-wrap items-center gap-3 text-xs text-slate-300">
                        <label className="inline-flex items-center gap-1.5 cursor-pointer">
                          <input type="checkbox" checked={ytShowProgress} onChange={(e) => setYtShowProgress(e.target.checked)} />
                          Progress Bar on Top
                        </label>
                        <label className="inline-flex items-center gap-1.5 cursor-pointer">
                          <input type="checkbox" checked={ytIncludeCaps} onChange={(e) => setYtIncludeCaps(e.target.checked)} />
                          Burn Captions
                        </label>
                        <label className="inline-flex items-center gap-1.5 cursor-pointer">
                          <input type="checkbox" checked={ytIncludeSub} onChange={(e) => setYtIncludeSub(e.target.checked)} />
                          Subscribe at End
                        </label>
                        <input
                          type="text"
                          value={d.banner}
                          onChange={(e) => updateDraft({ banner: e.target.value })}
                          placeholder={`Video Banner (${ytLang})...`}
                          className="flex-1 min-w-[160px] rounded-full border border-white/10 bg-slate-900 px-3 py-1 text-xs text-white"
                        />
                        <input
                          type="text"
                          value={d.subscribeText}
                          onChange={(e) => updateDraft({ subscribeText: e.target.value })}
                          placeholder="Subscribe caption..."
                          className="w-40 rounded-full border border-white/10 bg-slate-900 px-3 py-1 text-xs text-white"
                        />
                      </div>

                      <div className="flex flex-wrap items-center gap-2 pt-1">
                        <span className="text-[11px] text-slate-400 inline-flex items-center gap-1">
                          <Gauge className="h-3 w-3" /> Video + Voice Speed:
                        </span>
                        {[
                          { s: 1.0, label: "1.0x Original Voice" },
                          { s: 1.1, label: "1.1x" },
                          { s: 1.2, label: "1.2x" },
                        ].map((sp) => (
                          <button
                            key={sp.s}
                            type="button"
                            disabled={actionBusy === job.id}
                            onClick={() => runAction(job.id, `Speed set to ${sp.label}`, () => speedJob(job.id, sp.s))}
                            className="rounded-full bg-white/10 px-3 py-1 text-[11px] text-slate-200 hover:bg-white/20"
                          >
                            {sp.label}
                          </button>
                        ))}
                      </div>
                    </div>
                  )}

                  {/* 2. Metadata & Upload to Respective Channel */}
                  <div className="rounded-2xl border border-white/10 bg-slate-950/60 p-4 space-y-3">
                    <div className="flex items-center justify-between">
                      <span className="text-xs font-semibold text-slate-200">
                        {isYtTab ? "Telugu Metadata (Title, Description, Tags)" : "Metadata (Title, Description, Tags)"}
                      </span>
                      <button
                        type="button"
                        disabled={Boolean(busyLabel[job.id])}
                        onClick={() => handleRegenerate(job.id, isYtTab ? ytLang : "english")}
                        className="inline-flex items-center gap-1 rounded-full bg-white/10 px-3 py-1 text-[11px] text-white"
                      >
                        <RefreshCw className={`h-3 w-3 ${busyLabel[job.id] ? "animate-spin" : ""}`} />{" "}
                        {isYtTab ? "Regenerate Telugu Metadata" : "Regenerate Metadata"}
                      </button>
                    </div>
                    <input
                      type="text"
                      value={d.title}
                      onChange={(e) => updateDraft({ title: e.target.value })}
                      placeholder="YouTube Title..."
                      className="w-full rounded-xl border border-white/10 bg-slate-900 px-3 py-2 text-xs text-white"
                    />
                    <textarea
                      rows={2}
                      value={d.description}
                      onChange={(e) => updateDraft({ description: e.target.value })}
                      placeholder="YouTube Description..."
                      className="w-full rounded-xl border border-white/10 bg-slate-900 p-2.5 text-xs text-white"
                    />
                    <div className="flex flex-col sm:flex-row gap-2">
                      <input
                        type="text"
                        value={d.tags}
                        onChange={(e) => updateDraft({ tags: e.target.value })}
                        placeholder="Tags (comma-separated)..."
                        className="flex-1 rounded-xl border border-white/10 bg-slate-900 px-3 py-2 text-xs text-white"
                      />
                      <button
                        type="button"
                        disabled={!job.video_path || actionBusy === job.id}
                        onClick={() =>
                          runAction(
                            job.id,
                            `Uploading to ${isYtTab ? "Channel 2 (YouTube 2D)" : "Channel 1 (IG)"}`,
                            () =>
                              confirmJob(job.id, {
                                title: d.title || "Untitled Short",
                                description: d.description || "",
                                tags: d.tags.split(",").map((t) => t.trim()).filter(Boolean),
                                privacy_status: "public",
                                channel: isYtTab ? "youtube_2d" : "ig",
                              })
                          )
                        }
                        className="inline-flex items-center justify-center gap-2 rounded-full bg-emerald-500 px-5 py-2 text-xs font-semibold text-slate-950 hover:bg-emerald-400 disabled:opacity-50"
                      >
                        <CheckCircle2 className="h-3.5 w-3.5" />
                        {isYtTab ? "Upload to Channel 2 (YouTube 2D)" : "Upload to Channel 1 (IG)"}
                      </button>
                    </div>
                  </div>
                </div>
              </div>
            </div>
          );
        })}
      </div>

      {/* Uploaded Tab Below: Single-Line Table Instead of Cards */}
      <div className="glass-card rounded-3xl p-5 space-y-3">
        <h2 className="text-sm font-semibold text-white">Uploaded ({uploadedJobs.length})</h2>
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead>
              <tr className="border-b border-white/10 text-[11px] text-slate-400">
                <th className="py-2 pr-4">Title</th>
                <th className="py-2 pr-4">Source URL</th>
                <th className="py-2 pr-4">Status</th>
                <th className="py-2 pr-4">YouTube</th>
                <th className="py-2 pr-4">Created</th>
                <th className="py-2 text-right">Action</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-white/5">
              {uploadedJobs.map((j) => {
                const rowTitle = j.metadata?.final_title || j.metadata?.ai_title || j.ai_title || "Untitled";
                const ytUrl = j.youtube_result?.youtube_url || j.youtube_url;
                return (
                <tr key={j.id} className="hover:bg-white/[0.02]">
                  <td className="py-2.5 pr-4 font-medium text-white max-w-xs truncate">{rowTitle}</td>
                  <td className="py-2.5 pr-4 text-slate-400 max-w-[200px] truncate">{j.instagram_url}</td>
                  <td className="py-2.5 pr-4 text-emerald-300 font-medium">{j.status}</td>
                  <td className="py-2.5 pr-4">
                    {ytUrl ? (
                      <a href={ytUrl} target="_blank" rel="noreferrer" className="text-blue-300 hover:underline inline-flex items-center gap-1">
                        Watch <ExternalLink className="h-3 w-3" />
                      </a>
                    ) : (
                      "—"
                    )}
                  </td>
                  <td className="py-2.5 pr-4 text-slate-400 whitespace-nowrap">
                    {new Date(j.created_at).toLocaleString()}
                  </td>
                  <td className="py-2.5 text-right">
                    <button
                      type="button"
                      onClick={async () => { await deleteJob(j.id); load(); }}
                      className="p-1 text-slate-400 hover:text-rose-300"
                      title="Delete"
                    >
                      <Trash2 className="h-3.5 w-3.5 inline" />
                    </button>
                  </td>
                </tr>
              );
              })}
              {!uploadedJobs.length && (
                <tr>
                  <td colSpan={6} className="py-6 text-center text-slate-500">
                    No uploaded videos yet.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
