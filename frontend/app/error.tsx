"use client";

import * as React from "react";

export default function GlobalAppError({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  React.useEffect(() => {
    const msg = String(error?.name || "") + " " + String(error?.message || "");
    if (msg.includes("ChunkLoadError") || msg.includes("Loading chunk")) {
      const key = "insta2tube_chunk_reload_at";
      const last = Number(sessionStorage.getItem(key) || "0");
      const now = Date.now();
      if (now - last > 8000) {
        sessionStorage.setItem(key, String(now));
        window.location.reload();
      }
    }
  }, [error]);

  return (
    <div className="flex min-h-[60vh] items-center justify-center p-6">
      <div className="max-w-md rounded-2xl border border-white/15 bg-slate-900 p-6 text-center space-y-3">
        <h2 className="text-base font-semibold text-white">Page needs a quick refresh</h2>
        <p className="text-xs text-slate-400">
          {error?.message || "A script chunk was updated while the page was open."}
        </p>
        <div className="flex justify-center gap-2 pt-1">
          <button
            type="button"
            onClick={() => window.location.reload()}
            className="rounded-full bg-purple-600 px-4 py-1.5 text-xs font-semibold text-white hover:bg-purple-500"
          >
            Reload Page
          </button>
          <button
            type="button"
            onClick={() => reset()}
            className="rounded-full border border-white/15 px-4 py-1.5 text-xs text-slate-300 hover:bg-white/10"
          >
            Try Again
          </button>
        </div>
      </div>
    </div>
  );
}
