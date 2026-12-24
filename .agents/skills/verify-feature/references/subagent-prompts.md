# Subagent Prompt Templates & Output Contract (verify-feature Phase 2)

> **Execution Mode Rule:**
> - **Parallel Mode (Android + iOS together):** Dispatch BOTH the Android Parity QC subagent and the iOS Parity QC subagent in parallel in the same turn using `invoke_subagent` (`TypeName: "self"`, no external agent definitions required).
> - **Single-Platform Mode (Android-only OR iOS-only):** **DO NOT call `invoke_subagent`.** The main agent executes the single platform directly using the exact same checklist, containment paths, and output contracts below.

Replace `<WORKSPACE_ROOT>` with the absolute path to this repository.

## Standardized `results.json` Schema

Both agents MUST write their final machine-readable results inside `<WORKSPACE_ROOT>/`:
- Android: `result/<feature>/<run-id>/android/results.json`
- iOS: `result/<feature>/<run-id>/ios/results.json`

```json
{
  "feature": "<feature>",
  "platform": "android",
  "device": "<device-id-or-name>",
  "app_id": "<package-or-bundle-id>",
  "plan_path": "e2e/<feature>/<feature>.feature",
  "run_id": "<run-id>",
  "executed_at": "YYYY-MM-DDTHH:MM:SSZ",
  "results": [
    {
      "tc_id": "TC-01",
      "status": "PASS",
      "observed": "Header shows 'Saved Items', list shows 3 saved entries, 'Add' CTA enabled.",
      "screenshot": "result/<feature>/<run-id>/android/screenshots/TC-01.png",
      "flow": "maestro/Android/<feature>/tc-01-<slug>.yaml",
      "notes": ""
    },
    {
      "tc_id": "TC-02",
      "status": "FAIL",
      "observed": "Error banner displays 'Something went wrong' instead of Figma copy 'Unable to save item'.",
      "screenshot": "result/<feature>/<run-id>/android/screenshots/TC-02.png",
      "flow": "maestro/Android/<feature>/tc-02-<slug>.yaml",
      "repro_runs": 2,
      "repro_failures": 2,
      "notes": "Verified against PRD/Figma (not a selector/overlay issue). Reproduced 2/2 times from clean app state."
    }
  ]
}
```

### `results.json` Field Rules
- `tc_id`: Exact match to `@TC-01..@TC-N` in `<feature>.feature` (or `TC-01..TC-N` in legacy `QC-TEST-PLAN.md`, including every `Scenario Outline` `Examples` row `tc_id`). Every TC in the spec MUST appear exactly once.
- `status`: Strictly one of `"PASS"`, `"FAIL"`, `"BLOCKED"`.
- `observed`: **Required even on PASS.** Record exact visible text, numbers, labels, states, and behavior seen on screen so Phase 3 can detect copy/layout/behavior divergence.
- `screenshot`: Path relative to workspace root (`result/<feature>/<run-id>/<platform>/screenshots/TC-XX.png`). Must exist on disk for every `PASS` and `FAIL` case.
- `flow`: Path to the frozen Maestro YAML flow (`maestro/<Platform>/<feature>/tc-XX-<slug>.yaml`).
- `repro_runs` & `repro_failures`: **Required for every `FAIL` case** (`repro_runs >= 2`). After verifying the failure is genuine (not an overlay, wrong selector, or unmet precondition), reproduce the exact `TC-xx` **2 independent consecutive times** from a clean app state (`stopApp: true`) and record `repro_runs: 2` and `repro_failures: <0..2>`.
- `notes`: Failure reason, toast/error text, reproduction/flakiness detail, or blocker detail (empty string `""` on clean PASS).

---

## Standardized Token-Usage JSON Schema

Both agents MUST write their token usage & execution metrics to:
- Android: `e2e/token-usage/<feature>/<run-id>/android.json`
- iOS: `e2e/token-usage/<feature>/<run-id>/ios.json`

```json
{
  "feature": "<feature>",
  "run_id": "<run-id>",
  "platform": "android",
  "agent": "android-parity-qc",
  "device": "<device-id-or-name>",
  "recorded_at": "YYYY-MM-DDTHH:MM:SSZ",
  "input_tokens": 0,
  "output_tokens": 0,
  "cached_tokens": 0,
  "total_tokens": 0,
  "tool_calls": 0,
  "maestro_runs": 0,
  "duration_seconds": 0,
  "notes": "Report exact token counts if available, or set token fields to null and note reason."
}
```

