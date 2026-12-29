"use client";

import * as React from "react";
import { CheckCircle2, RotateCcw, Sparkles } from "lucide-react";
import {
  API_BASE,
  clearLibraryEdit,
  motionStyles,
  selectLibraryEdit,
  type LibraryItem,
  type MotionStyle,
  type PreviewResult,
  type SelectedEdit,
} from "@/lib/api";

export type LibraryPreview = {
  item: LibraryItem;
  response: PreviewResult;
  url: string;
  style?: MotionStyle;
  cuts?: PreviewResult[];
  index?: number;
};

export default function PreviewPlayer({
  preview,
  onClose,
  onSelectEdit,
}: {
  preview: LibraryPreview;
  onClose: () => void;
  onSelectEdit?: (selected: SelectedEdit | null) => void;
}) {
  const { item, cuts } = preview;
  const [index, setIndex] = React.useState(preview.index ?? 0);
  const result = cuts?.[index] ?? preview.response;
  const dialog = React.useRef<HTMLDialogElement>(null);
  const player = React.useRef<HTMLVideoElement>(null);
  const [original, setOriginal] = React.useState(false);
  const [failed, setFailed] = React.useState(false);
  const [time, setTime] = React.useState(0);
  const [savedEdit, setSavedEdit] = React.useState<SelectedEdit | null>(item.selected_edit ?? null);
  const [saving, setSaving] = React.useState(false);
  const [saveNotice, setSaveNotice] = React.useState("");
  const resume = React.useRef({ time: 0, play: true });

  const style = result.applied_style === undefined ? preview.style : result.applied_style;
  const currentStyleKey = String(style || result.technique || "edit_engine");
  const label =
    result.cut_title ||
    (style && Object.prototype.hasOwnProperty.call(motionStyles, style)
      ? motionStyles[style as MotionStyle]
      : "Smart Director");
  const status =
    result.review_status ??
    (result.reason?.startsWith("Gemini |")
      ? "Gemini"
      : result.reason?.startsWith("local fallback |")
      ? "local fallback"
      : null);
  const scenes = result.scenes ?? [];
  const effects = scenes.filter((s) => s.effect !== "live");
  const auto = style === "auto_director" || !!status;
  const detail = result.reason?.replace(/^(Gemini|local fallback|Local) \| /, "");
  const cues = scenes.length
    ? effects.map((s) => ({
        at: s.peak ?? s.accent_at ?? (s.start + s.end) / 2,
        name: s.name,
        start: s.start,
        end: s.end,
      }))
    : (result.beat_times ?? []).map((at) => ({ at, name: "Transition", start: at, end: at + 0.3 }));

  const isCurrentLocked = Boolean(
    savedEdit &&
      savedEdit.style === currentStyleKey &&
      savedEdit.source === (cuts ? "creative" : "preview")
  );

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
    setSaveNotice("");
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

  async function handleLockForSchedule() {
    if (saving || item.uploaded_to_youtube) return;
    setSaving(true);
    setSaveNotice("");
    try {
      const res = await selectLibraryEdit(item.id, {
        source: cuts ? "creative" : "preview",
        style: currentStyleKey,
        cut_title: result.cut_title || label,
        cut_summary: result.cut_summary || detail || "",
      });
      setSavedEdit(res.selected_edit);
      onSelectEdit?.(res.selected_edit);
      const slotInfo = res.scheduled_slot ? ` (Scheduled: ${res.scheduled_slot})` : "";
      setSaveNotice(`Saved "${res.selected_edit.cut_title}" for Scheduled upload${slotInfo}.`);
    } catch (err) {
      setSaveNotice(err instanceof Error ? err.message : "Could not save edit selection.");
    } finally {
      setSaving(false);
    }
  }

  async function handleResetToAuto() {
    if (saving) return;
    setSaving(true);
    setSaveNotice("");
    try {
      await clearLibraryEdit(item.id);
      setSavedEdit(null);
      onSelectEdit?.(null);
      setSaveNotice("Cleared locked edit — Schedule will use automatic Smart Director.");
    } catch (err) {
      setSaveNotice(err instanceof Error ? err.message : "Could not clear selection.");
    } finally {
      setSaving(false);
    }
  }

  return (
    <dialog
      ref={dialog}
      aria-labelledby="preview-title"
      onCancel={onClose}
      className="m-auto w-[min(94vw,880px)] max-h-[94dvh] overflow-y-auto rounded-2xl border border-white/15 bg-slate-950 p-4 text-slate-100 shadow-2xl backdrop:bg-black/80"
    >
      <header className="mb-3 flex items-center gap-3">
        <h2 id="preview-title" className="min-w-0 flex-1 truncate text-sm font-semibold">
          {cuts ? "3 Video-Tailored Edits" : label} · {item.title || item.filename || item.id}
        </h2>
        <button type="button" onClick={onClose} className="rounded-lg bg-white/10 px-3 py-1.5 text-xs hover:bg-white/15">
          Close
        </button>
      </header>
      <div className="grid gap-4 sm:grid-cols-[1fr_0.95fr]">
        <div>
          <div className="mb-2 flex gap-2">
            {[false, true].map((view) => (
              <button
                type="button"
                key={String(view)}
                aria-pressed={view === original}
                disabled={view && !item.media_url}
                onClick={() => switchView(view)}
                className="flex-1 rounded-lg bg-white/10 py-2 text-xs font-semibold disabled:opacity-40 aria-pressed:bg-cyan-200 aria-pressed:text-slate-950"
              >
                {view ? "Original" : result.cut_title ?? "Edited preview"}
              </button>
            ))}
          </div>
          <video
            key={original ? "original" : `${index}-${result.preview_url}`}
            ref={player}
            controls
            playsInline
            loop
            preload="auto"
            aria-label={original ? "Original video" : "Edited preview"}
            src={API_BASE + (original ? item.media_url : cuts ? result.preview_url : preview.url)}
            className="h-[48dvh] w-full rounded-xl bg-black object-contain sm:h-[66dvh]"
            onLoadedMetadata={(event) => {
              const video = event.currentTarget;
              video.currentTime = resume.current.time;
              if (resume.current.play) void video.play().catch(() => {});
            }}
            onTimeUpdate={(event) => setTime(event.currentTarget.currentTime)}
            onError={() => setFailed(true)}
          />
          {failed && (
            <p role="alert" className="mt-2 text-xs text-amber-300">
              Could not play this file. Close and render the preview again.
            </p>
          )}
        </div>
        <section className="space-y-3 text-sm">
          {cuts && (
            <div className="space-y-2" role="group" aria-label="Creative cuts">
              <div className="flex justify-between text-[11px] uppercase tracking-[0.15em] text-slate-400">
                <span>Choose a cut for this video</span>
                <span className="tabular-nums">{time.toFixed(2)} s</span>
              </div>
              {cuts.map((cut, i) => {
                const isCutSaved =
                  savedEdit?.source === "creative" && savedEdit?.style === cut.applied_style;
                return (
                  <button
                    type="button"
                    key={cut.applied_style || i}
                    onClick={() => switchView(false, i)}
                    aria-pressed={!original && index === i}
                    className="flex w-full items-center gap-3 rounded-xl border border-white/10 bg-white/[.03] px-3 py-2.5 text-left transition hover:bg-white/10 aria-pressed:border-cyan-200/60 aria-pressed:bg-cyan-300/10"
                  >
                    <span className="text-lg font-light tabular-nums text-cyan-200">0{i + 1}</span>
                    <span className="min-w-0 flex-1">
                      <span className="flex items-center gap-2 font-semibold">
                        <span className="truncate">{cut.cut_title || `Cut 0${i + 1}`}</span>
                        {isCutSaved && (
                          <span className="shrink-0 rounded-full border border-emerald-400/40 bg-emerald-500/20 px-2 py-0.5 text-[10px] font-semibold text-emerald-200">
                            ✓ Scheduled
                          </span>
                        )}
                      </span>
                      <span className="mt-0.5 block text-xs text-slate-300 line-clamp-2">
                        {cut.cut_summary || cut.reason || "Video-matched edit"}
                      </span>
                    </span>
                  </button>
                );
              })}
            </div>
          )}

          {!item.uploaded_to_youtube && (
            <div className="rounded-xl border border-emerald-400/25 bg-emerald-500/10 p-3 space-y-2">
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  disabled={saving || original || isCurrentLocked}
                  onClick={handleLockForSchedule}
                  className={
                    isCurrentLocked
                      ? "inline-flex flex-1 items-center justify-center gap-1.5 rounded-lg bg-emerald-500/25 border border-emerald-400/40 px-3 py-2 text-xs font-semibold text-emerald-100"
                      : "inline-flex flex-1 items-center justify-center gap-1.5 rounded-lg bg-emerald-400 px-3 py-2 text-xs font-semibold text-slate-950 hover:bg-emerald-300 disabled:opacity-50"
                  }
                >
                  <CheckCircle2 className="h-3.5 w-3.5" />
                  {saving
                    ? "Saving..."
                    : isCurrentLocked
                    ? `Selected for Schedule · ${savedEdit?.cut_title}`
                    : `Use "${result.cut_title || label}" for Schedule`}
                </button>
                {savedEdit && (
                  <button
                    type="button"
                    disabled={saving}
                    onClick={handleResetToAuto}
                    title="Clear locked selection and return to automatic editing"
                    className="inline-flex items-center gap-1 rounded-lg border border-white/15 bg-white/5 px-2.5 py-2 text-xs text-slate-300 hover:bg-white/10"
                  >
                    <RotateCcw className="h-3 w-3" /> Auto
                  </button>
                )}
              </div>
              {original && (
                <p className="text-[11px] text-amber-200">
                  Switch back from Original to an edited view above to lock it for Schedule.
                </p>
              )}
              {saveNotice ? (
                <p className="text-xs text-emerald-200">{saveNotice}</p>
              ) : (
                <p className="text-[11px] text-slate-300">
                  Locking an edit guarantees Auto-Pilot &amp; Upload Now upload this exact rendered cut (with Hook Banner &amp; Subscribe CTA).
                </p>
              )}
            </div>
          )}

          <div
            className={
              status === "local fallback"
                ? "rounded-xl bg-amber-400/10 p-3 text-amber-200"
                : "rounded-xl bg-white/5 p-3 space-y-1"
            }
          >
            <p className="font-semibold">
              {status === "Gemini"
                ? result.review_detail || "Gemini reviewed this clip"
                : status === "local fallback"
                ? "Local edit · Gemini unavailable"
                : style === "kinetic_text"
                ? "Kinetic Typography · Offline Speech Sync"
                : status === "Smart Director" || style === "edit_engine"
                ? "Smart Director · 100% Source Quality (CRF 14)"
                : auto
                ? "Local Auto Director"
                : "Local preview"}
            </p>
            {result.lab_applied && (
              <p className="inline-flex items-center gap-1 rounded-md bg-purple-500/20 border border-purple-400/30 px-2 py-0.5 text-[11px] font-medium text-purple-200">
                <Sparkles className="h-3 w-3" /> {result.lab_applied}
              </p>
            )}
            {status !== "Gemini" && result.review_detail && !result.lab_applied && (
              <p className="text-xs leading-5 text-slate-300">{result.review_detail}</p>
            )}
          </div>
          {detail && <p className="text-xs leading-5 text-slate-300">{detail}</p>}
          {cues.length > 0 ? (
            <>
              <p className="text-xs text-slate-400">
                Click any timestamp to jump to that effect, then toggle Original to compare sharpness and framing.
              </p>
              <div className="flex flex-wrap gap-2">
                {cues.map(({ at, name, start, end }, cueIdx) => (
                  <button
                    type="button"
                    key={cueIdx}
                    onClick={() => inspect(at)}
                    aria-pressed={start <= time && time < end}
                    className="rounded-lg border border-white/10 px-2.5 py-1.5 text-left text-xs hover:bg-white/10 aria-pressed:border-cyan-300/60 aria-pressed:bg-cyan-300/10"
                  >
                    <span className="mr-2 tabular-nums text-cyan-200">{at.toFixed(2)}s</span>
                    {name}
                  </button>
                ))}
              </div>
            </>
          ) : (
            auto && (
              <p className="text-xs text-amber-200">
                No motion effects selected. Auto Director kept the original movement.
              </p>
            )
          )}
          <p className="text-xs text-slate-400">Original library file untouched · Bit-exact original soundtrack</p>
        </section>
      </div>
    </dialog>
  );
}
