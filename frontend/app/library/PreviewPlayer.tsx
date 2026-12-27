"use client";

import * as React from "react";
import { API_BASE, motionStyles, type MotionStyle, type LibraryItem, type PreviewResult } from "@/lib/api";

export type LibraryPreview = {
  item: LibraryItem;
  response: PreviewResult;
  url: string;
  style?: MotionStyle;
  cuts?: PreviewResult[];
  index?: number;
};

export default function PreviewPlayer({ preview, onClose }: { preview: LibraryPreview; onClose: () => void }) {
  const { item, cuts } = preview;
  const [index, setIndex] = React.useState(preview.index ?? 0);
  const result = cuts?.[index] ?? preview.response;
  const dialog = React.useRef<HTMLDialogElement>(null);
  const player = React.useRef<HTMLVideoElement>(null);
  const [original, setOriginal] = React.useState(false);
  const [failed, setFailed] = React.useState(false);
  const [time, setTime] = React.useState(0);
  const resume = React.useRef({ time: 0, play: true });
  const style = result.applied_style === undefined ? preview.style : result.applied_style;
  const label = style && Object.prototype.hasOwnProperty.call(motionStyles, style) ? motionStyles[style as MotionStyle] : "Schedule settings";
  const status = result.review_status ?? (result.reason?.startsWith("Gemini |") ? "Gemini"
    : result.reason?.startsWith("local fallback |") ? "local fallback" : null);
  const scenes = result.scenes ?? [];
  const effects = scenes.filter(s => s.effect !== "live");
  const auto = style === "auto_director" || !!status;
  const detail = result.reason?.replace(/^(Gemini|local fallback|Local) \| /, "");
  const cues = scenes.length ? effects.map(s => ({
    at: s.peak ?? s.accent_at ?? (s.start + s.end) / 2,
    name: s.name, start: s.start, end: s.end,
  })) : (result.beat_times ?? []).map(at => ({ at, name: "Transition", start: at, end: at + .3 }));

  React.useEffect(() => {
    const modal = dialog.current!;
    modal.showModal();
    return () => modal.close();
  }, []);

  function switchView(showOriginal: boolean, next = index) {
    if (original === showOriginal && next === index) return;
    const video = player.current;
    if (video && video.readyState >= 1) {
      resume.current = { time: video.currentTime, play: !video.paused };
      video.pause();
    }
    setFailed(false);
    setOriginal(showOriginal);
    setIndex(next);
  }

  function inspect(at: number) {
    const video = player.current;
    if (!video) return;
    video.pause();
    resume.current = { time: at, play: false };
    if (video.readyState >= 1) video.currentTime = at;
    setTime(at);
  }

  return (
    <dialog ref={dialog} aria-labelledby="preview-title" onCancel={onClose}
      className="m-auto w-[min(94vw,850px)] max-h-[94dvh] overflow-y-auto rounded-2xl border border-white/15 bg-slate-950 p-4 text-slate-100 shadow-2xl backdrop:bg-black/80">
      <header className="mb-3 flex items-center gap-3">
        <h2 id="preview-title" className="min-w-0 flex-1 truncate text-sm font-semibold">
          {cuts ? "Creative comparison" : label} · {item.title || item.filename || item.id}
        </h2>
        <button type="button" onClick={onClose} className="rounded-lg bg-white/10 px-3 py-1.5 text-xs">Close</button>
      </header>
      <div className="grid gap-4 sm:grid-cols-[1fr_0.95fr]">
        <div>
          <div className="mb-2 flex gap-2">
            {[false, true].map(view => (
              <button type="button" key={String(view)} aria-pressed={view === original}
                disabled={view && !item.media_url} onClick={() => switchView(view)}
                className="flex-1 rounded-lg bg-white/10 py-2 text-xs font-semibold disabled:opacity-40 aria-pressed:bg-cyan-200 aria-pressed:text-slate-950">
                {view ? "Original" : result.cut_title ?? "Edited preview"}
              </button>
            ))}
          </div>
          <video key={original ? "original" : index} ref={player} controls playsInline loop preload="auto"
            aria-label={original ? "Original video" : "Edited preview"}
            src={API_BASE + (original ? item.media_url : cuts ? result.preview_url : preview.url)}
            className="h-[48dvh] w-full rounded-xl bg-black object-contain sm:h-[66dvh]"
            onLoadedMetadata={event => {
              const video = event.currentTarget;
              video.currentTime = resume.current.time;
              if (resume.current.play) void video.play().catch(() => {});
            }}
            onTimeUpdate={event => setTime(event.currentTarget.currentTime)}
            onError={() => setFailed(true)} />
          {failed && <p role="alert" className="mt-2 text-xs text-amber-300">Could not play this file. Close and render the preview again.</p>}
        </div>
        <section className="space-y-3 text-sm">
          {cuts && <div className="space-y-2" role="group" aria-label="Creative cuts">
            <div className="flex justify-between text-[11px] uppercase tracking-[0.15em] text-slate-400">
              <span>Choose a cut</span><span className="tabular-nums">{time.toFixed(2)} s</span>
            </div>
            {cuts.map((cut, i) => (
              <button type="button" key={cut.applied_style} onClick={() => switchView(false, i)}
                aria-pressed={!original && index === i}
                className="flex w-full items-center gap-3 rounded-xl border border-white/10 bg-white/[.03] px-3 py-2 text-left transition hover:bg-white/10 aria-pressed:border-cyan-200/50 aria-pressed:bg-cyan-300/10">
                <span className="text-lg font-light tabular-nums text-cyan-200">0{i + 1}</span>
                <span><span className="block font-semibold">{cut.cut_title}</span>
                  <span className="block text-xs text-slate-300">{[
                    "Monochrome, layered portraits and a color reveal",
                    "Magazine layouts and moving paper cutouts",
                    "Halftone bursts, silhouettes and rhythmic cuts"
                  ][i]}</span>
                </span>
              </button>
            ))}
          </div>}
          <div className={status === "local fallback" ? "rounded-xl bg-amber-400/10 p-3 text-amber-200" : "rounded-xl bg-white/5 p-3"}>
            <p className="font-semibold">{status === "Gemini" ? (result.review_detail || "Gemini reviewed this clip") :
              status === "local fallback" ? "Local edit · Gemini unavailable" :
              auto ? "Local Auto Director" : "Local preview"}</p>
            {status !== "Gemini" && result.review_detail && <p className="mt-1 text-xs leading-5">{result.review_detail}</p>}
          </div>
          {detail && <p className="text-xs leading-5 text-slate-300">{detail}</p>}
          {cues.length > 0 ? <>
            <p className="text-xs text-slate-400">Pause on an edit, then switch views to compare the same frame.</p>
            <div className="flex flex-wrap gap-2">
              {cues.map(({ at, name, start, end }, index) => (
                <button type="button" key={index} onClick={() => inspect(at)} aria-pressed={start <= time && time < end}
                  className="rounded-lg border border-white/10 px-2.5 py-2 text-left text-xs hover:bg-white/10 aria-pressed:border-cyan-300/60 aria-pressed:bg-cyan-300/10">
                  <span className="mr-2 tabular-nums text-cyan-200">{at.toFixed(2)}s</span>{name}
                </button>
              ))}
            </div>
          </> : auto && <p className="text-xs text-amber-200">No motion effects selected. Auto Director kept the original movement.</p>}
          <p className="text-xs text-slate-400">Preview only · Original file unchanged</p>
        </section>
      </div>
    </dialog>
  );
}
