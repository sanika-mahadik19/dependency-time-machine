"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { EvidenceBadge } from "@/components/evidence-badge";
import { dtmApi } from "@/lib/api-client";
import type { PackageNodeDTO, PackageVersionComparison } from "@/lib/types";

export default function VersionComparePage() {
  const { repoId } = useParams<{ repoId: string }>();
  const search = useSearchParams();
  const router = useRouter();
  const snapshotId = search.get("snapshot") || "";
  const initialPkg = search.get("package") || "";

  const [nodes, setNodes] = useState<PackageNodeDTO[]>([]);
  const [selectedPkg, setSelectedPkg] = useState(initialPkg);
  const [targetVersion, setTargetVersion] = useState("");
  const [comparison, setComparison] = useState<PackageVersionComparison | null>(null);
  const [loadingNodes, setLoadingNodes] = useState(false);
  const [loadingComparison, setLoadingComparison] = useState(false);
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!snapshotId) return;
    let active = true;
    setLoadingNodes(true);
    setError(null);
    void dtmApi
      .getSnapshotGraph(snapshotId)
      .then((g) => {
        if (!active) return;
        setNodes(g.nodes);
        setSelectedPkg((prev) => prev || g.nodes[0]?.name || "");
      })
      .catch((cause: unknown) => {
        if (active) {
          setError(cause instanceof Error ? cause.message : "Failed to load snapshot packages.");
        }
      })
      .finally(() => {
        if (active) setLoadingNodes(false);
      });
    return () => {
      active = false;
    };
  }, [snapshotId]);

  useEffect(() => {
    if (!snapshotId || !selectedPkg) return;
    let active = true;
    setLoadingComparison(true);
    setComparison(null);
    setError(null);
    void dtmApi
      .comparePackageVersions(snapshotId, selectedPkg, targetVersion || undefined)
      .then((data) => {
        if (!active) return;
        setComparison(data);
        if (!targetVersion && data.latest_version) {
          setTargetVersion(data.latest_version);
        }
      })
      .catch((cause: unknown) => {
        if (active) {
          setError(cause instanceof Error ? cause.message : "Failed to compare package versions.");
        }
      })
      .finally(() => {
        if (active) setLoadingComparison(false);
      });
    return () => {
      active = false;
    };
  }, [snapshotId, selectedPkg, targetVersion]);

  const handleCreateAndInspect = async () => {
    const chosenVersion = targetVersion.trim() || comparison?.latest_version || "";
    if (!snapshotId || !selectedPkg || !chosenVersion) return;
    setError(null);
    setCreating(true);
    try {
      const specifier = /^[0-9]/.test(chosenVersion) ? `==${chosenVersion}` : chosenVersion;
      const sc = await dtmApi.createScenario(repoId, {
        base_snapshot_id: snapshotId,
        name: `Upgrade ${selectedPkg} to ${chosenVersion}`,
        target_packages: { [selectedPkg]: specifier },
      });
      router.push(`/repos/${repoId}/scenarios/${sc.id}`);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Failed to create upgrade scenario.");
    } finally {
      setCreating(false);
    }
  };

  if (!snapshotId) {
    return (
      <div className="space-y-4">
        <div role="alert" className="rounded-xl border border-amber-500/40 bg-amber-500/10 p-4 text-sm text-amber-200">
          No snapshot selected. Open this page from a repository overview or dependency graph.
        </div>
        <Link href={`/repos/${repoId}`} className="text-sm text-sky-400 hover:underline">
          Back to Repository Overview
        </Link>
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <Link href={`/repos/${repoId}`} className="text-xs text-sky-400 hover:underline">
            ← Back to Repository
          </Link>
          <h1 className="mt-1 text-2xl font-bold text-slate-900 dark:text-white">Package Version Comparison</h1>
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <select
            className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white"
            value={selectedPkg}
            disabled={loadingNodes}
            onChange={(e) => {
              setSelectedPkg(e.target.value);
              setTargetVersion("");
            }}
          >
            {nodes.map((n) => (
              <option key={n.id} value={n.name}>
                {n.name} ({n.resolved_version || "?"})
              </option>
            ))}
          </select>
          <input
            className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white placeholder:text-slate-500"
            placeholder="Target version (e.g. 2.8.2)"
            value={targetVersion}
            onChange={(e) => setTargetVersion(e.target.value)}
            list="available-versions-list"
          />
          <datalist id="available-versions-list">
            {(comparison?.available_versions || []).map((ver) => (
              <option key={ver} value={ver} />
            ))}
          </datalist>
          <button
            onClick={handleCreateAndInspect}
            disabled={creating || !selectedPkg || (!targetVersion.trim() && !comparison?.latest_version)}
            className="rounded-lg bg-sky-500 px-4 py-2 text-sm font-semibold text-slate-950 hover:bg-sky-400 disabled:opacity-50"
          >
            {creating ? "Creating..." : "Create Scenario"}
          </button>
        </div>
      </div>

      {error && (
        <div role="alert" className="rounded-xl border border-rose-500/40 bg-rose-500/10 p-4 text-sm text-rose-300">
          {error}
        </div>
      )}

      {loadingComparison && !comparison && (
        <div className="text-sm text-slate-400">Loading package version comparison...</div>
      )}

      {comparison && (
        <div className="space-y-6">
          {comparison.metadata_error && (
            <div className="rounded-xl border border-amber-500/40 bg-amber-500/10 p-3 text-xs text-amber-200">
              PyPI metadata lookup notice: {comparison.metadata_error}. You can still enter a target version manually.
            </div>
          )}

          <div className="grid gap-4 md:grid-cols-3">
            <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
              <div className="text-xs text-slate-400">Current → Candidate</div>
              <div className="mt-1 text-lg font-semibold text-white">
                {comparison.current_version || "unresolved"} →{" "}
                {comparison.compared_version || "unavailable"}
              </div>
            </div>
            <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
              <div className="text-xs text-slate-400">OSV Advisories on Current</div>
              <div className="mt-1 text-lg font-semibold text-rose-300">
                {comparison.osv_advisories.length}
              </div>
            </div>
            <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
              <div className="text-xs text-slate-400">Upstream Blast Radius</div>
              <div className="mt-1 text-lg font-semibold text-amber-300">
                {comparison.blast_radius.upstream_packages?.length ?? 0} packages
              </div>
            </div>
          </div>

          <section className="rounded-xl border border-slate-800 bg-slate-900/60 p-5">
            <div className="mb-3 flex items-center justify-between">
              <h2 className="font-semibold text-white">Known OSV Advisories</h2>
              <EvidenceBadge type="observed" />
            </div>
            {comparison.osv_advisories.length === 0 ? (
              <p className="text-sm text-slate-400">No OSV advisories recorded for this snapshot node.</p>
            ) : (
              <ul className="space-y-2 text-sm">
                {comparison.osv_advisories.map((adv) => (
                  <li key={adv.id} className="rounded-lg border border-slate-800 bg-slate-950 p-3">
                    <div className="flex items-center justify-between">
                      <span className="font-mono font-semibold text-rose-300">{adv.advisory_id}</span>
                      <span className="rounded bg-rose-500/20 px-2 py-0.5 text-xs uppercase text-rose-200">
                        {adv.severity}
                      </span>
                    </div>
                    <p className="mt-1 text-xs text-slate-300">{adv.summary}</p>
                    {adv.fixed_versions.length > 0 && (
                      <p className="mt-1 text-xs text-emerald-300">
                        Fixed in: {adv.fixed_versions.join(", ")}
                      </p>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section className="rounded-xl border border-slate-800 bg-slate-900/60 p-5">
            <div className="mb-3 flex items-center justify-between">
              <h2 className="font-semibold text-white">Candidate API Compatibility Matches</h2>
              <EvidenceBadge type="static" />
            </div>
            {comparison.compatibility_status !== "compared" ? (
              <p className="text-sm text-amber-300">
                No candidate version is available, so static API compatibility has not been evaluated.
              </p>
            ) : comparison.api_changes.length === 0 ? (
              <p className="text-sm text-slate-400">No curated API breakages matched for this transition.</p>
            ) : (
              <ul className="space-y-2 text-sm">
                {comparison.api_changes.map((c, idx) => (
                  <li
                    key={`${c.symbol_path}-${c.file_path}-${c.line_number}-${idx}`}
                    className="rounded-lg border border-slate-800 bg-slate-950 p-3"
                  >
                    <div className="font-mono text-amber-300">
                      {c.symbol_path} ({c.change_type}) — {c.file_path}:{c.line_number}
                    </div>
                    <div className="mt-1 text-xs text-slate-400">{c.details}</div>
                    {c.replacement_symbol && (
                      <div className="mt-1 text-xs text-emerald-300">
                        Replacement: <code>{c.replacement_symbol}</code>
                      </div>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section className="rounded-xl border border-slate-800 bg-slate-900/60 p-5">
            <div className="mb-3 flex items-center justify-between">
              <h2 className="font-semibold text-white">Detected Source Usages ({comparison.api_usages?.length ?? 0})</h2>
              <EvidenceBadge type="static" />
            </div>
            {!comparison.api_usages || comparison.api_usages.length === 0 ? (
              <p className="text-sm text-slate-400">No direct AST usages of {comparison.package_name} detected in source files.</p>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead className="border-b border-slate-800 text-slate-400">
                    <tr>
                      <th className="py-2 pr-4">Location</th>
                      <th className="py-2 pr-4">Symbol</th>
                      <th className="py-2 pr-4">Kind</th>
                      <th className="py-2">Snippet</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/70">
                    {comparison.api_usages.map((u) => (
                      <tr key={u.id}>
                        <td className="py-2 pr-4 font-mono text-sky-300">
                          {u.file_path}:{u.line_number}
                        </td>
                        <td className="py-2 pr-4 font-mono text-slate-200">{u.symbol_path}</td>
                        <td className="py-2 pr-4 text-slate-400">{u.usage_kind}</td>
                        <td className="py-2 font-mono text-slate-400">{u.snippet}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        </div>
      )}
    </div>
  );
}
