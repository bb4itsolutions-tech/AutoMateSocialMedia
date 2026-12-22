"use client";

import * as React from "react";
import {
  AlertTriangle,
  CheckCircle2,
  FlaskConical,
  Play,
  RefreshCw,
  RotateCcw,
  Rocket,
  Star,
} from "lucide-react";
import {
  API_BASE,
  compareLabEvalRuns,
  getLabEvalRuns,
  getLabEvalVideos,
  promoteLabEvalRun,
  rateLabEvalRun,
  rollbackLabEval,
  runLabEval,
} from "@/lib/api";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { useToast } from "@/hooks/use-toast";

export function LabEvaluator() {
  const { toast } = useToast();
  const [videos, setVideos] = React.useState<any[]>([]);
  const [selectedVideos, setSelectedVideos] = React.useState<string[]>([]);
  const [runs, setRuns] = React.useState<any[]>([]);
  const [livePromoted, setLivePromoted] = React.useState<any>(null);
  const [estimate, setEstimate] = React.useState<any>(null);

  const [runName, setRunName] = React.useState("");
  const [language, setLanguage] = React.useState("telugu");
  const [rate, setRate] = React.useState(5);
  const [pitch, setPitch] = React.useState(2);
  const [cuteness, setCuteness] = React.useState(20);
  const [useCachedBeats, setUseCachedBeats] = React.useState(true);
  const [runJudge, setRunJudge] = React.useState(false);

  const [running, setRunning] = React.useState(false);
  const [confirmRunOpen, setConfirmRunOpen] = React.useState(false);
  const [confirmPromoteId, setConfirmPromoteId] = React.useState<string | null>(null);

  const [activeRunId, setActiveRunId] = React.useState<string>("");
  const [compareA, setCompareA] = React.useState<string>("");
  const [compareB, setCompareB] = React.useState<string>("");
  const [compareData, setCompareData] = React.useState<any>(null);

  const [ratingVal, setRatingVal] = React.useState(5);
  const [ratingNote, setRatingNote] = React.useState("");

  const loadAll = React.useCallback(async () => {
    try {
      const [vRes, rRes] = await Promise.all([
        getLabEvalVideos(useCachedBeats, runJudge),
        getLabEvalRuns(),
      ]);
      setVideos(vRes.videos || []);
      setLivePromoted(vRes.live_promoted || null);
      setEstimate(vRes.estimate || null);
      setRuns(rRes || []);
      if (!selectedVideos.length && vRes.videos?.length) {
        setSelectedVideos(vRes.videos.map((v: any) => v.name));
      }
      if (rRes?.length) {
        if (!activeRunId) setActiveRunId(rRes[0].run_id);
        if (!compareA) setCompareA(rRes[0].run_id);
        if (!compareB && rRes.length > 1) setCompareB(rRes[1].run_id);
      }
    } catch {
      // ignore initial offline
    }
  }, [useCachedBeats, runJudge, activeRunId, compareA, compareB, selectedVideos.length]);

  React.useEffect(() => {
    loadAll();
  }, [loadAll]);

  React.useEffect(() => {
    if (!compareA || !compareB) {
      setCompareData(null);
      return;
    }
    compareLabEvalRuns(compareA, compareB)
      .then(setCompareData)
      .catch(() => setCompareData(null));
  }, [compareA, compareB]);

  const activeRun = runs.find((r) => r.run_id === activeRunId) || runs[0] || null;
  const estCalls = selectedVideos.reduce((acc, name) => {
    const v = videos.find((x) => x.name === name);
    const script = useCachedBeats && v?.has_cached_beats ? 0 : 1;
    const judge = runJudge ? 1 : 0;
    return acc + script + 1 + judge;
  }, 0);

  const executeRun = async () => {
    setConfirmRunOpen(false);
    setRunning(true);
    try {
      const res = await runLabEval({
        video_names: selectedVideos,
        run_name: runName || undefined,
        language,
        use_cached_beats: useCachedBeats,
        run_judge: runJudge,
        config_override: { rate, pitch, cuteness },
      });
      toast({
        title: `Run complete: ${res.passed_videos}/${res.videos_count} passed`,
        description: `Avg free score ${res.avg_score}% • ${res.actual_api_calls} API calls used.`,
      });
      setActiveRunId(res.run_id);
      setCompareA(res.run_id);
      loadAll();
    } catch (err) {
      toast({
        title: "Eval run failed",
        description: err instanceof Error ? err.message : "Error",
        variant: "destructive",
      });
    } finally {
      setRunning(false);
    }
  };

  return (
    <div className="space-y-5">
      {/* Banner */}
      <div className="glass-card rounded-3xl p-5 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3 border border-purple-500/25">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="text-xl font-bold text-white flex items-center gap-2">
              <FlaskConical className="h-5 w-5 text-purple-400" />
              Lab Scorecard &amp; Experiments
            </h2>
            <span className="rounded-full border border-emerald-500/35 bg-emerald-500/15 px-2.5 py-0.5 text-[11px] font-medium text-emerald-300">
              Experiments never upload
            </span>
          </div>
          <p className="text-xs text-slate-400 mt-1">
            Live promoted:{" "}
            <strong className="text-slate-200">
              {livePromoted?.promoted_from_run || "baseline_v1"}
            </strong>{" "}
            • Daily eval calls:{" "}
            <strong className="text-slate-200">
              {estimate ? `${estimate.used_today}/${estimate.daily_limit}` : "0/30"}
            </strong>
          </p>
        </div>

        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            onClick={loadAll}
            className="inline-flex items-center gap-1.5 rounded-full border border-white/15 bg-slate-900 px-3 py-1.5 text-xs text-slate-200 hover:bg-white/10"
          >
            <RefreshCw className="h-3.5 w-3.5" /> Refresh
          </button>
          <button
            type="button"
            onClick={async () => {
              try {
                await rollbackLabEval();
                toast({ title: "Rolled back to previous promoted version" });
                loadAll();
              } catch (err) {
                toast({
                  title: "Rollback unavailable",
                  description: err instanceof Error ? err.message : "No previous version",
                  variant: "destructive",
                });
              }
            }}
            className="inline-flex items-center gap-1.5 rounded-full border border-amber-500/35 bg-amber-500/15 px-3 py-1.5 text-xs font-medium text-amber-200 hover:bg-amber-500/25"
          >
            <RotateCcw className="h-3.5 w-3.5" /> Rollback
          </button>
        </div>
      </div>

      {/* Panels 1 & 2: Test Set + One Change & Run */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
        <section className="glass-card rounded-3xl p-5 space-y-3">
          <h3 className="text-sm font-semibold text-white">1. Test Set (backend/data/lab_eval/videos)</h3>
          {videos.length === 0 ? (
            <div className="rounded-2xl border border-dashed border-white/15 bg-slate-900/50 p-4 text-xs text-slate-400">
              No test videos yet. Drop up to 5 `.mp4` test clips into{" "}
              <code className="text-purple-300">backend/data/lab_eval/videos/</code> and click Refresh.
            </div>
          ) : (
            <div className="space-y-2 max-h-56 overflow-y-auto">
              {videos.map((v) => {
                const checked = selectedVideos.includes(v.name);
                return (
                  <label
                    key={v.name}
                    className="flex items-center justify-between gap-2 rounded-xl border border-white/10 bg-slate-900/70 px-3 py-2 text-xs cursor-pointer"
                  >
                    <div className="flex items-center gap-2 min-w-0">
                      <input
                        type="checkbox"
                        checked={checked}
                        onChange={(e) =>
                          setSelectedVideos((prev) =>
                            e.target.checked ? [...prev, v.name] : prev.filter((x) => x !== v.name)
                          )
                        }
                      />
                      <span className="truncate text-white font-medium">{v.name}</span>
                    </div>
                    <div className="flex items-center gap-2 shrink-0 text-[11px] text-slate-400">
                      <span>{v.duration_sec}s</span>
                      {v.has_cached_beats && (
                        <span className="rounded bg-emerald-500/15 px-1.5 py-0.5 text-emerald-300">
                          cached beats
                        </span>
                      )}
                    </div>
                  </label>
                );
              })}
            </div>
          )}
        </section>

        <section className="glass-card rounded-3xl p-5 space-y-3">
          <h3 className="text-sm font-semibold text-white">2. Set One Change &amp; Run</h3>
          <div className="grid grid-cols-2 gap-2.5 text-xs">
            <input
              type="text"
              value={runName}
              onChange={(e) => setRunName(e.target.value)}
              placeholder="Experiment name (e.g. wps-1.25-pitch-2)"
              className="col-span-2 rounded-xl border border-white/10 bg-slate-900 px-3 py-2 text-white"
            />
            <select
              value={language}
              onChange={(e) => setLanguage(e.target.value)}
              className="rounded-xl border border-white/10 bg-slate-900 px-3 py-2 text-white"
            >
              <option value="telugu">Language: Telugu</option>
              <option value="hindi">Language: Hindi</option>
              <option value="english">Language: English</option>
            </select>
            <div className="flex items-center justify-between rounded-xl border border-white/10 bg-slate-900 px-3 py-2 text-slate-300">
              <span>Speed: +{rate}%</span>
              <input type="range" min={-10} max={20} value={rate} onChange={(e) => setRate(Number(e.target.value))} className="w-20 accent-purple-500" />
            </div>
            <div className="flex items-center justify-between rounded-xl border border-white/10 bg-slate-900 px-3 py-2 text-slate-300">
              <span>Pitch: +{pitch}Hz</span>
              <input type="range" min={-4} max={6} value={pitch} onChange={(e) => setPitch(Number(e.target.value))} className="w-20 accent-purple-500" />
            </div>
            <div className="flex items-center justify-between rounded-xl border border-white/10 bg-slate-900 px-3 py-2 text-slate-300">
              <span>Cuteness: {cuteness}%</span>
              <input type="range" min={0} max={50} step={5} value={cuteness} onChange={(e) => setCuteness(Number(e.target.value))} className="w-20 accent-pink-500" />
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-4 text-xs text-slate-300">
            <label className="inline-flex items-center gap-1.5 cursor-pointer">
              <input type="checkbox" checked={useCachedBeats} onChange={(e) => setUseCachedBeats(e.target.checked)} />
              Reuse cached beats (saves script calls)
            </label>
            <label className="inline-flex items-center gap-1.5 cursor-pointer">
              <input type="checkbox" checked={runJudge} onChange={(e) => setRunJudge(e.target.checked)} />
              Run Gemini Judge on passing videos
            </label>
          </div>

          <div className="flex items-center justify-between pt-1">
            <span className="text-xs text-slate-400">
              Estimated calls: <strong className="text-amber-300">{estCalls}</strong> Gemini call(s)
            </span>
            <button
              type="button"
              disabled={running || selectedVideos.length === 0}
              onClick={() => (estCalls > 2 ? setConfirmRunOpen(true) : executeRun())}
              className="inline-flex items-center gap-1.5 rounded-full bg-purple-600 px-4 py-2 text-xs font-semibold text-white hover:bg-purple-500 disabled:opacity-50"
            >
              <Play className="h-3.5 w-3.5" />
              {running ? "Running Eval..." : "Run Evaluation"}
            </button>
          </div>
        </section>
      </div>

      {/* Panel 3: Scorecard & Problem List */}
      <section className="glass-card rounded-3xl p-5 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-sm font-semibold text-white">3. Scorecard &amp; Problem List</h3>
          {runs.length > 0 && (
            <select
              value={activeRun?.run_id || ""}
              onChange={(e) => setActiveRunId(e.target.value)}
              className="rounded-xl border border-white/10 bg-slate-900 px-3 py-1.5 text-xs text-white"
            >
              {runs.map((r) => (
                <option key={r.run_id} value={r.run_id}>
                  {r.run_name} • {r.passed_videos}/{r.videos_count} passed ({r.avg_score}%)
                </option>
              ))}
            </select>
          )}
        </div>

        {!activeRun ? (
          <p className="text-xs text-slate-400">
            No evaluation runs yet. Run an evaluation above to see the 7 free checks and failing timestamps.
          </p>
        ) : (
          <div className="space-y-3">
            {(activeRun.results || []).map((r: any) => {
              const fs = r.free_score || {};
              const fails = fs.failures || [];
              return (
                <div key={r.video} className="rounded-2xl border border-white/10 bg-slate-900/75 p-4 space-y-2">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      {fs.passed ? (
                        <CheckCircle2 className="h-4 w-4 text-emerald-400" />
                      ) : (
                        <AlertTriangle className="h-4 w-4 text-amber-400" />
                      )}
                      <span className="text-sm font-semibold text-white">{r.video}</span>
                      <span className="rounded-full bg-white/10 px-2 py-0.5 text-[11px] text-slate-200">
                        Score: {fs.score ?? 0}% ({fs.passed_checks ?? 0}/{fs.total_checks ?? 7})
                      </span>
                      <span className="text-[11px] text-slate-400">
                        {r.tts_engine} • {r.sync_method}
                      </span>
                    </div>
                    {r.judge && (
                      <span className="text-xs text-purple-300">
                        Judge: Screen {r.judge.avg_matches_screen}/5 • Natural {r.judge.avg_natural_telugu}/5
                      </span>
                    )}
                  </div>

                  {fails.length > 0 ? (
                    <div className="space-y-1 pl-6 text-xs text-amber-200">
                      {fails.map((f: any, idx: number) => (
                        <div key={idx}>
                          • Beat {f.beat} @ {Number(f.timestamp || 0).toFixed(2)}s —{" "}
                          <strong>{f.check}</strong>: {f.detail}
                        </div>
                      ))}
                    </div>
                  ) : (
                    <p className="pl-6 text-xs text-emerald-300">All 7 free checks passed.</p>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </section>

      {/* Panels 4 & 5: Side-by-Side Comparison + Rate & Promote */}
      {runs.length >= 1 && (
        <section className="glass-card rounded-3xl p-5 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-sm font-semibold text-white">4 &amp; 5. Compare, Rate &amp; Promote</h3>
            {activeRun && (
              <button
                type="button"
                onClick={() => setConfirmPromoteId(activeRun.run_id)}
                className="inline-flex items-center gap-1.5 rounded-full bg-emerald-500 px-4 py-1.5 text-xs font-semibold text-slate-950 hover:bg-emerald-400"
              >
                <Rocket className="h-3.5 w-3.5" /> Promote {activeRun.run_name}
              </button>
            )}
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-xs">
            <select
              value={compareA}
              onChange={(e) => setCompareA(e.target.value)}
              className="rounded-xl border border-white/10 bg-slate-900 px-3 py-2 text-white"
            >
              {runs.map((r) => (
                <option key={r.run_id} value={r.run_id}>
                  Run A: {r.run_name} ({r.avg_score}%)
                </option>
              ))}
            </select>
            <select
              value={compareB}
              onChange={(e) => setCompareB(e.target.value)}
              className="rounded-xl border border-white/10 bg-slate-900 px-3 py-2 text-white"
            >
              <option value="">Select Run B to compare...</option>
              {runs.map((r) => (
                <option key={r.run_id} value={r.run_id}>
                  Run B: {r.run_name} ({r.avg_score}%)
                </option>
              ))}
            </select>
          </div>

          {compareData?.pairs?.length > 0 && (
            <div className="space-y-3">
              {compareData.pairs.map((p: any) => (
                <div key={p.video} className="grid grid-cols-1 md:grid-cols-2 gap-3 rounded-2xl border border-white/10 bg-slate-900/60 p-3">
                  <div className="space-y-1.5">
                    <div className="text-xs font-medium text-white">
                      Run A ({p.a?.free_score?.score ?? 0}%) — {p.video}
                    </div>
                    {p.a?.video_url && (
                      <video controls src={`${API_BASE}${p.a.video_url}`} className="w-full max-h-64 rounded-xl bg-black" />
                    )}
                  </div>
                  <div className="space-y-1.5">
                    <div className="text-xs font-medium text-white">
                      Run B ({p.b?.free_score?.score ?? "—"}%) — {p.video}
                    </div>
                    {p.b?.video_url ? (
                      <video controls src={`${API_BASE}${p.b.video_url}`} className="w-full max-h-64 rounded-xl bg-black" />
                    ) : (
                      <div className="flex h-40 items-center justify-center rounded-xl border border-dashed border-white/10 text-xs text-slate-500">
                        Not rendered in Run B
                      </div>
                    )}
                  </div>
                </div>
              ))}
            </div>
          )}

          {activeRun && (
            <div className="flex flex-wrap items-center gap-2 border-t border-white/10 pt-3 text-xs">
              <span className="text-slate-300 flex items-center gap-1">
                <Star className="h-3.5 w-3.5 text-amber-400" /> Your rating:
              </span>
              <select
                value={ratingVal}
                onChange={(e) => setRatingVal(Number(e.target.value))}
                className="rounded-lg border border-white/10 bg-slate-900 px-2 py-1 text-white"
              >
                {[5, 4, 3, 2, 1].map((n) => (
                  <option key={n} value={n}>{n} / 5</option>
                ))}
              </select>
              <input
                type="text"
                value={ratingNote}
                onChange={(e) => setRatingNote(e.target.value)}
                placeholder="Notes (e.g. Beat 4 felt rushed)..."
                className="flex-1 min-w-[180px] rounded-lg border border-white/10 bg-slate-900 px-3 py-1 text-white"
              />
              <button
                type="button"
                onClick={async () => {
                  await rateLabEvalRun(activeRun.run_id, ratingVal, ratingNote);
                  toast({ title: "Saved rating" });
                  setRatingNote("");
                  loadAll();
                }}
                className="rounded-full bg-white/10 px-3 py-1 font-medium text-white hover:bg-white/20"
              >
                Save rating
              </button>
            </div>
          )}
        </section>
      )}

      <ConfirmDialog
        open={confirmRunOpen}
        title="Run Lab Evaluation?"
        description={`This will spend about ${estCalls} Gemini API calls across ${selectedVideos.length} test video(s). Experiments never upload to YouTube.`}
        confirmLabel="Run Evaluation"
        onCancel={() => setConfirmRunOpen(false)}
        onConfirm={executeRun}
      />

      <ConfirmDialog
        open={Boolean(confirmPromoteId)}
        title="Promote this Lab config?"
        description="This sets the selected run's voice & pacing settings as the live promoted config."
        confirmLabel="Promote"
        onCancel={() => setConfirmPromoteId(null)}
        onConfirm={async () => {
          if (!confirmPromoteId) return;
          await promoteLabEvalRun(confirmPromoteId);
          toast({ title: "Promoted Lab config" });
          setConfirmPromoteId(null);
          loadAll();
        }}
      />
    </div>
  );
}
