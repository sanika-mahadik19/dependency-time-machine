"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { dtmApi } from "@/lib/api-client";
import type { JobStatusResponse, RepositorySummary } from "@/lib/types";

export default function HomePage() {
  const [repos, setRepos] = useState<RepositorySummary[]>([]);
  const [name, setName] = useState("");
  const [sourceType, setSourceType] = useState<"local_path" | "git_url">("local_path");
  const [sourceUri, setSourceUri] = useState("");
  const [zipFile, setZipFile] = useState<File | null>(null);
  const [activeJob, setActiveJob] = useState<JobStatusResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loadingRepos, setLoadingRepos] = useState(true);

  const loadRepos = async () => {
    try {
      const res = await dtmApi.listRepositories();
      setRepos(res.items);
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
    try {
      if (zipFile) {
        const fd = new FormData();
        fd.append("name", name || zipFile.name.replace(/\.zip$/i, ""));
        fd.append("archive", zipFile);
        const res = await dtmApi.uploadRepositoryZip(fd);
        setActiveJob(await dtmApi.getJob(res.job_id));
      } else {
        const res = await dtmApi.registerRepository({
          name,
          source_type: sourceType,
          source_uri: sourceUri,
        });
        setActiveJob(await dtmApi.getJob(res.job_id));
      }
      setName("");
      setSourceUri("");
      setZipFile(null);
      await loadRepos();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to register repository");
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

      {activeJob && (
        <div className="rounded-xl border border-sky-500/40 bg-sky-500/10 p-4 text-sm">
          <div className="flex items-center justify-between">
            <span className="font-medium text-sky-200">
              Ingestion Job ({activeJob.status}) — {activeJob.current_step || "queued"}
            </span>
            <span className="text-sky-300">{activeJob.progress_pct}%</span>
          </div>
          {activeJob.error_message && (
            <p className="mt-2 text-xs text-rose-300">{activeJob.error_message}</p>
          )}
        </div>
      )}

      {error && (
        <div className="rounded-xl border border-rose-500/40 bg-rose-500/10 p-4 text-sm text-rose-300">
          {error}
        </div>
      )}

      <form
        onSubmit={handleConnect}
        className="grid gap-4 rounded-xl border border-slate-800 bg-slate-900/60 p-6 md:grid-cols-4"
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
        <div className="flex items-center gap-2">
          <input
            type="file"
            accept=".zip"
            onChange={(e) => setZipFile(e.target.files?.[0] || null)}
            className="w-full text-xs text-slate-400"
          />
          <button
            type="submit"
            className="shrink-0 rounded-lg bg-sky-500 px-4 py-2 text-sm font-medium text-slate-950 hover:bg-sky-400"
          >
            Ingest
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
          <Link
            key={repo.id}
            href={`/repos/${repo.id}`}
            className="rounded-xl border border-slate-800 bg-slate-900/50 p-5 transition hover:border-sky-500/60"
          >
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
        ))}
      </div>
    </div>
  );
}
