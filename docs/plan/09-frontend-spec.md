# 09 — Frontend UI & Visualization Specification

## 1. Page Map (Next.js App Router)

| Route | Purpose | Primary Data Sources |
|---|---|---|
| `/` | Repository catalog, connect/upload modal, active job status banner | `GET /repositories`, `POST /repositories`, `GET /jobs/{id}` |
| `/repos/[repoId]` | **Repo Overview:** snapshot timeline, direct/vuln metrics, quick-launch upgrade scenario | `GET /repositories/{repoId}`, `GET /repositories/{repoId}/snapshots` |
| `/repos/[repoId]/graph` | **Temporal Graph View (React Flow):** interactive dependency graph, snapshot diff overlay, blast radius | `GET /snapshots/{id}/graph`, `GET /snapshots/diff` |
| `/repos/[repoId]/compare` | **Package Version Comparison Screen:** current vs target versions, OSV advisories, API changes, affected files | `GET /snapshots/{id}/packages/{pkg}/versions`, `GET /snapshots/{id}/usages` |
| `/repos/[repoId]/scenarios` | **Scenario Comparison Matrix:** side-by-side comparison of candidate scenarios | `GET /scenarios/compare?scenario_ids=...` |
| `/repos/[repoId]/scenarios/[scenarioId]` | **Scenario Detail Workbench:** Static vs Observed Risk header, Test Diff, Findings/Evidence, Report, Approval Dialog | `GET /scenarios/{id}`, `/test-runs`, `/findings`, `/recommendations`, `/report` |

---

## 2. Visual Language for Evidence & Risk (Non-Negotiable)

- **`EvidenceBadge` (`components/evidence-badge.tsx`):**
  - `observed`: Solid emerald/blue badge with check/terminal icon (`Observed • Sandbox / API`).
  - `static`: Amber outline badge with code-bracket icon (`Static • AST / Graph Candidate`).
  - `inferred`: Violet dashed badge with sparkle/info icon (`Inferred • AI / Heuristic — Verify`).
- **`RiskBadge` (`components/risk-badge.tsx`):**
  - Always renders two side-by-side cards: **Pre-Upgrade Static Risk** (`score` pts + category) and **Post-Simulation Observed Result** (`Pending` or category + test pass/fail counts). Never merges them into a single percentage.

---

## 3. Component Tree

```text
AppLayout (Sidebar + Topbar + JobPollerToast)
├── RepoListPage (/)
│   └── ConnectRepoModal (Local Path / Git URL / ZIP Upload)
├── RepoOverviewPage (/repos/[repoId])
│   ├── SnapshotTimelineTable (select 1 or 2 snapshots to diff)
│   └── VulnerabilitySummaryCard
├── TemporalGraphPage (/repos/[repoId]/graph)
│   ├── SnapshotSelectorBar (Base Snapshot vs Compare Snapshot toggle)
│   ├── DependencyCanvas (React Flow + custom PackageNode + dagre layout)
│   └── NodeInspectorDrawer (Edges, OSV advisories, ApiUsages, "Simulate Upgrade" CTA)
├── VersionComparisonPage (/repos/[repoId]/compare)
│   ├── PackagePicker + TargetVersionSelector
│   ├── DeltaSummaryCards (SemVer delta, OSV resolved/introduced, blast radius count)
│   └── ImpactedFilesTable (from ApiUsage + ApiChange candidates)
├── ScenarioComparisonPage (/repos/[repoId]/scenarios)
│   └── ScenarioComparisonMatrix (columns = scenarios; rows = static risk, observed risk, newly failing, unresolved vulns)
└── ScenarioWorkbenchPage (/repos/[repoId]/scenarios/[scenarioId])
    ├── RiskSplitHeader (Static Risk Card | Observed Result Card | Run/Re-run Button)
    ├── Tabs:
    │   ├── TestDiffView (Baseline vs Upgraded table + Unexecuted Tests warning banner)
    │   ├── FindingsPanel (Filter by evidence_type/severity + expandable raw evidence drawer)
    │   ├── RecommendationsTab (Ranked upgrade plans + validation_status badge)
    │   └── ReportViewer (Observed / Static / Inferred partitioned Markdown + Export + "Approve PR Action" button)
    └── ApprovalDialog (Shows exact payload hash & preview; requires explicit confirm)
```

---

## 4. State & Data-Fetching Approach

- **Fetching:** `@tanstack/react-query` (or lightweight typed hooks over `fetch` in `lib/api-client.ts`) with automatic `2s` polling whenever `job.status in ['queued', 'running']`, stopping immediately on `'completed' | 'failed'`.
- **URL State:** Active `snapshotId`, `compareSnapshotId`, and `evidence_type` filters live in URL search params so every view is shareable and bookmarkable.
- **Graph Layout:** Client-side `dagre` hierarchical layout inside React Flow (`@xyflow/react`) capped at smooth rendering for <= 300 nodes (with depth filter defaulting to `depth <= 3` and "Expand All" toggle).

---

## 5. Key Wireframe Descriptions

1. **Temporal Graph View (`/graph`):** Top toolbar with `[Snapshot A] vs [Snapshot B]` dropdowns, depth slider (`1..5`), and search box. Main 70% canvas renders directed React Flow nodes color-coded by status (`unchanged`, `upgraded`, `added`, `removed`, `vulnerable`). Clicking any node opens a right-side 30% drawer showing direct/transitive paths, OSV badges, and matched `ApiUsage` file links.
2. **Version Comparison Screen (`/compare`):** Two-column header (`Current: pydantic 1.10.15` -> `Candidate: 2.8.2`), followed by three panels: (a) OSV advisories fixed vs remaining, (b) `ApiChange` matches linked to exact repo `file:line`, and (c) `[Create & Run Scenario]` CTA.
3. **Scenario Comparison (`/scenarios`):** Sticky first column with metrics (`Static Risk`, `Observed Risk`, `Install Status`, `Newly Failing Tests`, `Unexecuted Tests`, `Unresolved High/Crit OSVs`); scenario columns side-by-side with green/red delta indicators.
4. **Findings & Evidence Panel:** Filter chips (`All`, `Observed`, `Static`, `Inferred`). Each row displays `EvidenceBadge`, severity pill, title, affected `file:line`, and an expandable "Raw Evidence" accordion showing exact `evidence_refs` JSON/log excerpt.
5. **Test-Diff View:** Summary bar (`32 Passed | 3 Newly Failing | 1 Pre-existing Fail | 0 Omitted`). If `unexecuted_tests.length > 0`, displays a prominent amber alert listing exact test nodeids **not run** in targeted mode. Clicking a failing row expands side-by-side baseline (`PASSED`) vs upgraded (`FAILED` + traceback).
6. **Recommendation & Report View:** Ranked cards (`#1 Constrained Upgrade`, `#2 Target Upgrade + Code Hint`) showing `validation_status` (`Validated Pass` vs `Unverified`). Report tab separates sections strictly into `1. Observed Sandbox Evidence`, `2. Static & Graph Analysis`, `3. Inferred AI Summary & Limitations`, with `Download Markdown`, `Download JSON`, and `Publish to GitHub PR` buttons.
7. **Approval Dialog:** Modal triggered before any GitHub branch/PR action. Displays `Action: publish_pr_comment`, `Target PR #42`, `Payload SHA256`, full rendered Markdown preview, reviewer name input, and explicit `[Confirm & Execute]` button calling `POST /scenarios/{id}/approvals`.
