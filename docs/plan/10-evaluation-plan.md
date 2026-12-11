# 10 — Evaluation Plan & Benchmark Methodology

## 1. Benchmark Dataset Construction (`eval/dataset/cases.jsonl`)

To evaluate both the deterministic analyzers and the Phase 6 ML risk baseline without data leakage, construct a labelled benchmark of **40–60 historical Python upgrade cases** across two sources:

1. **Synthetic Toy Benchmark (`6` curated fixture repos, `18` cases):**
   - Known pass/fail pairs covering: `pydantic` 1->2 (`dict`/`BaseSettings` breakage), `sqlalchemy` 1.4->2.0 (`Query`/`select` + constraint conflict), `urllib3` 1.26->2.0 (OpenSSL/API removal), `markupsafe`/`jinja2` transitive conflict, clean patch upgrade with OSV fix, and flaky baseline test repo.
2. **Real Open-Source Python Projects (`12–15` repos, `25–42` cases):**
   - Mine public permissive-licensed Python repos (e.g., FastAPI/Flask/CLI tools with `pytest` suites and pinned `requirements.txt` or `pyproject.toml`).
   - Select historical commits where a single dependency PR/commit bumped a package (both Dependabot/Renovate clean merges and commits/PRs that broke CI or required follow-up fix commits).
   - Ground truth labels (`EvalCase`):
     - `actual_outcome`: `'pass' | 'fail_api' | 'fail_conflict' | 'fail_runtime'` verified by running baseline vs. target commit in the sandbox.
     - `actual_affected_files`: list of source files modified in fix commits or appearing in failing tracebacks.

---

## 2. Project-Grouped Train / Validation / Test Split (`eval/dataset/splits.json`)

- **Anti-Leakage Rule:** Split strictly by `project_group` (repository family), **never** randomly by `EvalCase` row. All upgrade cases from the same repository stay in the same split so the model cannot memorize repo-specific test flakiness or file layouts.
- **Target Split Ratio:**
  - `train` (~60% of projects, e.g., 10 projects / ~28 cases)
  - `val` (~15% of projects, e.g., 3 projects / ~8 cases) — hyperparameter & threshold tuning
  - `test` (~25% of projects, e.g., 5 projects / ~14 cases + held-out real OSS repos) — locked until final Phase 6 evaluation.

---

## 3. Metrics Mapping (README §10)

| Area | Exact Metrics Computed by `eval/scripts/run_eval.py` | Target / Acceptance Bar |
|---|---|---|
| **Risk Prediction** | Binary/ordinal (`High+Critical` vs `Low+Medium` predicting actual failure): Precision, Recall, F1, Confusion Matrix; Brier Score & Expected Calibration Error (ECE) *only* for Phase 6 calibrated ML model. | Rule engine F1 >= `0.70` on test split; Recall >= `0.80` on breaking upgrades. |
| **Impact Mapping** | File-level Precision, Recall, F1 comparing `static_blast_radius` / `ApiUsage` flagged files against `actual_affected_files` in tracebacks/fix commits. | Recall >= `0.75` for curated-library API breakages. |
| **Test Prioritization** | `Time-to-First-Failure (TTFF)` speedup vs full suite, `Failures Detected @ Top-25% tests`, and `False-Clean Rate` (missed failures when running targeted only). | >= `80%` of failures caught in top `35%` of prioritized tests on multi-module fixtures. |
| **Simulation** | Reproducibility rate (identical `TestRun` outcomes across 3 repeated runs of the same snapshot+pins), resolution success rate, median wall-clock duration, peak container memory. | `100%` reproducibility on deterministic fixture repos; median run `< 90s`. |
| **Recommendations** | Constraint validity rate (`pip-compile` exits 0), sandbox `validated_pass` rate for top-1 recommendation, unnecessary package change count. | `100%` constraint validity on ranked feasible plans. |
| **System Performance** | End-to-end API latency (`p50/p95`), Celery queue wait time, sandbox failure/timeout rate (`Prometheus` metrics). | API CRUD `p95 < 250ms`; worker non-target-error crash rate `< 2%`. |

---

## 4. Baselines for Comparison

1. **Naive SemVer Baseline:** Predict failure iff `to_version.major > from_version.major`. (Tests whether AST + graph + conflict rules outperform naive major-bump heuristic).
2. **Random / Alphabetical Test Order Baseline:** Compare `TestSelector` TTFF and top-K failure detection against alphabetical pytest order.
3. **Rule Engine vs. Scikit-Learn Baseline:** Compare transparent rule thresholds (`06-risk-engine-spec.md`) against `LogisticRegression` / `RandomForestClassifier` trained on `train` split in Phase 6.

---

## 5. Experiment Log Template (`eval/reports/experiment_log.md`)

```markdown
### Experiment ID: EXP-YYYYMMDD-NN
- **Date / Commit SHA:** 2026-XX-XX (`<git sha>`)
- **Dataset Version & Split:** `cases.jsonl v1.0` (`test` split: N cases across M projects)
- **Model / Configuration:** RuleEngine v1 | LogisticRegression(C=1.0) | RandomForest
- **Results:**
  - Risk Prediction: Precision=__, Recall=__, F1=__, Confusion=[[TP,FP],[FN,TN]]
  - Calibration (ML only): Brier=__, ECE=__
  - Impact Mapping: File Precision=__, File Recall=__
  - Simulation Reproducibility: __/__ identical
- **Error Analysis & Next Change:** <which cases were false negatives/positives and why>
```
