"use client";

import * as React from "react";
import {
  Sparkles,
  FlaskConical,
  Link2,
  Play,
  CheckCircle2,
  ShieldCheck,
  Film,
  Music,
  Mic2,
  RefreshCw,
  FolderOutput,
  Send,
  Loader2,
  Wand2,
  ArrowRight,
  Eye,
} from "lucide-react";
import {
  API_BASE,
  analyzeLabReferenceUrl,
  downloadYouTubeLabVideo,
  generateDramaScript,
  generateLabVoice,
  generateScriptFromVideo,
  generateYouTubeLabScript,
  generateYouTubePackage,
  getGeminiQuota,
  getLabState,
  getLabVoices,
  queueDramaToYouTube,
  renderDramaMovie,
  renderYouTubeLabPreview,
  runLabTestRender,
  syncDailyIntoLab,
  updateLabRules,
  uploadYouTubeLabVideo,
  type DramaLine,
  type GeminiQuotaStatus,
  type LabScriptBeat,
  type LabStoryOverview,
  type LabState,
  type LabVoicePreset,
} from "@/lib/api";
import { GeminiQuotaCard } from "@/components/gemini-quota-card";
import { useToast } from "@/hooks/use-toast";

const FX_LABELS: Record<string, string> = {
  zoom_in: "Smooth Zoom In",
  zoom_out: "Smooth Zoom Out",
  punch_in: "Beat Punch-In",
  shake: "Camera Shake",
  scribble_outline: "Neon Outline",
  subject_glow: "Subject Glow",
  clone_echo: "Clone Echo",
  clone_slide: "Clone Slide",
  split_swap: "Split Swap",
  scatter_brain: "Scatter Cut",
  rgb_split: "RGB Glitch",
  dither: "Retro Dither",
  bloom: "Soft Dream Glow",
  crt: "Retro CRT",
  doodle: "Hand Doodle",
};

function labelFx(fx: string): string {
  return FX_LABELS[fx] || fx.replace(/_/g, " ");
}

