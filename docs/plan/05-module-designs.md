# 05 — Module Designs (README §4.1–4.12)

Each section maps 1-to-1 to README §4.1–4.12 and explicitly marks **MVP** vs **Stretch (Phase 5–6)** vs **Out of Semester Scope**.

---

## 4.1 Temporal Dependency Graph (`MVP`)
- **Purpose:** Store dependency snapshots across commits/releases, compare graph states over time, and trace direct/transitive paths.
- **Inputs:** Repo commit/archive, parsed `requirements*.txt` / `pyproject.toml`, supported `poetry.lock` / `uv.lock`, or bounded PyPI JSON release metadata.
- **Outputs:** `Snapshot`, `PackageNode[]`, `DependencyEdge[]`, `SnapshotDiffResponse`.
- **Algorithm:**
  1. Extract manifest files at `commit_sha` and compute SHA256 `manifest_hashes`.
  2. Parse PEP 508 requirements via `packaging.requirements.Requirement` (for `pyproject.toml` via stdlib `tomllib`).
  3. Resolve the transitive closure from supported `poetry.lock` / `uv.lock` entries when present, or from bounded PyPI JSON release metadata with a backtracking constraint solver. The resolver filters PEP 508 markers for the configured Python/platform target and never invokes pip or downloads/builds package artifacts on the API host. Duplicate graph edges merge requested extras and active marker conditions.
  4. Build `networkx.DiGraph` where `ROOT` connects to direct packages (`depth=1`), and BFS computes shortest `depth` for transitive packages.
  5. For `diff(snap_a, snap_b)`: compare node sets by normalized PEP 503 name (`added`, `removed`, `upgraded`, `downgraded` via `packaging.version.Version`), edge diffs, and delta in `VulnerabilityRecord` counts.
- **Libraries:** `tomllib`, `packaging`, `httpx`, `networkx`.
- **Data Written:** `snapshots`, `package_nodes`, `dependency_edges`.
- **Failure Modes:** Direct URL/VCS dependencies, private indexes, unsupported or oversized manifests (over 10 MiB), invalid metadata, unavailable PyPI, incompatible constraints, missing lock entries, unmapped requested Poetry extras, or lockfiles without parsed dependency roots remain explicitly incomplete. The target implementation is CPython; markers requiring unconfigured platform machine/release/version values are not evaluated using the host environment. No successful resolution is reported when inputs were skipped or a dependency is missing.
- **Scope:** *In:* Python `requirements*.txt`, PEP 621 / Poetry `pyproject.toml`, `poetry.lock`, `uv.lock`, and commit-level snapshots & diffs. *Out:* Conda, private indexes, arbitrary VCS sources, setup.py-only dependency discovery, and multi-language graphs. Without network access or a supported lockfile, only direct manifest constraints are listed as `manifest_only`.

---

## 4.2 Semantic API Compatibility Analyzer (`MVP`)
- **Purpose:** Detect Python symbol usages in target source files and match them against known/detected API changes as *candidate* (`evidence_type='static'`) breakages.
- **Inputs:** Target repository `.py` files at `Snapshot`, target package upgrade (`from_version -> to_version`), `api_changes` catalog + optional wheel AST diff.
- **Outputs:** `ApiUsage[]`, static `Finding[]` (`category='api_compat'`).
- **Algorithm:**
  1. Walk target repo `.py` files (excluding `.venv`, `build`, `dist`).
  2. Parse each file with Python `ast` (and `libcst` when exact CST positions/call signatures are needed); resolve import aliases (`import pydantic as pd` -> `pd.BaseModel` -> `pydantic.BaseModel`).
  3. Record `ApiUsage` rows (`import`, `from_import`, `call`, `attribute`, `inherit`) with file path, line, column, and snippet.
  4. Query `api_changes` where `package_name` matches and `introduced_in_version` / `removed_in_version` falls inside `(from_version, to_version]` using `packaging.version.Version`.
  5. (Optional wheel diff) If both old/new pure-Python wheels are cached, extract top-level public functions/classes & `inspect`-like AST `argspec` to flag removed/signature-changed symbols not yet in `curated_api_changes.json`.
  6. Emit `Finding(evidence_type='static', uncertainty='Static match only; runtime reachability and dynamic dispatch unverified until sandbox test run.')`.
