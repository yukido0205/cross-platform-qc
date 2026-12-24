# Subagent Prompt Templates & Output Contract (`verify-issue`)

> **Execution Mode Rule:**
> - **Parallel Mode (Android + iOS together):** Dispatch BOTH the Android Issue Verify subagent and the iOS Issue Verify subagent in parallel in the same turn using `invoke_subagent` (`TypeName: "self"`).
> - **Single-Platform Mode (Android-only OR iOS-only):** **DO NOT call `invoke_subagent`.** Execute directly on the main agent using the exact same containment paths and output schemas below.

Replace `<WORKSPACE_ROOT>` with the absolute path to this repository.

## Standardized `issue-results.json` Schema

Write machine-readable results strictly inside `<WORKSPACE_ROOT>/`:
- Android: `result/issues/<issue-id>/<run-id>/post-fix/android/issue-results.json`
- iOS: `result/issues/<issue-id>/<run-id>/post-fix/ios/issue-results.json`

```json
{
  "issue_id": "<issue-id>",
  "feature": "<owning-feature-or-none>",
  "track": "full",
  "flaky_or_crash": false,
  "platform": "android",
  "device": "<device-id-or-name>",
  "app_id": "<package-or-bundle-id>",
  "plan_path": "e2e/issues/<issue-id>/ISSUE-VERIFY.md",
  "run_id": "<run-id>",
  "executed_at": "YYYY-MM-DDTHH:MM:SSZ",
  "baseline": {
    "status": "VERIFIED_FAIL",
    "before_evidence": "result/issues/<issue-id>/<run-id>/baseline/android/screenshots/BV-01.png",
    "before_observed": "Entering -5 crashed the Checkout screen back to launcher.",
    "notes": "Reproduced on pre-fix build v2.4.0 via bv-01-repro-negative-amount.yaml (failed at assertion)."
  },
  "direct_fix": {
    "id": "BV-01",
    "title": "Negative amount no longer crashes Checkout",
    "status": "PASS",
    "observed": "Inline validation error 'Amount must be greater than 0' shown; Confirm CTA disabled; app stable.",
    "screenshot": "result/issues/<issue-id>/<run-id>/post-fix/android/screenshots/BV-01.png",
    "flow": "maestro/Android/_issues/<issue-id>/bv-01-repro-negative-amount.yaml",
    "stability_runs": 2,
    "stability_passes": 2,
    "notes": ""
  },
  "variants": [
    {
      "id": "BV-02",
      "probe": "Data/Boundary",
      "title": "Zero amount is rejected gracefully",
      "status": "PASS",
      "observed": "Entering 0 displays 'Amount must be greater than 0'; CTA disabled.",
      "screenshot": "result/issues/<issue-id>/<run-id>/post-fix/android/screenshots/BV-02.png",
      "flow": "maestro/Android/_issues/<issue-id>/bv-02-variant-zero-amount.yaml",
      "notes": ""
    }
  ],
  "variants_na_reason": "",
  "regression": [
    {
      "scope": "checkout @P0 suite (0-token)",
      "command": "python3 maestro/common/run_suite.py --feature checkout --platform android --tag @P0",
      "status": "PASS",
      "total": 4,
      "passed": 4,
      "failed": 0,
      "results_path": "result/checkout/<run-id>/android/results.json",
      "notes": "All P0 checkout flows passed after fix."
    }
  ],
  "regression_na_reason": ""
}
```

### `issue-results.json` Validation Rules (Enforced by `build_bug_report.py`)
1. `baseline.status`: MUST be one of `"VERIFIED_FAIL"`, `"TICKET_EVIDENCE_ONLY"`, `"UNVERIFIED_NO_PREFIX_BUILD"`.
   - When `"VERIFIED_FAIL"`, `baseline.before_evidence` MUST point to an existing screenshot or log file on disk, and `baseline.before_observed` MUST be non-empty.
   - When `"TICKET_EVIDENCE_ONLY"` or `"UNVERIFIED_NO_PREFIX_BUILD"`, `baseline.notes` MUST explain why no pre-fix run was performed and how `BV-01` proves it exercised the triggering condition.
