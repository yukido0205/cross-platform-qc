---
name: verify-issue
description: >-
  Orchestrate strict black-box Bug / Issue Fix Verification (Android, iOS, or Cross-Platform Parity)
  using a 5-step Investigate & Lock-in workflow: Intake & Blast-Radius Planning -> Baseline Confirmation
  (Before vs After Fail->Pass) -> Direct Fix & Stability Check -> Bug Variants Hunting (Fix-Shape Probes)
  -> Targeted Regression (0-token Blast Radius) -> ISSUE-VERIFICATION-REPORT.md & Regression Lock-in.
  Use when verifying a bug fix, re-testing an issues/<feature>/ISSUE-*.md defect, or validating a
  Jira/Linear bug ticket on Android/iOS. For new features against PRD & Figma, use `verify-feature`.
---

# Verify Issue — Strict Black-Box Bug Fix Verification & Lock-In

Verify that a reported bug or defect is **completely eliminated** (not superficially patched), its **variants** are safe, **adjacent features (Blast Radius)** have zero regression, and the fix is **locked in** as a reusable Maestro regression test — across Android, iOS, or both.

> **Mental Model (Investigate & Lock-In):**
> Prove `FAIL → PASS` against a confirmed baseline, hunt variants around the root cause, verify targeted regression around the blast radius, and lock the repro flow into the feature suite so the bug can never silently return.
> _Need to verify a brand-new feature against PRD & Figma? Switch to **`verify-feature`** instead — never use `verify-issue` to check a new feature._

## Strict Black-Box Rule

- **Never read Android or iOS application source code** (also enforced mechanically by `.agents/hooks/pre-tool-guard.py`).
- To determine **Bug Variants** and **Targeted Regression (Blast Radius)**, rely strictly on:
  1. The bug report / `issues/<feature>/ISSUE-TC-XX-*.md` / Jira ticket (steps to reproduce, expected vs actual, screenshots/logs).
  2. Optional **user/dev summary** passed in the prompt — or an automated black-box hand-off packet at `e2e/issues/<issue-id>/handoff.json` exported by `agentic-sdlc-core` (sanitized behavioral root cause summary, `fix_shape`, `affected_screens`, `flaky_or_crash`, `build_info`, `coverage_assessment`, and `uncovered_qc_steps`).
  3. Existing frozen feature specs (`e2e/<feature>/<feature>.feature`) and flows (`maestro/<Platform>/<feature>/`) inside this workspace.

## Inputs Required

Before starting, confirm:
- `<issue-id>`: kebab-case or ticket slug (e.g. `app-8092`, `checkout-tc-03`, `bug-123`).
- Bug source: either an **Internal QC Issue** (`issues/<feature>/ISSUE-TC-XX-*.md` — already has a frozen flow and prior FAIL screenshot!) or an **External Ticket** (Jira/Linear/Sentry/user report with repro steps + expected vs actual).
- Optional **Fix / Blast Radius Context** from user/dev: root cause summary, fix shape (`Bypass` / `State` / `Timing` / `UI`), affected feature slug(s), and whether this bug was crash/flaky/intermittent.
- Target build availability:
  - **Both pre-fix & post-fix builds** (or existing prior FAIL evidence in `result/<feature>/<old-run-id>/`) → enables full `VERIFIED_FAIL` baseline.
  - **Post-fix build only** → allowed, but MUST be disclosed explicitly as `TICKET_EVIDENCE_ONLY` or `UNVERIFIED_NO_PREFIX_BUILD` (caps verdict at `VERIFIED_FIXED_SOFT_BASELINE`).
- Target devices: run `mcp__maestro__list_devices` — **Parallel Mode** (both Android + iOS → spawn 2 parallel subagents) OR **Single-Platform Mode** (Android-only or iOS-only → run directly on main agent, DO NOT spawn a subagent).

---

## Resumable State File (`e2e/issues/<issue-id>/ISSUE-VERIFY.md`)

Create on Step 1 using [references/issue-verify-template.md](references/issue-verify-template.md) and read it first on any resume. Everything stays in this single file (Phase, Gate, Track, Baseline status, Fix-Shape Probes, 3-Tier Matrix, Loop Log) so you can `/clear` between pre-fix baseline and post-fix verification without losing state.

## Track Selection (`Fast` vs `Full`)

| Track | When to Use | Minimum Verification Scope |
| :--- | :--- | :--- |
| **Fast Track** | Isolated UI copy, color/spacing tweak, or single-field validation guard with no shared state or lifecycle impact. | Baseline check + `BV-01` (`@Direct-Fix`) + 1–2 `@Bug-Variant` checks + 1 adjacent smoke/regression flow. |
| **Full Track** | Crash, state/cache bug, async/timing race, payment/data mutation, shared component, or cross-platform divergence. | Baseline check + `BV-01` (`@Direct-Fix`, **2x clean pass** if crash/flaky) + 2–5 `@Bug-Variant` checks via Fix-Shape Probes + 3-Tier `@Targeted-Regression` (including `@P0` 0-token suite + lifecycle invariant) + Cross-Platform Parity check. |