- **Libraries:** Python `ast`, `libcst`, `packaging`.
- **Data Written:** `api_usages`, `api_changes`, `findings`.
- **Failure Modes:** Dynamic `getattr()`, monkey-patching, metaclass attributes, star imports (`from pkg import *`). Handled by flagging `uncertainty` and never claiming static certainty.
- **Scope:** *In:* Curated catalog (~8–10 core libraries) + basic wheel AST symbol diff. *Out:* Full inter-procedural type inference (`mypy`/`pyright` daemon).

---

## 4.3 Counterfactual Upgrade Simulator (`MVP`)
- **Purpose:** Run isolated baseline vs. upgraded environments in disposable Docker containers over temporary Git worktrees and diff exact outcomes.
- **Inputs:** `UpgradeScenario` (`base_snapshot_id`, `target_packages`), `Repository.test_command`.
- **Outputs:** Two `TestRun` records (`baseline`, `upgraded`), `observed` `Finding[]`.
- **Algorithm:** See `07-sandbox-spec.md` for full container lifecycle. Summary:
  1. Create temporary Git worktree at `base_snapshot.commit_sha`.
  2. Run **Baseline** container: install baseline pins via allowlist proxy -> disable network -> run `pytest --junitxml=/out/junit.xml --cov --cov-report=json:/out/coverage.json`.
  3. Run **Upgraded** container: apply target package pins -> resolve & install via allowlist proxy -> disable network -> run same pytest command + `pipdeptree --json-tree`.
  4. Parse both JUnit XML files and compute set diffs (`newly_failing`, `newly_passing`, `still_failing`, `unexecuted_tests`).
  5. Clean up worktree and container unconditionally in `finally`.
- **Libraries:** `docker` SDK / CLI subprocess, `junitparser` or `xml.etree.ElementTree`, `git worktree`.
- **Data Written:** `test_runs`, `findings`, `upgrade_scenarios.status`.
- **Failure Modes:** Install timeout, OOM (`exit_code=137`), flaky baseline tests (detected when baseline fails identically -> classified `preexisting_failure`, not upgrade regression).
- **Scope:** *In:* Single & multi-package target upgrades, baseline vs upgraded diff. *Out:* Stateful external DB services (Postgres/Redis sidecars inside target tests) unless mocked/SQLite in target repo.

---

## 4.4 Cascading Failure / Blast-Radius Analysis (`MVP`)
- **Purpose:** Compute graph reachability from upgraded packages to direct dependencies, source modules (`ApiUsage`), and tests, separating graph reachability from observed runtime failure.
- **Inputs:** NetworkX DiGraph of `Snapshot`, `target_packages`, `ApiUsage[]`, optional `coverage_summary`.
- **Outputs:** Blast-radius metrics + `Finding(category='blast_radius', evidence_type='static')`.
- **Algorithm:**
  1. Reverse-BFS on NetworkX graph from each upgraded `PackageNode` to find all upstream dependents up to `ROOT`.
  2. Map affected direct packages -> `ApiUsage` source files.
  3. If baseline `coverage.json` exists, map affected source files -> covered test nodeids (static/historical trace).
  4. Return separate fields: `static_blast_radius` (affected packages + source files) vs. `observed_failed_tests` (after simulation).
- **Libraries:** `networkx`.
- **Data Written:** `findings`, `upgrade_scenarios.resolution_result`.
- **Failure Modes:** Transitive package imported under a different distribution-to-import name (e.g., `Pillow` -> `PIL`, `beautifulsoup4` -> `bs4`). Mitigated via a `dist_to_import` mapping table + wheel `top_level.txt` inspection.
- **Scope:** *In:* Package-level & file-level blast radius. *Out:* Function-level dynamic call graphs across C extensions.

---

## 4.5 Explainable Risk Engine (`MVP` rules; `Stretch` ML)
- **Purpose:** Produce transparent `Low / Medium / High / Critical` risk categories with rule-by-rule point breakdown and evidence citations, strictly separating pre-upgrade static risk from post-simulation observed risk.
- **Inputs:** Version delta, NetworkX blast radius, static `ApiUsage` matches, `pip` resolution conflicts, `VulnerabilityRecord`s, `TestRun` diff.
- **Outputs:** `static_risk_level`, `static_risk_score`, `static_risk_reasons[]`, `observed_risk_level`, `observed_risk_reasons[]`.
- **Algorithm & Rules:** Fully specified in `06-risk-engine-spec.md`.
- **Libraries:** `packaging.version`, pure Python rule evaluator (`MVP`); `scikit-learn` + `shap` (`Stretch` Phase 6).
- **Data Written:** `upgrade_scenarios`.
- **Failure Modes:** Missing metadata (e.g. non-SemVer date version) -> falls back to unknown-bump rule (+5 pts) with explicit reason.
- **Scope:** *In:* Transparent deterministic rule engine (`MVP`). *Out:* Calibrated probability outputs before Phase 6 held-out evaluation.

