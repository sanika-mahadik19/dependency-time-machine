"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import Image from "next/image";
import { FolderGit2, GitBranch, Network, PlaySquare, Trash2, Upload } from "lucide-react";
import { ConfirmDialog } from "@/components/confirm-dialog";
import { useToast } from "@/components/providers";
import { CardSkeleton } from "@/components/skeleton";
import { dtmApi } from "@/lib/api-client";
import type { DashboardSummary, JobStatusResponse, RepositorySummary } from "@/lib/types";

const STAGE_LABELS: Record<string, string> = {
  queued: "Queued for worker",
  cloning_repository: "Cloning / preparing repository (10%)",
  discovering_manifests: "Discovering manifests (25%)",
  parsing_dependencies: "Parsing dependencies (45%)",
  resolving_dependencies: "Resolving direct & transitive dependencies (60%)",
  building_dependency_graph: "Building dependency graph (75%)",
  resolution_incomplete: "Partial resolution — building graph (75%)",
  scanning_code_and_pypi: "Scanning Python AST & PyPI metadata (82%)",
  checking_vulnerabilities: "Checking OSV security advisories (90%)",
  saving_analysis_results: "Saving snapshot & graph results (96%)",
  completed: "Completed",
  dispatch_failed: "Worker dispatch failed",
};

