"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { dtmApi } from "@/lib/api-client";
import type { ScenarioDetail } from "@/lib/types";

export default function ScenarioComparisonPage() {
  const { repoId } = useParams<{ repoId: string }>();
  const [comparison, setComparison] = useState<
    Array<{
      scenario: ScenarioDetail;
      test_runs: Array<{
        run_role: string;
        exit_code: number;
        passed_count: number;
        failed_count: number;
        unexecuted_count: number;
      }>;
    }>
  >([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    setLoading(true);
    void dtmApi
      .listScenarios(repoId)
      .then(async (list) => {
        if (!active) return;
        if (list.length === 0) {
          setComparison([]);
          return;
        }
        const res = await dtmApi.compareScenarios(list.map((s) => s.id));
        if (active) setComparison(res.scenarios);
      })
      .catch((cause: unknown) => {
        if (active) {
          setError(cause instanceof Error ? cause.message : "Failed to compare scenarios.");
        }
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [repoId]);

  return (
    <div className="space-y-6">
      <div>
        <Link href={`/repos/${repoId}`} className="text-xs text-sky-400 hover:underline">
          ← Back to Repository
        </Link>
        <h1 className="mt-1 text-2xl font-bold text-white">Scenario Comparison Matrix</h1>
      </div>

      {error && (
        <div role="alert" className="rounded-xl border border-rose-500/40 bg-rose-500/10 p-4 text-sm text-rose-300">
          {error}
        </div>
      )}

      {loading ? (
        <div className="text-sm text-slate-400">Loading scenarios...</div>
      ) : comparison.length === 0 ? (
        <div className="rounded-xl border border-slate-800 bg-slate-900/40 p-5 text-sm text-slate-400">
          No scenarios found for this repository yet.
        </div>
      ) : (
        <div className="overflow-x-auto rounded-xl border border-slate-800">
          <table className="w-full text-left text-sm">
            <thead className="bg-slate-900 text-xs uppercase text-slate-400">
              <tr>
                <th className="px-4 py-3">Scenario</th>
                <th className="px-4 py-3">Targets</th>
                <th className="px-4 py-3">Status</th>
                <th className="px-4 py-3">Static Risk</th>
                <th className="px-4 py-3">Observed Risk</th>
                <th className="px-4 py-3">Upgraded Tests</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800 bg-slate-950/60">
              {comparison.map(({ scenario, test_runs }) => {
                const upg = test_runs.find((r) => r.run_role === "upgraded");
                return (
                  <tr key={scenario.id}>
                    <td className="px-4 py-3 font-medium text-sky-300">
                      <Link href={`/repos/${repoId}/scenarios/${scenario.id}`} className="hover:underline">
                        {scenario.name}
                      </Link>
                    </td>
                    <td className="px-4 py-3 font-mono text-xs text-slate-300">
                      {JSON.stringify(scenario.target_packages)}
                    </td>
                    <td className="px-4 py-3 text-xs">{scenario.status}</td>
                    <td className="px-4 py-3 text-xs">
                      {scenario.static_risk_level ?? "—"} ({scenario.static_risk_score ?? 0} pts)
                    </td>
                    <td className="px-4 py-3 text-xs">{scenario.observed_risk_level ?? "pending"}</td>
                    <td className="px-4 py-3 text-xs">
                      {upg
                        ? `${upg.passed_count} passed / ${upg.failed_count} failed (exit ${upg.exit_code})`
                        : "Not run"}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