---

## 4.6 Autonomous Upgrade Investigation Agent (`MVP` deterministic pipeline + single grounded LLM report)
- **Purpose:** Orchestrate snapshot inspection -> static risk -> sandbox run -> traceback parsing -> grounded failure explanation report.
- **Inputs:** `UpgradeScenario`, `TestRun` pair, `ApiUsage[]`, `ApiChange[]`, `VulnerabilityRecord[]`.
- **Outputs:** Structured `FailureReport` stored as `Finding(evidence_type='inferred')` + `Recommendation`.
- **Algorithm:**
  1. Deterministic state machine (Celery chain/chord): `resolve` -> `static_analyze` -> `simulate_baseline` -> `simulate_upgraded` -> `parse_tracebacks` -> `llm_explain`.
  2. Traceback parser extracts failing test nodeid, exception class, message, and innermost target-repo frame.
  3. Match failing frames against `ApiUsage` and `ApiChange` IDs to build an `EvidenceBundle`.
  4. Invoke LLM client (`08-llm-layer-spec.md`) with strict JSON schema + citation verification.
  5. If LLM fails or hallucinates a citation ID, fall back to deterministic template summary.
- **Libraries:** `celery`, `pydantic`, `httpx`.
- **Data Written:** `findings`, `recommendations`, `jobs`.
- **Failure Modes:** Unbounded log truncation hiding root error -> keep first 40 lines + last 80 lines of pytest failure block per failing test.
- **Scope:** *In:* Fixed 6-stage state machine + 1 grounded failure report (`MVP`). *Out:* Free-form multi-turn ReAct tool loops mutating repo files autonomously.

---

## 4.7 Conflict Resolution and Upgrade Planner (`Stretch` — Phase 5)
- **Purpose:** When target pins conflict with sibling dependencies, generate and rank feasible alternative upgrade plans.
- **Inputs:** `Snapshot` constraints, desired `target_packages`, PyPI available versions.
- **Outputs:** Ranked `Recommendation[]` (`plan_type='constrained_upgrade' | 'target_upgrade'`).
- **Algorithm:**
  1. Run `pip-compile` on target constraints; if `ResolutionImpossible`, parse `pip` conflict report to identify blocking sibling package(s).
  2. Generate up to `max_candidates` (default 5) candidate pin sets: (a) relax target to latest compatible minor/patch, (b) co-upgrade conflicting direct sibling within major/minor bounds, (c) keep pinned with security patch.
  3. Dry-run resolve each candidate with `pip-compile`; discard unresolvable sets.
  4. Rank feasible candidates by composite key: `(unresolved_critical_vulns ASC, static_risk_score ASC, packages_changed_count ASC, semver_distance ASC)`.
  5. Optionally run sandbox simulation on top-1 or top-2 candidates to upgrade `validation_status` to `'validated_pass'`.
- **Libraries:** `pip-tools`, `packaging`.
- **Scope:** *Stretch (Phase 5)*. Ranked list only; no SAT/SMT custom solver replacement for `pip`'s `resolvelib`.

---

## 4.8 Security-Aware Upgrade Planning (`MVP` OSV lookup; `Stretch` security planner)
- **Purpose:** Query OSV.dev for known advisories, map affected version ranges, and surface fixed versions without making unverified malicious-package claims.
- **Inputs:** `PackageNode[]` (name + resolved version).
- **Outputs:** `VulnerabilityRecord[]`, `Finding(category='vulnerability', evidence_type='observed')`.
- **Algorithm:**
  1. Batch query `POST https://api.osv.dev/v1/querybatch` (chunks of 100 packages).
  2. Cache full advisory JSON in `vulnerability_records` (TTL 24h) and match `resolved_version` against `affected[].ranges` using `packaging.version`.
  3. Extract `fixed` events from ranges to populate `fixed_versions`.
  4. During planning (Phase 5), mark scenarios that leave `high`/`critical` advisories unresolved.