export default function RepositoriesPage() {
  const { showToast } = useToast();
  const [repos, setRepos] = useState<RepositorySummary[]>([]);
  const [recentRepoStats, setRecentRepoStats] = useState<
    Record<string, DashboardSummary["recent_repositories"][number]>
  >({});
  const [name, setName] = useState("");
  const [sourceType, setSourceType] = useState<"git_url" | "local_path">("git_url");
  const [sourceUri, setSourceUri] = useState("");
  const [testCommand, setTestCommand] = useState("pytest");
  const [pythonVersion, setPythonVersion] = useState("3.12");
  const [zipFile, setZipFile] = useState<File | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [activeJob, setActiveJob] = useState<JobStatusResponse | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [deleteTarget, setDeleteTarget] = useState<RepositorySummary | null>(null);
  const [deleting, setDeleting] = useState(false);

  const loadRepos = useCallback(async () => {
    try {
      const [res, summary] = await Promise.all([
        dtmApi.listRepositories(),
        dtmApi.getDashboardSummary(),
      ]);
      setRepos(res.items);
      const statsMap: Record<string, DashboardSummary["recent_repositories"][number]> = {};
      for (const item of summary.recent_repositories) {
        statsMap[item.id] = item;
      }
      setRecentRepoStats(statsMap);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load repositories");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadRepos();
  }, [loadRepos]);

  const activeJobId = activeJob?.id;
  const activeJobStatus = activeJob?.status;

  useEffect(() => {
    if (!activeJobId || activeJobStatus === "completed" || activeJobStatus === "failed") {
      return;
    }
    const timer = setInterval(async () => {
      try {
        const updated = await dtmApi.getJob(activeJobId);
        setActiveJob(updated);
        if (updated.status === "completed") {
          showToast("Repository ingested", "success", "Snapshot, graph, AST, and OSV data ready.");
          void loadRepos();
        } else if (updated.status === "failed") {
          showToast("Ingestion failed", "error", updated.error_message || "Check job details.");
          void loadRepos();
        }
      } catch (e) {
        setError(e instanceof Error ? e.message : "Failed to poll ingestion job");
        clearInterval(timer);
      }
    }, 1200);
    return () => clearInterval(timer);
  }, [activeJobId, activeJobStatus, loadRepos, showToast]);

  const handleConnect = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    if (!zipFile && (!name.trim() || !sourceUri.trim())) {
      setError("Repository name and source location are required.");
      return;
    }
    setSubmitting(true);
    try {
      if (zipFile) {
        const fd = new FormData();
        fd.append("name", name.trim() || zipFile.name.replace(/\.zip$/i, ""));
        fd.append("test_command", testCommand.trim() || "pytest");
        fd.append("python_version", pythonVersion);
        fd.append("archive", zipFile);
        const res = await dtmApi.uploadRepositoryZip(fd);
        setActiveJob(await dtmApi.getJob(res.job_id));
      } else {
        const res = await dtmApi.registerRepository({
          name: name.trim(),
          source_type: sourceType,
          source_uri: sourceUri.trim(),
          test_command: testCommand.trim() || "pytest",
          python_version: pythonVersion,
        });
        setActiveJob(await dtmApi.getJob(res.job_id));
      }
      showToast("Ingestion queued", "info", "Background worker is analyzing manifests.");
      setName("");
      setSourceUri("");
      setTestCommand("pytest");
      setZipFile(null);
      if (fileInputRef.current) fileInputRef.current.value = "";
      await loadRepos();
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to register repository";
      setError(msg);
      showToast("Registration failed", "error", msg);
    } finally {
      setSubmitting(false);
    }
  };

  const confirmDelete = async () => {
    if (!deleteTarget) return;
    setDeleting(true);
    try {
      await dtmApi.deleteRepository(deleteTarget.id);
      showToast("Repository deleted", "success", `Removed ${deleteTarget.name} and stored artifacts.`);
      setDeleteTarget(null);
      await loadRepos();
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to delete repository";
      setError(msg);
      showToast("Delete failed", "error", msg);
    } finally {
      setDeleting(false);
    }
  };

  return (
    <div className="space-y-8">
      <div>
        <h1 className="text-2xl font-bold text-slate-900 dark:text-white">Repositories</h1>
        <p className="mt-1 text-sm text-slate-600 dark:text-slate-400">
          Connect a public GitHub HTTPS URL, upload a ZIP archive, or reference an allowlisted local path.
        </p>
      </div>

      {activeJob && (
        <div
          role="status"
          className={`rounded-2xl border p-4 text-sm ${
            activeJob.status === "failed"
              ? "border-rose-500/40 bg-rose-500/10 text-rose-700 dark:text-rose-200"
              : activeJob.status === "completed"
                ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-200"
                : "border-sky-500/40 bg-sky-500/10 text-sky-700 dark:text-sky-200"
          }`}
        >
          <div className="flex items-center justify-between">
            <span className="font-semibold">
              Ingestion Job ({activeJob.status}) —{" "}
              {STAGE_LABELS[activeJob.current_step || "queued"] || activeJob.current_step || "queued"}
            </span>
            <span className="font-mono">{activeJob.progress_pct}%</span>
          </div>
          <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-slate-200 dark:bg-slate-800">
            <div
              className="h-full bg-sky-500 transition-all"
              style={{ width: `${activeJob.progress_pct}%` }}
            />
          </div>
          {activeJob.error_message && (
            <p className="mt-2 text-xs text-rose-500">{activeJob.error_message}</p>
          )}
        </div>
      )}

      {error && (
        <div
          role="alert"
          className="rounded-2xl border border-rose-500/40 bg-rose-500/10 p-4 text-sm text-rose-600 dark:text-rose-200"
        >
          {error}
        </div>
      )}

      {/* Ingestion Form */}
      <form
        onSubmit={handleConnect}
        className="space-y-4 rounded-2xl border border-slate-200 bg-white p-6 shadow-sm dark:border-slate-800 dark:bg-slate-900/70"
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-base font-semibold text-slate-900 dark:text-white">
            Ingest Python Repository
          </h2>
          <button
            type="button"
            onClick={() => {
              setZipFile(null);
              setSourceType("git_url");
              setName("psf-requests");
              setSourceUri("https://github.com/psf/requests");
              setTestCommand("pytest");
            }}
            className="text-xs font-medium text-sky-500 hover:text-sky-400"
          >
            Fill example (psf/requests)
          </button>
        </div>

        <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-5">
          <div>
            <label className="mb-1 block text-xs font-medium text-slate-500 dark:text-slate-400">
              Repository Name
            </label>
            <input
              className="w-full rounded-xl border border-slate-300 bg-slate-50 px-3 py-2 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
              placeholder="e.g. psf-requests"
              value={name}
              onChange={(e) => setName(e.target.value)}
              required={!zipFile}
            />
          </div>

          <div>
            <label className="mb-1 block text-xs font-medium text-slate-500 dark:text-slate-400">
              Source Type
            </label>
            <select
              className="w-full rounded-xl border border-slate-300 bg-slate-50 px-3 py-2 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
              value={sourceType}
              onChange={(e) => setSourceType(e.target.value as "git_url" | "local_path")}
              disabled={Boolean(zipFile)}
            >
              <option value="git_url">GitHub HTTPS URL</option>
              <option value="local_path">Local Path</option>
            </select>
          </div>

          <div className="lg:col-span-2">
            <label className="mb-1 block text-xs font-medium text-slate-500 dark:text-slate-400">
              GitHub HTTPS URL or Local Directory
            </label>
            <input
              className="w-full rounded-xl border border-slate-300 bg-slate-50 px-3 py-2 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
              placeholder="https://github.com/psf/requests"
              value={sourceUri}
              onChange={(e) => setSourceUri(e.target.value)}
              disabled={Boolean(zipFile)}
              required={!zipFile}
            />
          </div>

          <div className="grid grid-cols-2 gap-2">
            <div>
              <label className="mb-1 block text-xs font-medium text-slate-500 dark:text-slate-400">
                Test Cmd
              </label>
              <input
                className="w-full rounded-xl border border-slate-300 bg-slate-50 px-3 py-2 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                placeholder="pytest"
                value={testCommand}
                onChange={(e) => setTestCommand(e.target.value)}
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium text-slate-500 dark:text-slate-400">
                Python
              </label>
              <select
                className="w-full rounded-xl border border-slate-300 bg-slate-50 px-3 py-2 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                value={pythonVersion}
                onChange={(e) => setPythonVersion(e.target.value)}
              >
                <option value="3.12">3.12</option>
                <option value="3.11">3.11</option>
                <option value="3.10">3.10</option>
              </select>
            </div>
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-4 border-t border-slate-200 pt-4 dark:border-slate-800">
          <label className="inline-flex cursor-pointer items-center gap-2 text-xs text-slate-600 dark:text-slate-400">
            <Upload className="h-4 w-4 text-sky-500" />
            <span>{zipFile ? `Selected archive: ${zipFile.name}` : "Or upload a .zip archive (max 50 MB)"}</span>
            <input
              ref={fileInputRef}
              type="file"
              accept=".zip"
              onChange={(e) => setZipFile(e.target.files?.[0] || null)}
              className="hidden"
            />
          </label>
          <div className="flex items-center gap-2">
            {zipFile && (
              <button
                type="button"
                onClick={() => {
                  setZipFile(null);
                  if (fileInputRef.current) fileInputRef.current.value = "";
                }}
                className="rounded-xl border border-slate-300 px-3 py-2 text-xs text-slate-600 dark:border-slate-700 dark:text-slate-300"
              >
                Clear ZIP
              </button>
            )}
            <button
              type="submit"
              disabled={submitting}
              className="rounded-xl bg-sky-500 px-5 py-2 text-sm font-semibold text-slate-950 transition hover:bg-sky-400 disabled:opacity-50"
            >
              {submitting ? "Ingesting..." : "Ingest Repository"}
            </button>
          </div>
        </div>
      </form>

      {loading ? (
        <CardSkeleton count={4} />
      ) : repos.length === 0 ? (
        <div className="flex flex-col items-center gap-4 rounded-2xl border border-dashed border-slate-300 bg-white p-10 text-center dark:border-slate-800 dark:bg-slate-900/50">
          <Image
            src="/images/empty-workspace.svg"
            alt="No repositories connected yet"
            width={280}
            height={170}
            unoptimized
            className="rounded-xl border border-slate-800/40"
          />
          <div>
            <h3 className="text-base font-semibold text-slate-900 dark:text-white">
              No repositories registered yet
            </h3>
            <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
              Use the form above to ingest a GitHub HTTPS repository or ZIP archive.
            </p>
          </div>
        </div>
      ) : (
        <div className="grid gap-4 md:grid-cols-2">
          {repos.map((repo) => {
            const stat = recentRepoStats[repo.id];
            return (
              <div
                key={repo.id}
                className="flex flex-col justify-between rounded-2xl border border-slate-200 bg-white p-5 shadow-sm transition hover:border-sky-500/60 dark:border-slate-800 dark:bg-slate-900/70"
              >
                <div>
                  <div className="flex items-start justify-between gap-3">
                    <Link href={`/repos/${repo.id}`} className="group flex items-center gap-2.5">
                      <span className="flex h-9 w-9 items-center justify-center rounded-xl bg-sky-500/15 text-sky-500">
                        <FolderGit2 className="h-4 w-4" />
                      </span>
                      <div>
                        <h3 className="text-lg font-semibold text-slate-900 group-hover:text-sky-500 dark:text-white">
                          {repo.name}
                        </h3>
                        <div className="flex items-center gap-2 text-xs text-slate-500 dark:text-slate-400">
                          <GitBranch className="h-3 w-3" />
                          <span>{repo.default_branch}</span>
                          <span>•</span>
                          <span>Python {repo.python_version}</span>
                        </div>
                      </div>
                    </Link>
                    <span className="rounded-lg bg-slate-100 px-2.5 py-1 text-xs font-medium text-slate-700 dark:bg-slate-800 dark:text-slate-300">
                      {repo.source_type}
                    </span>
                  </div>

                  <div className="mt-4 flex flex-wrap gap-2 text-xs">
                    <span className="rounded-lg border border-slate-200 px-2.5 py-1 text-slate-600 dark:border-slate-800 dark:text-slate-300">
                      Test: <code>{repo.test_command}</code>
                    </span>
                    {stat && (
                      <>
                        <span className="rounded-lg bg-sky-500/10 px-2.5 py-1 font-medium text-sky-600 dark:text-sky-300">
                          {stat.node_count} dependencies
                        </span>
                        <span
                          className={`rounded-lg px-2.5 py-1 font-medium ${
                            stat.vulnerability_count > 0
                              ? "bg-rose-500/15 text-rose-500"
                              : "bg-emerald-500/15 text-emerald-500"
                          }`}
                        >
                          {stat.vulnerability_count} OSV alerts
                        </span>
                      </>
                    )}
                  </div>
                </div>

                <div className="mt-5 flex flex-wrap items-center justify-between gap-2 border-t border-slate-200 pt-4 dark:border-slate-800">
                  <div className="flex flex-wrap gap-2">
                    <Link
                      href={`/repos/${repo.id}`}
                      className="rounded-lg bg-sky-500/15 px-3 py-1.5 text-xs font-semibold text-sky-600 hover:bg-sky-500/25 dark:text-sky-300"
                    >
                      Open Workspace
                    </Link>
                    {stat?.latest_snapshot_id && (
                      <Link
                        href={`/repos/${repo.id}/graph?snapshot=${stat.latest_snapshot_id}`}
                        className="inline-flex items-center gap-1 rounded-lg border border-slate-300 px-3 py-1.5 text-xs text-slate-700 hover:bg-slate-100 dark:border-slate-700 dark:text-slate-300 dark:hover:bg-slate-800"
                      >
                        <Network className="h-3.5 w-3.5" /> Graph
                      </Link>
                    )}
                    <Link
                      href={`/repos/${repo.id}/scenarios`}
                      className="inline-flex items-center gap-1 rounded-lg border border-slate-300 px-3 py-1.5 text-xs text-slate-700 hover:bg-slate-100 dark:border-slate-700 dark:text-slate-300 dark:hover:bg-slate-800"
                    >
                      <PlaySquare className="h-3.5 w-3.5" /> Scenarios
                    </Link>
                  </div>
                  <button
                    type="button"
                    onClick={() => setDeleteTarget(repo)}
                    className="inline-flex items-center gap-1 rounded-lg border border-rose-500/40 px-3 py-1.5 text-xs font-medium text-rose-500 hover:bg-rose-500/10"
                  >
                    <Trash2 className="h-3.5 w-3.5" /> Delete
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      )}

      <ConfirmDialog
        open={Boolean(deleteTarget)}
        title={`Delete repository "${deleteTarget?.name ?? ""}"?`}
        description="This permanently removes all snapshots, dependency graphs, upgrade scenarios, approvals, and local checkout storage for this repository."
        confirmLabel="Delete repository"
        danger
        busy={deleting}
        onConfirm={() => void confirmDelete()}
        onCancel={() => setDeleteTarget(null)}
      />
    </div>
  );
}