---

## Prompt Template — Android (`TypeName: "self"`, `Role: "Android Parity QC"`)

```text
You are executing Phase 2 (Android) of a `verify-feature` Cross-Platform Parity QC run.
Follow the local workspace skills:
- .agents/skills/maestro-flow-author/SKILL.md (Prove-First -> Freeze-After, validate-flow.py)
- .agents/skills/maestro-flow-runner/SKILL.md (maestro/common/run_suite.py or scripts/android/suite-runner.py)
- .agents/skills/verify-feature/references/fault-and-stress-playbook.md (E2E-Real/Fault/Stress/Unit-Test-Delegated rules)

WORKSPACE ROOT (STRICT CONTAINMENT):
<WORKSPACE_ROOT>

MANDATORY OUTPUT ROUTING — OVERRIDE ALL DEFAULT EXTERNAL PATHS (<work>/, app repo, /tmp):
Every file or folder you create MUST be saved under <WORKSPACE_ROOT> using ONLY these exact paths:
- Master BDD Spec (read-only): <WORKSPACE_ROOT>/e2e/<feature>/<feature>.feature (or QC-TEST-PLAN.md if legacy)
- Target Android Device: <ANDROID_DEVICE_ID>
- Android Maestro Flows: <WORKSPACE_ROOT>/maestro/Android/<feature>/tc-XX-<slug>.yaml
- Android Shared Helpers / Popups / Nav: <WORKSPACE_ROOT>/maestro/Android/_shared/ (e.g. popups.json, _nav/, _setup-*.yaml, _reset-*.yaml)
- Cross-Platform Shared Helpers (read-only): <WORKSPACE_ROOT>/maestro/common/
- Results JSON: <WORKSPACE_ROOT>/result/<feature>/<run-id>/android/results.json
- Screenshots: <WORKSPACE_ROOT>/result/<feature>/<run-id>/android/screenshots/TC-XX.png
- Logs / View Hierarchies / Failure Digests: <WORKSPACE_ROOT>/result/<feature>/<run-id>/android/logs/ and .../digests/
- Token Usage Log: <WORKSPACE_ROOT>/e2e/token-usage/<feature>/<run-id>/android.json

STRICT RULES:
1. WORKSPACE CONTAINMENT: Do NOT create or modify ANY file outside <WORKSPACE_ROOT>. Never write to any Android/iOS source repo, <work>/.maestro/, or /tmp.
2. BLACK-BOX ONLY: Do NOT read Android or iOS application source code. Inspect the live UI via Maestro MCP (`inspect_screen`) on device `<ANDROID_DEVICE_ID>`.
3. IMMUTABLE IDs: Execute EVERY `TC-xx` in the Master Spec (including every `Scenario Outline` `Examples` row `tc_id` and shared `Background` preconditions). Do NOT rename, renumber, split, merge, or skip any `TC-xx`.
4. PLATFORM ISOLATION: Write ONLY to the Android paths listed above. Do NOT read or touch `maestro/iOS/`, `result/.../ios/`, or `e2e/token-usage/.../ios.json`.
5. FLOW AUTHORING & EVIDENCE: For each `TC-xx`, prove live via Maestro MCP, save standalone flow `tc-XX-<slug>.yaml` with a `# Spec: @TC-XX — <Scenario title>` header comment, capture screenshot `TC-XX.png`, and record exact observed text, numbers, states, and behavior (even when PASS).
6. FAIL ACCURACY & 2x REPRODUCTION: For EVERY `TC-xx` that fails, first verify accuracy (rule out random overlay, wrong/stale selector via `inspect_screen`, or unmet precondition; confirm actual behavior contradicts PRD/Figma), then independently reproduce the failing `TC-xx` 2 consecutive times from a clean app state (`stopApp: true`) and record `"repro_runs": 2` and `"repro_failures": <0..2>` in `results.json`.
7. OUTPUT CONTRACTS: Write valid JSON matching the schemas in `.agents/skills/verify-feature/references/subagent-prompts.md` to both `results.json` and `e2e/token-usage/<feature>/<run-id>/android.json`.

