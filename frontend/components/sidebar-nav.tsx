"use client";

import * as React from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  CalendarDays, LayoutDashboard, Settings2, Menu, X, Clapperboard,
  FlaskConical, Youtube, Instagram, LibraryBig, ArrowUpRight, Gauge,
} from "lucide-react";
import { useWorkspace } from "./workspace";

const groups = [
  { title: "Workspace", links: [
    { href: "/", label: "Dashboard", icon: LayoutDashboard },
    { href: "/library", label: "Library", icon: LibraryBig },
    { href: "/schedule", label: "Schedule", icon: CalendarDays },
  ] },
  { title: "Create", links: [
    { href: "/upload", label: "Studio", icon: Clapperboard },
    { href: "/lab", label: "Lab", icon: FlaskConical },
  ] },
];

export function SidebarNav() {
  const pathname = usePathname();
  const dialog = React.useRef<HTMLDialogElement>(null);
  const { status, queue, offline } = useWorkspace();
  const issues = queue?.filter(i => ["blocked_review", "failed"].includes(i.status)).length;
  React.useEffect(() => { dialog.current?.close(); }, [pathname]);
  React.useEffect(() => {
    const desktop = matchMedia("(min-width: 1024px)");
    const close = () => { if (desktop.matches) dialog.current?.close(); };
    desktop.addEventListener("change", close);
    return () => desktop.removeEventListener("change", close);
  }, []);

  const content = <div className="flex h-full flex-col overflow-y-auto px-4 pb-5" onClick={e => {
    if ((e.target as Element).closest("a")) dialog.current?.close();
  }}>
    <Link href="/" className="flex min-h-16 items-center gap-2.5 px-2 text-[20px] font-bold tracking-[-.8px]">
      <svg width="34" height="36" viewBox="0 0 36 36" fill="none" aria-hidden>
        <path d="M4 9c0-4 4-6.4 7.1-4.6l18.6 10.7c3.2 1.9 3.2 6.4 0 8.2L11 34C7.8 35.8 4 33.5 4 29.5Z" fill="#8157ff"/>
        <path d="M10 5c0-3.6 3.3-5 6.2-3.4l17 9.7c3 1.8 3 5.7 0 7.4l-17 9.7C13 30.2 10 28.2 10 25Z" fill="#b999ff" fillOpacity=".82"/>
        <path d="M12 10.5a1 1 0 0 1 1.5-.86l12 6.9a1 1 0 0 1 0 1.74l-12 7A1 1 0 0 1 12 24.4Z" fill="white"/>
      </svg>
      <span>Insta<span className="text-purple-400">2</span>Tube</span>
    </Link>
    <nav aria-label="Main navigation" className="mb-8">
      {groups.map(group => <div key={group.title} className="mt-8 space-y-1">
        <p className="px-3 pb-2 text-[10px] font-bold uppercase tracking-[.15em] text-slate-500">{group.title}</p>
        {group.links.map(({ href, label, icon: Icon }) =>
          <Link key={href} href={href} aria-current={pathname === href ? "page" : undefined} className="side-link">
            <Icon size={18} />{label}
            {href === "/schedule" && !!issues && <span aria-label={issues+" need attention"} title="Items needing attention"
              className="ml-auto rounded-md bg-amber-400/10 px-1.5 text-[11px] font-semibold leading-5 text-amber-300">{issues}</span>}
          </Link>)}
      </div>)}
    </nav>
    <div className="mt-auto space-y-4">
      <Link href="/schedule" className="block space-y-4 rounded-xl border border-white/10 bg-white/[.025] p-3.5 text-xs transition hover:border-purple-400/50">
        <span className="flex items-center gap-2 font-semibold"><Gauge size={16} className="text-purple-300"/>Daily uploads<ArrowUpRight size={14} className="ml-auto text-slate-400"/></span>
        {offline ? <p className="text-amber-300">Status unavailable</p> : status ? <>
          {([["Instagram", Instagram, status.ig_uploads_today, status.ig_daily_limit, "#c28aff"],
             ["YouTube 2D", Youtube, status.yt_uploads_today, status.yt_daily_limit, "#ff777d"]] as const)
            .map(([name, Icon, used, limit, color]) =>
            <div key={name}>
              <span className="flex items-center gap-1.5 text-slate-300"><Icon size={14} style={{color}}/>{name}
                <span className="ml-auto tabular-nums text-slate-400">{used} / {limit}</span></span>
              <div className="mt-2 h-1 overflow-hidden rounded bg-white/10"><div className="h-full rounded" style={{background: color, width: Math.min(100, 100*used/Math.max(1,limit))+"%"}}/></div>
            </div>)}
          {status.config.schedule_for_tomorrow && <div className="flex justify-between border-t border-white/10 pt-3 text-slate-400">Tomorrow ready <b className="text-white">{(status.ig_tomorrow_scheduled||0)+(status.yt_tomorrow_scheduled||0)}</b></div>}
        </> : <div className="h-16 animate-pulse rounded bg-white/5"/>}
      </Link>
      <Link href="/settings" aria-current={pathname==="/settings" ? "page" : undefined} className="side-link"><Settings2 size={18}/>Settings</Link>
    </div>
  </div>;

  return <>
    <button type="button" aria-label="Open navigation" onClick={() => dialog.current?.showModal()}
      className="fixed left-2 top-3 z-40 rounded-xl p-2.5 hover:bg-white/5 lg:hidden"><Menu size={20}/></button>
    <dialog ref={dialog} aria-label="Navigation" className="fixed inset-y-0 left-0 m-0 h-dvh max-h-none w-64 bg-slate-950 text-white backdrop:bg-black/70"
      onClick={e => { if (e.target===e.currentTarget) dialog.current?.close(); }}>
      <button type="button" aria-label="Close navigation" className="absolute right-2 top-3 p-2" onClick={() => dialog.current?.close()}><X size={20}/></button>
      {content}
    </dialog>
    <aside className="fixed inset-y-0 left-0 z-30 hidden w-56 border-r border-white/[.08] bg-[#101116] lg:block">{content}</aside>
  </>;
}
