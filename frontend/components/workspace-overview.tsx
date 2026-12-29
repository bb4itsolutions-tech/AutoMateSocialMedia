"use client";

import * as React from "react";
import Link from "next/link";
import { ArrowRight, ArrowUpRight, CalendarClock, ChevronLeft, ChevronRight, CircleAlert, CircleCheck,
  Clock3, Film, Instagram, LibraryBig, SlidersHorizontal, Sparkles, Youtube } from "lucide-react";
import { API_BASE, getLibrary, type LibraryItem, type ScheduleItem } from "@/lib/api";
import { useWorkspace } from "./workspace";
import { DirectorArt } from "./director-art";

function UploadCard({ item, video }: { item: ScheduleItem; video?: LibraryItem }) {
  const [error, setError] = React.useState(false);
  const source = item.platform === "youtube" ? "YouTube" : "Instagram";
  const Platform = source === "Instagram" ? Instagram : Youtube;
  const account = item.ig_username || video?.ig_username;
  const title = item.title || (account && (source==="Instagram" ? "@"+account.replace(/^@/, "") : account)) || video?.title || video?.ig_caption || video?.filename || source;
  const date = new Date((item.publish_at_local || "").replace(" ", "T"));
  const when = Number.isNaN(date.getTime()) ? item.publish_at_local || "Time pending" :
    date.toLocaleDateString("en-US", {month:"short", day:"numeric"})+" · "+date.toLocaleTimeString("en-US", {hour:"numeric",minute:"2-digit"});
  return <Link href={"/schedule?platform="+source.toLowerCase()+"&item="+encodeURIComponent(item.id)}
    className="group relative isolate flex aspect-[.93] min-w-0 flex-col justify-between overflow-hidden rounded-[14px] border border-white/10 bg-slate-800 p-3 transition hover:border-purple-400">
    <div className="absolute inset-0 -z-20 grid place-items-center bg-gradient-to-tr from-slate-900 to-purple-600/30">
      {video?.thumbnail_url && !error ?
        <img src={API_BASE+video.thumbnail_url} onError={() => setError(true)} alt="" loading="lazy"
          className="absolute inset-0 h-full w-full object-cover object-[50%_24%] transition duration-300 group-hover:scale-105"/>
        : <Film size={30} className="text-purple-300"/>}
    </div>
    <div className="absolute inset-0 -z-10 bg-gradient-to-t from-black/95 via-black/5 to-transparent"/>
    <span className="w-fit rounded-lg bg-black/45 p-1.5 text-white backdrop-blur" title={source}><Platform size={16} aria-label={source}/></span>
    <div>
      <p className="truncate text-[13px] font-semibold text-white" title={title}>{title}</p>
      <p className="mt-1 flex items-center gap-1.5 text-[12px] text-white/80"><Clock3 size={12}/>{when}</p>
    </div>
  </Link>;
}

