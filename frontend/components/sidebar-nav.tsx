"use client";

import * as React from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  FolderDown,
  LayoutDashboard,
  Settings,
  Menu,
  X,
  Upload,
  FlaskConical,
  Youtube,
  Instagram,
} from "lucide-react";
import { cn } from "@/lib/utils";
import { getSchedulerStatus, type SchedulerStatus } from "@/lib/api";

const NAV_ITEMS = [
  { href: "/", label: "Dashboard", icon: LayoutDashboard, match: (p: string) => p === "/" },
  { href: "/upload", label: "Studio Upload", icon: Upload, match: (p: string) => p.startsWith("/upload") },
  { href: "/library", label: "Scraper & Auto", icon: FolderDown, match: (p: string) => p.startsWith("/library") },
  { href: "/lab", label: "Lab", icon: FlaskConical, match: (p: string) => p.startsWith("/lab") },
  { href: "/settings", label: "Settings", icon: Settings, match: (p: string) => p.startsWith("/settings") },
];

export function SidebarNav() {
  const pathname = usePathname();
  const [mobileOpen, setMobileOpen] = React.useState(false);
  const [schedStatus, setSchedStatus] = React.useState<SchedulerStatus | null>(null);

  React.useEffect(() => setMobileOpen(false), [pathname]);

  React.useEffect(() => {
    let alive = true;
    const poll = () => {
      getSchedulerStatus()
        .then((s) => alive && setSchedStatus(s))
        .catch(() => {});
    };
    poll();
    const timer = setInterval(poll, 10000);
    return () => {
      alive = false;
      clearInterval(timer);
    };
  }, []);

  const navContent = (
    <div className="flex h-full flex-col justify-between p-4">
      <div className="space-y-6">
        <Link href="/" className="flex items-center gap-3 rounded-xl px-2.5 py-2 hover:bg-white/[0.04]">
          <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-gradient-to-br from-purple-500 via-indigo-500 to-blue-500 text-lg shadow-lg shadow-purple-500/25">
            <span role="img" aria-label="Clapperboard">🎬</span>
          </div>
          <div>
            <span className="block text-base font-bold tracking-tight text-white">
              Insta<span className="brand-gradient-text">2Tube</span>
            </span>
            <span className="block text-[11px] text-slate-400">AI Video Pipeline</span>
          </div>
        </Link>

        <nav className="space-y-1">
          {NAV_ITEMS.map((item) => {
            const active = item.match(pathname);
            const Icon = item.icon;
            return (
              <Link
                key={item.href}
                href={item.href}
                className={cn(
                  "flex items-center gap-3 rounded-xl px-3 py-2.5 text-sm font-medium transition",
                  active
                    ? "bg-white/10 text-white shadow-inner border border-white/10"
                    : "text-slate-400 hover:bg-white/[0.04] hover:text-slate-200"
                )}
              >
                <Icon className="h-4 w-4" />
                <span>{item.label}</span>
              </Link>
            );
          })}
        </nav>
      </div>

      {schedStatus && (
        <div className="rounded-2xl border border-white/10 bg-slate-900/70 p-3 space-y-2 text-[11px]">
          <div className="font-semibold text-slate-300">Auto-Pilot Today</div>
          <div className="flex items-center justify-between text-slate-400">
            <span className="inline-flex items-center gap-1"><Instagram className="h-3 w-3 text-pink-400" /> IG</span>
            <span className="font-mono text-slate-200">{schedStatus.ig_uploads_today} / {schedStatus.ig_daily_limit}</span>
          </div>
          <div className="flex items-center justify-between text-slate-400">
            <span className="inline-flex items-center gap-1"><Youtube className="h-3 w-3 text-red-400" /> YT 2D</span>
            <span className="font-mono text-slate-200">{schedStatus.yt_uploads_today} / {schedStatus.yt_daily_limit}</span>
          </div>
        </div>
      )}
    </div>
  );

  return (
    <>
      <button
        type="button"
        onClick={() => setMobileOpen(!mobileOpen)}
        className="fixed left-4 top-4 z-50 rounded-xl border border-white/10 bg-slate-900/90 p-2 text-slate-200 lg:hidden"
        aria-label="Toggle navigation"
      >
        {mobileOpen ? <X className="h-5 w-5" /> : <Menu className="h-5 w-5" />}
      </button>

      {mobileOpen && (
        <div className="fixed inset-0 z-40 bg-black/60 lg:hidden" onClick={() => setMobileOpen(false)}>
          <aside className="h-full w-64 border-r border-white/10 bg-slate-950" onClick={(e) => e.stopPropagation()}>
            {navContent}
          </aside>
        </div>
      )}

      <aside className="fixed inset-y-0 left-0 z-30 hidden w-64 border-r border-white/10 bg-slate-950/90 backdrop-blur-xl lg:block">
        {navContent}
      </aside>
    </>
  );
}
