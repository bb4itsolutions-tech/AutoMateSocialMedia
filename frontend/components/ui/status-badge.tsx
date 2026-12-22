"use client";

import * as React from "react";
import { cn } from "@/lib/utils";

export type UnifiedStatus =
  | "new"
  | "processing"
  | "needs_review"
  | "scheduled"
  | "published"
  | "failed";

const STATUS_STYLES: Record<UnifiedStatus, { label: string; cls: string }> = {
  new: { label: "New", cls: "border-slate-500/30 bg-slate-500/15 text-slate-200" },
  processing: { label: "Processing", cls: "border-blue-500/35 bg-blue-500/15 text-blue-300" },
  needs_review: { label: "Needs review", cls: "border-amber-500/40 bg-amber-500/15 text-amber-300" },
  scheduled: { label: "Scheduled", cls: "border-purple-500/35 bg-purple-500/15 text-purple-300" },
  published: { label: "Published", cls: "border-emerald-500/35 bg-emerald-500/15 text-emerald-300" },
  failed: { label: "Failed", cls: "border-rose-500/40 bg-rose-500/15 text-rose-300" },
};

export function mapRawStatus(raw?: string | null): UnifiedStatus {
  const s = (raw || "").toLowerCase();
  if (s === "completed" || s === "uploaded" || s === "uploaded_scheduled") return "published";
  if (s === "reviewing" || s === "needs_review" || s === "safety_review" || s === "blocked_review") return "needs_review";
  if (s === "failed" || s === "error") return "failed";
  if (s === "waiting" || s === "scheduled" || s === "queued") return "scheduled";
  if (
    s === "downloading" ||
    s === "ai_processing" ||
    s === "editing" ||
    s === "safety_check" ||
    s === "uploading" ||
    s === "processing"
  ) {
    return "processing";
  }
  return "new";
}

export function StatusBadge({
  status,
  className,
}: {
  status: string;
  className?: string;
}) {
  const key = mapRawStatus(status);
  const cfg = STATUS_STYLES[key];
  return (
    <span
      className={cn(
        "inline-flex items-center rounded-full border px-2.5 py-0.5 text-[11px] font-medium whitespace-nowrap",
        cfg.cls,
        className
      )}
    >
      {cfg.label}
    </span>
  );
}
