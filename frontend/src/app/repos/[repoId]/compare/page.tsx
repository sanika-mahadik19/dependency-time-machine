"use client";

import { useEffect, useState } from "react";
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

  useEffect(() => {
    if (!snapshotId) return;
    void (async () => {
      const g = await dtmApi.getSnapshotGraph(snapshotId);
      setNodes(g.nodes);
      if (!selectedPkg && g.nodes[0]) {
        setSelectedPkg(g.nodes[0].name);
      }
    })();
  }, [snapshotId, selectedPkg]);

  useEffect(() => {
    if (!snapshotId || !selectedPkg) return;
    void (async () => {
      const data = await dtmApi.comparePackageVersions(
        snapshotId,
        selectedPkg,
        targetVersion || undefined
      );
      setComparison(data);
      if (!targetVersion && data.latest_version) {
        setTargetVersion(data.latest_version);
      }
    })();
  }, [snapshotId, selectedPkg, targetVersion]);

  const handleCreateAndInspect = async () => {
    if (!snapshotId || !selectedPkg || !targetVersion) return;
    const sc = await dtmApi.createScenario(repoId, {
      base_snapshot_id: snapshotId,
      name: `Upgrade ${selectedPkg} to ${targetVersion}`,
      target_packages: { [selectedPkg]: `==${targetVersion}` },
    });
    router.push(`/repos/${repoId}/scenarios/${sc.id}`);
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <h1 className="text-2xl font-bold text-white">Package Version Comparison</h1>
        <div className="flex items-center gap-3">
          <select
            className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm"
            value={selectedPkg}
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
            className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm"
            placeholder="Target version"
            value={targetVersion}
            onChange={(e) => setTargetVersion(e.target.value)}
          />
          <button
            onClick={handleCreateAndInspect}
            className="rounded-lg bg-sky-500 px-4 py-2 text-sm font-semibold text-slate-950"
          >
            Create Scenario
          </button>
        </div>
      </div>

      {comparison && (
        <div className="space-y-6">
          <div className="grid gap-4 md:grid-cols-3">
            <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
              <div className="text-xs text-slate-400">Current → Candidate</div>
              <div className="mt-1 text-lg font-semibold text-white">
                {comparison.current_version || "unresolved"} →{" "}
                {targetVersion || comparison.latest_version || "?"}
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
              <h2 className="font-semibold text-white">Candidate API Compatibility Matches</h2>
              <EvidenceBadge type="static" />
            </div>
            {comparison.api_changes.length === 0 ? (
              <p className="text-sm text-slate-400">No curated API breakages matched.</p>
            ) : (
              <ul className="space-y-2 text-sm">
                {comparison.api_changes.map((c, idx) => (
                  <li key={idx} className="rounded-lg border border-slate-800 bg-slate-950 p-3">
                    <div className="font-mono text-amber-300">
                      {c.symbol_path} ({c.change_type}) — {c.file_path}:{c.line_number}
                    </div>
                    <div className="mt-1 text-xs text-slate-400">{c.details}</div>
                  </li>
                ))}
              </ul>
            )}
          </section>
        </div>
      )}
    </div>
  );
}
