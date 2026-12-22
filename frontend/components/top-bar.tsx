"use client";

import * as React from "react";
import { useRouter } from "next/navigation";
import {
  Plus,
  Search,
  Square,
  Upload,
  Youtube,
  X,
  Link2,
} from "lucide-react";
import {
  createJob,
  getGeminiQuota,
  getJobs,
  getYouTubeStatus,
  stopJob,
  uploadLocalToLibrary,
  type GeminiQuotaStatus,
  type Job,
} from "@/lib/api";
import { useToast } from "@/hooks/use-toast";

const QUICK_COMMANDS = [
  { label: "Dashboard — Channel stats & AI learning", href: "/", keywords: "dashboard home stats learning" },
  { label: "Schedule — Auto-pilot, waiting, scheduled & review", href: "/schedule", keywords: "schedule queue waiting review autopilot" },
  { label: "Library — Scrape channels & local videos", href: "/library", keywords: "library videos scraper download" },
  { label: "Studio — Manual video edit & upload", href: "/upload", keywords: "studio upload dub edit" },
  { label: "Lab — Scorecard, experiments & drama lab", href: "/lab", keywords: "lab experiments test" },
  { label: "Settings — Channels, keys & providers", href: "/settings", keywords: "settings keys youtube oauth" },
];

export function TopBar() {
  const router = useRouter();
  const { toast } = useToast();
  const [quota, setQuota] = React.useState<GeminiQuotaStatus | null>(null);
  const [jobs, setJobs] = React.useState<Job[]>([]);
  const [ytConnected, setYtConnected] = React.useState<boolean | null>(null);
  const [ytChannelName, setYtChannelName] = React.useState<string>("YT 2D");

  const [addOpen, setAddOpen] = React.useState(false);
  const [addUrl, setAddUrl] = React.useState("");
  const [addBusy, setAddBusy] = React.useState(false);
  const fileRef = React.useRef<HTMLInputElement | null>(null);

  const [cmdOpen, setCmdOpen] = React.useState(false);
  const [cmdQuery, setCmdQuery] = React.useState("");

  const refresh = React.useCallback(() => {
    getGeminiQuota(false).then(setQuota).catch(() => {});
    getJobs().then(setJobs).catch(() => {});
    getYouTubeStatus("youtube_2d")
      .then((res) => {
        setYtConnected(Boolean(res?.connected));
        if (res?.channel_title) setYtChannelName(String(res.channel_title));
      })
      .catch(() => setYtConnected(false));
  }, []);

  React.useEffect(() => {
    refresh();
    const timer = setInterval(refresh, 15000);
    return () => clearInterval(timer);
  }, [refresh]);

  React.useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setCmdOpen((v) => !v);
      } else if (e.key === "Escape") {
        setCmdOpen(false);
        setAddOpen(false);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const activeJob = React.useMemo(
    () =>
      jobs.find((j) =>
        ["downloading", "ai_processing", "uploading"].includes(j.status)
      ) || null,
    [jobs]
  );

  const voiceLeft = quota
    ? quota.slots
        .filter((s) => s.configured && s.enabled)
        .reduce((acc, s) => acc + (s.tts_25_remaining ?? Math.max(0, s.tts_25_limit - s.tts_25_used)), 0)
    : null;

  const filteredCmds = QUICK_COMMANDS.filter((c) => {
    const q = cmdQuery.trim().toLowerCase();
    if (!q) return true;
    return c.label.toLowerCase().includes(q) || c.keywords.includes(q);
  });

  const matchingJobs = jobs
    .filter((j) => {
      const q = cmdQuery.trim().toLowerCase();
      if (!q) return false;
      const title = (j.metadata?.final_title || j.metadata?.ai_title || j.instagram_url || "").toLowerCase();
      return title.includes(q);
    })
    .slice(0, 5);

  return (
    <>
      <header className="sticky top-0 z-30 h-12 border-b border-white/10 bg-slate-950/85 backdrop-blur-md">
        <div className="flex h-full items-center justify-between gap-2 px-4 sm:px-5 lg:px-6">
          <div className="flex items-center gap-2 pl-9 lg:pl-0">
            <button
              type="button"
              onClick={() => setAddOpen(true)}
              className="inline-flex items-center gap-1.5 rounded-full bg-purple-600 px-3 py-1 text-xs font-semibold text-white hover:bg-purple-500 transition"
            >
              <Plus className="h-3.5 w-3.5" />
              Add video
            </button>

            <button
              type="button"
              onClick={() => {
                setCmdQuery("");
                setCmdOpen(true);
              }}
              className="inline-flex items-center gap-2 rounded-full border border-white/10 bg-slate-900/90 px-3 py-1 text-xs text-slate-300 hover:border-white/25 hover:text-white transition"
            >
              <Search className="h-3.5 w-3.5 text-slate-400" />
              <span className="hidden sm:inline">Jump to...</span>
              <kbd className="rounded bg-white/10 px-1.5 py-0.5 text-[10px] font-mono text-slate-300">
                Ctrl+K
              </kbd>
            </button>
          </div>

          <div className="flex items-center gap-2 text-xs">
            {activeJob && (
              <div className="inline-flex items-center gap-2 rounded-full border border-blue-500/35 bg-blue-500/15 px-2.5 py-1 text-blue-200">
                <span className="h-2 w-2 rounded-full bg-blue-400 animate-pulse" />
                <span className="max-w-[150px] truncate">
                  {activeJob.status.replace("_", " ")} ({Math.round(activeJob.progress || 0)}%)
                </span>
                <button
                  type="button"
                  onClick={async () => {
                    try {
                      await stopJob(activeJob.id);
                      toast({ title: "Stopped current job" });
                      refresh();
                    } catch {
                      toast({ title: "Could not stop job", variant: "destructive" });
                    }
                  }}
                  className="inline-flex items-center gap-1 rounded-full bg-rose-500/25 px-2 py-0.5 text-[10px] font-medium text-rose-200 hover:bg-rose-500/40"
                >
                  <Square className="h-2.5 w-2.5" /> Stop
                </button>
              </div>
            )}

            <div className="hidden sm:inline-flex items-center gap-1.5 rounded-full border border-white/10 bg-slate-900/80 px-2.5 py-1 text-[11px] text-slate-300">
              <span>Voice left:</span>
              <strong className="font-mono text-white">{voiceLeft ?? "—"}</strong>
            </div>

            <button
              type="button"
              onClick={() => router.push("/settings")}
              className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11px] font-medium transition ${
                ytConnected
                  ? "border-red-500/30 bg-red-500/10 text-red-200 hover:bg-red-500/20"
                  : "border-amber-500/35 bg-amber-500/15 text-amber-200 hover:bg-amber-500/25"
              }`}
              title="YouTube OAuth connection"
            >
              <Youtube className="h-3.5 w-3.5 text-red-400" />
              <span className="max-w-[130px] truncate">
                {ytConnected === false ? "Connect Channel" : ytChannelName}
              </span>
            </button>
          </div>
        </div>
      </header>

      {/* Add Video Modal */}
      {addOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/80 p-4 backdrop-blur-sm">
          <div className="w-full max-w-md rounded-2xl border border-white/15 bg-slate-900 p-5 shadow-2xl space-y-4">
            <div className="flex items-center justify-between">
              <h2 className="text-base font-semibold text-white">Add video</h2>
              <button
                type="button"
                onClick={() => setAddOpen(false)}
                className="rounded-lg p-1 text-slate-400 hover:bg-white/10 hover:text-white"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <form
              className="space-y-3"
              onSubmit={async (e) => {
                e.preventDefault();
                if (!addUrl.trim()) return;
                setAddBusy(true);
                try {
                  await createJob(addUrl.trim());
                  toast({ title: "Video added to Studio" });
                  setAddUrl("");
                  setAddOpen(false);
                  refresh();
                  router.push("/upload");
                } catch (err) {
                  toast({
                    title: "Could not add link",
                    description: err instanceof Error ? err.message : "Check the URL and try again.",
                    variant: "destructive",
                  });
                } finally {
                  setAddBusy(false);
                }
              }}
            >
              <label className="block space-y-1.5 text-xs text-slate-300">
                <span>Paste Instagram or YouTube link</span>
                <div className="flex gap-2">
                  <div className="relative flex-1">
                    <Link2 className="absolute left-3 top-2.5 h-3.5 w-3.5 text-slate-400" />
                    <input
                      type="url"
                      value={addUrl}
                      onChange={(e) => setAddUrl(e.target.value)}
                      placeholder="https://..."
                      className="w-full rounded-xl border border-white/15 bg-slate-950 pl-8 pr-3 py-2 text-xs text-white focus:border-purple-400 focus:outline-none"
                    />
                  </div>
                  <button
                    type="submit"
                    disabled={addBusy || !addUrl.trim()}
                    className="rounded-xl bg-purple-600 px-4 py-2 text-xs font-semibold text-white hover:bg-purple-500 disabled:opacity-50"
                  >
                    {addBusy ? "Adding..." : "Import"}
                  </button>
                </div>
              </label>
            </form>

            <div className="border-t border-white/10 pt-3">
              <input
                ref={fileRef}
                type="file"
                accept="video/*"
                className="hidden"
                onChange={async (e) => {
                  const file = e.target.files?.[0];
                  if (!file) return;
                  setAddBusy(true);
                  try {
                    await uploadLocalToLibrary(file, "youtube");
                    toast({ title: "Uploaded to Library", description: file.name });
                    setAddOpen(false);
                    refresh();
                    router.push("/library");
                  } catch (err) {
                    toast({
                      title: "Upload failed",
                      description: err instanceof Error ? err.message : "Error",
                      variant: "destructive",
                    });
                  } finally {
                    setAddBusy(false);
                  }
                }}
              />
              <button
                type="button"
                disabled={addBusy}
                onClick={() => fileRef.current?.click()}
                className="flex w-full items-center justify-center gap-2 rounded-xl border border-dashed border-white/20 bg-slate-950/60 py-3 text-xs font-medium text-slate-200 hover:border-purple-400 hover:text-white"
              >
                <Upload className="h-4 w-4 text-purple-400" />
                Upload a local video file to Library
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Ctrl+K Search & Command Palette */}
      {cmdOpen && (
        <div
          className="fixed inset-0 z-50 flex items-start justify-center bg-slate-950/80 p-4 pt-20 backdrop-blur-sm"
          onClick={() => setCmdOpen(false)}
        >
          <div
            className="w-full max-w-lg rounded-2xl border border-white/15 bg-slate-900 p-3 shadow-2xl space-y-2"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center gap-2 border-b border-white/10 px-2 pb-2">
              <Search className="h-4 w-4 text-slate-400" />
              <input
                autoFocus
                type="text"
                value={cmdQuery}
                onChange={(e) => setCmdQuery(e.target.value)}
                placeholder="Search screens or video titles..."
                className="w-full bg-transparent text-sm text-white placeholder:text-slate-500 focus:outline-none"
              />
              <kbd className="rounded bg-white/10 px-1.5 py-0.5 text-[10px] text-slate-400">Esc</kbd>
            </div>

            <div className="max-h-72 overflow-y-auto space-y-1">
              {filteredCmds.map((c) => (
                <button
                  key={c.href}
                  type="button"
                  onClick={() => {
                    setCmdOpen(false);
                    router.push(c.href);
                  }}
                  className="flex w-full items-center justify-between rounded-xl px-3 py-2 text-left text-xs text-slate-200 hover:bg-white/10"
                >
                  <span>{c.label}</span>
                  <span className="text-[11px] text-slate-500">{c.href}</span>
                </button>
              ))}
              {matchingJobs.map((j) => (
                <button
                  key={j.id}
                  type="button"
                  onClick={() => {
                    setCmdOpen(false);
                    router.push("/upload");
                  }}
                  className="flex w-full items-center justify-between rounded-xl px-3 py-2 text-left text-xs text-purple-200 hover:bg-purple-500/15"
                >
                  <span className="truncate">
                    Studio: {j.metadata?.final_title || j.metadata?.ai_title || j.instagram_url}
                  </span>
                  <span className="text-[11px] text-slate-400">{j.status}</span>
                </button>
              ))}
            </div>
          </div>
        </div>
      )}
    </>
  );
}