export function AiLabStudio() {
  const { toast } = useToast();
  const [state, setState] = React.useState<LabState | null>(null);
  const [loading, setLoading] = React.useState(true);
  const [mode, setMode] = React.useState<"lab" | "youtube">("youtube");

  // YouTube Lab Playground state
  const [ytTopic, setYtTopic] = React.useState("3 psychological tricks that make people remember you");
  const [ytLang, setYtLang] = React.useState<"english" | "hindi" | "telugu">("telugu");
  const [ytTone, setYtTone] = React.useState<"storytelling" | "satire" | "energetic">("storytelling");
  const [ytDuration, setYtDuration] = React.useState(35);
  const [ytScript, setYtScript] = React.useState("");
  const [ytEditPrompt, setYtEditPrompt] = React.useState("");
  const [ytGeneratingScript, setYtGeneratingScript] = React.useState(false);

  const [voicePresets, setVoicePresets] = React.useState<Record<string, LabVoicePreset[]>>({});
  const [ytVoice, setYtVoice] = React.useState("gemini:Leda");
  const [ytRate, setYtRate] = React.useState(5);
  const [ytPitch, setYtPitch] = React.useState(2);
  const [ytVolumeDb, setYtVolumeDb] = React.useState(3);
  const [ytCuteness, setYtCuteness] = React.useState(20);
  const [ytAudioUrl, setYtAudioUrl] = React.useState("");
  const [ytAudioPath, setYtAudioPath] = React.useState("");
  const [ytGeneratingVoice, setYtGeneratingVoice] = React.useState(false);
  const [ytAllowEdgeFallback, setYtAllowEdgeFallback] = React.useState(false);
  const [ytAutoFitToVideo, setYtAutoFitToVideo] = React.useState(true);
  const [ytUseKeyframes, setYtUseKeyframes] = React.useState(true);
  const [ytUseWhisperSync, setYtUseWhisperSync] = React.useState(true);
  const [ytSourceDuration, setYtSourceDuration] = React.useState<number>(0);
  const [ytBeats, setYtBeats] = React.useState<LabScriptBeat[]>([]);
  const [ytStoryOverview, setYtStoryOverview] = React.useState<LabStoryOverview | null>(null);
  const [geminiQuota, setGeminiQuota] = React.useState<GeminiQuotaStatus | null>(null);
  const [refreshingQuota, setRefreshingQuota] = React.useState(false);
  const [ytVoiceMeta, setYtVoiceMeta] = React.useState<{
    voice: string;
    engine: string;
    audio_duration_sec?: number;
    max_gap_sec?: number;
    aligned_to_scenes?: boolean;
    sync_method?: string;
    tts_model?: string;
    api_key_label?: string;
    fallback_used?: boolean;
    fallback_reason?: string | null;
    rate: number;
    pitch: number;
    volume_db: number;
    cuteness: number;
  } | null>(null);

  const refreshGeminiQuota = React.useCallback(async (clearCooldowns = false) => {
    if (clearCooldowns) setRefreshingQuota(true);
    try {
      const q = await getGeminiQuota(clearCooldowns);
      setGeminiQuota(q);
    } catch {
      // ignore transient quota fetch error
    } finally {
      if (clearCooldowns) setRefreshingQuota(false);
    }
  }, []);

  React.useEffect(() => {
    void refreshGeminiQuota();
    const onFocus = () => void refreshGeminiQuota();
    window.addEventListener("focus", onFocus);
    return () => window.removeEventListener("focus", onFocus);
  }, [refreshGeminiQuota]);

  const [ytSourceUrl, setYtSourceUrl] = React.useState("");
  const [ytSourcePath, setYtSourcePath] = React.useState("");
  const [ytSourceName, setYtSourceName] = React.useState("");
  const [ytSourceVideoUrl, setYtSourceVideoUrl] = React.useState("");
  const [ytLoadingSource, setYtLoadingSource] = React.useState(false);

  const [ytSyncPlayVideo, setYtSyncPlayVideo] = React.useState(true);
  const [ytLiveTime, setYtLiveTime] = React.useState(0);
  const ytAudioRef = React.useRef<HTMLAudioElement | null>(null);
  const ytSyncVideoRef = React.useRef<HTMLVideoElement | null>(null);

  const [ytPkgInstruction, setYtPkgInstruction] = React.useState("");
  const [ytTitle, setYtTitle] = React.useState("");
  const [ytDescription, setYtDescription] = React.useState("");
  const [ytTags, setYtTags] = React.useState("");
  const [ytBannerText, setYtBannerText] = React.useState("");
  const [ytSubscribeEnabled, setYtSubscribeEnabled] = React.useState(true);
  const [ytSubscribeText, setYtSubscribeText] = React.useState("Subscribe for more!");
  const [ytGeneratingPkg, setYtGeneratingPkg] = React.useState(false);

  const [ytPreviewUrl, setYtPreviewUrl] = React.useState("");
  const [ytRendering, setYtRendering] = React.useState(false);

  const [refUrl, setRefUrl] = React.useState("");
  const [analyzingUrl, setAnalyzingUrl] = React.useState(false);
  const [testingRender, setTestingRender] = React.useState(false);
  const [syncingDaily, setSyncingDaily] = React.useState(false);

  const [dramaTopic, setDramaTopic] = React.useState(
    "Two childhood friends meet at a rainy train station in a quiet town and finally say what they hid for years"
  );
  const [dramaLang, setDramaLang] = React.useState<"telugu" | "hindi" | "english">("telugu");
  const [dramaDuration, setDramaDuration] = React.useState(35);
  const [dramaTitle, setDramaTitle] = React.useState("");
  const [dramaMood, setDramaMood] = React.useState("emotional_piano");
  const [dramaLines, setDramaLines] = React.useState<DramaLine[]>([]);
  const [dramaOutDir, setDramaOutDir] = React.useState("");
  const [generatingScript, setGeneratingScript] = React.useState(false);
  const [renderingDrama, setRenderingDrama] = React.useState(false);

  const load = React.useCallback(async () => {
    try {
      const s = await getLabState();
      setState(s);
      setDramaOutDir(s.drama_output_dir || "");
    } catch (err) {
      toast({
        title: "Could not load Lab",
        description: err instanceof Error ? err.message : "Backend unreachable",
        variant: "destructive",
      });
    } finally {
      setLoading(false);
    }
  }, [toast]);

  React.useEffect(() => {
    load();
    getLabVoices()
      .then((v) => setVoicePresets(v))
      .catch(() => {});
  }, [load]);

  React.useEffect(() => {
    const list = voicePresets[ytLang];
    if (list && list.length > 0 && !list.some((v) => v.id === ytVoice)) {
      setYtVoice(list[0].id);
    }
  }, [ytLang, voicePresets, ytVoice]);

  const handleYtGenerateScript = async (isEdit = false) => {
    if (!isEdit && ytSourcePath) {
      await handleYtScriptFromVideo();
      return;
    }
    setYtGeneratingScript(true);
    try {
      const paragraphs = ytScript.trim().split(/\n\s*\n/).map((p) => p.trim()).filter(Boolean);
      const currentBeats =
        isEdit && ytBeats.length >= 2
          ? ytBeats.map((b, idx) => ({
              ...b,
              narration: paragraphs.length === ytBeats.length ? paragraphs[idx] : b.narration,
            }))
          : undefined;
      const res = await generateYouTubeLabScript({
        topic: ytTopic,
        language: ytLang,
        duration_sec: ytSourceDuration > 0 ? Math.round(ytSourceDuration) : ytDuration,
        current_script: isEdit ? ytScript : "",
        edit_instruction: isEdit ? ytEditPrompt : "",
        beats: currentBeats,
        tone: ytTone,
      });
      setYtScript(res.script);
      if (res.beats && res.beats.length > 0) {
        setYtBeats(res.beats);
      }
      if (isEdit) setYtEditPrompt("");
      void refreshGeminiQuota();
      toast({
        title: isEdit ? "Script updated (scene sync kept)" : "Script generated",
      });
    } catch (err) {
      void refreshGeminiQuota();
      toast({ title: "Script error", description: err instanceof Error ? err.message : "Failed", variant: "destructive" });
    } finally {
      setYtGeneratingScript(false);
    }
  };

  const handleYtUploadVideo = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setYtLoadingSource(true);
    try {
      const res = await uploadYouTubeLabVideo(file);
      setYtSourcePath(res.video_path);
      setYtSourceName(res.filename);
      if (res.duration_sec && res.duration_sec > 0) {
        setYtSourceDuration(res.duration_sec);
        setYtDuration(Math.round(res.duration_sec));
      }
      const freshUrl = `${API_BASE}${res.video_url}?t=${Date.now()}`;
      setYtSourceVideoUrl(freshUrl);
      setYtPreviewUrl(freshUrl);
      toast({
        title: "Video uploaded",
        description: res.duration_sec ? `${res.filename} (${res.duration_sec.toFixed(1)}s)` : res.filename,
      });
    } catch (err) {
      toast({ title: "Upload failed", description: err instanceof Error ? err.message : "Failed", variant: "destructive" });
    } finally {
      setYtLoadingSource(false);
    }
  };

  const handleYtDownloadVideo = async () => {
    if (!ytSourceUrl.trim()) return;
    setYtLoadingSource(true);
    try {
      const res = await downloadYouTubeLabVideo(ytSourceUrl.trim());
      setYtSourcePath(res.video_path);
      setYtSourceName(res.filename);
      if (res.duration_sec && res.duration_sec > 0) {
        setYtSourceDuration(res.duration_sec);
        setYtDuration(Math.round(res.duration_sec));
      }
      const freshUrl = `${API_BASE}${res.video_url}?t=${Date.now()}`;
      setYtSourceVideoUrl(freshUrl);
      setYtPreviewUrl(freshUrl);
      toast({
        title: "Video downloaded",
        description: res.duration_sec ? `${res.filename} (${res.duration_sec.toFixed(1)}s)` : res.filename,
      });
    } catch (err) {
      toast({ title: "Download failed", description: err instanceof Error ? err.message : "Failed", variant: "destructive" });
    } finally {
      setYtLoadingSource(false);
    }
  };

  const handleYtScriptFromVideo = async () => {
    if (!ytSourcePath) {
      toast({ title: "Upload or download a video first", variant: "destructive" });
      return;
    }
    setYtGeneratingScript(true);
    try {
      const res = await generateScriptFromVideo({
        video_path: ytSourcePath,
        language: ytLang,
        duration_sec: ytDuration,
        instruction: ytEditPrompt,
        tone: ytTone,
        use_keyframes: ytUseKeyframes,
      });
      setYtScript(res.script);
      setYtBeats(res.beats || []);
      setYtStoryOverview(res.story_overview || null);
      if (res.video_duration_sec && res.video_duration_sec > 0) {
        setYtSourceDuration(res.video_duration_sec);
        setYtDuration(Math.round(res.video_duration_sec));
      }
      void refreshGeminiQuota();
      toast({
        title: "Scene-synced script generated!",
        description: res.word_count && res.video_duration_sec
          ? `${res.word_count} words (~${res.estimated_voice_sec}s) for ${res.video_duration_sec.toFixed(1)}s video across ${res.scenes_count ?? 1} scenes`
          : undefined,
      });
    } catch (err) {
      void refreshGeminiQuota();
      toast({ title: "Video script error", description: err instanceof Error ? err.message : "Failed", variant: "destructive" });
    } finally {
      setYtGeneratingScript(false);
    }
  };

  const handleYtGenerateVoice = async () => {
    if (!ytScript.trim()) {
      toast({ title: "Write or generate a script first", variant: "destructive" });
      return;
    }
    setYtGeneratingVoice(true);
    try {
      const paragraphs = ytScript.trim().split(/\n\s*\n/).map((p) => p.trim()).filter(Boolean);
      const syncedBeats =
        ytBeats.length >= 2 && paragraphs.length === ytBeats.length
          ? ytBeats.map((b, idx) => ({ ...b, narration: paragraphs[idx] }))
          : ytBeats.length >= 2
            ? ytBeats
            : undefined;
      const res = await generateLabVoice({
        text: ytScript,
        voice: ytVoice,
        rate: ytRate,
        pitch: ytPitch,
        volume_db: ytVolumeDb,
        cuteness: ytCuteness,
        allow_edge_fallback: ytAllowEdgeFallback,
        language: ytLang,
        target_duration_sec: ytSourceDuration > 0 ? ytSourceDuration : ytDuration,
        auto_fit_to_video: ytAutoFitToVideo,
        beats: syncedBeats,
        use_whisper_sync: ytUseWhisperSync,
      });
      setYtAudioUrl(`${API_BASE}${res.audio_url}?t=${Date.now()}`);
      setYtAudioPath(res.audio_path);
      const voiceLabel =
        (voicePresets[ytLang] || []).find((v) => v.id === ytVoice)?.label || ytVoice;
      setYtVoiceMeta({
        voice: voiceLabel,
        engine: res.engine || "TTS",
        audio_duration_sec: res.audio_duration_sec,
        max_gap_sec: res.max_gap_sec,
        aligned_to_scenes: res.aligned_to_scenes,
        sync_method: res.sync_method,
        tts_model: res.tts_model,
        api_key_label: res.api_key_label,
        fallback_used: res.fallback_used,
        fallback_reason: res.fallback_reason,
        rate: ytRate,
        pitch: ytPitch,
        volume_db: ytVolumeDb,
        cuteness: ytCuteness,
      });
      void refreshGeminiQuota();
      toast({
        title: res.fallback_used ? "Voice generated (Fallback used)" : "Voice generated",
        description: res.api_key_label
          ? `${res.api_key_label} • ${res.tts_model || res.engine}${res.audio_duration_sec ? ` • ${res.audio_duration_sec.toFixed(1)}s` : ""}`
          : res.fallback_reason || "Press play to listen and adjust rate/pitch/cuteness.",
      });
    } catch (err) {
      void refreshGeminiQuota();
      toast({ title: "Voice error", description: err instanceof Error ? err.message : "Failed", variant: "destructive" });
    } finally {
      setYtGeneratingVoice(false);
    }
  };

  const handleYtGeneratePackage = async (section = "all") => {
    setYtGeneratingPkg(true);
    try {
      const res = await generateYouTubePackage({
        script_text: ytScript,
        topic: ytTopic,
        language: ytLang,
        instruction: ytPkgInstruction,
        section,
      });
      if (section === "all" || section === "metadata") {
        setYtTitle(res.title);
        setYtDescription(res.description);
        setYtTags(res.tags.join(", "));
      }
      if (section === "all" || section === "banner") {
        setYtBannerText(res.banner_text);
      }
      if (section === "all" || section === "subscribe") {
        setYtSubscribeEnabled(res.subscribe_enabled);
        setYtSubscribeText(res.subscribe_text);
      }
      toast({ title: section === "all" ? "Metadata, Banner & Subscribe generated" : `Regenerated ${section}` });
    } catch (err) {
      toast({ title: "Package generation failed", description: err instanceof Error ? err.message : "Failed", variant: "destructive" });
    } finally {
      setYtGeneratingPkg(false);
    }
  };

  const handleYtRenderPreview = async () => {
    setYtRendering(true);
    try {
      const res = await renderYouTubeLabPreview({
        audio_path: ytAudioPath || undefined,
        script_text: ytScript,
        voice: ytVoice,
        rate: ytRate,
        pitch: ytPitch,
        volume_db: ytVolumeDb,
        cuteness: ytCuteness,
        banner_text: ytBannerText,
        subscribe_enabled: ytSubscribeEnabled,
        subscribe_text: ytSubscribeText,
        source_video_path: ytSourcePath || undefined,
      });
      setYtPreviewUrl(`${API_BASE}${res.video_url}?t=${Date.now()}`);
      toast({ title: "Preview rendered!" });
    } catch (err) {
      toast({ title: "Render failed", description: err instanceof Error ? err.message : "Failed", variant: "destructive" });
    } finally {
      setYtRendering(false);
    }
  };

  async function handleAnalyzeUrl(e: React.FormEvent) {
    e.preventDefault();
    if (!refUrl.trim()) return;
    setAnalyzingUrl(true);
    try {
      const res = await analyzeLabReferenceUrl(refUrl.trim(), true);
      setState(res.state);
      setRefUrl("");
      toast({
        title: "Style Learned!",
        description: `Saved editing style from "${res.entry.title}" into your Lab.`,
      });
    } catch (err) {
      toast({
        title: "Could not analyze video",
        description: err instanceof Error ? err.message : "Failed to download or analyze link",
        variant: "destructive",
      });
    } finally {
      setAnalyzingUrl(false);
    }
  }

  async function handleSyncDaily() {
    setSyncingDaily(true);
    try {
      const s = await syncDailyIntoLab();
      setState(s);
      toast({
        title: "Daily Learnings Pulled Into Lab",
        description: "Review and test them below before turning them on for Auto-Pilot.",
      });
    } finally {
      setSyncingDaily(false);
    }
  }

  async function handleToggleAutoPilot(nextVal: boolean) {
    try {
      const s = await updateLabRules({ auto_apply_to_autopilot: nextVal });
      setState(s);
      toast({
        title: nextVal ? "Lab Improvements Active in Auto-Pilot" : "Lab Kept in Safe Testing Mode",
        description: nextVal
          ? "Future Auto-Pilot edits will now use your tested Lab style automatically."
          : "Auto-Pilot is untouched. You can keep testing safely here in the Lab.",
      });
    } catch (err) {
      toast({
        title: "Could not update mode",
        description: err instanceof Error ? err.message : "Error",
        variant: "destructive",
      });
    }
  }

  async function handleCycleEffect(fx: string) {
    if (!state) return;
    const drops = new Set(state.staged_rules.drop_effects || []);
    const boosts = new Set(state.staged_rules.boost_effects || []);
    if (boosts.has(fx)) {
      boosts.delete(fx);
      drops.add(fx);
    } else if (drops.has(fx)) {
      drops.delete(fx);
    } else {
      boosts.add(fx);
    }
    const s = await updateLabRules({
      boost_effects: Array.from(boosts),
      drop_effects: Array.from(drops),
    });
    setState(s);
  }

  async function handleTestRender() {
    setTestingRender(true);
    try {
      const res = await runLabTestRender();
      setState(res.state);
      toast({
        title: "Test Video Ready",
        description: "Watch the preview below to decide if you like these changes.",
      });
    } catch (err) {
      toast({
        title: "Test render failed",
        description: err instanceof Error ? err.message : "No local video available to test",
        variant: "destructive",
      });
    } finally {
      setTestingRender(false);
    }
  }

  async function handleGenerateDramaScript() {
    if (!dramaTopic.trim()) return;
    setGeneratingScript(true);
    try {
      const res = await generateDramaScript({
        topic: dramaTopic.trim(),
        language: dramaLang,
        duration_sec: dramaDuration,
      });
      setDramaTitle(res.title);
      setDramaMood(res.music_mood);
      setDramaLines(res.lines);
      toast({
        title: "Dialogue Script Created",
        description: `${res.lines.length} character lines ready to edit or render.`,
      });
    } catch (err) {
      toast({
        title: "Script generation failed",
        description: err instanceof Error ? err.message : "Error",
        variant: "destructive",
      });
    } finally {
      setGeneratingScript(false);
    }
  }

  async function handleRenderDrama() {
    if (!dramaLines.length) return;
    setRenderingDrama(true);
    try {
      const res = await renderDramaMovie({
        title: dramaTitle || "Ghibli Drama Short",
        lines: dramaLines,
        language: dramaLang,
        music_mood: dramaMood,
        output_dir: dramaOutDir,
      });
      setState(res.state);
      toast({
        title: "Drama Movie Rendered!",
        description: `Saved to ${res.drama.output_path}`,
      });
    } catch (err) {
      toast({
        title: "Drama render failed",
        description: err instanceof Error ? err.message : "Error",
        variant: "destructive",
      });
    } finally {
      setRenderingDrama(false);
    }
  }

  async function handleQueueDrama(dramaId: string) {
    try {
      const res = await queueDramaToYouTube(dramaId);
      setState(res.state);
      toast({
        title: "Sent to YouTube 2D Queue",
        description: "Your Drama movie is now queued in Auto-Pilot.",
      });
    } catch (err) {
      toast({
        title: "Could not queue",
        description: err instanceof Error ? err.message : "Error",
        variant: "destructive",
      });
    }
  }

  const isLive = Boolean(state?.auto_apply_to_autopilot);
  const testedCount = state?.staged_rules.tested_count ?? 0;

  return (
    <div className="space-y-6">
      <div className="rounded-3xl border border-white/10 bg-gradient-to-br from-slate-900/90 via-slate-900/75 to-purple-950/40 p-6 shadow-[0_20px_50px_-20px_rgba(0,0,0,0.6),inset_0_1px_0_rgba(255,255,255,0.08)] backdrop-blur-xl">
        <div className="flex flex-col gap-5 lg:flex-row lg:items-center lg:justify-between">
          <div className="space-y-1.5">
            <div className="inline-flex items-center gap-2 rounded-full border border-purple-400/25 bg-purple-500/10 px-3 py-1 text-[11px] font-medium text-purple-200">
              <FlaskConical className="h-3.5 w-3.5" />
              <span>AI Lab · Test Safely Before Auto-Pilot</span>
            </div>
            <h1 className="text-2xl sm:text-3xl font-bold tracking-tight text-white">
              Test New Styles &amp; Create Ghibli Dramas
            </h1>
            <p className="text-sm text-slate-400 max-w-2xl">
              Nothing here changes your live Auto-Pilot uploads until you test it and turn on{" "}
              <strong className="text-slate-200">Apply to Auto-Pilot</strong>.
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2 rounded-2xl border border-white/10 bg-slate-950/60 p-1.5 self-start lg:self-auto">
            <button
              type="button"
              onClick={() => setMode("youtube")}
              className={`inline-flex items-center gap-2 rounded-xl px-4 py-2 text-xs font-semibold transition ${
                mode === "youtube"
                  ? "bg-white text-slate-950 shadow"
                  : "text-slate-300 hover:text-white"
              }`}
            >
              <Wand2 className="h-3.5 w-3.5" />
              YouTube Lab
            </button>
            <button
              type="button"
              onClick={() => setMode("lab")}
              className={`inline-flex items-center gap-2 rounded-xl px-4 py-2 text-xs font-semibold transition ${
                mode === "lab"
                  ? "bg-white text-slate-950 shadow"
                  : "text-slate-300 hover:text-white hover:bg-white/5"
              }`}
            >
              <Wand2 className="h-3.5 w-3.5" />
              1. Edit &amp; Style Lab
            </button>
          </div>
        </div>

        {mode === "lab" && (
          <div className="mt-5 grid grid-cols-1 sm:grid-cols-3 gap-3 pt-5 border-t border-white/10">
            <div className="rounded-2xl border border-white/10 bg-slate-950/50 px-4 py-3 flex items-center gap-3">
              <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-purple-500/20 text-xs font-bold text-purple-300">
                1
              </span>
              <div>
                <div className="text-xs font-semibold text-white">Learn from a Video</div>
                <div className="text-[11px] text-slate-400">
                  {state?.reference_learnings.length ?? 0} internet video(s) studied
                </div>
              </div>
            </div>

            <div className="rounded-2xl border border-white/10 bg-slate-950/50 px-4 py-3 flex items-center gap-3">
              <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-blue-500/20 text-xs font-bold text-blue-300">
                2
              </span>
              <div>
                <div className="text-xs font-semibold text-white">Test on Your Clip</div>
                <div className="text-[11px] text-slate-400">
                  {testedCount} test preview(s) rendered
                </div>
              </div>
            </div>

            <div className="rounded-2xl border border-white/10 bg-slate-950/50 px-4 py-3 flex items-center justify-between gap-2">
              <div className="flex items-center gap-3">
                <span
                  className={`flex h-7 w-7 shrink-0 items-center justify-center rounded-full text-xs font-bold ${
                    isLive ? "bg-emerald-500/20 text-emerald-300" : "bg-amber-500/20 text-amber-300"
                  }`}
                >
                  3
                </span>
                <div>
                  <div className="text-xs font-semibold text-white">
                    {isLive ? "Auto-Pilot: ON" : "Auto-Pilot: OFF (Safe)"}
                  </div>
                  <div className="text-[11px] text-slate-400">
                    {isLive ? "Using Lab style on new uploads" : "Testing in Lab only"}
                  </div>
                </div>
              </div>
              <button
                type="button"
                onClick={() => handleToggleAutoPilot(!isLive)}
                className={`rounded-full px-3 py-1.5 text-[11px] font-semibold transition ${
                  isLive
                    ? "bg-emerald-500 text-slate-950 hover:bg-emerald-400"
                    : "bg-white text-slate-950 hover:bg-slate-200"
                }`}
              >
                {isLive ? "Turn OFF" : "Turn ON"}
              </button>
            </div>
          </div>
        )}
      </div>

      {loading && (
        <div className="glass-card rounded-3xl p-8 text-center text-sm text-slate-400">
          Loading Lab...
        </div>
      )}

      {!loading && mode === "lab" && state && (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
          <div className="lg:col-span-7 space-y-5">
            <div className="glass-card rounded-3xl p-5 space-y-4">
              <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2">
                <div>
                  <h2 className="text-base font-semibold text-white">
                    Step 1 · Learn From Any Video You Liked
                  </h2>
                  <p className="text-xs text-slate-400">
                    Paste a YouTube, Shorts, or Reel link. We download it temporarily, study its edits &amp; captions, and add what works to your Lab.
                  </p>
                </div>
                <button
                  type="button"
                  onClick={handleSyncDaily}
                  disabled={syncingDaily}
                  className="inline-flex items-center gap-1.5 self-start rounded-full border border-white/10 bg-white/5 px-3 py-1.5 text-[11px] font-medium text-slate-200 hover:bg-white/10 transition"
                >
                  <RefreshCw className={`h-3 w-3 ${syncingDaily ? "animate-spin" : ""}`} />
                  Pull Daily Learnings
                </button>
              </div>

              <form onSubmit={handleAnalyzeUrl} className="flex flex-col sm:flex-row gap-2.5">
                <div className="relative flex-1">
                  <Link2 className="h-4 w-4 text-slate-400 absolute left-3.5 top-1/2 -translate-y-1/2" />
                  <input
                    type="url"
                    value={refUrl}
                    onChange={(e) => setRefUrl(e.target.value)}
                    placeholder="Paste YouTube / Shorts / Instagram Reel link..."
                    className="w-full h-10 rounded-full border border-white/10 bg-slate-950/70 pl-10 pr-4 text-xs text-white placeholder:text-slate-500 focus:outline-none focus:ring-2 focus:ring-purple-500/40"
                    required
                  />
                </div>
                <button
                  type="submit"
                  disabled={analyzingUrl}
                  className="inline-flex items-center justify-center gap-2 rounded-full bg-gradient-to-r from-purple-500 to-indigo-500 px-5 h-10 text-xs font-semibold text-white hover:opacity-95 transition disabled:opacity-60"
                >
                  {analyzingUrl ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Wand2 className="h-3.5 w-3.5" />}
                  {analyzingUrl ? "Studying Video..." : "Study This Video"}
                </button>
              </form>

              {state.reference_learnings.length > 0 ? (
                <div className="space-y-2.5 max-h-72 overflow-y-auto pr-1">
                  {state.reference_learnings.map((ref) => (
                    <div key={ref.id} className="rounded-2xl border border-white/10 bg-slate-950/60 p-3.5 space-y-2">
                      <div className="flex items-start justify-between gap-2">
                        <div className="text-xs font-semibold text-white line-clamp-1">{ref.title}</div>
                        <span className="rounded-full bg-purple-500/15 px-2.5 py-0.5 text-[10px] font-medium text-purple-300">
                          Captions: {ref.caption_style}
                        </span>
                      </div>
                      <p className="text-xs text-slate-300">{ref.takeaway}</p>
                      <div className="flex flex-wrap gap-1.5 text-[10px] text-slate-400">
                        {ref.effects_detected.map((fx) => (
                          <span key={fx} className="rounded-full border border-white/10 bg-white/5 px-2 py-0.5 text-slate-200">
                            {labelFx(fx)}
                          </span>
                        ))}
                        {ref.voice_style && (
                          <span className="rounded-full border border-white/10 bg-white/5 px-2 py-0.5">
                            Voice: {ref.voice_style.replace(/_/g, " ")}
                          </span>
                        )}
                      </div>
                    </div>
                  ))}
                </div>
              ) : (
                <div className="rounded-2xl border border-dashed border-white/10 bg-slate-950/30 p-4 text-center text-xs text-slate-400">
                  No reference videos studied yet. Paste any link above to teach the Lab a new editing style.
                </div>
              )}
            </div>

            <div className="glass-card rounded-3xl p-5 space-y-4">
              <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2">
                <div>
                  <h2 className="text-base font-semibold text-white">
                    Step 2 · Choose Effects &amp; Captions to Test
                  </h2>
                  <p className="text-xs text-slate-400">
                    Click any effect to switch between{" "}
                    <span className="text-emerald-300 font-medium">Use More</span>,{" "}
                    <span className="text-rose-300 font-medium">Avoid</span>, or Normal.
                  </p>
                </div>

                <select
                  aria-label="Caption style to test"
                  value={state.staged_rules.preferred_caption_style}
                  onChange={async (e) =>
                    setState(await updateLabRules({ preferred_caption_style: e.target.value }))
                  }
                  className="rounded-full border border-white/10 bg-slate-950 px-3.5 py-1.5 text-xs font-medium text-slate-200"
                >
                  <option value="auto">Caption Style: Auto</option>
                  {state.available_caption_styles.map((cs) => (
                    <option key={cs} value={cs}>
                      Caption: {cs}
                    </option>
                  ))}
                </select>
              </div>

              <div className="flex flex-wrap gap-2">
                {state.available_effects.map((fx) => {
                  const boosted = state.staged_rules.boost_effects.includes(fx);
                  const dropped = state.staged_rules.drop_effects.includes(fx);
                  return (
                    <button
                      key={fx}
                      type="button"
                      onClick={() => handleCycleEffect(fx)}
                      className={`rounded-full px-3 py-1.5 text-xs font-medium transition border ${
                        boosted
                          ? "border-emerald-400/40 bg-emerald-500/15 text-emerald-200"
                          : dropped
                          ? "border-rose-400/40 bg-rose-500/15 text-rose-300 line-through"
                          : "border-white/10 bg-white/5 text-slate-300 hover:bg-white/10"
                      }`}
                    >
                      {boosted ? "✓ Use More: " : dropped ? "✕ Avoid: " : ""}
                      {labelFx(fx)}
                    </button>
                  );
                })}
              </div>
            </div>
          </div>

          <div className="lg:col-span-5 space-y-5">
            <div className="glass-card rounded-3xl p-5 space-y-4">
              <div className="flex items-center justify-between gap-2">
                <div>
                  <h2 className="text-base font-semibold text-white flex items-center gap-2">
                    <Eye className="h-4 w-4 text-blue-400" />
                    Preview Your Test Edit
                  </h2>
                  <p className="text-xs text-slate-400">
                    Renders a sample video using Step 2 settings without uploading anything.
                  </p>
                </div>
                <button
                  type="button"
                  onClick={handleTestRender}
                  disabled={testingRender}
                  className="inline-flex items-center gap-1.5 rounded-full bg-white px-4 py-2 text-xs font-semibold text-slate-950 hover:bg-slate-200 transition disabled:opacity-60"
                >
                  {testingRender ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Play className="h-3.5 w-3.5" />}
                  {testingRender ? "Rendering..." : "Test on My Video"}
                </button>
              </div>

              {state.test_renders[0] ? (
                <div className="space-y-2.5">
                  <video
                    key={state.test_renders[0].id}
                    src={`${API_BASE}${state.test_renders[0].media_url}`}
                    controls
                    className="w-full max-h-[380px] rounded-2xl border border-white/10 bg-black object-contain"
                  />
                  <div className="rounded-xl border border-white/10 bg-slate-950/60 px-3 py-2 text-[11px] text-slate-300 flex flex-wrap items-center justify-between gap-2">
                    <span>
                      Effects: {state.test_renders[0].effects_used.map(labelFx).join(", ") || "Clean"}
                    </span>
                    <span>Captions: {state.test_renders[0].caption_style}</span>
                  </div>
                </div>
              ) : (
                <div className="rounded-2xl border border-dashed border-white/10 bg-slate-950/40 p-10 text-center space-y-2">
                  <Play className="h-8 w-8 text-slate-500 mx-auto" />
                  <p className="text-xs text-slate-400">
                    Click <strong className="text-white">Test on My Video</strong> to watch how your Lab settings look before using them on real uploads.
                  </p>
                </div>
              )}

              <div
                className={`rounded-2xl border p-4 flex items-center justify-between gap-3 ${
                  isLive
                    ? "border-emerald-500/30 bg-emerald-500/10"
                    : "border-white/10 bg-slate-950/60"
                }`}
              >
                <div className="space-y-0.5">
                  <div className="text-xs font-semibold text-white flex items-center gap-1.5">
                    <ShieldCheck className={`h-4 w-4 ${isLive ? "text-emerald-400" : "text-slate-400"}`} />
                    Step 3 · Apply Tested Style to Auto-Pilot
                  </div>
                  <p className="text-[11px] text-slate-400">
                    {isLive
                      ? "Active: new Auto-Pilot edits automatically use these Lab rules."
                      : "Off right now: happy with the preview above? Turn this on."}
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => handleToggleAutoPilot(!isLive)}
                  className={`shrink-0 inline-flex items-center gap-1 rounded-full px-4 py-2 text-xs font-semibold transition ${
                    isLive
                      ? "bg-emerald-500 text-slate-950 hover:bg-emerald-400"
                      : "bg-purple-500 text-white hover:bg-purple-400"
                  }`}
                >
                  {isLive ? "Active ✓" : "Enable Now"}
                  {!isLive && <ArrowRight className="h-3.5 w-3.5" />}
                </button>
              </div>
            </div>
          </div>
        </div>
      )}

      {mode === "youtube" && (
        <div className="space-y-4">
          <GeminiQuotaCard
            quota={geminiQuota}
            refreshing={refreshingQuota}
            onRefresh={() => refreshGeminiQuota(true)}
            allowEdgeFallback={ytAllowEdgeFallback}
          />
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
          {/* Left Column: Video Source, Script & Voice Studio */}
          <div className="space-y-6">
            {/* 0. Video Source (Upload Local or Download URL) */}
            <div className="rounded-3xl border border-white/10 bg-slate-900/70 p-5 space-y-3">
              <div className="flex items-center justify-between">
                <h2 className="text-sm font-semibold text-white flex items-center gap-2">
                  <Film className="h-4 w-4 text-sky-400" />
                  0. Video Source (Upload or Download)
                </h2>
                {ytSourceName && (
                  <span className="text-[11px] text-emerald-300 truncate max-w-[180px]" title={ytSourceName}>
                    Loaded: {ytSourceName}
                  </span>
                )}
              </div>

              <div className="flex flex-wrap gap-2">
                <label className="inline-flex cursor-pointer items-center gap-1.5 rounded-xl border border-white/15 bg-white/5 px-3.5 py-2 text-xs font-semibold text-white hover:bg-white/10">
                  <FolderOutput className="h-3.5 w-3.5" />
                  Upload Local Video
                  <input type="file" accept="video/*" onChange={handleYtUploadVideo} className="hidden" />
                </label>

                <div className="flex flex-1 min-w-[200px] gap-2">
                  <input
                    type="text"
                    value={ytSourceUrl}
                    onChange={(e) => setYtSourceUrl(e.target.value)}
                    placeholder="Paste Instagram / YouTube video URL..."
                    className="flex-1 rounded-xl border border-white/10 bg-slate-950 px-3 py-2 text-xs text-white placeholder:text-slate-500"
                  />
                  <button
                    type="button"
                    disabled={ytLoadingSource || !ytSourceUrl.trim()}
                    onClick={handleYtDownloadVideo}
                    className="inline-flex items-center gap-1.5 rounded-xl bg-sky-500 px-3.5 py-2 text-xs font-semibold text-slate-950 hover:bg-sky-400 disabled:opacity-40"
                  >
                    {ytLoadingSource ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Link2 className="h-3.5 w-3.5" />}
                    Download
                  </button>
                </div>
              </div>

              {ytSourcePath && (
                <div className="space-y-2">
                  {ytPreviewUrl && (
                    <video
                      key={ytPreviewUrl}
                      controls
                      playsInline
                      src={ytPreviewUrl}
                      onLoadedMetadata={(e) => {
                        const dur = Math.round(e.currentTarget.duration || 0);
                        if (dur > 0) setYtDuration(dur);
                      }}
                      className="w-full max-h-[240px] rounded-xl bg-black"
                    />
                  )}
                  <button
                    type="button"
                    disabled={ytGeneratingScript}
                    onClick={handleYtScriptFromVideo}
                    className="w-full inline-flex items-center justify-center gap-1.5 rounded-xl bg-amber-400/90 px-4 py-2 text-xs font-semibold text-slate-950 hover:bg-amber-300 disabled:opacity-50"
                  >
                    {ytGeneratingScript ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Sparkles className="h-3.5 w-3.5" />}
                    Analyze Video & Generate Script
                  </button>
                </div>
              )}
            </div>

            {/* 1. Script Studio */}
            <div className="rounded-3xl border border-white/10 bg-slate-900/70 p-5 space-y-4">
              <div className="flex items-center justify-between">
                <h2 className="text-sm font-semibold text-white flex items-center gap-2">
                  <Sparkles className="h-4 w-4 text-amber-400" />
                  1. Script Studio
                </h2>
                <div className="flex flex-wrap items-center gap-2">
                  <select
                    value={ytLang}
                    onChange={(e) => setYtLang(e.target.value as "english" | "hindi" | "telugu")}
                    className="rounded-lg border border-white/10 bg-slate-950 px-2.5 py-1 text-xs text-white"
                  >
                    <option value="english">English</option>
                    <option value="hindi">Hindi</option>
                    <option value="telugu">Telugu</option>
                  </select>
                  <select
                    value={ytTone}
                    onChange={(e) => setYtTone(e.target.value as "storytelling" | "satire" | "energetic")}
                    className="rounded-lg border border-white/10 bg-slate-950 px-2.5 py-1 text-xs text-white"
                    title="Storytelling tone & hook vibe"
                  >
                    <option value="storytelling">Cute Story</option>
                    <option value="satire">Playful Funny</option>
                    <option value="energetic">Energetic Hook</option>
                  </select>
                  <input
                    type="number"
                    min={5}
                    max={600}
                    value={ytDuration}
                    onChange={(e) => setYtDuration(Number(e.target.value) || 35)}
                    className="w-16 rounded-lg border border-white/10 bg-slate-950 px-2 py-1 text-xs text-white"
                    title="Target duration (seconds, auto-set from video length)"
                  />
                  <span className="text-[11px] text-slate-400">sec</span>
                </div>
              </div>

              <div className="flex gap-2">
                <input
                  type="text"
                  value={ytTopic}
                  onChange={(e) => setYtTopic(e.target.value)}
                  placeholder="Enter a YouTube Shorts topic or idea..."
                  className="flex-1 rounded-xl border border-white/10 bg-slate-950 px-3 py-2 text-xs text-white placeholder:text-slate-500"
                />
                <button
                  type="button"
                  disabled={ytGeneratingScript}
                  onClick={() => handleYtGenerateScript(false)}
                  className="inline-flex items-center gap-1.5 rounded-xl bg-white px-4 py-2 text-xs font-semibold text-slate-950 hover:bg-slate-200 disabled:opacity-50"
                >
                  {ytGeneratingScript ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Sparkles className="h-3.5 w-3.5" />}
                  Generate
                </button>
              </div>

              {ytStoryOverview && (ytStoryOverview.theme || ytStoryOverview.story_arc) && (
                <div className="rounded-xl border border-amber-400/20 bg-amber-500/5 p-3 space-y-1.5 text-[11px]">
                  <div className="flex flex-wrap items-center gap-1.5">
                    {ytStoryOverview.theme && (
                      <span className="rounded-full bg-amber-400/15 border border-amber-400/30 px-2.5 py-0.5 font-medium text-amber-200">
                        {ytStoryOverview.theme}
                      </span>
                    )}
                    {ytStoryOverview.overall_mood && (
                      <span className="rounded-full bg-pink-500/15 border border-pink-500/30 px-2 py-0.5 text-[10px] text-pink-200">
                        Mood: {ytStoryOverview.overall_mood.replace(/_/g, " ")}
                      </span>
                    )}
                    {ytStoryOverview.characters && ytStoryOverview.characters.length > 0 && (
                      <span className="text-[10px] text-slate-300">
                        Characters: {ytStoryOverview.characters.join(", ")}
                      </span>
                    )}
                  </div>
                  {ytStoryOverview.story_arc && (
                    <div className="text-[10px] text-slate-300/90">
                      <strong className="text-slate-200">Story Arc:</strong> {ytStoryOverview.story_arc}
                    </div>
                  )}
                </div>
              )}

              <textarea
                rows={6}
                value={ytScript}
                onChange={(e) => setYtScript(e.target.value)}
                placeholder="Write your script directly here, or click Generate above..."
                className="w-full rounded-xl border border-white/10 bg-slate-950 p-3 text-xs leading-relaxed text-white placeholder:text-slate-500"
              />

              {(() => {
                const words = ytScript.trim() ? ytScript.trim().split(/\s+/).length : 0;
                const wps = ytLang === "telugu" ? 1.8 : ytLang === "hindi" ? 1.9 : 2.15;
                const targetSec = ytSourceDuration > 0 ? ytSourceDuration : ytDuration;
                const targetWords = Math.max(15, Math.round(targetSec * wps));
                const estSec = words > 0 ? words / wps : 0;
                const over = estSec > targetSec + 4;
                const under = words > 0 && estSec < targetSec * 0.85;
                return (
                  <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-white/10 bg-slate-950/60 px-3 py-1.5 text-[11px]">
                    <span className="text-slate-300 font-mono">
                      Words: <strong className="text-white">{words}</strong> / ~{targetWords} target
                    </span>
                    <span className={`font-mono ${over ? "text-rose-300" : under ? "text-amber-300" : "text-emerald-300"}`}>
                      Est. Voice: ~{estSec.toFixed(0)}s / {ytSourceDuration > 0 ? `Video: ${ytSourceDuration.toFixed(0)}s` : `Target: ${ytDuration}s`}
                      {over ? " (Too long — trim words)" : under ? " (Short)" : words > 0 ? " (Synced)" : ""}
                    </span>
                  </div>
                );
              })()}

              {ytBeats.length > 0 && (
                <details className="rounded-xl border border-white/10 bg-slate-950/60 px-3 py-2 text-[11px]">
                  <summary className="cursor-pointer font-medium text-sky-300">
                    Scene Timeline ({ytBeats.length} detected scenes — inspect & edit per-scene sync, characters & emotion)
                  </summary>
                  <div className="mt-2 max-h-72 overflow-y-auto space-y-2 pr-1">
                    {ytBeats.map((b, idx) => {
                      const wc = b.narration.split(/\s+/).filter(Boolean).length;
                      return (
                        <div key={b.beat} className="rounded-lg border border-white/10 bg-slate-900/80 p-2.5 space-y-1.5">
                          <div className="flex flex-wrap items-center justify-between gap-1 text-[10px] font-mono text-slate-400">
                            <span>
                              Beat {b.beat}: {b.start_sec.toFixed(1)}s → {b.end_sec.toFixed(1)}s ({(b.end_sec - b.start_sec).toFixed(1)}s)
                              {b.cut_type ? ` • ${b.cut_type}` : ""}
                            </span>
                            <div className="flex items-center gap-1.5">
                              {b.emotion && (
                                <span className="rounded-full bg-pink-500/15 border border-pink-500/30 px-2 py-0.5 text-[9px] text-pink-200 font-sans">
                                  {b.emotion.replace(/_/g, " ")}
                                </span>
                              )}
                              <span className="text-slate-300">
                                {wc}{b.target_words ? ` / ~${b.target_words}` : ""}w
                              </span>
                            </div>
                          </div>
                          {b.characters && (
                            <div className="text-[10px] text-violet-300/90">Characters: {b.characters}</div>
                          )}
                          {b.visual_summary && (
                            <div className="text-[10px] text-emerald-300/90">{b.visual_summary}</div>
                          )}
                          <textarea
                            rows={2}
                            value={b.narration}
                            onChange={(e) => {
                              const nextVal = e.target.value;
                              const nextBeats = ytBeats.map((item, i) =>
                                i === idx ? { ...item, narration: nextVal } : item
                              );
                              setYtBeats(nextBeats);
                              setYtScript(nextBeats.map((item) => item.narration).filter(Boolean).join("\n\n"));
                            }}
                            className="w-full rounded-lg border border-white/10 bg-slate-950/90 px-2 py-1 text-[11px] text-white"
                          />
                        </div>
                      );
                    })}
                  </div>
                </details>
              )}

              <div className="flex gap-2">
                <input
                  type="text"
                  value={ytEditPrompt}
                  onChange={(e) => setYtEditPrompt(e.target.value)}
                  placeholder="Give AI edit instructions (e.g. 'make hook punchier', 'shorter')..."
                  className="flex-1 rounded-xl border border-white/10 bg-slate-950 px-3 py-2 text-xs text-white placeholder:text-slate-500"
                />
                <button
                  type="button"
                  disabled={ytGeneratingScript || !ytScript.trim() || !ytEditPrompt.trim()}
                  onClick={() => handleYtGenerateScript(true)}
                  className="inline-flex items-center gap-1.5 rounded-xl border border-white/15 bg-white/5 px-3.5 py-2 text-xs font-semibold text-white hover:bg-white/10 disabled:opacity-40"
                >
                  <RefreshCw className="h-3.5 w-3.5" />
                  Apply Edit
                </button>
              </div>
            </div>

            {/* 2. Voice Studio */}
            <div className="rounded-3xl border border-white/10 bg-slate-900/70 p-5 space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h2 className="text-sm font-semibold text-white flex items-center gap-2">
                  <Mic2 className="h-4 w-4 text-emerald-400" />
                  2. Voice Studio (Adjustable & Playable)
                </h2>
                <div className="flex flex-wrap gap-1">
                  {[
                    { label: "Sweet Cute", rate: 5, pitch: 2, vol: 3, cute: 20 },
                    { label: "Extra Bubbly", rate: 8, pitch: 4, vol: 4, cute: 30 },
                    { label: "Soft Cozy", rate: 0, pitch: 0, vol: 2, cute: 10 },
                    { label: "Natural 1x", rate: 0, pitch: 0, vol: 0, cute: 0 },
                  ].map((p) => (
                    <button
                      key={p.label}
                      type="button"
                      disabled={ytGeneratingVoice}
                      onClick={() => {
                        setYtVoice("gemini:Leda");
                        setYtRate(p.rate);
                        setYtPitch(p.pitch);
                        setYtVolumeDb(p.vol);
                        setYtCuteness(p.cute);
                      }}
                      className="rounded-full border border-pink-400/25 bg-pink-500/10 px-2.5 py-0.5 text-[10px] font-medium text-pink-200 hover:bg-pink-500/20 disabled:opacity-40"
                    >
                      {p.label}
                    </button>
                  ))}
                </div>
              </div>

              <div className={`grid grid-cols-1 gap-3 sm:grid-cols-3 ${ytGeneratingVoice ? "opacity-60 pointer-events-none" : ""}`}>
                <div className="sm:col-span-3">
                  <label className="block text-[11px] text-slate-400 mb-1">Voice</label>
                  <select
                    disabled={ytGeneratingVoice}
                    value={ytVoice}
                    onChange={(e) => setYtVoice(e.target.value)}
                    className="w-full rounded-xl border border-white/10 bg-slate-950 px-3 py-2 text-xs text-white disabled:cursor-not-allowed"
                  >
                    {(voicePresets[ytLang] || [{ id: "en-US-AndrewNeural", label: "Andrew (US Male)" }]).map((v) => (
                      <option key={v.id} value={v.id}>
                        {v.label}
                      </option>
                    ))}
                  </select>
                </div>

                <div>
                  <label className="block text-[11px] text-slate-400 mb-1">Speed: {ytRate >= 0 ? `+${ytRate}%` : `${ytRate}%`}</label>
                  <input
                    type="range"
                    disabled={ytGeneratingVoice}
                    min={-50}
                    max={50}
                    step={5}
                    value={ytRate}
                    onChange={(e) => setYtRate(Number(e.target.value))}
                    className="w-full accent-emerald-400"
                  />
                </div>

                <div>
                  <label className="block text-[11px] text-slate-400 mb-1">Pitch: {ytPitch >= 0 ? `+${ytPitch}Hz` : `${ytPitch}Hz`}</label>
                  <input
                    type="range"
                    disabled={ytGeneratingVoice}
                    min={-20}
                    max={20}
                    step={2}
                    value={ytPitch}
                    onChange={(e) => setYtPitch(Number(e.target.value))}
                    className="w-full accent-emerald-400"
                  />
                </div>

                <div>
                  <label className="block text-[11px] text-slate-400 mb-1">Vocal Boost: {ytVolumeDb >= 0 ? `+${ytVolumeDb}dB` : `${ytVolumeDb}dB`}</label>
                  <input
                    type="range"
                    disabled={ytGeneratingVoice}
                    min={-6}
                    max={12}
                    step={1}
                    value={ytVolumeDb}
                    onChange={(e) => setYtVolumeDb(Number(e.target.value))}
                    className="w-full accent-emerald-400"
                  />
                </div>

                <div>
                  <label className="block text-[11px] text-slate-400 mb-1">Cuteness / Tone: {ytCuteness > 0 ? `+${ytCuteness} (Cute)` : ytCuteness < 0 ? `${ytCuteness} (Deep)` : "0 (Natural)"}</label>
                  <input
                    type="range"
                    disabled={ytGeneratingVoice}
                    min={-20}
                    max={40}
                    step={5}
                    value={ytCuteness}
                    onChange={(e) => setYtCuteness(Number(e.target.value))}
                    className="w-full accent-pink-400"
                  />
                </div>

                <div className="sm:col-span-3 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-white/10 bg-slate-950/60 px-3 py-2">
                  <label className="inline-flex items-center gap-2 text-[11px] text-slate-300 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={ytAllowEdgeFallback}
                      onChange={(e) => setYtAllowEdgeFallback(e.target.checked)}
                      className="rounded border-white/20 bg-slate-900 accent-amber-400"
                    />
                    Allow machine voice (Edge TTS) fallback
                  </label>
                  <label className="inline-flex items-center gap-2 text-[11px] text-slate-300 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={ytAutoFitToVideo}
                      onChange={(e) => setYtAutoFitToVideo(e.target.checked)}
                      className="rounded border-white/20 bg-slate-900 accent-emerald-400"
                    />
                    Continuous gap-free sync to video length ({ytSourceDuration > 0 ? `${ytSourceDuration.toFixed(0)}s` : `${ytDuration}s`})
                  </label>
                  <label className="inline-flex items-center gap-2 text-[11px] text-sky-200 cursor-pointer" title="Uses faster-whisper + VAD to locate exact spoken boundaries">
                    <input
                      type="checkbox"
                      checked={ytUseWhisperSync}
                      onChange={(e) => setYtUseWhisperSync(e.target.checked)}
                      className="rounded border-white/20 bg-slate-900 accent-sky-400"
                    />
                    Whisper Exact Sync
                  </label>
                  <label className="inline-flex items-center gap-2 text-[11px] text-amber-200 cursor-pointer" title="Attaches labeled middle keyframes per chapter so Gemini anchors timestamps visually">
                    <input
                      type="checkbox"
                      checked={ytUseKeyframes}
                      onChange={(e) => setYtUseKeyframes(e.target.checked)}
                      className="rounded border-white/20 bg-slate-900 accent-amber-400"
                    />
                    Keyframe Anchors
                  </label>
                </div>

                <div className="flex items-end">
                  <button
                    type="button"
                    disabled={ytGeneratingVoice || !ytScript.trim()}
                    onClick={handleYtGenerateVoice}
                    className="w-full inline-flex items-center justify-center gap-1.5 rounded-xl bg-emerald-500 px-4 py-2 text-xs font-semibold text-slate-950 hover:bg-emerald-400 disabled:opacity-40"
                  >
                    {ytGeneratingVoice ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Play className="h-3.5 w-3.5" />}
                    {ytGeneratingVoice ? "Generating..." : "Generate Voice"}
                  </button>
                </div>
              </div>

              {ytAudioUrl && (
                <div className="rounded-xl border border-white/10 bg-slate-950 p-3 space-y-2.5">
                  {ytVoiceMeta && (
                    <div className="flex flex-wrap gap-1.5">
                      <span className="rounded-full bg-emerald-500/15 border border-emerald-500/30 px-2.5 py-0.5 text-[10px] font-medium text-emerald-300">
                        {ytVoiceMeta.voice}
                      </span>
                      <span className={`rounded-full border px-2.5 py-0.5 text-[10px] font-medium ${
                        ytVoiceMeta.fallback_used
                          ? "bg-amber-500/15 border-amber-500/30 text-amber-300"
                          : "bg-sky-500/15 border-sky-500/30 text-sky-300"
                      }`}>
                        {ytVoiceMeta.engine}
                      </span>
                      {ytVoiceMeta.api_key_label && (
                        <span className="rounded-full bg-violet-500/15 border border-violet-500/30 px-2.5 py-0.5 text-[10px] font-mono text-violet-200">
                          Key: {ytVoiceMeta.api_key_label}
                        </span>
                      )}
                      {ytVoiceMeta.tts_model && (
                        <span className="rounded-full bg-white/5 border border-white/10 px-2 py-0.5 text-[10px] font-mono text-slate-300">
                          {ytVoiceMeta.tts_model}
                        </span>
                      )}
                      {ytVoiceMeta.aligned_to_scenes && (
                        <span className="rounded-full bg-emerald-500/20 border border-emerald-400/40 px-2.5 py-0.5 text-[10px] font-medium text-emerald-200">
                          Continuous Flow{ytVoiceMeta.sync_method ? ` • ${ytVoiceMeta.sync_method}` : ""}{typeof ytVoiceMeta.max_gap_sec === "number" ? ` (max gap ${ytVoiceMeta.max_gap_sec.toFixed(2)}s)` : ""}
                        </span>
                      )}
                      {ytVoiceMeta.audio_duration_sec ? (
                        <span className={`rounded-full border px-2 py-0.5 text-[10px] font-mono ${
                          ytSourceDuration > 0 && ytVoiceMeta.audio_duration_sec > ytSourceDuration + 1.5
                            ? "bg-rose-500/15 border-rose-500/30 text-rose-300"
                            : "bg-emerald-500/15 border-emerald-500/30 text-emerald-300"
                        }`}>
                          Duration: {ytVoiceMeta.audio_duration_sec.toFixed(1)}s{ytSourceDuration > 0 ? ` / ${ytSourceDuration.toFixed(1)}s` : ""}
                        </span>
                      ) : null}
                      <span className="rounded-full bg-white/5 border border-white/10 px-2 py-0.5 text-[10px] text-slate-300">
                        Speed: {ytVoiceMeta.rate >= 0 ? `+${ytVoiceMeta.rate}%` : `${ytVoiceMeta.rate}%`}
                      </span>
                      <span className="rounded-full bg-white/5 border border-white/10 px-2 py-0.5 text-[10px] text-slate-300">
                        Pitch: {ytVoiceMeta.pitch >= 0 ? `+${ytVoiceMeta.pitch}Hz` : `${ytVoiceMeta.pitch}Hz`}
                      </span>
                      <span className="rounded-full bg-white/5 border border-white/10 px-2 py-0.5 text-[10px] text-slate-300">
                        Boost: {ytVoiceMeta.volume_db >= 0 ? `+${ytVoiceMeta.volume_db}dB` : `${ytVoiceMeta.volume_db}dB`}
                      </span>
                      <span className="rounded-full bg-pink-500/15 border border-pink-500/30 px-2 py-0.5 text-[10px] text-pink-300">
                        Cuteness: {ytVoiceMeta.cuteness >= 0 ? `+${ytVoiceMeta.cuteness}` : ytVoiceMeta.cuteness}
                      </span>
                    </div>
                  )}
                  <div className="flex flex-wrap items-center justify-between gap-2 pt-1 border-t border-white/10">
                    <label className="inline-flex items-center gap-2 text-[11px] font-medium text-sky-200 cursor-pointer">
                      <input
                        type="checkbox"
                        checked={ytSyncPlayVideo}
                        onChange={(e) => {
                          const checked = e.target.checked;
                          setYtSyncPlayVideo(checked);
                          if (!checked && ytSyncVideoRef.current) {
                            ytSyncVideoRef.current.pause();
                          }
                        }}
                        className="rounded border-white/20 bg-slate-900 accent-sky-400"
                      />
                      Play video along with voice (muted, live side-by-side — no render)
                    </label>
                    {ytSyncPlayVideo && (ytSourceVideoUrl || ytPreviewUrl) && (
                      <div className="flex items-center gap-1.5">
                        <button
                          type="button"
                          onClick={() => {
                            const aud = ytAudioRef.current;
                            const vid = ytSyncVideoRef.current;
                            if (!aud) return;
                            if (aud.paused) {
                              if (vid) {
                                vid.muted = true;
                                vid.currentTime = aud.currentTime;
                                void vid.play().catch(() => {});
                              }
                              void aud.play().catch(() => {});
                            } else {
                              aud.pause();
                              vid?.pause();
                            }
                          }}
                          className="rounded-lg bg-sky-500/20 border border-sky-400/30 px-2.5 py-1 text-[10px] font-semibold text-sky-200 hover:bg-sky-500/30"
                        >
                          Play / Pause Sync
                        </button>
                        <button
                          type="button"
                          onClick={() => {
                            const aud = ytAudioRef.current;
                            const vid = ytSyncVideoRef.current;
                            if (aud) aud.currentTime = 0;
                            if (vid) {
                              vid.muted = true;
                              vid.currentTime = 0;
                              void vid.play().catch(() => {});
                            }
                            if (aud) void aud.play().catch(() => {});
                          }}
                          className="rounded-lg bg-white/5 border border-white/10 px-2 py-1 text-[10px] text-slate-300 hover:bg-white/10"
                        >
                          Restart 0:00
                        </button>
                      </div>
                    )}
                  </div>

                  {ytSyncPlayVideo && (ytSourceVideoUrl || ytPreviewUrl) ? (
                    <div className="grid grid-cols-1 gap-3 sm:grid-cols-[170px_1fr] items-start pt-1">
                      <div className="relative overflow-hidden rounded-xl border border-white/10 bg-black flex items-center justify-center">
                        <video
                          ref={ytSyncVideoRef}
                          key={ytSourceVideoUrl || ytPreviewUrl}
                          src={ytSourceVideoUrl || ytPreviewUrl}
                          muted
                          playsInline
                          preload="auto"
                          className="w-full max-h-[280px] aspect-[9/16] object-contain bg-black"
                        />
                        <span className="pointer-events-none absolute top-1.5 left-1.5 rounded bg-black/70 px-1.5 py-0.5 text-[9px] font-mono text-sky-300">
                          LIVE SYNC • {ytLiveTime.toFixed(1)}s
                        </span>
                      </div>

                      <div className="space-y-2.5">
                        <audio
                          ref={ytAudioRef}
                          key={ytAudioUrl}
                          controls
                          src={ytAudioUrl}
                          onPlay={(e) => {
                            const vid = ytSyncVideoRef.current;
                            if (ytSyncPlayVideo && vid) {
                              vid.muted = true;
                              vid.currentTime = e.currentTarget.currentTime;
                              void vid.play().catch(() => {});
                            }
                          }}
                          onPause={() => {
                            ytSyncVideoRef.current?.pause();
                          }}
                          onEnded={() => {
                            ytSyncVideoRef.current?.pause();
                          }}
                          onSeeked={(e) => {
                            const t = e.currentTarget.currentTime;
                            setYtLiveTime(t);
                            const vid = ytSyncVideoRef.current;
                            if (ytSyncPlayVideo && vid) {
                              vid.currentTime = t;
                            }
                          }}
                          onTimeUpdate={(e) => {
                            const t = e.currentTarget.currentTime;
                            setYtLiveTime(t);
                            const vid = ytSyncVideoRef.current;
                            if (ytSyncPlayVideo && vid && !e.currentTarget.paused) {
                              if (vid.paused && t < (vid.duration || 9999)) {
                                vid.muted = true;
                                void vid.play().catch(() => {});
                              }
                              if (Math.abs(vid.currentTime - t) > 0.32) {
                                vid.currentTime = t;
                              }
                            }
                          }}
                          className="w-full h-9"
                        />

                        {(() => {
                          const activeBeat =
                            ytBeats.find((b) => ytLiveTime >= b.start_sec && ytLiveTime < b.end_sec) ||
                            ytBeats[ytBeats.length - 1];
                          if (!activeBeat) {
                            return (
                              <div className="rounded-lg border border-white/5 bg-slate-900/70 p-2.5 text-[11px] text-slate-400">
                                Press play on the voice player — the muted source video on the left plays in lockstep so you can judge timing & feel instantly without rendering.
                              </div>
                            );
                          }
                          return (
                            <div className="rounded-lg border border-sky-400/20 bg-slate-900/80 p-2.5 space-y-1 text-[11px]">
                              <div className="flex items-center justify-between text-[10px] font-mono text-sky-300">
                                <span>
                                  Chapter {activeBeat.beat} ({activeBeat.start_sec.toFixed(1)}s → {activeBeat.end_sec.toFixed(1)}s)
                                </span>
                                {activeBeat.emotion && (
                                  <span className="rounded-full bg-pink-500/15 border border-pink-500/30 px-2 py-0.5 text-[9px] font-sans text-pink-200">
                                    {activeBeat.emotion.replace(/_/g, " ")}
                                  </span>
                                )}
                              </div>
                              {activeBeat.visual_summary && (
                                <div className="text-[10px] text-emerald-300/90">{activeBeat.visual_summary}</div>
                              )}
                              <div className="text-xs text-white leading-relaxed">{activeBeat.narration}</div>
                            </div>
                          );
                        })()}
                      </div>
                    </div>
                  ) : (
                    <audio
                      ref={ytAudioRef}
                      key={ytAudioUrl}
                      controls
                      src={ytAudioUrl}
                      className="w-full h-9"
                    />
                  )}
                </div>
              )}
            </div>
          </div>

          {/* Right Column: Metadata + Video Banner + Subscribe (Single Generate) & Preview */}
          <div className="space-y-6">
            <div className="rounded-3xl border border-white/10 bg-slate-900/70 p-5 space-y-4">
              <div className="flex items-center justify-between">
                <h2 className="text-sm font-semibold text-white flex items-center gap-2">
                  <Wand2 className="h-4 w-4 text-violet-400" />
                  3. Metadata, Video Banner & Subscribe
                </h2>
                <button
                  type="button"
                  disabled={ytGeneratingPkg}
                  onClick={() => handleYtGeneratePackage("all")}
                  className="inline-flex items-center gap-1.5 rounded-xl bg-violet-500 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-violet-400 disabled:opacity-50"
                >
                  {ytGeneratingPkg ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Sparkles className="h-3.5 w-3.5" />}
                  Generate All
                </button>
              </div>

              <input
                type="text"
                value={ytPkgInstruction}
                onChange={(e) => setYtPkgInstruction(e.target.value)}
                placeholder="Optional style/instruction for AI (e.g. 'curiosity gap title, 3-word banner')..."
                className="w-full rounded-xl border border-white/10 bg-slate-950 px-3 py-2 text-xs text-white placeholder:text-slate-500"
              />

              <div className="space-y-3">
                <div>
                  <div className="flex items-center justify-between mb-1">
                    <label className="text-[11px] text-slate-400">YouTube Title</label>
                    <button
                      type="button"
                      onClick={() => handleYtGeneratePackage("metadata")}
                      className="text-[11px] text-violet-300 hover:text-white inline-flex items-center gap-1"
                    >
                      <RefreshCw className="h-3 w-3" /> Regenerate
                    </button>
                  </div>
                  <input
                    type="text"
                    value={ytTitle}
                    onChange={(e) => setYtTitle(e.target.value)}
                    placeholder="Shorts title..."
                    className="w-full rounded-xl border border-white/10 bg-slate-950 px-3 py-2 text-xs text-white"
                  />
                </div>

                <div>
                  <label className="block text-[11px] text-slate-400 mb-1">Description</label>
                  <textarea
                    rows={2}
                    value={ytDescription}
                    onChange={(e) => setYtDescription(e.target.value)}
                    placeholder="Video description & hashtags..."
                    className="w-full rounded-xl border border-white/10 bg-slate-950 p-2.5 text-xs text-white"
                  />
                </div>

                <div>
                  <label className="block text-[11px] text-slate-400 mb-1">Tags (comma-separated)</label>
                  <input
                    type="text"
                    value={ytTags}
                    onChange={(e) => setYtTags(e.target.value)}
                    placeholder="shorts, psychology, viral"
                    className="w-full rounded-xl border border-white/10 bg-slate-950 px-3 py-2 text-xs text-white"
                  />
                </div>

                <div className="pt-2 border-t border-white/10">
                  <div className="flex items-center justify-between mb-1">
                    <label className="text-[11px] text-slate-400">Video Banner Text</label>
                    <button
                      type="button"
                      onClick={() => handleYtGeneratePackage("banner")}
                      className="text-[11px] text-violet-300 hover:text-white inline-flex items-center gap-1"
                    >
                      <RefreshCw className="h-3 w-3" /> Regenerate
                    </button>
                  </div>
                  <input
                    type="text"
                    value={ytBannerText}
                    onChange={(e) => setYtBannerText(e.target.value)}
                    placeholder="Top video banner hook..."
                    className="w-full rounded-xl border border-white/10 bg-slate-950 px-3 py-2 text-xs text-white"
                  />
                </div>

                <div className="pt-2 border-t border-white/10">
                  <div className="flex items-center justify-between mb-1">
                    <label className="inline-flex items-center gap-2 text-xs text-white">
                      <input
                        type="checkbox"
                        checked={ytSubscribeEnabled}
                        onChange={(e) => setYtSubscribeEnabled(e.target.checked)}
                        className="rounded border-white/20"
                      />
                      Include Subscribe Button CTA
                    </label>
                    <button
                      type="button"
                      onClick={() => handleYtGeneratePackage("subscribe")}
                      className="text-[11px] text-violet-300 hover:text-white inline-flex items-center gap-1"
                    >
                      <RefreshCw className="h-3 w-3" /> Regenerate
                    </button>
                  </div>
                  {ytSubscribeEnabled && (
                    <input
                      type="text"
                      value={ytSubscribeText}
                      onChange={(e) => setYtSubscribeText(e.target.value)}
                      placeholder="Subscribe CTA text..."
                      className="w-full rounded-xl border border-white/10 bg-slate-950 px-3 py-2 text-xs text-white"
                    />
                  )}
                </div>
              </div>
            </div>

            {/* 4. Render & Preview */}
            <div className="rounded-3xl border border-white/10 bg-slate-900/70 p-5 space-y-4">
              <div className="flex items-center justify-between">
                <h2 className="text-sm font-semibold text-white flex items-center gap-2">
                  <Film className="h-4 w-4 text-sky-400" />
                  4. Preview Video
                </h2>
                <button
                  type="button"
                  disabled={ytRendering || (!ytAudioPath && !ytScript.trim())}
                  onClick={handleYtRenderPreview}
                  className="inline-flex items-center gap-1.5 rounded-xl bg-sky-500 px-4 py-2 text-xs font-semibold text-slate-950 hover:bg-sky-400 disabled:opacity-40"
                >
                  {ytRendering ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Play className="h-3.5 w-3.5" />}
                  Render Preview
                </button>
              </div>
              {ytPreviewUrl ? (
                <video key={ytPreviewUrl} controls playsInline src={ytPreviewUrl} className="w-full max-h-[380px] rounded-2xl bg-black" />
              ) : (
                <div className="rounded-2xl border border-dashed border-white/10 bg-slate-950/30 p-6 text-center text-xs text-slate-400">
                  Generate your script, voice, and package, then click <strong className="text-white">Render Preview</strong> to watch it here.
                </div>
              )}
            </div>
          </div>
        </div>
        </div>
      )}
    </div>
  );
}