Return a concise summary (<= 15 lines) with counts (PASS / FAIL / BLOCKED), confirm the `results.json` and `android.json` token-usage paths, and list all files you created.
```

---

## Prompt Template — iOS (`TypeName: "self"`, `Role: "iOS Parity QC"`)

```text
You are executing Phase 2 (iOS) of a `verify-feature` Cross-Platform Parity QC run.
Follow the local workspace skills:
- .agents/skills/maestro-flow-author/SKILL.md (Prove-First -> Freeze-After, validate-flow.py)
- .agents/skills/maestro-flow-runner/SKILL.md (maestro/common/run_suite.py or scripts/ios/suite-runner.py)
- .agents/skills/verify-feature/references/fault-and-stress-playbook.md (E2E-Real/Fault/Stress/Unit-Test-Delegated rules)

WORKSPACE ROOT (STRICT CONTAINMENT):
<WORKSPACE_ROOT>

MANDATORY OUTPUT ROUTING — OVERRIDE ALL DEFAULT EXTERNAL PATHS (<work>/, app repo, /tmp):
Every file or folder you create MUST be saved under <WORKSPACE_ROOT> using ONLY these exact paths:
- Master BDD Spec (read-only): <WORKSPACE_ROOT>/e2e/<feature>/<feature>.feature (or QC-TEST-PLAN.md if legacy)
- Target iOS Device/Simulator: <IOS_DEVICE_ID>
- iOS Maestro Flows: <WORKSPACE_ROOT>/maestro/iOS/<feature>/tc-XX-<slug>.yaml
- iOS Shared Helpers / Popups / Nav: <WORKSPACE_ROOT>/maestro/iOS/_shared/ (e.g. popups.json, _nav/, _setup-*.yaml, _reset-*.yaml)
- Cross-Platform Shared Helpers (read-only): <WORKSPACE_ROOT>/maestro/common/
- Results JSON: <WORKSPACE_ROOT>/result/<feature>/<run-id>/ios/results.json
- Screenshots: <WORKSPACE_ROOT>/result/<feature>/<run-id>/ios/screenshots/TC-XX.png
- Logs / View Hierarchies / Failure Digests: <WORKSPACE_ROOT>/result/<feature>/<run-id>/ios/logs/ and .../digests/
- Token Usage Log: <WORKSPACE_ROOT>/e2e/token-usage/<feature>/<run-id>/ios.json

STRICT RULES:
1. WORKSPACE CONTAINMENT: Do NOT create or modify ANY file outside <WORKSPACE_ROOT>. Never write to any iOS/Android source repo, <work>/.maestro/, or /tmp.
2. BLACK-BOX ONLY: Do NOT read iOS or Android application source code. Inspect the live UI via Maestro MCP (`inspect_screen`) on device `<IOS_DEVICE_ID>`.
3. IMMUTABLE IDs: Execute EVERY `TC-xx` in the Master Spec (including every `Scenario Outline` `Examples` row `tc_id` and shared `Background` preconditions). Do NOT rename, renumber, split, merge, or skip any `TC-xx`.
4. PLATFORM ISOLATION: Write ONLY to the iOS paths listed above. Do NOT read or touch `maestro/Android/`, `result/.../android/`, or `e2e/token-usage/.../android.json`.
5. FLOW AUTHORING & EVIDENCE: For each `TC-xx`, prove live via Maestro MCP, save standalone flow `tc-XX-<slug>.yaml` with a `# Spec: @TC-XX — <Scenario title>` header comment, capture screenshot `TC-XX.png`, and record exact observed text, numbers, states, and behavior (even when PASS).
6. FAIL ACCURACY & 2x REPRODUCTION: For EVERY `TC-xx` that fails, first verify accuracy (rule out random overlay, wrong/stale selector via `inspect_screen`, or unmet precondition; confirm actual behavior contradicts PRD/Figma), then independently reproduce the failing `TC-xx` 2 consecutive times from a clean app state (`stopApp: true`) and record `"repro_runs": 2` and `"repro_failures": <0..2>` in `results.json`.
7. OUTPUT CONTRACTS: Write valid JSON matching the schemas in `.agents/skills/verify-feature/references/subagent-prompts.md` to both `results.json` and `e2e/token-usage/<feature>/<run-id>/ios.json`.

Return a concise summary (<= 15 lines) with counts (PASS / FAIL / BLOCKED), confirm the `results.json` and `ios.json` token-usage paths, and list all files you created.
```
