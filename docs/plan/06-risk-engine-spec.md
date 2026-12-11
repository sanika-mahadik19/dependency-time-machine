# 06 — Explainable Risk Engine Specification

## 1. Design Principles

1. **No Uncalibrated Probabilities:** The MVP rule engine outputs a deterministic integer point total (`0–100+`), a category (`low | medium | high | critical`), and an ordered list of contributing `RiskReasonDTO`s with evidence IDs. It never outputs percentages (`"72% chance of breaking"`).
2. **Strict Separation of Static vs. Observed:**
   - **Pre-Upgrade Static Risk (`static_risk_level`, `static_risk_score`, `static_risk_reasons`):** Computed before running the sandbox from manifest/graph/AST/OSV/resolver signals (`evidence_type = 'static'` or `'observed'` for OSV/PyPI API metadata).
   - **Post-Simulation Observed Risk (`observed_risk_level`, `observed_risk_reasons`):** Computed strictly from sandbox `TestRun` outcomes and `pip` install/resolution results (`evidence_type = 'observed'`). Never overwrites `static_risk_level`.

---

## 2. Pre-Upgrade Static Risk Rule Table

| Rule ID | Signal | How Computed | Points | Evidence Type |
|---|---|---|---|---|
| `R01_MAJOR_BUMP` | Major SemVer increase | `packaging.version.Version(to).major > Version(from).major` | `+25` | `static` |
| `R02_MINOR_BUMP` | Minor SemVer increase (same major) | `to.major == from.major and to.minor > from.minor` | `+10` | `static` |
| `R03_PATCH_OR_NONSEMVER` | Patch bump or non-SemVer tag | Patch bump (`+2`) or non-PEP440/CalVer (`+5`) | `+2` / `+5` | `static` |
| `R04_DIRECT_API_REMOVED` | Source uses symbol marked `removed` or `renamed` in `(from, to]` | Count distinct `ApiUsage` files matching `ApiChange(type in {'removed','renamed'})`: `min(count * 15, 35)` | `+15` to `+35` | `static` |
| `R05_DIRECT_API_SIG` | Source uses symbol with `signature_changed` or `deprecated` | `min(distinct_files * 8, 20)` | `+8` to `+20` | `static` |
| `R06_TRANSITIVE_BLAST` | Downstream/upstream graph reachability | Reverse-BFS from target package: `>= 5` upstream packages or `>= 3` direct dependents (`+12`); `2–4` upstream (`+6`) | `+6` / `+12` | `static` |
| `R07_RES_CONFLICT` | Dependency resolution conflict | `pip-compile --dry-run` returns `ResolutionImpossible` | `+30` | `observed` |
| `R08_TRANSITIVE_CHURN` | Number of transitive packages changed | `>= 10` transitive nodes added/upgraded/removed (`+10`); `4–9` (`+5`) | `+5` / `+10` | `static` |
| `R09_VULN_TARGET` | Unresolved OSV advisory in target version | Any `critical`/`high` OSV affecting `to_version` (`+20`); `medium` (`+10`) | `+10` / `+20` | `observed` |
| `R10_HISTORICAL_FAIL` | Prior failed `UpgradeScenario` in DB for same package+major | At least 1 prior `observed` test failure in same repo/package major (`+10`) | `+10` | `observed` |
| `R11_VULN_RESOLVED` | Target upgrade fixes an existing OSV advisory | Informational offset noted in reasons (`0` risk reduction or `-5` advisory mitigation note; **cannot** mask a `R07` conflict or `R04` removal) | `0` (annotated) | `observed` |

### Category Thresholds (Pre-Upgrade Static Risk)

| Total Static Points | Category (`static_risk_level`) | Guidance |
|---|---|---|
| `0 – 14` | `low` | Routine upgrade; standard CI verification recommended. |
| `15 – 34` | `medium` | Moderate surface area or minor API risk; run targeted + full tests in sandbox. |
| `35 – 64` | `high` | Major bump, static API breakages, or resolution conflict; sandbox simulation required before merge. |
| `65+` | `critical` | Multiple severe signals (e.g., removed APIs + conflict + high vuln or high blast radius); manual intervention expected. |

---

## 3. Post-Simulation Observed Risk Rules (`observed_risk_level`)

