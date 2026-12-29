"use client";

import * as React from "react";
import { Film, Play, Pause, Upload, Sparkles, Code2, CheckCircle2, Trash2, Wand2 } from "lucide-react";
import {
  API_BASE,
  activateIGReference,
  analyzeIGReference,
  approveIGTechnique,
  compareIGReference,
  deleteIGTechnique,
  getIGTechniqueCode,
  getLibrary,
  learnIGLink,
  learnIGTechniquesFromFile,
  learnIGTechniquesFromLink,
  listIGReferences,
  listIGTechniques,
  previewIGTechnique,
  type IGComparison,
  type IGLearnedTechnique,
  type IGProfile,
  type LibraryItem,
} from "@/lib/api";

const button = "primary-button";
const select = "min-w-0 w-full rounded-lg border border-white/15 bg-slate-950 p-2.5 text-sm text-white";

function Comparison({ pair }: { pair: IGComparison }) {
  const left = React.useRef<HTMLVideoElement>(null);
  const right = React.useRef<HTMLVideoElement>(null);
  const [time, setTime] = React.useState(0);
  const [playing, setPlaying] = React.useState(false);
  const [error, setError] = React.useState(false);
  const duration = pair.adapted.scenes[pair.adapted.scenes.length - 1].end;
  const seek = (t: number) => {
    if (left.current && right.current) {
      left.current.currentTime = right.current.currentTime = t;
      setTime(t);
    }
  };
  const pause = () => {
    left.current?.pause();
    right.current?.pause();
    setPlaying(false);
  };
  const toggle = async () => {
    if (playing) return pause();
    if (!left.current || !right.current) return;
    if (right.current.ended) seek(0);
    try {
      setError(false);
      await Promise.all([left.current.play(), right.current.play()]);
      setPlaying(true);
    } catch {
      pause();
      setError(true);
    }
  };
  return <div className="space-y-4">
    <div className="grid grid-cols-2 gap-3">
      {[pair.baseline, pair.adapted].map((render, i) => (
        <div key={render.url} className="min-w-0 space-y-2">
          <h3 className="text-sm font-semibold">{i ? "B · Reference edit" : "A · Standard Auto Director"}</h3>
          <video ref={i ? right : left} playsInline muted={!i} preload="auto" src={API_BASE + render.url}
            className="max-h-[52vh] w-full rounded-xl bg-black object-contain" onClick={toggle}
            onEnded={pause} onError={() => setError(true)}
            onTimeUpdate={i ? e => {
              const t = e.currentTarget.currentTime;
              if (left.current && Math.abs(left.current.currentTime - t) > .11) left.current.currentTime = t;
              setTime(t);
            } : undefined} />
          <p className="break-words text-xs text-slate-400">{render.reason}</p>
        </div>
      ))}
    </div>
    <div className="flex items-center gap-4">
      <button type="button" className={button} onClick={toggle}>
        {playing ? <Pause size={14}/> : <Play size={14}/>} {playing ? "Pause" : "Play both"}
      </button>
      <input type="range" aria-label="Seek both videos" min={0} max={duration} step={.01}
        value={time} onChange={e => seek(Number(e.target.value))} className="min-w-0 flex-1 accent-purple-400"/>
      <span className="text-xs tabular-nums">{time.toFixed(1)} / {duration.toFixed(1)}s</span>
    </div>
    {error && <p role="alert">Playback failed. Try rendering this comparison again.</p>}
    <div className="flex flex-wrap gap-2">
      {pair.adapted.scenes.map(scene => <button key={scene.start} type="button"
        onClick={() => seek(Math.max(0, (scene.accent_at ?? scene.start) - .4))}
        className="rounded-lg border border-white/10 px-2.5 py-2 text-xs hover:bg-white/10">
        <span className="mr-2 tabular-nums text-purple-300">{(scene.accent_at ?? scene.start).toFixed(2)}s</span>{scene.name}
      </button>)}
    </div>
    <p className="text-xs text-slate-400">{pair.eligible ? "This clip meets the reference threshold." : "This example falls below the automatic threshold. Auto Director would skip it."} Both renders passed the original audio and timing checks.</p>
  </div>;
}

