"use client";

import * as React from "react";
import {
  RefreshCw,
  TrendingUp,
  Sparkles,
  Flame,
  Ban,
  FlaskConical,
  Youtube,
  Instagram,
  CheckCircle2,
} from "lucide-react";
import {
  getLearningSummary,
  getSchedulerStatus,
  researchNiche,
  runDailyLearning,
  syncLearningStats,
  type SchedulerStatus,
} from "@/lib/api";
import { useToast } from "@/hooks/use-toast";

export default function DashboardPage() {
  const { toast } = useToast();
  const [sched, setSched] = React.useState<SchedulerStatus | null>(null);
  const [learning, setLearning] = React.useState<Record<string, any> | null>(null);
  const [niche, setNiche] = React.useState("telugu mini vlog story");
  const [syncing, setSyncing] = React.useState(false);
  const [learningBusy, setLearningBusy] = React.useState(false);

  const load = React.useCallback(async () => {
    try {
      const [s, l] = await Promise.all([
        getSchedulerStatus().catch(() => null),
        getLearningSummary().catch(() => null),
      ]);
      setSched(s);
      setLearning(l);
    } catch {
      // ignore
    }
  }, []);

  React.useEffect(() => {
    load();
    const timer = setInterval(load, 15000);
    return () => clearInterval(timer);
  }, [load]);

  const playbook = learning?.playbook || {};
  const igCh = learning?.channels?.ig || {};
  const ytCh = learning?.channels?.youtube_2d || {};

  return (
    <div className="w-full space-y-5">
      {/* Top Bar */}
      <div className="glass-card rounded-3xl p-5 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-white">Channel Stats &amp; Learning Dashboard</h1>
          <p className="text-xs text-slate-400">
            Daily Cycles: <strong className="text-purple-300">{learning?.daily_runs ?? 0}</strong> · Synced Videos:{" "}
            <strong className="text-slate-200">{learning?.synced_youtube_videos ?? 0}</strong> · Viral Breakdowns:{" "}
            <strong className="text-slate-200">{learning?.viral_breakdowns_count ?? 0}</strong>
          </p>
        </div>

        <div className="flex flex-wrap gap-2.5">
          <button
            type="button"
            disabled={syncing}
            onClick={async () => {
              setSyncing(true);
              try {
                const res = await syncLearningStats();
                toast({
                  title: "YouTube Channels Synced",
                  description: `Synced ${res?.synced ?? 0} video(s) across connected channels.`,
                });
                load();
              } catch (err) {
                toast({
                  title: "Sync failed",
                  description: err instanceof Error ? err.message : "Error",
                  variant: "destructive",
                });
              } finally {
                setSyncing(false);
              }
            }}
            className="inline-flex items-center gap-2 rounded-full bg-white px-4 py-2 text-xs font-semibold text-slate-950 hover:bg-slate-200 disabled:opacity-60"
          >
            <TrendingUp className={`h-3.5 w-3.5 ${syncing ? "animate-pulse" : ""}`} />
            {syncing ? "Syncing Channels..." : "Sync YouTube Performance"}
          </button>

          <button
            type="button"
            disabled={learningBusy}
            onClick={async () => {
              setLearningBusy(true);
              try {
                await runDailyLearning();
                toast({ title: "Daily Learning Updated" });
                load();
              } catch (err) {
                toast({
                  title: "Daily learning failed",
                  description: err instanceof Error ? err.message : "Error",
                  variant: "destructive",
                });
              } finally {
                setLearningBusy(false);
              }
            }}
            className="inline-flex items-center gap-2 rounded-full bg-purple-500 px-4 py-2 text-xs font-semibold text-white hover:bg-purple-400 disabled:opacity-60"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${learningBusy ? "animate-spin" : ""}`} />
            {learningBusy ? "Learning..." : "Run Daily Learning"}
          </button>
        </div>
      </div>

      {/* TWO-COLUMN FULL-PAGE SPLIT: IG DETAILS | YOUTUBE DETAILS */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-5 items-start">
        {/* LEFT BAR: IG DETAILS */}
        <div className="glass-card rounded-3xl p-6 space-y-5">
          <div className="flex items-center justify-between gap-2 pb-3 border-b border-white/10">
            <div className="flex items-center gap-2.5">
              <span className="h-9 w-9 rounded-xl bg-pink-500/15 flex items-center justify-center">
                <Instagram className="h-5 w-5 text-pink-400" />
              </span>
              <div>
                <h2 className="text-base font-bold text-white">{igCh.title || "Channel 1 · IG Reels"}</h2>
                <p className="text-[11px] text-slate-400">Instagram → YouTube Shorts</p>
              </div>
            </div>
            <span className={`rounded-full px-3 py-1 text-[11px] font-semibold ${igCh.connected ? "bg-emerald-500/20 text-emerald-300" : "bg-amber-500/20 text-amber-300"}`}>
              {igCh.connected ? "Connected" : "Not Connected"}
            </span>
          </div>

          {/* IG Channel Stats */}
          <div className="grid grid-cols-3 gap-3 text-center">
            <div className="rounded-2xl border border-white/10 bg-slate-950/60 p-3">
              <div className="text-xl font-bold text-white tabular-nums">
                {igCh.subscribers != null ? Number(igCh.subscribers).toLocaleString() : "—"}
              </div>
              <div className="text-[11px] text-slate-400">Subscribers</div>
            </div>
            <div className="rounded-2xl border border-white/10 bg-slate-950/60 p-3">
              <div className="text-xl font-bold text-white tabular-nums">
                {igCh.video_count != null ? igCh.video_count : (igCh.tracked_videos ?? 0)}
              </div>
              <div className="text-[11px] text-slate-400">{igCh.video_count != null ? "Videos" : "Synced Videos"}</div>
            </div>
            <div className="rounded-2xl border border-white/10 bg-slate-950/60 p-3">
              <div className="text-xl font-bold text-white tabular-nums">
                {Number(igCh.tracked_likes ?? 0).toLocaleString()}
              </div>
              <div className="text-[11px] text-slate-400">Tracked Likes</div>
            </div>
          </div>

          {/* IG Auto-Pilot Today & Quota */}
          <div className="rounded-2xl border border-white/10 bg-slate-950/60 p-4 flex items-center justify-between text-xs">
            <span className="text-slate-300">
              Today&apos;s Uploads: <strong className="text-white">{sched ? `${sched.ig_uploads_today} / ${sched.ig_daily_limit}` : "—"}</strong>
            </span>
            <span className="text-slate-300">
              API Units Left: <strong className="text-emerald-300">{sched ? sched.ig_units_left.toLocaleString() : "—"}</strong>
            </span>
          </div>

          {/* IG Learned Vibes & Visual FX */}
          <div className="space-y-3">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-400 flex items-center gap-1.5">
              <Flame className="h-3.5 w-3.5 text-amber-400" /> Learned Vibes &amp; Visual Effects
            </h3>
            <div className="flex flex-wrap gap-1.5 text-xs">
              {(learning?.top_vibes || []).map(([name, count]: [string, number]) => (
                <span key={name} className="rounded-full border border-pink-400/25 bg-pink-500/10 px-3 py-1 text-pink-200">
                  Vibe: {name} ({count})
                </span>
              ))}
              {(learning?.top_effects || []).map(([name, count]: [string, number]) => (
                <span key={name} className="rounded-full border border-purple-400/25 bg-purple-500/10 px-3 py-1 text-purple-200">
                  {name} ({count})
                </span>
              ))}
            </div>
          </div>

          {/* IG Playbook (Keep & Avoid) */}
          <div className="space-y-2.5">
            <div className="rounded-2xl border border-emerald-500/20 bg-slate-950/60 p-3.5 space-y-1.5">
              <div className="text-xs font-semibold text-emerald-300 flex items-center gap-1.5">
                <CheckCircle2 className="h-3.5 w-3.5" /> Winning Patterns (Keep)
              </div>
              {(playbook.winning_patterns || []).map((w: string, i: number) => (
                <p key={i} className="text-xs text-slate-300">• {w}</p>
              ))}
            </div>
            <div className="rounded-2xl border border-rose-500/20 bg-slate-950/60 p-3.5 space-y-1.5">
              <div className="text-xs font-semibold text-rose-300 flex items-center gap-1.5">
                <Ban className="h-3.5 w-3.5" /> Underperforming (Avoid)
              </div>
              {(playbook.avoid_patterns || []).map((a: string, i: number) => (
                <p key={i} className="text-xs text-slate-300">• {a}</p>
              ))}
            </div>
          </div>

          {/* IG Recent Winning Hooks */}
          <div className="space-y-2">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-400">IG Winning Hooks</h3>
            <div className="space-y-1.5 max-h-48 overflow-y-auto pr-1">
              {(learning?.recent_hooks || []).map((h: string, i: number) => (
                <div key={i} className="rounded-xl border border-white/10 bg-slate-950/60 px-3 py-2 text-xs text-slate-200">
                  &ldquo;{h}&rdquo;
                </div>
              ))}
            </div>
          </div>
        </div>

        {/* RIGHT BAR: YOUTUBE 2D DETAILS */}
        <div className="glass-card rounded-3xl p-6 space-y-5">
          <div className="flex items-center justify-between gap-2 pb-3 border-b border-white/10">
            <div className="flex items-center gap-2.5">
              <span className="h-9 w-9 rounded-xl bg-red-500/15 flex items-center justify-center">
                <Youtube className="h-5 w-5 text-red-400" />
              </span>
              <div>
                <h2 className="text-base font-bold text-white">{ytCh.title || "Channel 2 · YouTube 2D Studio"}</h2>
                <p className="text-[11px] text-slate-400">2D / Ghibli Story Narration</p>
              </div>
            </div>
            <span className={`rounded-full px-3 py-1 text-[11px] font-semibold ${ytCh.connected ? "bg-emerald-500/20 text-emerald-300" : "bg-amber-500/20 text-amber-300"}`}>
              {ytCh.connected ? "Connected" : "Not Connected"}
            </span>
          </div>

          {/* YT 2D Channel Stats */}
          <div className="grid grid-cols-3 gap-3 text-center">
            <div className="rounded-2xl border border-white/10 bg-slate-950/60 p-3">
              <div className="text-xl font-bold text-white tabular-nums">
                {ytCh.subscribers != null ? Number(ytCh.subscribers).toLocaleString() : "—"}
              </div>
              <div className="text-[11px] text-slate-400">Subscribers</div>
            </div>
            <div className="rounded-2xl border border-white/10 bg-slate-950/60 p-3">
              <div className="text-xl font-bold text-white tabular-nums">
                {ytCh.video_count != null ? ytCh.video_count : (ytCh.tracked_videos ?? 0)}
              </div>
              <div className="text-[11px] text-slate-400">{ytCh.video_count != null ? "Videos" : "Synced Videos"}</div>
            </div>
            <div className="rounded-2xl border border-white/10 bg-slate-950/60 p-3">
              <div className="text-xl font-bold text-white tabular-nums">
                {Number(ytCh.tracked_likes ?? 0).toLocaleString()}
              </div>
              <div className="text-[11px] text-slate-400">Tracked Likes</div>
            </div>
          </div>

          {/* YT 2D Auto-Pilot Today & Quota */}
          <div className="rounded-2xl border border-white/10 bg-slate-950/60 p-4 flex items-center justify-between text-xs">
            <span className="text-slate-300">
              Today&apos;s Uploads: <strong className="text-white">{sched ? `${sched.yt_uploads_today} / ${sched.yt_daily_limit}` : "—"}</strong>
            </span>
            <span className="text-slate-300">
              API Units Left: <strong className="text-emerald-300">{sched ? sched.yt_units_left.toLocaleString() : "—"}</strong>
            </span>
          </div>

          {/* YT 2D Languages, Tones & Niches */}
          <div className="space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-400 flex items-center gap-1.5">
                <Sparkles className="h-3.5 w-3.5 text-purple-400" /> Learned Story Styles &amp; Niches
              </h3>
              <form
                onSubmit={async (e) => {
                  e.preventDefault();
                  if (!niche.trim()) return;
                  setLearningBusy(true);
                  try {
                    await researchNiche(niche.trim());
                    toast({ title: "Studied viral Shorts in niche" });
                    load();
                  } finally {
                    setLearningBusy(false);
                  }
                }}
                className="flex gap-1.5"
              >
                <input
                  type="text"
                  value={niche}
                  onChange={(e) => setNiche(e.target.value)}
                  placeholder="Study niche..."
                  className="rounded-full border border-white/10 bg-slate-950 px-3 py-1 text-[11px] text-white"
                />
                <button type="submit" disabled={learningBusy} className="rounded-full bg-white px-3 py-1 text-[11px] font-semibold text-slate-950">
                  Study
                </button>
              </form>
            </div>
            <div className="flex flex-wrap gap-1.5 text-xs">
              {(learning?.top_languages || []).map(([name, count]: [string, number]) => (
                <span key={name} className="rounded-full border border-blue-400/25 bg-blue-500/10 px-3 py-1 text-blue-200">
                  Lang: {name} ({count})
                </span>
              ))}
              {(learning?.top_tones || []).map(([name, count]: [string, number]) => (
                <span key={name} className="rounded-full border border-white/10 bg-white/5 px-3 py-1 text-slate-200">
                  Tone: {name} ({count})
                </span>
              ))}
              {(learning?.tracked_niches || []).map((n: string) => (
                <span key={n} className="rounded-full border border-emerald-400/25 bg-emerald-500/10 px-3 py-1 text-emerald-200">
                  {n}
                </span>
              ))}
            </div>
          </div>

          {/* Next Experiments */}
          <div className="rounded-2xl border border-purple-500/20 bg-slate-950/60 p-3.5 space-y-1.5">
            <div className="text-xs font-semibold text-purple-300 flex items-center gap-1.5">
              <FlaskConical className="h-3.5 w-3.5" /> Next Experiments to Test
            </div>
            {(playbook.next_experiments || []).map((n: string, i: number) => (
              <p key={i} className="text-xs text-slate-300">• {n}</p>
            ))}
          </div>

          {/* YT 2D Narration Hooks */}
          <div className="space-y-2">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-400">Recent 2D Narration Hooks</h3>
            <div className="space-y-1.5 max-h-48 overflow-y-auto pr-1">
              {(learning?.narration_hooks || []).map((h: string, i: number) => (
                <div key={i} className="rounded-xl border border-white/10 bg-slate-950/60 px-3 py-2 text-xs text-slate-200">
                  &ldquo;{h}&rdquo;
                </div>
              ))}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