| Condition Observed in Sandbox (`TestRun` diff) | Category (`observed_risk_level`) | Rule ID |
|---|---|---|
| Install/resolution fails (`exit_code != 0` in install step) OR `>= 1` newly failing test AND import/collection error (`error_count > 0`) | `critical` | `OBS_INSTALL_OR_COLLECT_FAIL` |
| `>= 1` newly failing test(s) compared to baseline (`newly_failing_count >= 1`) | `high` | `OBS_NEW_TEST_FAILURES` |
| Install succeeds, `newly_failing_count == 0`, but targeted tests skipped some suite tests (`unexecuted_tests > 0`) OR target still has `high`/`critical` OSV | `medium` | `OBS_PARTIAL_COVERAGE_OR_VULN` |
| Install succeeds, full suite ran (`unexecuted_tests == 0`), `newly_failing_count == 0`, no unresolved `high`/`critical` OSV | `low` | `OBS_FULL_SUITE_PASS` |

---

## 4. Explanation Template

Each `RiskReasonDTO` is formatted deterministically:
```text
[{rule_id}] (+{points} pts, {evidence_type}): {summary} (Evidence: {evidence_refs})
```
Example scenario summary template:
> **Pre-upgrade static risk:** `HIGH` (`52` points) based on 4 static/observed metadata signals (`R01_MAJOR_BUMP`, `R04_DIRECT_API_REMOVED`, `R06_TRANSITIVE_BLAST`, `R08_TRANSITIVE_CHURN`).  
> **Post-simulation observed result:** `HIGH` — `3` newly failing tests out of `48` executed (`0` omitted). Static findings matched `2` of the `3` runtime failures.

---

## 5. Three Worked Examples

### Example A — Patch Upgrade of `requests` (`2.31.0 -> 2.32.3`) Fixing a Medium OSV
- **Signals:**
  - `R03_PATCH_OR_NONSEMVER`: Patch bump `2.31.0 -> 2.32.3` -> `+2`
  - `R04` / `R05`: `0` matching `ApiChange` rows -> `+0`
  - `R06_TRANSITIVE_BLAST`: `requests` is direct, `1` upstream (`ROOT`), `2` transitive deps (`urllib3`, `certifi` unchanged) -> `+0`
  - `R11_VULN_RESOLVED`: Resolves `GHSA-9wx4-h78v-vm56` (`medium`) -> `+0` (annotated mitigation)
- **Static Score:** `2` points -> **`low`**
- **Simulation Result:** Baseline `32/32` pass; Upgraded `32/32` pass (`unexecuted_tests = []`).
- **Observed Risk:** **`low`** (`OBS_FULL_SUITE_PASS`).

### Example B — Major Upgrade of `pydantic` (`1.10.15 -> 2.8.2`) in FastAPI Service
- **Signals:**
  - `R01_MAJOR_BUMP`: `1 -> 2` -> `+25`
  - `R04_DIRECT_API_REMOVED`: `ApiUsage` finds `BaseModel.dict()` in `app/schemas/user.py` and `BaseSettings` in `app/config.py` (`2` distinct files * `15` = `30`) -> `+30`
  - `R05_DIRECT_API_SIG`: `@validator` deprecated in `1` file -> `+8`
  - `R06_TRANSITIVE_BLAST`: `fastapi` + `pydantic` (`3` upstream dependents) -> `+6`
  - `R08_TRANSITIVE_CHURN`: `5` transitive nodes (`pydantic-core`, `annotated-types`, etc.) -> `+5`
- **Static Score:** `25 + 30 + 8 + 6 + 5 = 74` points -> **`critical`**
- **Simulation Result:** Install succeeds (`exit=0`); pytest fails collection on `ImportError: BaseSettings has been moved to pydantic-settings` (`error_count = 4`).
- **Observed Risk:** **`critical`** (`OBS_INSTALL_OR_COLLECT_FAIL`).

### Example C — Minor Upgrade of `sqlalchemy` (`2.0.10 -> 2.0.35`) with Transitive Pin Conflict
- **Signals:**
  - `R03_PATCH_OR_NONSEMVER`: Patch bump `2.0.10 -> 2.0.35` -> `+2`
  - `R07_RES_CONFLICT`: Sibling package `alembic==1.8.0` or `sqlmodel==0.0.8` pins `sqlalchemy<2.0.20` -> `+30`
  - `R06_TRANSITIVE_BLAST`: `2` upstream packages -> `+6`
- **Static Score:** `2 + 30 + 6 = 38` points -> **`high`**
- **Simulation Result:** Install step exits `1` (`ResolutionImpossible`). Test step not reached.
- **Observed Risk:** **`critical`** (`OBS_INSTALL_OR_COLLECT_FAIL`), triggering Phase 5 Conflict Planner to suggest co-upgrading `sqlmodel`.