---

## 5-Step Verification Workflow

### Step 1 — Intake, Fix-Shape Probes & Verification Plan (`🚦 Gate 1`)

1. Read the bug report (or `issues/<feature>/ISSUE-*.md`), check if `e2e/issues/<issue-id>/handoff.json` exists (auto-prepopulating `fix_shape`, `affected_screens`, `flaky_or_crash`, `build_info`, `matched_frozen_flows`, and `uncovered_qc_steps` — verify it contains zero source-code paths/diffs), and read any dev/user root-cause & blast-radius summary. When `handoff.json` lists `uncovered_qc_steps` (or `coverage_assessment != "exact_frozen_match"`), prioritize proving those exact uncovered QC steps live via Maestro MCP rather than relying solely on frozen flows.
2. Select **Track** (`Fast` or `Full`) and record it in `e2e/issues/<issue-id>/ISSUE-VERIFY.md`.
3. **Derive Bug Variants using Black-Box Fix-Shape Probes** (even without reading source code, classify the described fix shape):
   - **Data / Input / Validation:** Test boundaries around the triggering value (`0`, negative, empty, max length, special chars, decimal/currency formatting) AND any other screen sharing that same input/component.
   - **Bypass / Guard (early-return / skipped step):** Verify side effects that used to happen along the old path (analytics/counters/navigation/state updates on preceding or following screens) still occur properly.
   - **State / Cache / Persistence:** Test logout/login, account switch, pull-to-refresh, leave & reopen screen, and kill/relaunch (`stopApp: true`).
   - **Timing / Async / Crash:** Test rapid double-tap/spam click, navigating Back mid-loading, background/resume mid-request, and offline/retry.
4. **Build the 3-Tier Verification Matrix** inside `e2e/issues/<issue-id>/ISSUE-VERIFY.md`:
   - **Tier 1 (`BV-01` — Direct Fix):** Exact reproduction steps from the bug ticket asserting the **EXPECTED** (fixed) behavior.
   - **Tier 2 (`BV-02..BV-k` — Bug Variants & Downstream):** Variants from Fix-Shape Probes + existing frozen feature flows (`maestro/<Platform>/<related-feature>/tc-*.yaml`) covering downstream screens.
   - **Tier 3 (Lifecycle Invariants — Full Track):** Clean restart (`stopApp: true`), back/reopen, and rotation/background resume where applicable.
5. **Gate 1 (Concise 3-Line Executive Summary):**
   - `[Issue & Track]`: `<issue-id>` | `Fast` / `Full` | Platforms: `Android` / `iOS` / `Both`
   - `[Baseline Mode]`: `VERIFIED_FAIL` (pre-fix build or existing `result/` evidence) vs `SOFT_BASELINE` (post-fix build only)
   - `[Planned Scope]`: `BV-01` repro + `<k>` variants + `<m>` targeted regression flows (`0-token` where frozen flows exist)
   Pause for user confirmation unless the user asked to run straight through.

### Step 2 — Baseline Confirmation (Before Fix: Prove the Bug Exists)

> **Golden QC Principle:** A `PASS` after a fix is weak unless the exact same check failed before the fix (or you explicitly disclose the unverified baseline).

1. **1-Flow, 2-Way Design (`bv-01-repro-<slug>.yaml`):**
   - For **Internal QC Issues**, reuse the existing frozen `maestro/<Platform>/<feature>/tc-XX-<slug>.yaml` directly (or reference it) — its prior FAIL screenshot/log under `result/<feature>/<old-run-id>/` already serves as `VERIFIED_FAIL` baseline!
   - For **External Issues**, author `maestro/<Platform>/_issues/<issue-id>/bv-01-repro-<slug>.yaml` (via `maestro-flow-author`, Prove-First via Maestro MCP) so it asserts the **EXPECTED (correct) behavior**:
     - Preconditions and final assertion MUST fail with distinct steps so you can verify it fails at the bug assertion, not at setup.
2. **Record Baseline Evidence** under `result/issues/<issue-id>/<run-id>/baseline/<platform>/` (or link prior `result/` artifact):
   - **Pre-fix build available:** Run `bv-01-repro-*.yaml` on the unfixed build (or via `python3 maestro/common/run_suite.py --issue <issue-id> --platform <android|ios> --mode repro --screenshots all`). Confirm it **FAILS** at the exact bug assertion → record `baseline.status = "VERIFIED_FAIL"` + `before_evidence` screenshot/log.
   - **Only post-fix build available:** Record `baseline.status = "TICKET_EVIDENCE_ONLY"` (if ticket includes screenshot/video/stacktrace) or `"UNVERIFIED_NO_PREFIX_BUILD"`, and document explicitly in `baseline.notes` how `BV-01` confirms it exercises the exact triggering condition.

### Step 3 & 4 — Post-Fix Execution: Direct Fix, Variants & Targeted Regression

