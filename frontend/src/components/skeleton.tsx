export function CardSkeleton({ count = 4 }: { count?: number }) {
  return (
    <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
      {Array.from({ length: count }).map((_, idx) => (
        <div
          key={idx}
          className="h-24 animate-pulse rounded-2xl border border-slate-200 bg-slate-200/60 dark:border-slate-800 dark:bg-slate-900/70"
        />
      ))}
    </div>
  );
}

export function PanelSkeleton({ height = "h-48" }: { height?: string }) {
  return (
    <div
      className={`${height} w-full animate-pulse rounded-2xl border border-slate-200 bg-slate-200/60 dark:border-slate-800 dark:bg-slate-900/70`}
    />
  );
}
