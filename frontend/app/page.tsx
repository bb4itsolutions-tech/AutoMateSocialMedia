"use client";

import * as React from "react";
import { WorkspaceOverview } from "@/components/workspace-overview";
import { useWorkspace } from "@/components/workspace";
import Link from "next/link";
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
  researchNiche,
  runDailyLearning,
  syncLearningStats,
} from "@/lib/api";
import { useToast } from "@/hooks/use-toast";

export default function DashboardPage() {
  const { status, offline } = useWorkspace();
  const { toast } = useToast();
  const [learning, setLearning] = React.useState<Record<string, any> | null>(null);
  const [niche, setNiche] = React.useState("telugu mini vlog story");
  const [syncing, setSyncing] = React.useState(false);
  const [learningBusy, setLearningBusy] = React.useState(false);

  const load = React.useCallback(async () => {
    try {
      const l = await getLearningSummary().catch(() => null);
      setLearning(l);
    } catch {
      // ignore
    }
  }, []);

  React.useEffect(() => {
    load();
    const timer = setInterval(load, 20000);
    return () => clearInterval(timer);
  }, [load]);

  const playbook = learning?.playbook || {};
  const igCh = learning?.channels?.ig || {};
  const ytCh = learning?.channels?.youtube_2d || {};
  const totalTrackedViews = learning?.synced_youtube_videos ? Number(learning.total_tracked_views).toLocaleString() : "—";

  return (
    <div className="w-full space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="page-title">Dashboard</h1>
        {status && !offline && <Link href="/schedule" className="flex items-center gap-2 text-[13px] text-slate-400 hover:text-white">
          <span className={"h-2 w-2 rounded-full "+(status.config.ig_autopilot_enabled ? "bg-emerald-400" : "bg-slate-500")}/>
          Instagram Auto-Pilot {status.config.ig_autopilot_enabled ? "on" : "off"}
        </Link>}
      </div>
      <WorkspaceOverview/>
      <div className="flex flex-wrap items-center justify-between gap-4 border-t border-white/10 pt-6">
        <div className="space-y-2">
          <h2 className="section-title">Channel performance</h2>
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-slate-400">
            <span>
              Learning cycles <strong className="text-purple-300 tabular-nums">{learning?.daily_runs ?? 0}</strong>
            </span>
            <span>·</span>
            <span>
              Synced videos <strong className="text-slate-200 tabular-nums">{learning?.synced_youtube_videos ?? 0}</strong>
            </span>
            <span>·</span>
            <span>
              Tracked views <strong className="text-emerald-300 tabular-nums">{totalTrackedViews}</strong>
            </span>
            <span>·</span>
            <span>
              Breakdowns <strong className="text-slate-200 tabular-nums">{learning?.viral_breakdowns_count ?? 0}</strong>
            </span>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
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
            className="secondary-button"
          >
            <TrendingUp className={`h-3.5 w-3.5 ${syncing ? "animate-pulse" : ""}`} />
            {syncing ? "Syncing..." : "Sync stats"}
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
            className="secondary-button"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${learningBusy ? "animate-spin" : ""}`} />
            {learningBusy ? "Learning..." : "Run learning"}
          </button>
        </div>
      </div>

      {/* Two-Column Balanced Full-Width Split: IG Channel | YouTube 2D Channel */}
      <div className="grid grid-cols-1 xl:grid-cols-2 gap-4 items-start">
        {/* LEFT COLUMN: CHANNEL 1 (IG REELS) */}
        <section className="glass-card rounded-2xl p-5 space-y-5">
          <div className="flex items-center justify-between gap-2 pb-3 border-b border-white/10">
            <div className="flex items-center gap-2.5 min-w-0">
              <span className="h-9 w-9 shrink-0 rounded-xl bg-pink-500/15 flex items-center justify-center">
                <Instagram className="h-4 w-4 text-pink-400" />
              </span>
              <div className="min-w-0">
                <h2 className="text-sm font-bold text-white truncate">
                  {igCh.title || "Channel 1 · IG Reels"}
                </h2>
                <p className="text-xs text-slate-400">Instagram → YouTube Shorts</p>
              </div>
            </div>
            <span
              className={`shrink-0 rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${
                igCh.connected ? "bg-emerald-500/20 text-emerald-300" : "bg-amber-500/20 text-amber-300"
              }`}
            >
              {!learning ? "Checking…" : igCh.connected ? "Connected" : "Not connected"}
            </span>
          </div>

          {/* 4-Metric Stat Strip */}
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5 text-center">
            <div className="min-w-0 rounded-xl bg-white/[.03] p-2.5">
              <div className="text-[17px] font-semibold text-white tabular-nums">
                {igCh.subscribers != null ? Number(igCh.subscribers).toLocaleString() : "—"}
              </div>
              <div className="text-xs text-slate-400">Subscribers</div>
            </div>
            <div className="min-w-0 rounded-xl bg-white/[.03] p-2.5">
              <div className="text-[17px] font-semibold text-white tabular-nums">
                {igCh.video_count != null ? igCh.video_count : (igCh.tracked_videos ?? 0)}
              </div>
              <div className="text-xs text-slate-400">
                {igCh.video_count != null ? "Videos" : "Synced"}
              </div>
            </div>
            <div className="min-w-0 rounded-xl bg-white/[.03] p-2.5">
              <div className="text-[17px] font-semibold text-emerald-300 tabular-nums">
                {igCh.total_views != null || igCh.tracked_videos ? Number(igCh.total_views ?? igCh.tracked_views).toLocaleString() : "—"}
              </div>
              <div className="text-xs text-slate-400">Views</div>
            </div>
            <div className="min-w-0 rounded-xl bg-white/[.03] p-2.5">
              <div className="text-[17px] font-semibold text-white tabular-nums">
                {igCh.tracked_videos ? Number(igCh.tracked_likes ?? 0).toLocaleString() : "—"}
              </div>
              <div className="text-xs text-slate-400">Likes</div>
            </div>
          </div>

          {/* Learned Vibes & Visual Effects */}
          <div className="space-y-2">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-400 flex items-center gap-1.5">
              <Flame className="h-3.5 w-3.5 text-amber-400" /> Learned Vibes &amp; Visual Effects
            </h3>
            <div className="flex flex-wrap gap-1.5 text-xs">
              {(learning?.top_vibes || []).map(([name, count]: [string, number]) => (
                <span
                  key={name}
                  className="rounded-full border border-pink-400/25 bg-pink-500/10 px-2.5 py-0.5 text-[11px] text-pink-200"
                >
                  Vibe: {name} ({count})
                </span>
              ))}
              {(learning?.top_effects || []).map(([name, count]: [string, number]) => (
                <span
                  key={name}
                  className="rounded-full border border-purple-400/25 bg-purple-500/10 px-2.5 py-0.5 text-[11px] text-purple-200"
                >
                  {name} ({count})
                </span>
              ))}
              {!(learning?.top_vibes?.length || learning?.top_effects?.length) && (
                <span className="text-xs text-slate-500">Sync stats or run daily learning to populate.</span>
              )}
            </div>
          </div>

          {/* Playbook: Winning & Avoid side by side */}
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div className="rounded-xl border border-emerald-500/20 bg-slate-950/60 p-3 space-y-1.5">
              <div className="text-xs font-semibold text-emerald-300 flex items-center gap-1.5">
                <CheckCircle2 className="h-3.5 w-3.5" /> Winning Patterns
              </div>
              {(playbook.winning_patterns || []).length > 0 ? (
                (playbook.winning_patterns || []).map((w: string, i: number) => (
                  <p key={i} className="text-xs text-slate-300 leading-relaxed">
                    • {w}
                  </p>
                ))
              ) : (
                <p className="text-xs text-slate-500">No winning patterns learned yet.</p>
              )}
            </div>

            <div className="rounded-xl border border-rose-500/20 bg-slate-950/60 p-3 space-y-1.5">
              <div className="text-xs font-semibold text-rose-300 flex items-center gap-1.5">
                <Ban className="h-3.5 w-3.5" /> Avoid Patterns
              </div>
              {(playbook.avoid_patterns || []).length > 0 ? (
                (playbook.avoid_patterns || []).map((a: string, i: number) => (
                  <p key={i} className="text-xs text-slate-300 leading-relaxed">
                    • {a}
                  </p>
                ))
              ) : (
                <p className="text-xs text-slate-500">No avoid patterns recorded yet.</p>
              )}
            </div>
          </div>

          {/* IG Winning Hooks */}
          <div className="space-y-2">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
              IG Winning Hooks
            </h3>
            {(learning?.recent_hooks || []).length > 0 ? (
              <div className="space-y-1.5 max-h-44 overflow-y-auto pr-1">
                {(learning?.recent_hooks || []).map((h: string, i: number) => (
                  <div
                    key={i}
                    className="rounded-xl border border-white/10 bg-slate-950/60 px-3 py-1.5 text-xs text-slate-200"
                  >
                    &ldquo;{h}&rdquo;
                  </div>
                ))}
              </div>
            ) : (
              <p className="text-xs text-slate-500">Approved hooks will appear here.</p>
            )}
          </div>
        </section>

        {/* RIGHT COLUMN: CHANNEL 2 (YOUTUBE 2D STUDIO) */}
        <section className="glass-card rounded-2xl p-5 space-y-5">
          <div className="flex items-center justify-between gap-2 pb-3 border-b border-white/10">
            <div className="flex items-center gap-2.5 min-w-0">
              <span className="h-9 w-9 shrink-0 rounded-xl bg-red-500/15 flex items-center justify-center">
                <Youtube className="h-4 w-4 text-red-400" />
              </span>
              <div className="min-w-0">
                <h2 className="text-sm font-bold text-white truncate">
                  {ytCh.title || "Channel 2 · YouTube 2D Studio"}
                </h2>
                <p className="text-xs text-slate-400">2D / Ghibli Story Narration</p>
              </div>
            </div>
            <span
              className={`shrink-0 rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${
                ytCh.connected ? "bg-emerald-500/20 text-emerald-300" : "bg-amber-500/20 text-amber-300"
              }`}
            >
              {!learning ? "Checking…" : ytCh.connected ? "Connected" : "Not connected"}
            </span>
          </div>

          {/* 4-Metric Stat Strip */}
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5 text-center">
            <div className="min-w-0 rounded-xl bg-white/[.03] p-2.5">
              <div className="text-[17px] font-semibold text-white tabular-nums">
                {ytCh.subscribers != null ? Number(ytCh.subscribers).toLocaleString() : "—"}
              </div>
              <div className="text-xs text-slate-400">Subscribers</div>
            </div>
            <div className="min-w-0 rounded-xl bg-white/[.03] p-2.5">
              <div className="text-[17px] font-semibold text-white tabular-nums">
                {ytCh.video_count != null ? ytCh.video_count : (ytCh.tracked_videos ?? 0)}
              </div>
              <div className="text-xs text-slate-400">
                {ytCh.video_count != null ? "Videos" : "Synced"}
              </div>
            </div>
            <div className="min-w-0 rounded-xl bg-white/[.03] p-2.5">
              <div className="text-[17px] font-semibold text-emerald-300 tabular-nums">
                {ytCh.total_views != null || ytCh.tracked_videos ? Number(ytCh.total_views ?? ytCh.tracked_views).toLocaleString() : "—"}
              </div>
              <div className="text-xs text-slate-400">Views</div>
            </div>
            <div className="min-w-0 rounded-xl bg-white/[.03] p-2.5">
              <div className="text-[17px] font-semibold text-white tabular-nums">
                {ytCh.tracked_videos ? Number(ytCh.tracked_likes ?? 0).toLocaleString() : "—"}
              </div>
              <div className="text-xs text-slate-400">Likes</div>
            </div>
          </div>

          {/* Learned Story Styles & Niche Research */}
          <div className="space-y-2">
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
                  } catch (err) {
                    toast({
                      title: "Niche study failed",
                      description: err instanceof Error ? err.message : "Error",
                      variant: "destructive",
                    });
                  } finally {
                    setLearningBusy(false);
                  }
                }}
                className="flex max-w-full items-center gap-1.5"
              >
                <input
                  type="text"
                  value={niche}
                  onChange={(e) => setNiche(e.target.value)}
                  aria-label="Study niche" placeholder="Study niche..."
                  className="h-7 w-44 rounded-full border border-white/10 bg-slate-950 px-3 text-[11px] text-white"
                />
                <button
                  type="submit"
                  disabled={learningBusy}
                  className="h-7 rounded-full bg-white px-3 text-[11px] font-semibold text-slate-950 hover:bg-slate-200 disabled:opacity-60"
                >
                  Study
                </button>
              </form>
            </div>
            <div className="flex flex-wrap gap-1.5 text-xs">
              {(learning?.top_languages || []).map(([name, count]: [string, number]) => (
                <span
                  key={name}
                  className="rounded-full border border-blue-400/25 bg-blue-500/10 px-2.5 py-0.5 text-[11px] text-blue-200"
                >
                  Lang: {name} ({count})
                </span>
              ))}
              {(learning?.top_tones || []).map(([name, count]: [string, number]) => (
                <span
                  key={name}
                  className="rounded-full border border-white/10 bg-white/5 px-2.5 py-0.5 text-[11px] text-slate-200"
                >
                  Tone: {name} ({count})
                </span>
              ))}
              {(learning?.tracked_niches || []).map((n: string) => (
                <span
                  key={n}
                  className="rounded-full border border-emerald-400/25 bg-emerald-500/10 px-2.5 py-0.5 text-[11px] text-emerald-200"
                >
                  {n}
                </span>
              ))}
            </div>
          </div>

          {/* Next Experiments */}
          <div className="rounded-xl border border-purple-500/20 bg-slate-950/60 p-3 space-y-1.5">
            <div className="text-xs font-semibold text-purple-300 flex items-center gap-1.5">
              <FlaskConical className="h-3.5 w-3.5" /> Next Experiments to Test
            </div>
            {(playbook.next_experiments || []).length > 0 ? (
              (playbook.next_experiments || []).map((n: string, i: number) => (
                <p key={i} className="text-xs text-slate-300 leading-relaxed">
                  • {n}
                </p>
              ))
            ) : (
              <p className="text-xs text-slate-500">Run daily learning to generate next experiments.</p>
            )}
          </div>

          {/* Recent 2D Narration Hooks */}
          <div className="space-y-2">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
              Recent 2D Narration Hooks
            </h3>
            {(learning?.narration_hooks || []).length > 0 ? (
              <div className="space-y-1.5 max-h-44 overflow-y-auto pr-1">
                {(learning?.narration_hooks || []).map((h: string, i: number) => (
                  <div
                    key={i}
                    className="rounded-xl border border-white/10 bg-slate-950/60 px-3 py-1.5 text-xs text-slate-200"
                  >
                    &ldquo;{h}&rdquo;
                  </div>
                ))}
              </div>
            ) : (
              <p className="text-xs text-slate-500">Recent 2D narration hooks will appear here.</p>
            )}
          </div>
        </section>
      </div>
    </div>
  );
}
