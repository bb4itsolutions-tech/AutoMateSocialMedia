"use client";

import * as React from "react";
import { RefreshCw } from "lucide-react";
import type { GeminiQuotaStatus } from "@/lib/api";

interface GeminiQuotaCardProps {
  quota: GeminiQuotaStatus | null;
  refreshing?: boolean;
  onRefresh: () => void | Promise<void>;
  allowEdgeFallback?: boolean;
}

export function GeminiQuotaCard({
  quota,
  refreshing = false,
  onRefresh,
  allowEdgeFallback = true,
}: GeminiQuotaCardProps) {
  if (!quota) return null;

  const configuredSlots = quota.slots.filter((s) => s.configured);
  const total25Rem = configuredSlots.reduce(
    (sum, s) =>
      sum +
      (s.enabled
        ? (s.tts_25_remaining ?? (s.tts_25_exhausted ? 0 : Math.max(0, s.tts_25_limit - s.tts_25_used)))
        : 0),
    0
  );
  const total31Rem = configuredSlots.reduce(
    (sum, s) =>
      sum +
      (s.enabled
        ? (s.tts_31_remaining ??
          (s.tts_31_exhausted ? 0 : Math.max(0, (s.tts_31_limit ?? 10) - (s.tts_31_used ?? 0))))
        : 0),
    0
  );

  return (
    <div className="rounded-2xl border border-white/10 bg-slate-950/75 px-3.5 py-2.5 space-y-2 text-[11px]">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-semibold text-slate-200">
            Gemini API Quota
          </span>
          <span className="rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2 py-0.5 font-mono text-[10px] text-emerald-300">
            {total25Rem}× 2.5-TTS • {total31Rem}× 3.1-TTS left
          </span>
        </div>
        <div className="flex items-center gap-2">
          {quota.last_active && (
            <span className="text-emerald-300 font-mono text-[10px]">
              Using: {quota.last_active.label} • {quota.last_active.model}
            </span>
          )}
          <button
            type="button"
            onClick={() => void onRefresh()}
            disabled={refreshing}
            title="Refresh Gemini quota & clear transient cooldowns"
            className="inline-flex items-center gap-1 rounded-lg border border-white/10 bg-slate-900 px-2 py-1 text-[10px] text-slate-200 hover:bg-slate-800 disabled:opacity-50"
          >
            <RefreshCw className={`h-2.5 w-2.5 ${refreshing ? "animate-spin" : ""}`} />
            {refreshing ? "Refreshing..." : "Refresh"}
          </button>
        </div>
      </div>

      <div className="flex flex-wrap gap-1.5">
        {configuredSlots.length === 0 ? (
          <span className="text-amber-300 text-[10px]">
            No Gemini API keys configured. Add keys in Settings.
          </span>
        ) : (
          configuredSlots.map((s) => {
            const rem25 =
              s.tts_25_remaining ??
              (s.tts_25_exhausted ? 0 : Math.max(0, s.tts_25_limit - s.tts_25_used));
            const limit31 = s.tts_31_limit ?? 10;
            const rem31 =
              s.tts_31_remaining ??
              (s.tts_31_exhausted ? 0 : Math.max(0, limit31 - (s.tts_31_used ?? 0)));
            const allTtsExhausted = rem25 === 0 && rem31 === 0;
            return (
              <span
                key={s.slot}
                className={`inline-flex items-center gap-1 rounded-lg px-2 py-0.5 border font-mono text-[10px] ${
                  !s.enabled
                    ? "border-slate-700 bg-slate-900/60 text-slate-500"
                    : allTtsExhausted
                      ? "border-rose-500/40 bg-rose-950/40 text-rose-300"
                      : rem25 === 0
                        ? "border-amber-500/40 bg-amber-950/40 text-amber-300"
                        : "border-emerald-500/35 bg-emerald-950/35 text-emerald-200"
                }`}
              >
                {s.label} ({s.masked}):{" "}
                {!s.enabled
                  ? "OFF"
                  : `2.5: ${rem25}/${s.tts_25_limit} • 3.1: ${rem31}/${limit31} • ${s.script_calls_today} scripts${
                      s.cooldown_sec > 0 ? ` • ${s.cooldown_sec}s cd` : ""
                    }`}
              </span>
            );
          })
        )}
      </div>

      <div className="flex flex-wrap items-center justify-between gap-2 text-[10px] text-slate-400 border-t border-white/5 pt-1.5">
        <span>
          Fallback:{" "}
          <span className="text-slate-300">
            2.5-TTS (All Keys) → 3.1-TTS (All Keys) →{" "}
            {allowEdgeFallback ? (
              <span className="text-amber-300">Edge TTS (Machine Voice)</span>
            ) : (
              <span className="text-emerald-300">Stop (No Machine Voice)</span>
            )}
          </span>
        </span>
      </div>
    </div>
  );
}