export function WorkspaceOverview() {
  const {status, queue, offline} = useWorkspace();
  const [library, setLibrary] = React.useState<LibraryItem[] | null>(null);
  const [libraryError, setLibraryError] = React.useState(false);
  const [offset, setOffset] = React.useState(0);
  const [count, setCount] = React.useState(5);
  const rail = React.useRef<HTMLDivElement>(null);
  React.useEffect(() => {
    let live = true;
    const load = () => getLibrary().then(items => {
      if (live) { setLibrary(items); setLibraryError(false); }
    }).catch(() => { if (live) setLibraryError(true); });
    load();
    const timer = setInterval(load, 60000);
    return () => { live = false; clearInterval(timer); };
  }, []);
  React.useEffect(() => {
    const size = new ResizeObserver(([entry]) => {
      setCount(Math.max(2,Math.min(6, Math.floor((entry.contentRect.width+16)/192))));
    });
    size.observe(rail.current!);
    return () => size.disconnect();
  }, []);
  const byId = React.useMemo(() => new Map(library?.map(i => [i.id, i])), [library]);
  const waiting = (queue || []).filter(q => ["scheduled","editing","uploading","safety_check"].includes(q.status));
  const upcoming = waiting.filter(q => !q.publish_at_local || !status?.today_date || q.publish_at_local.slice(0,10)>=status.today_date)
    .sort((a,b) => (a.publish_at_local || "z").localeCompare(b.publish_at_local || "z"));
  const issues = queue?.filter(i => ["failed","blocked_review"].includes(i.status));
  const problem = issues?.[0];
  const last = Math.max(0, upcoming.length-count);
  const start = Math.min(offset,last);
  const active = status?.config.enable_ai_fx && ["edit_engine", "smart_engine", "kinetic_text", "auto_director"].includes(status.config.ig_edit_style || "");
  const metrics = [
    ["Library videos", library?.length, LibraryBig, "text-purple-300 bg-purple-500/15", "/library"],
    ["In queue", queue ? waiting.length : undefined, CalendarClock, "text-sky-300 bg-sky-400/10", "/schedule"],
    ["Uploaded", queue?.filter(i => i.status==="uploaded_scheduled").length, CircleCheck, "text-emerald-300 bg-emerald-400/10", "/schedule?tab=uploaded"],
    ["Needs attention", issues?.length, CircleAlert, "text-amber-300 bg-amber-400/10", "/schedule?platform="+(problem?.platform||"instagram")+"&tab="+(problem?.status==="blocked_review"?"review":"failed")],
  ] as const;
  return <>
    {(offline || libraryError) && <p role="status" className="text-sm text-amber-300">Couldn’t refresh {offline ? "the schedule" : "the library"}. Retrying automatically.</p>}
    <section className="relative isolate overflow-hidden rounded-[18px] border border-purple-400/25 bg-[linear-gradient(106deg,#201939_0%,#241948_51%,#3e2069_100%)] px-5 py-5 sm:px-7 sm:py-6">
      <div className="absolute inset-0 -z-10 hidden opacity-50 [mask-image:linear-gradient(90deg,transparent_48%,black_78%)] sm:block min-[920px]:opacity-100"><DirectorArt/></div>
      <div className="flex items-center gap-2.5">
        <Sparkles className="text-purple-300" size={23}/>
        <h2 className="text-[23px] font-semibold tracking-tight">Auto Director</h2>
        {status && !offline && <span className={"inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-[11px] font-semibold "+(active?"bg-emerald-400/[.13] text-emerald-300":"bg-white/10 text-slate-300")}>
          <span className="h-1.5 w-1.5 rounded-full bg-current"/>{active ? "Enabled" : "Off"}
        </span>}
      </div>
      <p className="mt-1.5 max-w-[450px] text-[14px] leading-relaxed text-[#d0cae7] sm:w-[56%]">Edits each Reel to match the movement and beat, keeping the original song and duration.</p>
      <div className="mt-4 flex flex-wrap items-center gap-2.5">
        <Link href="/lab?tab=instagram" className="primary-button">Open Lab <ArrowUpRight size={15}/></Link>
        <Link href="/schedule?panel=editing" className="secondary-button"><SlidersHorizontal size={14}/>Edit settings</Link>
      </div>
    </section>
    <div className="grid grid-cols-2 gap-3 sm:gap-4 md:grid-cols-4">
      {metrics.map(([name, value, Icon, color, href]) =>
        <Link key={name} href={href} className="glass-card-hover flex min-w-0 flex-col gap-2 rounded-[14px] p-4 sm:flex-row sm:items-center xl:gap-4 xl:p-5">
          <span className={"grid h-10 w-10 shrink-0 place-items-center rounded-xl xl:h-11 xl:w-11 "+color}><Icon size={21}/></span>
          <div><div className="text-[12px] font-medium text-slate-400 xl:text-[13px]">{name}</div>
            <div className="mt-1 text-[25px] font-semibold leading-7 tracking-tight tabular-nums">{value?.toLocaleString() ?? "—"}</div></div>
        </Link>)}
    </div>
    <section>
      <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
        <h2 className="section-title">Upcoming uploads</h2>
        <div className="flex items-center gap-2">
          <Link href="/schedule" className="mr-2 flex items-center gap-1.5 text-[13px] font-medium text-purple-300 hover:text-white">View schedule <ArrowRight size={14}/></Link>
          {last>0 && <>
            <button aria-label="Earlier uploads" disabled={!start} onClick={() => setOffset(Math.max(0,start-count))}
              className="rounded-lg border border-white/10 p-1.5 hover:bg-white/10 disabled:opacity-30"><ChevronLeft size={15}/></button>
            <button aria-label="Later uploads" disabled={start>=last} onClick={() => setOffset(Math.min(last,start+count))}
              className="rounded-lg border border-white/10 p-1.5 hover:bg-white/10 disabled:opacity-30"><ChevronRight size={15}/></button>
          </>}
        </div>
      </div>
      <div ref={rail} className="grid gap-3 sm:gap-4" style={{gridTemplateColumns:"repeat("+count+", minmax(0,1fr))"}}>
        {!queue && !offline ? Array.from({length:count},(_,i)=><div key={i} className="aspect-[.93] animate-pulse rounded-xl bg-slate-900"/>) :
          upcoming.length ? upcoming.slice(start,start+count).map(i => <UploadCard key={i.id} item={i} video={byId.get(i.library_item_id)}/>) :
          <Link className="glass-card col-span-full rounded-xl p-6 text-center text-sm text-slate-400" href="/schedule">{offline?"Schedule unavailable":"No upcoming uploads. Open schedule"}</Link>}
      </div>
    </section>
  </>;
}
