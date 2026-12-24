"use client";

import * as React from "react";
import { Instagram, ChartNoAxesCombined, Youtube } from "lucide-react";
import { AiLabStudio } from "@/components/ai-lab-studio";
import { LabEvaluator } from "@/components/lab-evaluator";
import { InstagramLab } from "@/components/instagram-lab";

export default function LabPage() {
  const [tab, setTab] = React.useState<"eval" | "studio" | "instagram">("eval");

  React.useEffect(() => {
    if (new URLSearchParams(window.location.search).get("tab")==="instagram") setTab("instagram");
  }, []);
  return (
    <div className="w-full space-y-5">
      <h1 className="page-title">Lab</h1>
      <nav aria-label="Lab tools" className="flex flex-wrap gap-1 border-b border-white/10">
        {([["eval","Scorecard & experiments", ChartNoAxesCombined], ["studio","YouTube & drama", Youtube],
           ["instagram","Instagram references", Instagram]] as const).map(([id, name, Icon]) =>
          <button type="button" key={id} aria-pressed={tab===id} onClick={() => setTab(id)}
            className="inline-flex items-center gap-2 border-b-2 border-transparent px-3 py-3 text-[13px] font-medium text-slate-400 hover:text-white aria-pressed:border-purple-400 aria-pressed:text-purple-300">
            <Icon size={16}/>{name}
          </button>)}
      </nav>
      {tab === "eval" ? <LabEvaluator /> : tab === "instagram" ? <InstagramLab /> : <AiLabStudio />}
    </div>
  );
}