export function InstagramLab() {
  const [profiles,setProfiles] = React.useState<IGProfile[]>([]);
  const [threshold,setThreshold] = React.useState(0);
  const [key,setKey] = React.useState("");
  const [link,setLink] = React.useState("");
  const [autoApply,setAutoApply] = React.useState(true);
  const [items,setItems] = React.useState<LibraryItem[]>([]);
  const [item,setItem] = React.useState("");
  const [busy,setBusy] = React.useState("");
  const [message,setMessage] = React.useState("");
  const [pair,setPair] = React.useState<IGComparison | null>(null);
  const [techniques, setTechniques] = React.useState<IGLearnedTechnique[]>([]);
  const [techLink, setTechLink] = React.useState("");
  const [techItem, setTechItem] = React.useState("");
  const [techCodeId, setTechCodeId] = React.useState("");
  const [techCode, setTechCode] = React.useState("");
  const [techPreview, setTechPreview] = React.useState<{ id: string; url: string } | null>(null);
  const [techNotice, setTechNotice] = React.useState("");
  const profile = profiles.find(p => p.id === key);
  const activeRefCount = profiles.filter(p => p.active).length;
  const approvedTechCount = techniques.filter(t => t.approved).length;
  const file = React.useRef<HTMLInputElement>(null);
  const techFile = React.useRef<HTMLInputElement>(null);

  React.useEffect(() => {
    listIGReferences().then(r => {
      setProfiles(r.profiles); setThreshold(r.threshold); setKey(r.profiles[0]?.id || "");
    }).catch(() => setMessage("Could not load local references."));
    listIGTechniques().then(r => setTechniques(r.techniques || []))
      .catch(() => {});
    getLibrary().then(all => setItems(all.filter(i => i.source === "instagram")))
      .catch(() => setMessage("Could not load the library."));
  }, []);
  async function run(label:string, work:()=>Promise<void>) {
    setMessage(""); setBusy(label);
    try { await work(); }
    catch(e) { setMessage(e instanceof Error ? e.message : "Please try another video."); }
    finally { setBusy(""); }
  }
  function update(p:IGProfile) {
    setProfiles(all => [p,...all.filter(other => other.id !== p.id)]);
    setKey(p.id);
  }

  return <div className="space-y-4">
    <section className="glass-card space-y-4 rounded-2xl p-5">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h2 className="flex items-center gap-2 text-lg font-semibold"><Film size={19} className="text-purple-300"/>Instagram Reference Lab</h2>
          <p className="mt-1 text-xs text-slate-400">Study camera moves, transitions and color changes while keeping each Reel’s own song and duration.</p>
          <p className="mt-1.5 inline-flex items-center gap-1.5 rounded-full border border-emerald-400/30 bg-emerald-500/10 px-2.5 py-0.5 text-[11px] font-medium text-emerald-200">
            <CheckCircle2 size={12} /> Active in Library, 3-Edits &amp; Schedule: {activeRefCount} Reference{activeRefCount === 1 ? "" : "s"} · {approvedTechCount} Approved Plugin{approvedTechCount === 1 ? "" : "s"}
          </p>
        </div>
        <button className="secondary-button" disabled={!!busy} onClick={() => file.current?.click()}><Upload size={15}/>Import video</button>
        <input className="hidden" type="file" accept="video/*" ref={file} onChange={e => {
          const source = e.target.files?.[0]; e.target.value = "";
          if (source) void run("Measuring cuts, motion and song timing…", async () => {
            let created = await analyzeIGReference(source);
            if (autoApply && !created.active) {
              created = await activateIGReference(created.id, true);
            }
            update(created); setPair(null);
          });
        }}/>
      </div>
      <form className="space-y-3" onSubmit={e => {
        e.preventDefault();
        if (!link.trim() || busy) return;
        void run("Finding the Reel and measuring transitions…", async () => {
          update(await learnIGLink(link.trim(),autoApply));
          setPair(null);setLink("");
        });
      }}>
        <div className="flex flex-wrap gap-3">
          <input type="url" required disabled={!!busy} maxLength={2048} className={select+" flex-1 basis-64"}
            aria-label="Instagram Reel link" placeholder="https://www.instagram.com/reel/…" value={link}
            onChange={e => setLink(e.target.value)} />
          <button type="submit" className={button} disabled={!!busy || !link.trim()}><Sparkles size={15}/>Learn from Reel</button>
        </div>
        <label className="flex items-center gap-2 text-sm text-slate-200">
          <input type="checkbox" checked={autoApply} disabled={!!busy} onChange={e => setAutoApply(e.target.checked)} className="accent-purple-400" />
          Automatically enable reliable new link profiles for matching clips
        </label>
        <p className="text-xs text-slate-400">Links use your Instagram library first, then an accessible video-only stream. File imports start in preview mode. Up to 120 seconds and 150 MB.</p>
      </form>
    </section>
    {!!profiles.length && <section className="glass-card space-y-4 rounded-2xl p-5">
      <h2 className="section-title">Saved references</h2>
      <div className="flex flex-wrap gap-2">
        {profiles.map(p => <button key={p.id} disabled={!!busy} aria-pressed={p.id === key}
          onClick={() => {setPair(null); setMessage(""); setKey(p.id);}}
          className={"max-w-full truncate rounded-full border px-3 py-2 text-xs " + (p.id === key ? "border-purple-400 bg-purple-500/20" : "border-white/10")}>
          {p.name} <span className={p.active ? "text-emerald-300" : "text-slate-400"}>{p.active ? " · Active" : " · Preview"}</span>
        </button>)}
      </div>
      {profile && <>
        <div className="flex flex-wrap justify-between gap-2 text-sm font-medium">
          <h3>Detected transitions</h3>
          <span className="text-slate-400">{profile.duration.toFixed(1)}s · {profile.visual_only ? "Visual timing" : profile.bpm ? profile.bpm+" BPM" : "No steady pulse"} · {profile.events.length} cues · {profile.learned_count ?? 0} custom</span>
        </div>
        {profile.review && <p className="text-xs text-amber-200">{profile.review}</p>}
        {profile.events.length > 0 && <div className="space-y-4">
          <div aria-hidden="true" className="rounded-xl bg-slate-950/75 px-4 py-3">
            <div className="relative h-9 rounded-md bg-[repeating-linear-gradient(to_right,#2d2c40_0_1px,transparent_1px_2%)]">
              {profile.events.map((ev,i) => {
                const unit = 100/Math.max(.1,profile.duration);
                if (profile.events[i-1]?.at === ev.at) return null;
                const next = profile.events.findIndex(cue => cue.at > ev.at);
                const end = profile.events[next]?.at ?? profile.duration;
                const together = profile.events.slice(i, next < 0 ? undefined : next);
                const label = together.map((_, j) => i+j+1).join(" + ");
                return <div key={i} title={together.map(e => e.name).join(" + ")+" · "+ev.at.toFixed(2)+"s"}
                  className={"absolute inset-y-0 overflow-hidden rounded-md border-r-2 max-sm:text-[10px] border-slate-950 text-xs font-medium leading-9 "+
                    ["bg-purple-500/40 text-purple-200","bg-sky-500/30 text-sky-200","bg-pink-500/30 text-pink-200"][i%3]}
                  style={{left:ev.at*unit+"%",width:Math.max(0,end-ev.at)*unit+"%"}}>
                  <span className="hidden whitespace-nowrap text-center sm:block">{(end-ev.at)*unit>6 ? label : ""}</span>
                </div>;
              })}
            </div>
            <div className="mt-2 flex justify-between text-[11px] tabular-nums text-slate-400">
              {[0,1,2,3,4].map(i=><span key={i}>{(i*profile.duration/4).toFixed(1)}s</span>)}
            </div>
          </div>
          <ol className="grid gap-2 text-xs sm:grid-cols-2 xl:grid-cols-3">
            {profile.events.map((ev,i) => <li key={i} className="flex items-center gap-2.5 rounded-lg bg-white/[.035] px-3 py-2.5">
              <span className={"grid h-5 w-5 shrink-0 place-items-center rounded-md "+["bg-purple-500/40 text-purple-200","bg-sky-500/30 text-sky-200","bg-pink-500/30 text-pink-200"][i%3]}>{i+1}</span>
              <span className="tabular-nums text-slate-400">{ev.at.toFixed(2)}s</span>
              <span className="font-medium">{ev.name}</span>
              {(ev.effect === "mask" || ev.effect === "curve") && <span className="ml-auto text-emerald-300">Custom · {ev.span.toFixed(2)}s</span>}
            </li>)}
          </ol>
        </div>}
        <div className="flex flex-wrap items-center gap-3 border-t border-white/10 pt-4">
          <p className="min-w-[180px] flex-1 text-xs text-slate-400">Active references compete on framing, motion and rhythm. Auto Director requires a {Math.round(threshold*100)}% match. This setting leaves the upload schedule unchanged.</p>
          <button className={button} disabled={!!busy} onClick={() => run("Saving…", async () => {
            update(await activateIGReference(profile.id,!profile.active));
          })}>{profile.active ? "Disable reference" : "Enable for matching clips"}</button>
        </div>
      </>}
    </section>}
    {profile && <section className="glass-card space-y-4 rounded-2xl p-5">
      <h3 className="font-semibold">Compare on an Instagram clip</h3>
      <div className="flex flex-wrap items-center gap-3">
        <select disabled={!!busy} aria-label="Choose library video" className={select+" flex-1 basis-60"} value={item}
          onChange={e => {setItem(e.target.value);setPair(null);}}>
          <option value="">Select a full-length or medium shot</option>
          {items.map(i => <option key={i.id} value={i.id}>{(i.title || i.ig_caption || i.filename || i.id).slice(0,68)} · {i.id}</option>)}
        </select>
        <button className={button} disabled={!!busy || !item} onClick={() => run("Rendering both previews locally…", async () => {
          setPair(null); setPair(await compareIGReference(key,item));
        })}>Render comparison</button>
      </div>
      {pair && <Comparison pair={pair}/>}
    </section>}

    <section className="glass-card space-y-4 rounded-2xl p-5">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h2 className="flex items-center gap-2 text-lg font-semibold">
            <Wand2 size={19} className="text-emerald-300" />
            Learned Smart Director Techniques
          </h2>
          <p className="mt-1 text-xs text-slate-400">
            Extract reusable OpenCV effects from a reference Reel (Gemini runs once to learn; rendering &amp; scheduling stay 100% local). Review code &amp; preview before approving.
          </p>
        </div>
        <button className="secondary-button" disabled={!!busy} onClick={() => techFile.current?.click()}>
          <Upload size={15} />
          Learn from MP4
        </button>
        <input
          className="hidden"
          type="file"
          accept="video/*"
          ref={techFile}
          onChange={e => {
            const source = e.target.files?.[0];
            e.target.value = "";
            if (!source) return;
            void run("Extracting reusable OpenCV techniques with Gemini (runs once)…", async () => {
              setTechNotice("");
              const res = await learnIGTechniquesFromFile(source);
              setTechniques(res.techniques || []);
              const learned = res.result?.learned?.length || 0;
              const failed = res.result?.failed?.length || 0;
              const skipped = res.result?.skipped?.length || 0;
              setTechNotice(`Saved ${learned} candidate(s)${skipped ? `, skipped ${skipped}` : ""}${failed ? `, ${failed} failed smoke test` : ""}.`);
            });
          }}
        />
      </div>

      <form
        className="flex flex-wrap gap-3"
        onSubmit={e => {
          e.preventDefault();
          if (!techLink.trim() || busy) return;
          void run("Fetching Reel and learning OpenCV techniques…", async () => {
            setTechNotice("");
            const res = await learnIGTechniquesFromLink(techLink.trim());
            setTechniques(res.techniques || []);
            setTechLink("");
            const learned = res.result?.learned?.length || 0;
            const failed = res.result?.failed?.length || 0;
            const skipped = res.result?.skipped?.length || 0;
            setTechNotice(`Saved ${learned} candidate(s)${skipped ? `, skipped ${skipped}` : ""}${failed ? `, ${failed} failed smoke test` : ""}.`);
          });
        }}
      >
        <input
          type="url"
          required
          disabled={!!busy}
          maxLength={2048}
          className={select + " flex-1 basis-64"}
          aria-label="Instagram Reel link for technique learner"
          placeholder="https://www.instagram.com/reel/…"
          value={techLink}
          onChange={e => setTechLink(e.target.value)}
        />
        <button type="submit" className={button} disabled={!!busy || !techLink.trim()}>
          <Sparkles size={15} />
          Learn Techniques
        </button>
      </form>

      {techNotice && <p className="text-xs text-emerald-300">{techNotice}</p>}

      {techniques.length > 0 && (
        <div className="space-y-3">
          <div className="flex flex-wrap items-center gap-3">
            <select
              disabled={!!busy}
              aria-label="Library clip for technique preview"
              className={select + " flex-1 basis-60"}
              value={techItem}
              onChange={e => {
                setTechItem(e.target.value);
                setTechPreview(null);
              }}
            >
              <option value="">Select an Instagram clip to preview any technique</option>
              {items.map(i => (
                <option key={i.id} value={i.id}>
                  {(i.title || i.ig_caption || i.filename || i.id).slice(0, 68)} · {i.id}
                </option>
              ))}
            </select>
          </div>

          <div className="grid gap-3 md:grid-cols-2">
            {techniques.map(t => (
              <div key={t.id} className="space-y-2.5 rounded-xl border border-white/10 bg-slate-950/60 p-4">
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <h3 className="truncate text-sm font-semibold text-white">{t.name || t.id}</h3>
                    <p className="text-[11px] font-mono text-slate-400">{t.id}</p>
                  </div>
                  <span
                    className={
                      "shrink-0 rounded-full border px-2.5 py-0.5 text-[11px] font-medium " +
                      (t.approved
                        ? "border-emerald-400/40 bg-emerald-500/15 text-emerald-300"
                        : "border-amber-400/40 bg-amber-500/15 text-amber-200")
                    }
                  >
                    {t.approved ? "Approved · Active" : "Candidate"}
                  </span>
                </div>

                {t.look && <p className="text-xs text-slate-300">{t.look}</p>}
                {t.not_possible && <p className="text-xs text-amber-300">Note: {t.not_possible}</p>}

                <div className="flex flex-wrap gap-1.5 text-[11px] text-slate-300">
                  {t.length ? <span className="rounded bg-white/5 px-2 py-0.5">{t.length}s</span> : null}
                  {t.when?.framing && <span className="rounded bg-white/5 px-2 py-0.5">framing: {t.when.framing}</span>}
                  {t.when?.motion && <span className="rounded bg-white/5 px-2 py-0.5">motion: {t.when.motion}</span>}
                  {t.when?.needs_face && <span className="rounded bg-white/5 px-2 py-0.5">needs face</span>}
                  {(t.needs || []).map(n => (
                    <span key={n} className="rounded bg-purple-500/15 px-2 py-0.5 text-purple-200">
                      {n}
                    </span>
                  ))}
                </div>

                <div className="flex flex-wrap items-center gap-2 pt-1">
                  <button
                    type="button"
                    disabled={!!busy}
                    className="secondary-button !px-2.5 !py-1.5 text-xs"
                    onClick={() => {
                      if (techCodeId === t.id) {
                        setTechCodeId("");
                        setTechCode("");
                        return;
                      }
                      void run("Loading technique code…", async () => {
                        const res = await getIGTechniqueCode(t.id);
                        setTechCodeId(t.id);
                        setTechCode(res.code);
                      });
                    }}
                  >
                    <Code2 size={13} />
                    {techCodeId === t.id ? "Hide code" : "Review code"}
                  </button>

                  <button
                    type="button"
                    disabled={!!busy || !techItem}
                    className="secondary-button !px-2.5 !py-1.5 text-xs"
                    onClick={() =>
                      void run(`Rendering ${t.id} preview…`, async () => {
                        setTechPreview(null);
                        const res = await previewIGTechnique(t.id, techItem);
                        setTechPreview({ id: t.id, url: res.url });
                      })
                    }
                  >
                    <Play size={13} />
                    Preview
                  </button>

                  {!t.approved && (
                    <button
                      type="button"
                      disabled={!!busy}
                      className={button + " !px-2.5 !py-1.5 text-xs"}
                      onClick={() =>
                        void run(`Verifying & approving ${t.id}…`, async () => {
                          const res = await approveIGTechnique(t.id);
                          setTechniques(res.techniques || []);
                          setTechNotice(`Approved "${t.id}" — Smart Director can now pick it automatically (max 2 learned looks per video).`);
                        })
                      }
                    >
                      <CheckCircle2 size={13} />
                      Approve
                    </button>
                  )}

                  <button
                    type="button"
                    disabled={!!busy}
                    className="ml-auto rounded-lg border border-rose-500/30 px-2 py-1.5 text-xs text-rose-300 hover:bg-rose-500/15"
                    onClick={() =>
                      void run(`Deleting ${t.id}…`, async () => {
                        const res = await deleteIGTechnique(t.id);
                        setTechniques(res.techniques || []);
                        if (techCodeId === t.id) {
                          setTechCodeId("");
                          setTechCode("");
                        }
                        if (techPreview?.id === t.id) setTechPreview(null);
                      })
                    }
                  >
                    <Trash2 size={13} />
                  </button>
                </div>

                {techCodeId === t.id && techCode && (
                  <pre className="max-h-64 overflow-auto rounded-lg border border-white/10 bg-black/70 p-3 text-[11px] leading-relaxed text-slate-200">
                    {techCode}
                  </pre>
                )}

                {techPreview?.id === t.id && (
                  <video
                    controls
                    playsInline
                    src={API_BASE + techPreview.url}
                    className="max-h-[45vh] w-full rounded-xl bg-black object-contain"
                  />
                )}
              </div>
            ))}
          </div>
        </div>
      )}
    </section>

    {busy && <p role="status" className="text-sm text-purple-200">{busy}</p>}
    {message && <p role="alert" className="text-sm text-amber-200">{message}</p>}
  </div>;
}
