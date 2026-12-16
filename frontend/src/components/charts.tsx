"use client";

export function RiskDistributionBar({
  distribution,
}: {
  distribution: {
    critical: number;
    high: number;
    medium: number;
    low: number;
    unknown: number;
  };
}) {
  const entries = [
    { key: "Critical", count: distribution.critical, color: "bg-rose-500", dot: "bg-rose-500" },
    { key: "High", count: distribution.high, color: "bg-orange-500", dot: "bg-orange-500" },
    { key: "Medium", count: distribution.medium, color: "bg-amber-400", dot: "bg-amber-400" },
    { key: "Low", count: distribution.low, color: "bg-emerald-500", dot: "bg-emerald-500" },
    { key: "Unknown", count: distribution.unknown, color: "bg-slate-500", dot: "bg-slate-500" },
  ];
  const total = entries.reduce((sum, e) => sum + e.count, 0);

  return (
    <div className="space-y-4">
      <div className="flex h-3.5 w-full overflow-hidden rounded-full bg-slate-200 dark:bg-slate-800">
        {total === 0 ? (
          <div className="h-full w-full bg-emerald-500/30" />
        ) : (
          entries.map((item) =>
            item.count > 0 ? (
              <div
                key={item.key}
                style={{ width: `${(item.count / total) * 100}%` }}
                className={item.color}
                title={`${item.key}: ${item.count}`}
              />
            ) : null
          )
        )}
      </div>

      <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-5">
        {entries.map((item) => (
          <div
            key={item.key}
            className="rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 dark:border-slate-800 dark:bg-slate-950/60"
          >
            <div className="flex items-center gap-1.5 text-xs text-slate-500 dark:text-slate-400">
              <span className={`h-2 w-2 rounded-full ${item.dot}`} />
              <span>{item.key}</span>
            </div>
            <div className="mt-1 text-lg font-bold text-slate-900 dark:text-white">
              {item.count}
            </div>
          </div>
        ))}
      </div>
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
              className="group relative flex flex-1 flex-col items-center justify-end gap-1.5 h-full"
            >
              <div className="w-full max-w-[36px] flex-1 flex items-end justify-center">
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