Pre-create workspace-contained directories:
- `maestro/<Platform>/_issues/<issue-id>/`
- `result/issues/<issue-id>/<run-id>/post-fix/<platform>/{screenshots,logs,digests}/`
- `e2e/token-usage/issues/<issue-id>/<run-id>/`

Dispatch according to Execution Mode:
- **Parallel Mode (Android + iOS):** Spawn **2 parallel subagents** (`Android Issue Verify` + `iOS Issue Verify`, `TypeName: "self"`) using [references/issue-subagent-prompts.md](references/issue-subagent-prompts.md). Stop calling tools and wait for both reports.
- **Single-Platform Mode (Android-only OR iOS-only):** **DO NOT spawn a subagent.** Execute directly on the main agent following the exact same contract in [references/issue-subagent-prompts.md](references/issue-subagent-prompts.md).

Execution order inside each platform:
1. **Direct Fix (`BV-01`) + Stability Gate:**
   - Run `bv-01-repro-*.yaml` on the fixed build and capture `screenshots/BV-01.png` + concrete `observed` behavior.
   - **If `BV-01` FAILS:** Verify accuracy (not overlay/selector), reproduce **2 consecutive times** from clean state (`repro_runs: 2`), and stop early → verdict `FIX_FAILED` (save tokens!).
   - **If `BV-01` PASSES and bug was crash/flaky/race (`flaky_or_crash: true`):** Run **2 consecutive clean passes** (`stopApp: true`) and record `stability_runs: 2`, `stability_passes: 2`.
2. **Bug Variants (`BV-02..BV-k`):**
   - Prove & freeze `maestro/<Platform>/_issues/<issue-id>/bv-02-<slug>.yaml` ... `bv-k-<slug>.yaml`, capture `screenshots/BV-XX.png` and `observed` text for every variant.
   - Any failing variant MUST pass the 2x Reproduction Gate (`repro_runs >= 2`).
3. **Targeted Regression (Blast Radius — 0-Token First!):**
   - Run existing frozen flows in affected features via `run_suite.py` (0 agent tokens!):
     ```bash
     python3 maestro/common/run_suite.py --feature <affected-feature> --platform <android|ios> --tag @P0 --screenshots fail
     ```
     *(or `--only TC-01,TC-04` for specific adjacent TCs).*
   - If no frozen flows exist for an affected downstream screen, run 1–2 lightweight smoke checks covering the adjacent flow + Tier 3 lifecycle check (`stopApp: true` persistence).
4. Write `result/issues/<issue-id>/<run-id>/post-fix/<platform>/issue-results.json` and `e2e/token-usage/issues/<issue-id>/<run-id>/<platform>.json`.

### Step 5 — Anti-Red-Flag Report, Parity Audit & Regression Lock-In (`🚦 Gate 2`)

1. Run the deterministic validator and Before/After report generator:
   ```bash
   python3 .agents/skills/verify-issue/scripts/build_bug_report.py \
     --issue <issue-id> \
     --plan e2e/issues/<issue-id>/ISSUE-VERIFY.md \
     --android result/issues/<issue-id>/<run-id>/post-fix/android/issue-results.json \
     --ios result/issues/<issue-id>/<run-id>/post-fix/ios/issue-results.json \
     --token-usage-dir e2e/token-usage/issues/<issue-id>/<run-id> \
     --out result/issues/<issue-id>/<run-id>/ISSUE-VERIFICATION-REPORT.md
   ```
   *(Omit `--android` or `--ios` in Single-Platform Mode.)*
   The script **hard-blocks** common QC Red Flags: missing baseline disclosure, missing `before_evidence` when claiming `VERIFIED_FAIL`, missing screenshots/`observed`, missing 2x repro on `FAIL`, missing 2x stability on crash/flaky `PASS`, or missing Variants / Targeted Regression without explicit justification.
2. **Cross-Platform Parity Audit (when both platforms ran):** Compare Android & iOS screenshots (`read_file`) and `observed` text on `BV-01` and variants to ensure the fix didn't introduce a new copy/layout/behavior divergence.
3. **Regression Lock-In (when verdict is `VERIFIED_FIXED` or `VERIFIED_FIXED_SOFT_BASELINE`):**
   - Propose (or execute on user approval) promoting `bv-01-repro-*.yaml` (and high-value variants) into the owning feature's permanent suite:
     - Append the scenario to `e2e/<feature>/<feature>.feature` tagged `@TC-NN @Regression @Issue-<issue-id>` (next sequential `@TC-NN`, never renumbering existing TCs), and validate with `validate_feature.py`.
     - Copy the frozen flow into `maestro/<Platform>/<feature>/tc-NN-<slug>.yaml` and validate with `validate-flow.py`.
   - Future releases can then guard against this bug at **0 tokens** via:
     ```bash
     python3 maestro/common/run_suite.py --feature <feature> --platform <android|ios> --tag @Regression
     ```
4. **Retro (Optional):** If an unexpected device/UI/process gotcha was discovered, append a 1-line candidate to `.agents/gotcha-candidates.md`.
5. Present the final Verdict, Before vs After evidence links, Variants & Regression summary, token usage, and Lock-in status.
