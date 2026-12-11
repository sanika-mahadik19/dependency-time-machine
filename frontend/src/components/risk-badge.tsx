import type { RiskLevel } from "@/lib/types";

const LEVEL_COLORS: Record<RiskLevel, string> = {
  low: "bg-emerald-500/20 text-emerald-300 border-emerald-500/40",
  medium: "bg-amber-500/20 text-amber-300 border-amber-500/40",
  high: "bg-orange-500/20 text-orange-300 border-orange-500/40",
  critical: "bg-rose-500/20 text-rose-300 border-rose-500/40",
};

export function RiskBadge({
  title,
  level,
  subtitle,
}: {
  title: string;
  level: RiskLevel | null;
  subtitle: string;
}) {
  const badgeStyle = level
    ? LEVEL_COLORS[level]
    : "bg-slate-800 text-slate-400 border-slate-700";

  return (
    <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-4">
      <div className="text-xs uppercase tracking-wider text-slate-400">{title}</div>
      <div className="mt-2 flex items-center gap-3">
        <span
          className={`rounded-md border px-2.5 py-1 text-xs font-semibold uppercase ${badgeStyle}`}
        >
          {level ?? "Pending"}
        </span>
        <span className="text-sm text-slate-300">{subtitle}</span>
      </div>
    </div>
  );
}
