"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { dtmApi } from "@/lib/api-client";
import type { JobStatusResponse, RepositorySummary } from "@/lib/types";

export default function HomePage() {
  const [repos, setRepos] = useState<RepositorySummary[]>([]);
  const [name, setName] = useState("");
  const [sourceType, setSourceType] = useState<"local_path" | "git_url">("local_path");
  const [sourceUri, setSourceUri] = useState("");
  const [testCommand, setTestCommand] = useState("pytest");
  const [zipFile, setZipFile] = useState<File | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [activeJob, setActiveJob] = useState<JobStatusResponse | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [loadingRepos, setLoadingRepos] = useState(true);
  const [summary, setSummary] = useState<{
    repository_count: number;
    snapshot_count: number;
    pending_simulations: number;
    vulnerability_count: number;
    failed_jobs: number;
    recent_scenarios: Array<{
      id: string;
      repository_id: string;
      name: string;
      status: string;
      static_risk_level: string | null;
      created_at: string;
    }>;
  } | null>(null);

  const loadRepos = async () => {
    try {
      const [res, dashboard] = await Promise.all([
        dtmApi.listRepositories(),
        dtmApi.getDashboardSummary(),
      ]);
      setRepos(res.items);
      setSummary(dashboard);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load repositories");
    } finally {
      setLoadingRepos(false);
    }
  };

  useEffect(() => {
    void loadRepos();
  }, []);

  useEffect(() => {
    if (!activeJob || activeJob.status === "completed" || activeJob.status === "failed") {
      return;
    }
    const timer = setInterval(async () => {
      try {
        const updated = await dtmApi.getJob(activeJob.id);
        setActiveJob(updated);
        if (updated.status === "completed" || updated.status === "failed") {
          void loadRepos();
        }
      } catch (e) {
        setError(e instanceof Error ? e.message : "Failed to poll ingestion job");
        clearInterval(timer);
      }
    }, 2000);
    return () => clearInterval(timer);
  }, [activeJob]);

  const handleConnect = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      if (zipFile) {
        const fd = new FormData();
        fd.append("name", name || zipFile.name.replace(/\.zip$/i, ""));
        fd.append("test_command", testCommand || "pytest");
        fd.append("archive", zipFile);
        const res = await dtmApi.uploadRepositoryZip(fd);
        setActiveJob(await dtmApi.getJob(res.job_id));
      } else {
        const res = await dtmApi.registerRepository({
          name,
          source_type: sourceType,
          source_uri: sourceUri,
          test_command: testCommand || "pytest",
        });
        setActiveJob(await dtmApi.getJob(res.job_id));
      }
      setName("");
      setSourceUri("");
      setTestCommand("pytest");
      setZipFile(null);
      if (fileInputRef.current) {
        fileInputRef.current.value = "";
      }
      await loadRepos();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to register repository");
    } finally {
      setSubmitting(false);
    }
  };

  const handleDelete = async (repoId: string, repoName: string) => {
    if (!window.confirm(`Delete repository "${repoName}" and all persisted analysis data?`)) {
      return;
    }
    try {
      await dtmApi.deleteRepository(repoId);
      await loadRepos();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to delete repository");
    }
  };

  return (
    <div className="space-y-8">
      <div>
        <h1 className="text-2xl font-bold text-white">Python Repositories</h1>
        <p className="mt-1 text-sm text-slate-400">
          Connect a Python project or upload a ZIP archive to build its temporal dependency graph and simulate upgrades.
        </p>
        <p className="mt-1 text-xs text-slate-500">
          Local paths must be added to the API&apos;s LOCAL_REPOSITORY_ROOTS setting. Offline analysis uses lockfiles when available.
        </p>
      </div>

      {summary && (
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
          {[
            ["Repositories", summary.repository_count],
            ["Snapshots", summary.snapshot_count],
            ["Pending simulations", summary.pending_simulations],
            ["Vulnerability records", summary.vulnerability_count],
            ["Failed jobs", summary.failed_jobs],
          ].map(([label, value]) => (
            <div key={String(label)} className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
              <div className="text-xs uppercase text-slate-400">{label}</div>
              <div className="mt-1 text-2xl font-bold text-white">{value}</div>
            </div>
          ))}
        </div>
      )}

      {activeJob && (
        <div
          role="status"
          className={`rounded-xl border p-4 text-sm ${
            activeJob.status === "failed"
              ? "border-rose-500/40 bg-rose-500/10 text-rose-200"
              : activeJob.status === "completed"
                ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-200"
                : "border-sky-500/40 bg-sky-500/10 text-sky-200"
          }`}
        >
          <div className="flex items-center justify-between">
            <span className="font-medium">
              Ingestion Job ({activeJob.status}) — {activeJob.current_step || "queued"}
            </span>
            <span>{activeJob.progress_pct}%</span>
          </div>
          {activeJob.error_message && (
            <p className="mt-2 text-xs text-rose-300">{activeJob.error_message}</p>
          )}
        </div>
      )}

      {error && (
        <div role="alert" className="rounded-xl border border-rose-500/40 bg-rose-500/10 p-4 text-sm text-rose-300">
          {error}
        </div>
      )}

      <form
        onSubmit={handleConnect}
        className="grid gap-4 rounded-xl border border-slate-800 bg-slate-900/60 p-6 md:grid-cols-5"
      >
        <input
          className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white"
          placeholder="Repository name"
          value={name}
          onChange={(e) => setName(e.target.value)}
          required={!zipFile}
        />
        <select
          className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white"
          value={sourceType}
          onChange={(e) => setSourceType(e.target.value as "local_path" | "git_url")}
          disabled={Boolean(zipFile)}
        >
          <option value="local_path">Local Path</option>
          <option value="git_url">Git HTTPS URL</option>
        </select>
        <input
          className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white"
          placeholder="/path/to/repo or https://github.com/..."
          value={sourceUri}
          onChange={(e) => setSourceUri(e.target.value)}
          disabled={Boolean(zipFile)}
          required={!zipFile}
        />
        <input
          className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white"
          placeholder="Test command (pytest)"
          value={testCommand}
          onChange={(e) => setTestCommand(e.target.value)}
        />
        <div className="flex items-center gap-2">
          <input
            ref={fileInputRef}
            type="file"
            accept=".zip"
            onChange={(e) => setZipFile(e.target.files?.[0] || null)}
            className="w-full text-xs text-slate-400"
          />
          <button
            type="submit"
            disabled={submitting}
            className="shrink-0 rounded-lg bg-sky-500 px-4 py-2 text-sm font-medium text-slate-950 hover:bg-sky-400 disabled:opacity-50"
          >
            {submitting ? "Ingesting..." : "Ingest"}
          </button>
        </div>
      </form>

      <div className="grid gap-4 md:grid-cols-2">
        {!loadingRepos && repos.length === 0 && !error && (
          <p className="rounded-xl border border-slate-800 bg-slate-900/40 p-5 text-sm text-slate-400">
            No repositories yet. Connect a local project, GitHub repository, or ZIP archive above.
          </p>
        )}
        {loadingRepos && repos.length === 0 && (
          <p className="text-sm text-slate-400">Loading repositories...</p>
        )}
        {repos.map((repo) => (
          <div
            key={repo.id}
            className="rounded-xl border border-slate-800 bg-slate-900/50 p-5 transition hover:border-sky-500/60"
          >
            <Link href={`/repos/${repo.id}`} className="block">
              <div className="flex items-center justify-between">
                <h2 className="text-lg font-semibold text-white">{repo.name}</h2>
                <span className="rounded bg-slate-800 px-2 py-0.5 text-xs text-slate-300">
                  {repo.source_type}
                </span>
              </div>
              <p className="mt-2 text-xs text-slate-400">
                Test command: <code>{repo.test_command}</code> • Python {repo.python_version}
              </p>
            </Link>
            <button
              type="button"
              onClick={() => handleDelete(repo.id, repo.name)}
              className="mt-4 rounded-lg border border-rose-500/40 px-3 py-1.5 text-xs text-rose-300 hover:bg-rose-500/10"
            >
              Delete repository
            </button>
          </div>
        ))}
      </div>

      {summary && summary.recent_scenarios.length > 0 && (
        <section className="space-y-3">
          <h2 className="text-lg font-semibold text-white">Recent Upgrade Scenarios</h2>
          <div className="grid gap-2">
            {summary.recent_scenarios.map((sc) => (
              <Link
                key={sc.id}
                href={`/repos/${sc.repository_id}/scenarios/${sc.id}`}
                className="flex items-center justify-between rounded-xl border border-slate-800 bg-slate-900/40 px-4 py-3 text-sm hover:border-sky-500/50"
              >
                <span className="font-medium text-white">{sc.name}</span>
                <span className="text-xs text-slate-400">
                  Status: {sc.status} • Static risk: {sc.static_risk_level ?? "—"}
                </span>
              </Link>
            ))}
          </div>
        </section>
      )}
    </div>
  );
}
