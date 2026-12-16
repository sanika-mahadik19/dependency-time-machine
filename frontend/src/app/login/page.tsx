"use client";

import { useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import Image from "next/image";
import { History, Lock, Mail, ShieldCheck } from "lucide-react";
import { useAuth, useToast } from "@/components/providers";
import { dtmApi } from "@/lib/api-client";

export default function LoginPage() {
  const router = useRouter();
  const { setAuthenticatedUser } = useAuth();
  const { showToast } = useToast();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    if (!email.trim() || !password) {
      setError("Please enter your email address and password.");
      return;
    }
    setSubmitting(true);
    try {
      const res = await dtmApi.login({ email: email.trim(), password });
      setAuthenticatedUser(res.user);
      showToast("Welcome back", "success", `Signed in as ${res.user?.email}`);
      router.replace("/");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Sign in failed.");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="grid min-h-screen bg-slate-950 text-slate-100 lg:grid-cols-2">
      <div className="hidden flex-col justify-between border-r border-slate-800/80 bg-gradient-to-br from-slate-950 via-[#0d1527] to-indigo-950/60 p-10 lg:flex">
        <div className="flex items-center gap-3">
          <span className="flex h-10 w-10 items-center justify-center rounded-xl bg-gradient-to-br from-sky-500 to-indigo-600 text-white">
            <History className="h-5 w-5" />
          </span>
          <div>
            <div className="text-base font-bold text-white">Dependency Time Machine</div>
            <div className="text-xs text-sky-400">
              Predictive Software Reliability &amp; Upgrade Intelligence
            </div>
          </div>
        </div>

        <div className="space-y-6">
          <Image
            src="/images/hero-time-machine.svg"
            alt="Temporal dependency graph showing baseline snapshots, static AST and OSV analysis, and isolated sandbox verification"
            width={640}
            height={420}
            unoptimized
            className="w-full max-w-xl rounded-2xl border border-slate-800 shadow-2xl"
          />
          <div className="max-w-lg space-y-2">
            <h1 className="text-2xl font-bold text-white">
              Simulate every Python upgrade before it breaks production.
            </h1>
            <p className="text-sm text-slate-400">
              Inspect historical dependency snapshots, OSV CVE advisories, AST API compatibility signals,
              and non-root Docker sandbox test diffs behind session-protected governance.
            </p>
          </div>
        </div>

        <div className="flex items-center gap-2 text-xs text-slate-400">
          <ShieldCheck className="h-4 w-4 text-emerald-400" />
          <span>HttpOnly cookie sessions • Scoped repository access • Hardened sandbox runner</span>
        </div>
      </div>

      <div className="flex items-center justify-center p-6 sm:p-10">
        <div className="w-full max-w-md space-y-6 rounded-2xl border border-slate-800 bg-slate-900/70 p-8 shadow-2xl">
          <div>
            <h2 className="text-2xl font-bold text-white">Sign in to workspace</h2>
            <p className="mt-1 text-sm text-slate-400">
              Access your repositories, vulnerability alerts, and upgrade approvals.
            </p>
          </div>

          {error && (
            <div
              role="alert"
              className="rounded-xl border border-rose-500/40 bg-rose-500/10 px-4 py-3 text-sm text-rose-200"
            >
              {error}
            </div>
          )}

          <form onSubmit={handleSubmit} className="space-y-4">
            <div>
              <label htmlFor="login-email" className="block text-xs font-medium text-slate-300">
                Work or College Email
              </label>
              <div className="relative mt-1.5">
                <Mail className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-slate-500" />
                <input
                  id="login-email"
                  type="email"
                  autoComplete="email"
                  required
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  placeholder="sanika@example.com"
                  className="w-full rounded-xl border border-slate-700 bg-slate-950 py-2 pl-10 pr-3 text-sm text-white placeholder-slate-500 focus:border-sky-500 focus:outline-none"
                />
              </div>
            </div>

            <div>
              <label htmlFor="login-password" className="block text-xs font-medium text-slate-300">
                Password
              </label>
              <div className="relative mt-1.5">
                <Lock className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-slate-500" />
                <input
                  id="login-password"
                  type="password"
                  autoComplete="current-password"
                  required
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder="Enter your password"
                  className="w-full rounded-xl border border-slate-700 bg-slate-950 py-2 pl-10 pr-3 text-sm text-white placeholder-slate-500 focus:border-sky-500 focus:outline-none"
                />
              </div>
            </div>

            <button
              type="submit"
              disabled={submitting}
              className="w-full rounded-xl bg-sky-500 px-4 py-2.5 text-sm font-semibold text-slate-950 transition hover:bg-sky-400 disabled:opacity-50"
            >
              {submitting ? "Signing in..." : "Sign in"}
            </button>
          </form>

          <p className="text-center text-sm text-slate-400">
            Need an account?{" "}
            <Link href="/register" className="font-medium text-sky-400 hover:text-sky-300">
              Create workspace account
            </Link>
          </p>
        </div>
      </div>
    </div>
  );
}
