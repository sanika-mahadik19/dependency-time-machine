"use client";

import { useState } from "react";
import type { DashboardSummary } from "@/lib/types";

export function RiskDistributionBar({
  breakdown,
}: {
  breakdown: DashboardSummary["risk_breakdown"];
}) {
  const [activeCategory, setActiveCategory] = useState<
    "critical" | "high" | "medium" | "low" | null
  >(null);

  const entries: Array<{
    id: "critical" | "high" | "medium" | "low";
    label: string;
    color: string;
    dot: string;
    data: { count: number; percentage: number; packages: DashboardSummary["risk_breakdown"]["categories"]["critical"]["packages"] };
  }> = [
    {
      id: "critical",
      label: "Critical",
      color: "bg-rose-500",
      dot: "bg-rose-500",
      data: breakdown.categories.critical,
    },
    {
      id: "high",
      label: "High",
      color: "bg-orange-500",
      dot: "bg-orange-500",
      data: breakdown.categories.high,
    },
    {
      id: "medium",
      label: "Medium",
      color: "bg-amber-400",
      dot: "bg-amber-400",
      data: breakdown.categories.medium,
    },
    {
      id: "low",
      label: "Low",
      color: "bg-emerald-500",
      dot: "bg-emerald-500",
      data: breakdown.categories.low,
    },
  ];

  const denom = breakdown.denominator;
  const unflaggedPct =
    denom > 0 ? Math.round((breakdown.safe_count / denom) * 1000) / 10 : 0;
  const inspectedEntry = entries.find((e) => e.id === activeCategory);

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between text-xs text-slate-500 dark:text-slate-400">
        <span>
          Denominator: <strong>{denom}</strong> {breakdown.denominator_label}
        </span>
        <span>
          Unflagged packages: <strong>{breakdown.safe_count}</strong> ({unflaggedPct}%)
        </span>
      </div>

      {/* Stacked Interactive Proportion Bar */}
      <div className="flex h-4 w-full overflow-hidden rounded-full bg-slate-200 dark:bg-slate-800">
        {denom === 0 ? (
          <div className="h-full w-full bg-slate-300 dark:bg-slate-700" />
        ) : (
          <>
            {entries.map((item) =>
              item.data.count > 0 ? (
                <button
                  key={item.id}
                  type="button"
                  onMouseEnter={() => setActiveCategory(item.id)}
                  onFocus={() => setActiveCategory(item.id)}
                  onClick={() =>
                    setActiveCategory((prev) => (prev === item.id ? null : item.id))
                  }
                  style={{ width: `${(item.data.count / denom) * 100}%` }}
                  className={`${item.color} h-full transition-opacity hover:opacity-85`}
                  title={`${item.label}: ${item.data.count} / ${denom} packages (${item.data.percentage}%)`}
                />
              ) : null
            )}
            {breakdown.safe_count > 0 && (
              <div
                style={{ width: `${(breakdown.safe_count / denom) * 100}%` }}
                className="h-full bg-slate-400/35 dark:bg-slate-700/70"
                title={`No flagged risk: ${breakdown.safe_count} / ${denom} (${unflaggedPct}%)`}
              />
            )}
          </>
        )}
      </div>

      {/* Interactive Category Cards */}
      <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-4">
        {entries.map((item) => {
          const isSelected = activeCategory === item.id;
          return (
            <button
              key={item.id}
              type="button"
              onMouseEnter={() => setActiveCategory(item.id)}
              onClick={() => setActiveCategory((prev) => (prev === item.id ? null : item.id))}
              className={`rounded-xl border px-3 py-2.5 text-left transition ${
                isSelected
                  ? "border-sky-500 bg-sky-500/10"
                  : "border-slate-200 bg-slate-50 hover:border-slate-400 dark:border-slate-800 dark:bg-slate-950/60 dark:hover:border-slate-700"
              }`}
            >
              <div className="flex items-center justify-between gap-1 text-xs text-slate-500 dark:text-slate-400">
                <span className="flex items-center gap-1.5">
                  <span className={`h-2 w-2 rounded-full ${item.dot}`} />
                  {item.label}
                </span>
                <span className="font-mono text-[11px]">{item.data.percentage}%</span>
              </div>
              <div className="mt-1 text-lg font-bold text-slate-900 dark:text-white">
                {item.data.count}
                <span className="ml-1 text-xs font-normal text-slate-500">/ {denom}</span>
              </div>
            </button>
          );
        })}
      </div>

      {/* Tooltip / Detail Drawer for Active Category */}
      {inspectedEntry && (
        <div
          role="status"
          className="rounded-xl border border-slate-200 bg-slate-50 p-3 text-xs dark:border-slate-800 dark:bg-slate-950/80"
        >
          <div className="font-semibold text-slate-800 dark:text-slate-200">
            {inspectedEntry.label} Risk Packages ({inspectedEntry.data.count} / {denom} ={" "}
            {inspectedEntry.data.percentage}%)
          </div>
          {inspectedEntry.data.packages.length === 0 ? (
            <p className="mt-1 text-slate-500">
              No packages classified in {inspectedEntry.label.toLowerCase()} risk for this scope.
            </p>
          ) : (
            <ul className="mt-2 space-y-1">
              {inspectedEntry.data.packages.map((pkg, idx) => (
                <li
                  key={`${pkg.repository_name}-${pkg.name}-${pkg.version || "unpinned"}-${idx}`}
                  className="flex flex-wrap items-center justify-between gap-2 font-mono text-[11px]"
                >
                  <span>
                    {pkg.name}@{pkg.version || "?"}{" "}
                    <span className="text-slate-500">({pkg.repository_name})</span>
                  </span>
                  <span className="text-sky-500">{pkg.advisory_ids.join(", ")}</span>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}

export function DependencyTrendChart({
  points,
}: {
  points: Array<{
    label: string;
    node_count: number;
    direct_count: number;
    vulnerability_count: number;
  }>;
}) {
  if (!points.length) {
    return (
      <div className="flex h-44 items-center justify-center rounded-xl border border-dashed border-slate-300 text-xs text-slate-500 dark:border-slate-800 dark:text-slate-400">
        Ingest snapshots across repositories to visualize dependency &amp; vulnerability trends.
      </div>
    );
  }

  const maxNodes = Math.max(1, ...points.map((p) => p.node_count));

  return (
    <div className="space-y-3">
      <div className="flex h-44 items-end gap-2 rounded-xl border border-slate-200 bg-slate-50 px-4 pb-3 pt-6 dark:border-slate-800 dark:bg-slate-950/60">
        {points.map((p, idx) => {
          const totalPct = Math.max(8, Math.round((p.node_count / maxNodes) * 100));
          const directPct =
            p.node_count > 0 ? Math.round((p.direct_count / p.node_count) * 100) : 0;
          return (
            <div
              key={`${p.label}-${idx}`}
              className="group relative flex h-full flex-1 flex-col items-center justify-end gap-1.5"
            >
              <div className="flex w-full max-w-[36px] flex-1 items-end justify-center">
                <div
                  style={{ height: `${totalPct}%` }}
                  className="relative w-full overflow-hidden rounded-t-lg bg-sky-500/35 dark:bg-sky-500/25"
                  title={`${p.label}: ${p.node_count} total (${p.direct_count} direct), ${p.vulnerability_count} OSV`}
                >
                  <div
                    style={{ height: `${directPct}%` }}
                    className="absolute bottom-0 left-0 right-0 bg-sky-500"
                  />
                </div>
              </div>
              {p.vulnerability_count > 0 && (
                <span className="rounded bg-rose-500/20 px-1 text-[10px] font-semibold text-rose-500">
                  {p.vulnerability_count}
                </span>
              )}
              <span className="w-full truncate text-center text-[10px] text-slate-500 dark:text-slate-400">
                {p.label}
              </span>
            </div>
          );
        })}
      </div>
      <div className="flex flex-wrap items-center gap-4 text-xs text-slate-500 dark:text-slate-400">
        <span className="inline-flex items-center gap-1.5">
          <span className="h-2.5 w-2.5 rounded-sm bg-sky-500" /> Direct dependencies
        </span>
        <span className="inline-flex items-center gap-1.5">
          <span className="h-2.5 w-2.5 rounded-sm bg-sky-500/30" /> Total resolved graph
        </span>
        <span className="inline-flex items-center gap-1.5">
          <span className="h-2.5 w-2.5 rounded-sm bg-rose-500/50" /> OSV count badge
        </span>
      </div>
    </div>
  );
}
