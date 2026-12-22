"use client";

import * as React from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  CalendarClock,
  FolderDown,
  LayoutDashboard,
  Settings,
  Menu,
  X,
  Sliders,
  FlaskConical,
  Youtube,
  Instagram,
} from "lucide-react";
import { cn } from "@/lib/utils";
import { getScheduleQueue, getSchedulerStatus, type ScheduleItem, type SchedulerStatus } from "@/lib/api";

const NAV_ITEMS = [
  { href: "/", label: "Dashboard", icon: LayoutDashboard, match: (p: string) => p === "/" },
  { href: "/schedule", label: "Schedule", icon: CalendarClock, match: (p: string) => p.startsWith("/schedule") },
  { href: "/library", label: "Library", icon: FolderDown, match: (p: string) => p.startsWith("/library") },
  { href: "/upload", label: "Studio", icon: Sliders, match: (p: string) => p.startsWith("/upload") },
  { href: "/lab", label: "Lab", icon: FlaskConical, match: (p: string) => p.startsWith("/lab") },
  { href: "/settings", label: "Settings", icon: Settings, match: (p: string) => p.startsWith("/settings") },
];

export function SidebarNav() {
  const pathname = usePathname();
  const [mobileOpen, setMobileOpen] = React.useState(false);
  const [schedStatus, setSchedStatus] = React.useState<SchedulerStatus | null>(null);
  const [attentionCount, setAttentionCount] = React.useState<number>(0);

  React.useEffect(() => setMobileOpen(false), [pathname]);

  React.useEffect(() => {
    let alive = true;
    const poll = () => {
      getSchedulerStatus()
        .then((s) => alive && setSchedStatus(s))
        .catch(() => {});
      getScheduleQueue()
        .then((q: ScheduleItem[]) => {
          if (!alive || !Array.isArray(q)) return;
          const count = q.filter((i) => i.status === "blocked_review" || i.status === "failed").length;
          setAttentionCount(count);
        })
        .catch(() => {});
    };
    poll();
    const timer = setInterval(poll, 12000);
    return () => {
      alive = false;
      clearInterval(timer);
    };
  }, []);

  const navContent = (
    <div className="flex h-full flex-col justify-between p-3">
      <div className="space-y-4">
        <Link href="/" className="flex items-center gap-2.5 rounded-xl px-2 py-1.5 hover:bg-white/[0.04]">
          <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-gradient-to-br from-purple-500 via-indigo-500 to-blue-500 text-base shadow-lg shadow-purple-500/25">
            <span role="img" aria-label="Clapperboard">🎬</span>
          </div>
          <div className="min-w-0">
            <span className="block text-sm font-bold tracking-tight text-white">
              Insta<span className="brand-gradient-text">2Tube</span>
            </span>
            <span className="block text-[10px] text-slate-400">AI Video Pipeline</span>
          </div>
        </Link>

        <nav className="space-y-1">
          {NAV_ITEMS.map((item) => {
            const active = item.match(pathname);
            const Icon = item.icon;
            const showBadge = item.href === "/schedule" && attentionCount > 0;
            return (
              <Link
                key={item.href}
                href={item.href}
                className={cn(
                  "flex items-center justify-between rounded-xl px-3 py-2 text-[13px] font-medium transition",
                  active
                    ? "bg-white/10 text-white shadow-inner border border-white/10"
                    : "text-slate-400 hover:bg-white/[0.04] hover:text-slate-200"
                )}
              >
                <span className="flex items-center gap-2.5">
                  <Icon className="h-4 w-4 shrink-0" />
                  <span>{item.label}</span>
                </span>
                {showBadge && (
                  <span className="rounded-full bg-amber-500/20 border border-amber-400/40 px-1.5 py-0.5 text-[10px] font-semibold text-amber-200 tabular-nums">
                    {attentionCount}
                  </span>
                )}
              </Link>
            );
          })}
        </nav>
      </div>

      {schedStatus && (
        <Link
          href="/schedule"
          className="block rounded-2xl border border-white/10 bg-slate-900/70 p-3 space-y-1.5 text-[11px] hover:border-purple-400/30 transition"
        >
          <div className="flex items-center justify-between">
            <span className="font-semibold text-slate-300">Auto-Pilot</span>
            {(schedStatus.config?.schedule_for_tomorrow ?? true) && (
              <span className="rounded-full bg-purple-500/20 px-1.5 py-0.5 text-[9px] font-semibold text-purple-200">
                Next-Day
              </span>
            )}
          </div>
          <div className="flex items-center justify-between text-slate-400">
            <span className="inline-flex items-center gap-1"><Instagram className="h-3 w-3 text-pink-400" /> IG</span>
            <span className="font-mono text-slate-200">{schedStatus.ig_uploads_today}/{schedStatus.ig_daily_limit}</span>
          </div>
          <div className="flex items-center justify-between text-slate-400">
            <span className="inline-flex items-center gap-1"><Youtube className="h-3 w-3 text-red-400" /> YT 2D</span>
            <span className="font-mono text-slate-200">{schedStatus.yt_uploads_today}/{schedStatus.yt_daily_limit}</span>
          </div>
          {(schedStatus.config?.schedule_for_tomorrow ?? true) && (
            <div className="flex items-center justify-between text-purple-300 pt-1.5 border-t border-white/10">
              <span>Tomorrow Ready</span>
              <span className="font-mono font-semibold">
                {(schedStatus.ig_tomorrow_scheduled ?? 0) + (schedStatus.yt_tomorrow_scheduled ?? 0)}
              </span>
            </div>
          )}
        </Link>
      )}
    </div>
  );

  return (
    <>
      <button
        type="button"
        onClick={() => setMobileOpen(!mobileOpen)}
        className="fixed left-3 top-2.5 z-50 rounded-lg border border-white/10 bg-slate-900/90 p-1.5 text-slate-200 lg:hidden"
        aria-label="Toggle navigation"
      >
        {mobileOpen ? <X className="h-4 w-4" /> : <Menu className="h-4 w-4" />}
      </button>

      {mobileOpen && (
        <div className="fixed inset-0 z-40 bg-black/60 lg:hidden" onClick={() => setMobileOpen(false)}>
          <aside className="h-full w-56 border-r border-white/10 bg-slate-950" onClick={(e) => e.stopPropagation()}>
            {navContent}
          </aside>
        </div>
      )}

      <aside className="fixed inset-y-0 left-0 z-30 hidden w-56 border-r border-white/10 bg-slate-950/90 backdrop-blur-xl lg:block">
        {navContent}
      </aside>
    </>
  );
}
