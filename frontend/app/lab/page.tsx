"use client";

import * as React from "react";
import { AiLabStudio } from "@/components/ai-lab-studio";
import { LabEvaluator } from "@/components/lab-evaluator";

export default function LabPage() {
  const [tab, setTab] = React.useState<"eval" | "studio">("eval");

  return (
    <div className="w-full space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          onClick={() => setTab("eval")}
          className={`rounded-full px-4 py-1.5 text-xs font-semibold transition ${
            tab === "eval"
              ? "bg-purple-600 text-white"
              : "border border-white/15 bg-slate-900 text-slate-300 hover:text-white"
          }`}
        >
          Scorecard &amp; Experiments
        </button>
        <button
          type="button"
          onClick={() => setTab("studio")}
          className={`rounded-full px-4 py-1.5 text-xs font-semibold transition ${
            tab === "studio"
              ? "bg-purple-600 text-white"
              : "border border-white/15 bg-slate-900 text-slate-300 hover:text-white"
          }`}
        >
          YouTube &amp; Drama Lab
        </button>
      </div>

      {tab === "eval" ? <LabEvaluator /> : <AiLabStudio />}
    </div>
  );
}
