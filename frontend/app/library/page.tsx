"use client";

import * as React from "react";
import Link from "next/link";
import {
  Archive,
  CalendarClock,
  Eye,
  FolderDown,
  RotateCcw,
  Search,
  Send,
  Trash2,
  Upload,
  Wrench,
} from "lucide-react";
import {
  API_BASE,
  activateLibraryItem,
  archiveLibraryItem,
  browseYouTubeVideos,
  deleteLibraryItem,
  downloadBatchToLibrary,
  getLibrary,
  getLibraryAccounts,
  previewEditLibraryItem,
  motionStyles,
  type MotionStyle,
  type PreviewScene,
  scrapeAccountVideos,
  sendLibraryToJob,
  uploadLibraryNow,
  uploadLocalToLibrary,
  type LibraryItem,
} from "@/lib/api";
import { useToast } from "@/hooks/use-toast";

export default function LibraryPage() {
  const { toast } = useToast();
  const [platform, setPlatform] = React.useState<"instagram" | "youtube">("instagram");
  const [library, setLibrary] = React.useState<LibraryItem[]>([]);
  const [accounts, setAccounts] = React.useState<string[]>([]);
  const [accountFilter, setAccountFilter] = React.useState<string>("all");
  const [libTab, setLibTab] = React.useState<"active" | "archived" | "all">("active");

  const [dlUrls, setDlUrls] = React.useState("");
  const [dlBusy, setDlBusy] = React.useState(false);

  const [previewUrl, setPreviewUrl] = React.useState<string | null>(null);
  const [previewTitle, setPreviewTitle] = React.useState<string>("Video Preview");
  const [previewBusy, setPreviewBusy] = React.useState<string | null>(null);
  const [previewStyle, setPreviewStyle] = React.useState<MotionStyle | "">("auto_director");
  const [previewReason, setPreviewReason] = React.useState("");
  const [previewScenes, setPreviewScenes] = React.useState<PreviewScene[]>([]);
  const [currentShot, setCurrentShot] = React.useState(0);
  const player = React.useRef<HTMLVideoElement>(null);
  const [refrain, setRefrain] = React.useState("");

  // Account / Channel Scraper Browser
  const [scrapeInput, setScrapeInput] = React.useState("");
  const [scrapeLimit, setScrapeLimit] = React.useState(24);
  const [ytContentType, setYtContentType] = React.useState<"shorts" | "videos" | "playlist">("shorts");
  const [scraping, setScraping] = React.useState(false);
  const [scrapedVideos, setScrapedVideos] = React.useState<any[]>([]);
  const [selectedScraped, setSelectedScraped] = React.useState<Record<string, boolean>>({});

  const isYt = platform === "youtube";

  const load = React.useCallback(async () => {
    try {
      const [lib, accts] = await Promise.all([
        getLibrary().catch(() => [] as LibraryItem[]),
        getLibraryAccounts().catch(() => [] as string[]),
      ]);
      setLibrary(Array.isArray(lib) ? lib : []);
      setAccounts(Array.isArray(accts) ? accts : []);
    } catch {
      // ignore
    }
  }, []);

  React.useEffect(() => {
    load();
    const timer = setInterval(load, 15000);
    return () => clearInterval(timer);
  }, [load]);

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
      toast({
        title: "Scrape failed",
        description: err instanceof Error ? err.message : "Error",
        variant: "destructive",
      });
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
      toast({ title: `Downloaded ${urls.length} video(s) to library` });
      setScrapedVideos([]);
      load();
    } catch (err) {
      toast({
        title: "Download failed",
        description: err instanceof Error ? err.message : "Error",
        variant: "destructive",
      });
    } finally {
      setDlBusy(false);
    }
  }

  const libFiltered = React.useMemo(
    () =>
      (library || []).filter((i) => {
        const f = (i.folder || "").toLowerCase();
        const p = (i.video_path || "").toLowerCase();
        const platOk = isYt
          ? f.startsWith("youtube") ||
            p.includes("\\youtube\\") ||
            p.includes("/youtube/") ||
            i.platform === "youtube" ||
            i.source === "youtube"
          : f === "instagram" ||
            p.includes("\\instagram\\") ||
            p.includes("/instagram/") ||
            i.source === "instagram" ||
            f === "local";
        if (!platOk) return false;
        if (accountFilter !== "all") {
          const acct = ((i as any).ig_username || "local").replace(/^@/, "").toLowerCase();
          return acct === accountFilter.toLowerCase();
        }
        return true;
      }),
    [library, isYt, accountFilter]
  );

  const libActiveCount = libFiltered.filter((i) => !i.uploaded_to_youtube && i.safety_status !== "blocked").length;
  const libArchivedCount = libFiltered.filter((i) => Boolean(i.uploaded_to_youtube)).length;
  const libVisible = libFiltered.filter((i) => {
    if (libTab === "active") return !i.uploaded_to_youtube && i.safety_status !== "blocked";
    if (libTab === "archived") return Boolean(i.uploaded_to_youtube);
    return true;
  });

  return (
    <div className="w-full space-y-4">
      {/* Compact Header */}
      <div className="flex flex-col xl:flex-row xl:items-center xl:justify-between gap-3">
        <div>
          <h1 className="page-title">Library</h1>
          <p className="mt-1.5 text-sm text-slate-400">
            Import videos from channels, links or local files.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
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

          <label className="inline-flex cursor-pointer items-center gap-1.5 rounded-full border border-white/15 bg-white/5 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-white/10 transition">
            <Upload className="h-3.5 w-3.5" /> Upload MP4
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

          <Link
            href="/schedule"
            className="inline-flex items-center gap-1.5 rounded-full border border-purple-400/30 bg-purple-500/15 px-3 py-1.5 text-xs font-medium text-purple-200 hover:bg-purple-500/25 transition"
          >
            <CalendarClock className="h-3.5 w-3.5" /> Schedule &amp; Queues
          </Link>
        </div>
      </div>

      {/* 2-Column Compact Import Strip: Scraper (7 cols) | Batch Paste URLs (5 cols) */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4 items-start">
        <section className="lg:col-span-7 glass-card rounded-2xl p-4 space-y-3">
          <div>
            <h2 className="text-sm font-semibold text-white">
              {isYt ? "Browse a channel or playlist" : "Import Instagram Reels"}
            </h2>
            <p className="text-[11px] text-slate-400">
              {isYt
                ? "Enter a YouTube @handle, channel URL, or playlist URL to import videos."
                : "Enter an Instagram @username or profile URL (up to 200 Reels)."}
            </p>
          </div>

          <form onSubmit={handleScrape} className="flex flex-wrap gap-2 items-center">
            <input
              type="text"
              value={scrapeInput}
              onChange={(e) => setScrapeInput(e.target.value)}
              placeholder={isYt ? "@channelhandle or playlist URL..." : "@username or instagram.com/username"}
              aria-label="Channel or profile URL"
              className="flex-1 basis-full sm:basis-[180px] h-9 rounded-lg border border-white/10 bg-slate-950/70 px-3.5 text-xs text-white"
            />
            {isYt && (
              <select
                aria-label="YouTube content type"
                value={ytContentType}
                onChange={(e) => setYtContentType(e.target.value as any)}
                className="h-9 rounded-full border border-white/10 bg-slate-950 px-3 text-xs text-white"
              >
                <option value="shorts">Shorts</option>
                <option value="videos">Videos</option>
                <option value="playlist">Playlist</option>
              </select>
            )}
            <select
              aria-label="Scrape limit"
              value={scrapeLimit}
              onChange={(e) => setScrapeLimit(Number(e.target.value))}
              className="h-9 rounded-full border border-white/10 bg-slate-950 px-3 text-xs text-white"
            >
              <option value={24}>24 videos</option>
              <option value={50}>50 videos</option>
              <option value={100}>100 videos</option>
              <option value={200}>All (200)</option>
            </select>
            <button
              type="submit"
              disabled={scraping}
              className="inline-flex items-center gap-1.5 rounded-full bg-white px-4 h-9 text-xs font-semibold text-slate-950 hover:bg-slate-200 disabled:opacity-60"
            >
              <Search className="h-3.5 w-3.5" /> {scraping ? "Scraping..." : "Fetch"}
            </button>
          </form>

          {scrapedVideos.length > 0 && (
            <div className="space-y-2.5 pt-2 border-t border-white/10">
              <div className="flex items-center justify-between">
                <span className="text-xs text-slate-300">
                  Selected: {Object.values(selectedScraped).filter(Boolean).length} / {scrapedVideos.length}
                </span>
                <button
                  type="button"
                  disabled={dlBusy}
                  onClick={handleDownloadSelectedScraped}
                  className="rounded-full bg-emerald-500 px-3.5 py-1 text-xs font-semibold text-slate-950 hover:bg-emerald-400"
                >
                  {dlBusy ? "Downloading..." : "Download Selected"}
                </button>
              </div>
              <div className="grid grid-cols-3 sm:grid-cols-4 lg:grid-cols-5 gap-2 max-h-72 overflow-y-auto pr-1">
                {scrapedVideos.map((v: any, idx: number) => {
                  const u = v.url || "";
                  const checked = Boolean(selectedScraped[u]);
                  return (
                    <label
                      key={u || idx}
                      className="rounded-xl border border-white/10 bg-slate-950/70 p-1.5 space-y-1 cursor-pointer"
                    >
                      {v.thumbnail && (
                        <img
                          src={`${API_BASE}/api/accounts/proxy-thumb?url=${encodeURIComponent(v.thumbnail)}`}
                          alt={v.title || "Reel"}
                          className="w-full aspect-[9/16] object-cover rounded-lg bg-black"
                        />
                      )}
                      <div className="flex items-center gap-1 text-[10px] text-white">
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
        </section>

        <section className="lg:col-span-5 glass-card rounded-2xl p-4 space-y-3">
          <div>
            <h2 className="text-sm font-semibold text-white">Download from links</h2>
            <p className="text-[11px] text-slate-400">
              Paste one or more Reel / Short links (one per line) to save straight into your library.
            </p>
          </div>
          <form
            onSubmit={async (e) => {
              e.preventDefault();
              const urls = dlUrls
                .split(/\r?\n/)
                .map((u) => u.trim())
                .filter(Boolean);
              if (!urls.length) return;
              setDlBusy(true);
              try {
                await downloadBatchToLibrary(urls);
                setDlUrls("");
                toast({ title: `Downloaded ${urls.length} URL(s) to library` });
                load();
              } catch (err) {
                toast({
                  title: "Download failed",
                  description: err instanceof Error ? err.message : "Error",
                  variant: "destructive",
                });
              } finally {
                setDlBusy(false);
              }
            }}
            className="flex gap-2 items-end"
          >
            <textarea
              rows={2}
              value={dlUrls}
              onChange={(e) => setDlUrls(e.target.value)}
              placeholder="https://www.instagram.com/reel/..."
              className="flex-1 rounded-xl border border-white/10 bg-slate-950/70 p-2.5 text-xs text-white resize-none"
            />
            <button
              type="submit"
              disabled={dlBusy}
              className="shrink-0 inline-flex items-center gap-1.5 rounded-full bg-white px-4 h-9 text-xs font-semibold text-slate-950 hover:bg-slate-200 disabled:opacity-60"
            >
              <FolderDown className="h-3.5 w-3.5" /> {dlBusy ? "Saving..." : "Download"}
            </button>
          </form>
        </section>
      </div>

      {!isYt && (
        <div className="glass-card rounded-2xl flex flex-wrap items-center gap-2 p-3">
          <span className="text-xs font-semibold text-white">Preview style</span>
          {([...Object.keys(motionStyles), ""] as Array<MotionStyle | "">).map(style => (
            <button
              type="button"
              key={style}
              disabled={!!previewBusy}
              aria-pressed={previewStyle === style}
              onClick={() => setPreviewStyle(style)}
              className={previewStyle === style
                ? "rounded-full bg-white px-3 py-1.5 text-xs font-semibold text-slate-900"
                : "rounded-full bg-white/5 px-3 py-1.5 text-xs text-slate-300 hover:bg-white/10"}
            >
              {style ? motionStyles[style] : "Schedule settings"}
            </button>
          ))}
          {(previewStyle === "music_video" || previewStyle === "orbit_3d") && (
            <input value={refrain} onChange={e => setRefrain(e.target.value)}
              aria-label="Optional refrain" placeholder="Refrain (optional)" maxLength={10}
              className="w-36 rounded-lg border border-white/10 bg-slate-950 px-2 py-1.5 text-xs text-white" />
          )}
          <span className="text-[11px] text-slate-400">
            {previewStyle === "auto_director" && "Chooses shots from movement, framing and the song. "}
            Select Preview on a clip below. The queue stays unchanged.
          </span>
        </div>
      )}

      {/* Inline AI Preview Modal/Bar */}
      {previewUrl && (
        <div className="glass-card rounded-2xl p-4 space-y-2.5">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold text-white">{previewTitle}</span>
            <button
              type="button"
              onClick={() => setPreviewUrl(null)}
              className="text-xs text-slate-400 hover:text-white"
            >
              Close
            </button>
          </div>
          {previewReason && <p className="text-xs text-slate-300">{previewReason}</p>}
          <video
            ref={player}
            key={previewUrl}
            src={`${API_BASE}${previewUrl}`}
            onTimeUpdate={e => {
              const t = e.currentTarget.currentTime;
              setCurrentShot(previewScenes.findIndex(scene => scene.start <= t && scene.end > t));
            }}
            controls
            autoPlay
            loop
            className="w-full max-h-[64vh] rounded-xl bg-black object-contain"
          />
          {!!previewScenes.length && (
            <div className="space-y-2 pt-1">
              <div className="flex items-center justify-between text-[11px] text-slate-400">
                <span>Jump to a shot</span>
                <span>Original audio and duration verified</span>
              </div>
              <div className="flex flex-wrap gap-1.5">
                {previewScenes.map((scene, index) => (
                  <button key={scene.start} type="button" aria-pressed={currentShot === index}
                    onClick={() => {
                      if (player.current) player.current.currentTime = scene.start + Math.min(.05, (scene.end - scene.start) / 2);
                    }}
                    className={`rounded-lg border px-2.5 py-1.5 text-left text-xs ${currentShot === index
                      ? "border-cyan-300/50 bg-cyan-300/15 text-cyan-100"
                      : "border-white/10 text-slate-200 hover:bg-white/10"}`}>
                    <span className="mr-1.5 tabular-nums text-slate-400">{scene.start.toFixed(2)}s</span>{scene.name}
                    <span className="block text-[10px] text-slate-400">{scene.cue}</span>
                  </button>
                ))}
              </div>
            </div>
          )}
        </div>
      )}

      {/* Local Library Media Vault — Proportional 4–5 Column Portrait Grid */}
      <section className="glass-card rounded-2xl p-4 space-y-3">
        <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2.5">
          <div className="flex flex-wrap items-center gap-2.5">
            <h2 className="section-title">Local library ({libVisible.length})</h2>
            <select
              aria-label="Filter by account"
              value={accountFilter}
              onChange={(e) => setAccountFilter(e.target.value)}
              className="rounded-lg border border-white/10 bg-slate-950 px-2.5 py-1 text-[11px] text-slate-200"
            >
              <option value="all">All Accounts</option>
              {accounts.map((a) => (
                <option key={a} value={a}>
                  @{a}
                </option>
              ))}
            </select>
          </div>

          <div className="flex flex-wrap gap-1 rounded-xl border border-white/10 bg-slate-950/70 p-0.5">
            {[
              { id: "active" as const, label: `Active (${libActiveCount})` },
              { id: "archived" as const, label: `Uploaded / Archived (${libArchivedCount})` },
              { id: "all" as const, label: `All (${libFiltered.length})` },
            ].map((t) => (
              <button
                key={t.id}
                type="button"
                onClick={() => setLibTab(t.id)}
                className={`rounded-lg px-3 py-1 text-[11px] font-semibold transition ${
                  libTab === t.id ? "bg-white text-slate-950" : "text-slate-300 hover:text-white"
                }`}
              >
                {t.label}
              </button>
            ))}
          </div>
        </div>

        <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 xl:grid-cols-5 gap-3">
          {libVisible.map((item) => {
            const isArchived = Boolean(item.uploaded_to_youtube);
            return (
              <div
                key={item.id}
                className="rounded-xl border border-white/10 bg-slate-950/60 p-2.5 flex flex-col gap-2"
              >
                {item.media_url && (
                  <div className="relative w-full rounded-lg overflow-hidden bg-black aspect-[9/16]">
                    <video
                      src={`${API_BASE}${item.media_url}`}
                      poster={item.thumbnail_url ? `${API_BASE}${item.thumbnail_url}` : undefined}
                      preload={item.thumbnail_url ? "none" : "metadata"}
                      controls
                      playsInline
                      className="w-full h-full object-cover"
                    />
                  </div>
                )}

                <div className="min-w-0">
                  <div className="text-xs font-medium text-white truncate">
                    {item.title || item.filename || item.id}
                  </div>
                  <div className="text-[10px] mt-0.5 flex items-center gap-1.5">
                    <span className={isArchived ? "text-amber-300" : "text-emerald-300"}>
                      {isArchived ? "Uploaded" : "Active"}
                    </span>
                    {item.safety_status === "blocked" && (
                      <Link href="/schedule" className="text-rose-300 hover:underline">
                        · In Review
                      </Link>
                    )}
                  </div>
                </div>

                <div className="flex flex-wrap items-center gap-1 pt-1.5 border-t border-white/5 mt-auto">
                  <button
                    type="button"
                    disabled={!!previewBusy}
                    onClick={async () => {
                      setPreviewBusy(item.id);
                      try {
                        const manualLyrics = previewStyle === "music_video" || previewStyle === "orbit_3d";
                        const res = await previewEditLibraryItem(item.id, (!isYt && previewStyle) || undefined, manualLyrics ? refrain : "");
                        const techLabel = motionStyles[res.technique as MotionStyle] ?? (res.technique === "reference_montage"
                          ? "Reference Montage"
                          : res.technique === "portrait_film"
                          ? "Portrait Film"
                          : res.technique === "scrapbook_freeze"
                          ? "Scrapbook Freeze"
                          : res.technique === "depth_lyrics_tunnel"
                            ? "3D Depth Lyrics"
                            : "Clean Cinematic");
                        const times = res.beat_times ?? [];
                        const rhythm = times.length ? " · " + times.length + (times.length === 1 ? " beat accent" : " beat accents") : "";
                        setPreviewTitle(`AI Preview [${techLabel}${rhythm}]: ${item.title || item.filename || item.id}`);
                        setPreviewScenes(res.scenes ?? []);
                        setCurrentShot(0);
                        setPreviewReason(res.reason ?? "");
                        setPreviewUrl(res.preview_url + (res.preview_url.includes("?") ? "&" : "?") + "t=" + Date.now());
                        if (res.reason) {
                          toast({ title: techLabel, description: res.reason });
                        }
                      } catch (error) {
                        toast({ title: "Preview failed", description: error instanceof Error ? error.message : "Check the source video and retry." });
                      } finally {
                        setPreviewBusy(null);
                      }
                    }}
                    className="inline-flex items-center gap-1 rounded-md bg-white/5 px-2 py-1 text-[10px] font-medium text-slate-200 hover:bg-white/15"
                    title="Render AI Edit Preview"
                  >
                    <Eye className="h-3 w-3" /> {previewBusy === item.id ? "Rendering..." : "Preview"}
                  </button>

                  <button
                    type="button"
                    onClick={async () => {
                      await sendLibraryToJob(item.id);
                      toast({ title: "Sent to Studio Upload" });
                    }}
                    className="inline-flex items-center gap-1 rounded-md bg-white/5 px-2 py-1 text-[10px] font-medium text-slate-200 hover:bg-white/15"
                    title="Edit in Studio"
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
                      className="inline-flex items-center gap-1 rounded-md bg-white/10 px-2 py-1 text-[10px] font-medium text-white hover:bg-white/20"
                      title="Upload Now"
                    >
                      <Send className="h-3 w-3" /> Upload
                    </button>
                  )}

                  {isArchived ? (
                    <button
                      type="button"
                      onClick={async () => {
                        await activateLibraryItem(item.id);
                        toast({ title: "Moved back to Active" });
                        load();
                      }}
                      className="inline-flex items-center gap-1 rounded-md bg-emerald-500/20 px-2 py-1 text-[10px] font-semibold text-emerald-300 hover:bg-emerald-500/30"
                    >
                      <RotateCcw className="h-3 w-3" /> Restore
                    </button>
                  ) : (
                    <button
                      type="button"
                      onClick={async () => {
                        await archiveLibraryItem(item.id);
                        toast({ title: "Moved to Archived" });
                        load();
                      }}
                      className="inline-flex items-center gap-1 rounded-md bg-amber-500/20 px-2 py-1 text-[10px] font-semibold text-amber-200 hover:bg-amber-500/30"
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
                    className="ml-auto rounded-md p-1 text-slate-400 hover:bg-rose-500/20 hover:text-rose-300"
                    aria-label="Delete library item"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
              </div>
            );
          })}
          {!libVisible.length && (
            <div className="col-span-full rounded-xl border border-dashed border-white/10 p-6 text-center text-xs text-slate-400">
              No videos in this view.
            </div>
          )}
        </div>
      </section>
    </div>
  );
}