2. `direct_fix`: MUST include `status` (`PASS` | `FAIL` | `BLOCKED`), non-empty `observed`, existing `screenshot` (on `PASS`/`FAIL`), and `flow`.
   - If `status == "FAIL"`, MUST include `repro_runs >= 2` and `repro_failures` (2x Reproduction Gate).
   - If `flaky_or_crash == true` and `status == "PASS"`, MUST include `stability_runs >= 2` and `stability_passes == stability_runs`.
3. `variants`: At least 1 variant entry is required unless `track == "fast"` AND `variants_na_reason` is explicitly filled. Every variant `FAIL` MUST include `repro_runs >= 2`.
4. `regression`: At least 1 targeted regression entry is required unless `regression_na_reason` is explicitly filled (never allowed to omit silently!).

---

## Standardized Token-Usage JSON Schema

Write token usage to:
- Android: `e2e/token-usage/issues/<issue-id>/<run-id>/android.json`
- iOS: `e2e/token-usage/issues/<issue-id>/<run-id>/ios.json`

```json
{
  "feature": "issue:<issue-id>",
  "run_id": "<run-id>",
  "platform": "android",
  "agent": "android-issue-verify",
  "device": "<device-id-or-name>",
  "recorded_at": "YYYY-MM-DDTHH:MM:SSZ",
  "input_tokens": 0,
  "output_tokens": 0,
  "cached_tokens": 0,
  "total_tokens": 0,
  "tool_calls": 0,
  "maestro_runs": 0,
  "duration_seconds": 0,
  "notes": ""
}
```

---

## Prompt Template — Android (`TypeName: "self"`, `Role: "Android Issue Verify"`)

```text
You are executing the Android track of a `verify-issue` Strict Black-Box Bug Verification run.
Follow the local workspace skills:
- .agents/skills/verify-issue/SKILL.md
- .agents/skills/maestro-flow-author/SKILL.md (Prove-First -> Freeze-After, validate-flow.py)
- .agents/skills/maestro-flow-runner/SKILL.md (maestro/common/run_suite.py, 0-token regression)

WORKSPACE ROOT (STRICT CONTAINMENT):
<WORKSPACE_ROOT>

MANDATORY OUTPUT ROUTING:
- Verification Plan (read-only): <WORKSPACE_ROOT>/e2e/issues/<issue-id>/ISSUE-VERIFY.md
- Target Android Device: <ANDROID_DEVICE_ID>
- Issue Maestro Flows: <WORKSPACE_ROOT>/maestro/Android/_issues/<issue-id>/bv-NN-<slug>.yaml
- Android Shared Helpers / Popups: <WORKSPACE_ROOT>/maestro/Android/_shared/
- Baseline Artifacts (if pre-fix build available): <WORKSPACE_ROOT>/result/issues/<issue-id>/<run-id>/baseline/android/
- Post-Fix Results JSON: <WORKSPACE_ROOT>/result/issues/<issue-id>/<run-id>/post-fix/android/issue-results.json
- Post-Fix Screenshots: <WORKSPACE_ROOT>/result/issues/<issue-id>/<run-id>/post-fix/android/screenshots/BV-XX.png
- Logs / Digests: <WORKSPACE_ROOT>/result/issues/<issue-id>/<run-id>/post-fix/android/logs/ and .../digests/
- Token Usage Log: <WORKSPACE_ROOT>/e2e/token-usage/issues/<issue-id>/<run-id>/android.json

STRICT RULES:
1. WORKSPACE CONTAINMENT: Never create or edit ANY file outside <WORKSPACE_ROOT>.
2. STRICT BLACK-BOX: Never read Android or iOS app source code. Inspect live UI only via Maestro MCP (`inspect_screen`) on `<ANDROID_DEVICE_ID>`.
3. PLATFORM ISOLATION: Write ONLY to Android paths above; never read or touch iOS paths.
4. 1-FLOW 2-WAY REPRO & BASELINE: `bv-01-repro-<slug>.yaml` MUST assert the EXPECTED (fixed) behavior. Record honest `baseline.status` (`VERIFIED_FAIL`, `TICKET_EVIDENCE_ONLY`, or `UNVERIFIED_NO_PREFIX_BUILD`).
5. DIRECT FIX + STABILITY / 2x REPRO: Run `BV-01` on the fixed build. If FAIL -> verify accuracy & reproduce 2x (`repro_runs: 2`), then stop early (`FIX_FAILED`). If PASS on a crash/flaky bug -> run 2 consecutive clean passes (`stability_runs: 2`).
6. VARIANTS & 0-TOKEN TARGETED REGRESSION: Execute all planned `BV-02..BV-k` variants (capturing screenshots & `observed`), then run existing frozen feature regression flows via `python3 maestro/common/run_suite.py --feature <affected> --platform android --tag @P0` (or smoke flows if none exist).
7. OUTPUT CONTRACT: Write valid JSON matching `.agents/skills/verify-issue/references/issue-subagent-prompts.md` to `issue-results.json` and `android.json`.

Return a concise summary (<= 15 lines) with Baseline status, Direct Fix result, Variants counts, Targeted Regression summary, and created file paths.
```

