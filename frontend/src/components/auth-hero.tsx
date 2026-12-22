"use client";

import {
  AlertTriangle,
  CheckCircle2,
  GitBranch,
  History,
  Lock,
  ShieldAlert,
  ShieldCheck,
  Terminal,
} from "lucide-react";

export function AuthHero({
  mode,
}: {
  mode: "login" | "register";
}) {
  return (
    <div className="relative flex flex-col justify-between overflow-hidden border-b border-slate-800/80 bg-gradient-to-br from-[#050914] via-[#0b1328] to-[#13183b] p-6 sm:p-8 lg:border-b-0 lg:border-r lg:p-10">
      {/* Subtle Ambient Glows */}
      <div
        aria-hidden="true"
        className="pointer-events-none absolute -left-24 -top-24 h-72 w-72 rounded-full bg-cyan-500/15 blur-3xl"
      />
      <div
        aria-hidden="true"
        className="pointer-events-none absolute -bottom-24 right-0 h-80 w-80 rounded-full bg-indigo-500/15 blur-3xl"
      />

      {/* Top Brand Lockup */}
      <div className="relative z-10 flex items-center gap-3">
        <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-gradient-to-br from-cyan-400 via-sky-500 to-indigo-600 text-slate-950 shadow-lg shadow-sky-500/20">
          <History className="h-5 w-5" />
        </span>
        <div>
          <div className="text-base font-bold tracking-tight text-white">
            DepInsight
          </div>
          <div className="text-xs font-medium text-cyan-400">
            Predictive Software Reliability &amp; Upgrade Intelligence
          </div>
        </div>
      </div>

      {/* Main Headline + Interactive Dependency Visualization */}
      <div className="relative z-10 my-6 space-y-6 lg:my-0">
        <div className="max-w-xl space-y-2.5">
          <span className="inline-flex items-center gap-1.5 rounded-full border border-cyan-500/30 bg-cyan-500/10 px-3 py-1 text-[11px] font-semibold uppercase tracking-wider text-cyan-300">
            <GitBranch className="h-3.5 w-3.5" />
            {mode === "login" ? "Temporal Dependency Intelligence" : "Isolated Workspace Setup"}
          </span>
          <h1 className="text-2xl font-bold leading-tight tracking-tight text-white sm:text-3xl lg:text-4xl">
            Predict every upgrade.{" "}
            <span className="bg-gradient-to-r from-cyan-300 via-sky-400 to-indigo-400 bg-clip-text text-transparent">
              Prevent every regression.
            </span>
          </h1>
          <p className="text-sm leading-relaxed text-slate-300/90">
            Trace transitive Python dependency trees, cross-check OSV security advisories and
            AST API usage, and verify candidate upgrades inside network-isolated Docker sandboxes
            before code ever reaches production.
          </p>
        </div>

        {/* Dependency Upgrade Pipeline Visualization */}
        <div className="rounded-2xl border border-slate-800/90 bg-[#070d1c]/90 p-4 shadow-2xl backdrop-blur sm:p-5">
          <div className="mb-3 flex items-center justify-between text-[11px] font-medium text-slate-400">
            <span className="flex items-center gap-1.5 font-mono text-cyan-300">
              <span className="h-2 w-2 animate-pulse rounded-full bg-cyan-400" />
              Upgrade Simulation Graph
            </span>
            <span className="rounded bg-slate-800/90 px-2 py-0.5 font-mono text-[10px] text-slate-300">
              AST + OSV + Sandbox
            </span>
          </div>

          {/* Connected Node Flow */}
          <div className="grid gap-3 sm:grid-cols-3">
            {/* Node 1: Current Version */}
            <div className="relative rounded-xl border border-slate-700/80 bg-slate-900/90 p-3">
              <div className="text-[10px] font-semibold uppercase tracking-wider text-slate-400">
                Current Version
              </div>
              <div className="mt-1 flex items-center justify-between">
                <span className="font-mono text-xs font-bold text-white">pydantic</span>
                <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                  1.10.13
                </span>
              </div>
              <div className="mt-2 flex items-center gap-1 text-[11px] text-amber-300">
                <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
                <span>2 transitive advisories</span>
              </div>
            </div>

            {/* Node 2: Candidate + AST/OSV Gate */}
            <div className="relative rounded-xl border border-cyan-500/40 bg-gradient-to-br from-slate-900 via-sky-950/40 to-indigo-950/40 p-3 shadow-inner">
              <div className="text-[10px] font-semibold uppercase tracking-wider text-cyan-300">
                Candidate Version
              </div>
              <div className="mt-1 flex items-center justify-between">
                <span className="font-mono text-xs font-bold text-white">pydantic</span>
                <span className="rounded bg-cyan-500/20 px-1.5 py-0.5 font-mono text-[10px] text-cyan-200">
                  2.7.1
                </span>
              </div>
              <div className="mt-2 flex items-center gap-1.5 text-[11px] text-sky-300">
                <ShieldAlert className="h-3.5 w-3.5 shrink-0 text-indigo-300" />
                <span>AST + OSV static check</span>
              </div>
            </div>

            {/* Node 3: Dual Sandbox Verification Outcomes */}
            <div className="flex flex-col justify-between gap-2">
              <div className="rounded-xl border border-emerald-500/40 bg-emerald-500/10 px-3 py-2">
                <div className="flex items-center justify-between text-[11px] font-semibold text-emerald-300">
                  <span className="flex items-center gap-1.5">
                    <CheckCircle2 className="h-3.5 w-3.5" />
                    Sandbox Pass
                  </span>
                  <span className="font-mono text-[10px]">0 failed</span>
                </div>
                <div className="mt-0.5 text-[10px] text-emerald-200/80">
                  requests 2.32.3 verified
                </div>
              </div>

              <div className="rounded-xl border border-rose-500/40 bg-rose-500/10 px-3 py-2">
                <div className="flex items-center justify-between text-[11px] font-semibold text-rose-300">
                  <span className="flex items-center gap-1.5">
                    <Terminal className="h-3.5 w-3.5" />
                    Regression Blocked
                  </span>
                  <span className="font-mono text-[10px]">BaseSettings</span>
                </div>
                <div className="mt-0.5 text-[10px] text-rose-200/80">
                  AST &amp; pytest caught breakage
                </div>
              </div>
            </div>
          </div>

          {/* Mini SVG Dependency Graph Edges (hidden on extra-compact viewports) */}
          <svg
            viewBox="0 0 560 44"
            className="mt-3 hidden w-full sm:block"
            aria-hidden="true"
          >
            <defs>
              <linearGradient id="dtmEdgeGrad" x1="0" y1="0" x2="1" y2="0">
                <stop offset="0%" stopColor="#38bdf8" stopOpacity="0.45" />
                <stop offset="50%" stopColor="#818cf8" stopOpacity="0.9" />
                <stop offset="100%" stopColor="#10b981" stopOpacity="0.85" />
              </linearGradient>
            </defs>
            <path
              d="M 18 22 C 110 22, 130 10, 220 22 S 330 34, 420 14 L 540 14"
              fill="none"
              stroke="url(#dtmEdgeGrad)"
              strokeWidth="2"
              strokeDasharray="5 4"
            />
            <path
              d="M 220 22 C 310 22, 340 34, 420 34 L 540 34"
              fill="none"
              stroke="#f43f5e"
              strokeOpacity="0.65"
              strokeWidth="1.75"
            />
            <circle cx="18" cy="22" r="4" fill="#38bdf8" />
            <circle cx="220" cy="22" r="4.5" fill="#818cf8" />
            <circle cx="420" cy="14" r="4" fill="#10b981" />
            <circle cx="420" cy="34" r="4" fill="#f43f5e" />
            <text x="432" y="17" fill="#6ee7b7" fontSize="9.5" fontFamily="monospace">
              allowlist install + --network=none test pass
            </text>
            <text x="432" y="37" fill="#fda4af" fontSize="9.5" fontFamily="monospace">
              breaking change flagged before approval
            </text>
          </svg>
        </div>
      </div>

      {/* Security Footer Pills */}
      <div className="relative z-10 hidden flex-wrap items-center gap-x-5 gap-y-2 text-xs text-slate-400 lg:flex">
        <span className="inline-flex items-center gap-1.5">
          <ShieldCheck className="h-4 w-4 text-emerald-400" />
          HttpOnly session cookies
        </span>
        <span className="inline-flex items-center gap-1.5">
          <Lock className="h-4 w-4 text-sky-400" />
          Non-root Docker sandbox
        </span>
        <span className="inline-flex items-center gap-1.5">
          <CheckCircle2 className="h-4 w-4 text-indigo-400" />
          Cryptographic approval audit log
        </span>
      </div>
    </div>
  );
}