- **Libraries:** `httpx`, `packaging`.
- **Failure Modes:** OSV API rate limit or offline environment -> retry with exponential backoff (3x) and serve stale cached advisories flagged with `retrieved_at`.
- **Scope:** *In (MVP):* Advisory lookup + display + risk rule input. *Stretch:* Automated security-first upgrade candidate generation.

---

## 4.9 Test Selection Intelligence (`Stretch` — Phase 5)
- **Purpose:** Prioritize pytest nodeids likely impacted by an upgrade while transparently reporting omitted tests.
- **Inputs:** `ApiUsage` affected files, baseline `coverage_summary` (file -> test mapping if collected per-test or module-level), historical failed test nodeids.
- **Outputs:** Prioritized pytest nodeid list + `TestRun.unexecuted_tests`.
- **Algorithm:**
  1. Discover full test suite via `pytest --collect-only -q` inside baseline sandbox.
  2. Score each test file/nodeid: `+3` if historical failure in same package, `+2` if imports/covers a file with `ApiUsage` of target package, `+1` if unit test naming convention matches affected module.
  3. In `'targeted'` mode, run top-K tests first, record exact `unexecuted_tests = all_collected - executed`, and surface a UI banner comparing targeted coverage vs. full suite.
- **Libraries:** `pytest`, `coverage.py`.
- **Scope:** *Stretch (Phase 5)*. Note: `test_selection_mode='full'` remains the default in MVP.

---

## 4.10 Historical Failure Learning (`Stretch` — Phase 6)
- **Purpose:** Store structured scenario features and observed outcomes (`eval_cases`) to train/evaluate a baseline ML risk classifier without project leakage.
- **Inputs:** Completed `UpgradeScenario` + `EvalCase` dataset split by `project_group`.
- **Outputs:** Trained `scikit-learn` (`LogisticRegression` / `RandomForestClassifier`) baseline + calibration curve + optional `SHAP` summary.
- **Algorithm:** Extract numeric/categorical features (semver delta, direct/transitive count, API match count, conflict flag, OSV count) -> fit on `train` split -> evaluate Precision/Recall/F1/Brier score on held-out `test` split. Only expose calibrated probability scores if Brier/ECE thresholds pass validation.
- **Libraries:** `scikit-learn`, `pandas`, `numpy`, `shap` (optional).
- **Scope:** *Stretch (Phase 6)*.

---

## 4.11 Minimal Repair Suggestions (`Stretch` — Phase 5/6)
- **Purpose:** Propose the smallest plausible constraint pin or LibCST code edit to resolve an observed failure, and validate it in a sandbox before marking it verified.
- **Inputs:** Failing `TestRun`, `ApiUsage`, `ApiChange` replacement symbol.
- **Outputs:** `Recommendation(plan_type='code_change_hint', validation_status='unverified' | 'validated_pass' | 'validated_fail')`.
- **Algorithm:**
  1. If `ApiChange` provides a deterministic `replacement_symbol` (e.g., `BaseModel.dict` -> `BaseModel.model_dump`), generate a candidate LibCST patch or LLM diff.
  2. Apply patch in a temporary worktree and re-run the failing test(s) inside the sandbox.
  3. Only mark `validation_status='validated_pass'` and `evidence_type='observed'` if the sandbox re-run exits `0`.
- **Libraries:** `libcst`, `sandbox_runner`.
- **Scope:** *Stretch (Phase 5/6)*. Autonomous multi-file repair / auto-merging is strictly **out of scope**.

---

## 4.12 GitHub Pull Request Integration (`Stretch` — Phase 6)
- **Purpose:** Analyze dependency PRs triggered via GitHub webhooks and publish concise, evidence-separated reports only after explicit `Approval`.
- **Inputs:** GitHub `pull_request` webhook payload (`requirements.txt` or `pyproject.toml` diff).
- **Outputs:** `UpgradeScenario`, `Approval`-gated Markdown PR comment.
- **Algorithm:** Verify `X-Hub-Signature-256` HMAC -> clone PR head SHA -> diff manifests against base SHA -> create & run `UpgradeScenario` -> render PR preview -> wait for user `Approval` row in DB before calling GitHub Issues/PR Comments API.
- **Libraries:** `httpx`, `PyJWT` (GitHub App auth).
- **Scope:** *Stretch (Phase 6)*.
