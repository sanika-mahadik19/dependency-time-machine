import type { EvidenceType } from "@/lib/types";
import { CheckCircle2, Code2, Sparkles } from "lucide-react";

const STYLES: Record<EvidenceType, { label: string; cls: string; Icon: typeof CheckCircle2 }> = {
  observed: {
    label: "Observed • Sandbox / API",
    cls: "border-emerald-500/40 bg-emerald-500/15 text-emerald-300",
    Icon: CheckCircle2,
  },
  static: {
    label: "Static • AST / Graph Candidate",
    cls: "border-amber-500/40 bg-amber-500/15 text-amber-300",
    Icon: Code2,
  },
  inferred: {
    label: "Inferred • AI / Heuristic",
    cls: "border-violet-500/40 border-dashed bg-violet-500/15 text-violet-300",
    Icon: Sparkles,
  },
};

export function EvidenceBadge({ type }: { type: EvidenceType }) {
  const cfg = STYLES[type] || STYLES.static;
  const Icon = cfg.Icon;
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-medium ${cfg.cls}`}
    >
      <Icon className="h-3.5 w-3.5" />
      {cfg.label}
    </span>
  );
}