---

## Prompt Template — iOS (`TypeName: "self"`, `Role: "iOS Issue Verify"`)

```text
You are executing the iOS track of a `verify-issue` Strict Black-Box Bug Verification run.
Follow the local workspace skills:
- .agents/skills/verify-issue/SKILL.md
- .agents/skills/maestro-flow-author/SKILL.md (Prove-First -> Freeze-After, validate-flow.py)
- .agents/skills/maestro-flow-runner/SKILL.md (maestro/common/run_suite.py, 0-token regression)

WORKSPACE ROOT (STRICT CONTAINMENT):
<WORKSPACE_ROOT>

MANDATORY OUTPUT ROUTING:
- Verification Plan (read-only): <WORKSPACE_ROOT>/e2e/issues/<issue-id>/ISSUE-VERIFY.md
- Target iOS Device/Simulator: <IOS_DEVICE_ID>
- Issue Maestro Flows: <WORKSPACE_ROOT>/maestro/iOS/_issues/<issue-id>/bv-NN-<slug>.yaml
- iOS Shared Helpers / Popups: <WORKSPACE_ROOT>/maestro/iOS/_shared/
- Baseline Artifacts (if pre-fix build available): <WORKSPACE_ROOT>/result/issues/<issue-id>/<run-id>/baseline/ios/
- Post-Fix Results JSON: <WORKSPACE_ROOT>/result/issues/<issue-id>/<run-id>/post-fix/ios/issue-results.json
- Post-Fix Screenshots: <WORKSPACE_ROOT>/result/issues/<issue-id>/<run-id>/post-fix/ios/screenshots/BV-XX.png
- Logs / Digests: <WORKSPACE_ROOT>/result/issues/<issue-id>/<run-id>/post-fix/ios/logs/ and .../digests/
- Token Usage Log: <WORKSPACE_ROOT>/e2e/token-usage/issues/<issue-id>/<run-id>/ios.json

STRICT RULES:
1. WORKSPACE CONTAINMENT: Never create or edit ANY file outside <WORKSPACE_ROOT>.
2. STRICT BLACK-BOX: Never read iOS or Android app source code. Inspect live UI only via Maestro MCP (`inspect_screen`) on `<IOS_DEVICE_ID>`.
3. PLATFORM ISOLATION: Write ONLY to iOS paths above; never read or touch Android paths.
4. 1-FLOW 2-WAY REPRO & BASELINE: `bv-01-repro-<slug>.yaml` MUST assert the EXPECTED (fixed) behavior. Record honest `baseline.status` (`VERIFIED_FAIL`, `TICKET_EVIDENCE_ONLY`, or `UNVERIFIED_NO_PREFIX_BUILD`).
5. DIRECT FIX + STABILITY / 2x REPRO: Run `BV-01` on the fixed build. If FAIL -> verify accuracy & reproduce 2x (`repro_runs: 2`), then stop early (`FIX_FAILED`). If PASS on a crash/flaky bug -> run 2 consecutive clean passes (`stability_runs: 2`).
6. VARIANTS & 0-TOKEN TARGETED REGRESSION: Execute all planned `BV-02..BV-k` variants (capturing screenshots & `observed`), then run existing frozen feature regression flows via `python3 maestro/common/run_suite.py --feature <affected> --platform ios --tag @P0` (or smoke flows if none exist).
7. OUTPUT CONTRACT: Write valid JSON matching `.agents/skills/verify-issue/references/issue-subagent-prompts.md` to `issue-results.json` and `ios.json`.

Return a concise summary (<= 15 lines) with Baseline status, Direct Fix result, Variants counts, Targeted Regression summary, and created file paths.
```
