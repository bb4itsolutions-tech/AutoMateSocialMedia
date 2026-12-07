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
  generateDramaScript,
  getLabState,
  queueDramaToYouTube,
  renderDramaMovie,
  runLabTestRender,
  syncDailyIntoLab,
  updateLabRules,
  type DramaLine,
  type LabState,
} from "@/lib/api";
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
  const [mode, setMode] = React.useState<"lab" | "drama">("lab");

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
  }, [load]);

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
            <button
              type="button"
              onClick={() => setMode("drama")}
              className={`inline-flex items-center gap-2 rounded-xl px-4 py-2 text-xs font-semibold transition ${
                mode === "drama"
                  ? "bg-white text-slate-950 shadow"
                  : "text-slate-300 hover:text-white hover:bg-white/5"
              }`}
            >
              <Film className="h-3.5 w-3.5" />
              2. Ghibli Drama Maker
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

      {!loading && mode === "drama" && state && (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
          <div className="lg:col-span-7 glass-card rounded-3xl p-5 space-y-4">
            <div>
              <h2 className="text-base font-semibold text-white flex items-center gap-2">
                <Sparkles className="h-4 w-4 text-purple-400" />
                Create a Multi-Voice Drama Video
              </h2>
              <p className="text-xs text-slate-400">
                Writes a 2–3 character movie scene (not plain narration), gives each character their own voice, adds music, and saves to your chosen folder.
              </p>
            </div>

            <textarea
              rows={2}
              value={dramaTopic}
              onChange={(e) => setDramaTopic(e.target.value)}
              placeholder="Write your short story or drama scene idea..."
              className="w-full rounded-2xl border border-white/10 bg-slate-950/70 p-3.5 text-sm text-white placeholder:text-slate-500 focus:outline-none focus:ring-2 focus:ring-purple-500/40"
            />

            <div className="flex flex-wrap items-center gap-2.5">
              <select
                aria-label="Drama language"
                value={dramaLang}
                onChange={(e) => setDramaLang(e.target.value as "telugu" | "hindi" | "english")}
                className="rounded-full border border-white/10 bg-slate-950 px-3.5 py-2 text-xs font-medium text-slate-200"
              >
                <option value="telugu">Language: Telugu</option>
                <option value="hindi">Language: Hindi</option>
                <option value="english">Language: English</option>
              </select>

              <select
                aria-label="Drama length"
                value={dramaDuration}
                onChange={(e) => setDramaDuration(Number(e.target.value))}
                className="rounded-full border border-white/10 bg-slate-950 px-3.5 py-2 text-xs font-medium text-slate-200"
              >
                <option value={25}>Length: ~25s</option>
                <option value={35}>Length: ~35s</option>
                <option value={50}>Length: ~50s</option>
              </select>

              <button
                type="button"
                onClick={handleGenerateDramaScript}
                disabled={generatingScript}
                className="inline-flex items-center gap-2 rounded-full bg-white px-4 py-2 text-xs font-semibold text-slate-950 hover:bg-slate-200 transition disabled:opacity-60"
              >
                {generatingScript ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Mic2 className="h-3.5 w-3.5" />}
                {generatingScript ? "Writing Script..." : "1. Write Character Script"}
              </button>
            </div>

            {dramaLines.length > 0 && (
              <div className="space-y-3 pt-3 border-t border-white/10">
                <div className="flex flex-wrap items-center gap-2">
                  <input
                    type="text"
                    value={dramaTitle}
                    onChange={(e) => setDramaTitle(e.target.value)}
                    placeholder="Video Title..."
                    className="flex-1 rounded-full border border-white/10 bg-slate-950 px-4 py-2 text-xs font-semibold text-white"
                  />
                  <span className="inline-flex items-center gap-1 rounded-full border border-purple-400/25 bg-purple-500/15 px-3 py-1.5 text-[11px] font-medium text-purple-200">
                    <Music className="h-3 w-3" /> {dramaMood.replace(/_/g, " ")}
                  </span>
                </div>

                <div className="max-h-64 overflow-y-auto space-y-2 pr-1">
                  {dramaLines.map((ln, idx) => (
                    <div key={idx} className="rounded-2xl border border-white/10 bg-slate-950/60 p-3 space-y-2">
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-xs font-semibold text-purple-300">
                          {ln.speaker} <span className="text-slate-500 font-normal">({ln.emotion})</span>
                        </span>
                        <select
                          aria-label={`Voice for ${ln.speaker}`}
                          value={ln.voice_profile}
                          onChange={(e) => {
                            const next = [...dramaLines];
                            next[idx] = { ...ln, voice_profile: e.target.value as DramaLine["voice_profile"] };
                            setDramaLines(next);
                          }}
                          className="rounded-full border border-white/10 bg-slate-900 px-2.5 py-1 text-[10px] font-medium text-slate-200"
                        >
                          <option value="cute_female">Voice: Cute Female</option>
                          <option value="warm_female">Voice: Warm Female</option>
                          <option value="male">Voice: Male</option>
                        </select>
                      </div>
                      <input
                        type="text"
                        value={ln.text}
                        onChange={(e) => {
                          const next = [...dramaLines];
                          next[idx] = { ...ln, text: e.target.value };
                          setDramaLines(next);
                        }}
                        className="w-full rounded-xl border border-white/10 bg-slate-900/80 px-3 py-1.5 text-xs text-white"
                      />
                    </div>
                  ))}
                </div>

                <div className="flex flex-col sm:flex-row gap-2.5 pt-1">
                  <div className="relative flex-1">
                    <FolderOutput className="h-3.5 w-3.5 text-slate-400 absolute left-3.5 top-1/2 -translate-y-1/2" />
                    <input
                      type="text"
                      value={dramaOutDir}
                      onChange={(e) => setDramaOutDir(e.target.value)}
                      placeholder="Folder path to save Drama videos..."
                      className="w-full h-10 rounded-full border border-white/10 bg-slate-950 pl-9 pr-3 text-[11px] text-slate-200"
                    />
                  </div>
                  <button
                    type="button"
                    onClick={handleRenderDrama}
                    disabled={renderingDrama}
                    className="inline-flex items-center justify-center gap-2 rounded-full bg-gradient-to-r from-purple-500 to-pink-500 px-5 h-10 text-xs font-semibold text-white hover:opacity-95 transition disabled:opacity-60"
                  >
                    {renderingDrama ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Film className="h-3.5 w-3.5" />}
                    {renderingDrama ? "Creating Video..." : "2. Create Drama Video"}
                  </button>
                </div>
              </div>
            )}
          </div>

          <div className="lg:col-span-5 glass-card rounded-3xl p-5 space-y-3">
            <div>
              <h2 className="text-base font-semibold text-white">Your Created Drama Videos</h2>
              <p className="text-[11px] text-slate-400 truncate">
                Saved in: <code className="text-slate-300">{state.drama_output_dir}</code>
              </p>
            </div>

            <div className="space-y-3 max-h-[460px] overflow-y-auto pr-1">
              {state.drama_renders.map((d) => (
                <div key={d.id} className="rounded-2xl border border-white/10 bg-slate-950/60 p-3.5 space-y-2.5">
                  <div className="flex items-center justify-between gap-2">
                    <div className="text-xs font-semibold text-white line-clamp-1">{d.title}</div>
                    <span className="text-[11px] text-slate-400">{d.duration_sec}s</span>
                  </div>
                  <video
                    src={`${API_BASE}${d.media_url}`}
                    controls
                    className="w-full max-h-52 rounded-xl bg-black object-contain"
                  />
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-[11px] text-slate-400">
                      {d.voices_used.length} voices · {d.music_mood.replace(/_/g, " ")}
                    </span>
                    {d.queued_to_yt ? (
                      <span className="inline-flex items-center gap-1 text-[11px] font-semibold text-emerald-400">
                        <CheckCircle2 className="h-3.5 w-3.5" /> Queued to YouTube 2D
                      </span>
                    ) : (
                      <button
                        type="button"
                        onClick={() => handleQueueDrama(d.id)}
                        className="inline-flex items-center gap-1.5 rounded-full bg-white px-3.5 py-1.5 text-[11px] font-semibold text-slate-950 hover:bg-slate-200 transition"
                      >
                        <Send className="h-3 w-3" /> Send to YouTube 2D
                      </button>
                    )}
                  </div>
                </div>
              ))}

              {!state.drama_renders.length && (
                <div className="rounded-2xl border border-dashed border-white/10 bg-slate-950/30 p-8 text-center text-xs text-slate-400">
                  Click <strong className="text-white">1. Write Character Script</strong> on the left, review the voices, then click <strong className="text-white">2. Create Drama Video</strong>.
                </div>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
