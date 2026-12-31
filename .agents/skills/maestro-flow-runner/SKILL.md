---
name: maestro-flow-runner
description: >-
  Standalone black-box Maestro test runner skill for cross-platform-qc (Android & iOS).
  Runs frozen tc-NN-<slug>.yaml suites via maestro/common/run_suite.py (zero-token
  batch) or platform-specific suite runners under scripts/android/ and scripts/ios/
  with device isolation, overlay recovery, failure digests, and token tracking.
---

# Maestro Flow Runner (Standalone Black-Box QC — Android & iOS)

Self-contained execution skill for `cross-platform-qc`. Runs standalone against any Android or iOS app without reading application source code.

## Which Runner to Use

| Use Case | Command |
| :--- | :--- |
| **Quick feature parity / regression (0 tokens)** | `python3 maestro/common/run_suite.py --feature <feature> --platform <android\|ios> [--only TC-01,TC-02] [--tag @P0] [--repro-on-fail 2] [--screenshots all\|fail]` |
| **Issue verify / baseline repro (0 tokens)** | `python3 maestro/common/run_suite.py --issue <issue-id> --platform <android\|ios> [--mode verify\|repro] [--only BV-01] [--screenshots all]` |
| **Android full suite runner** (emulator mutex, overlay recovery, logcat digest) | `python3 .agents/skills/maestro-flow-runner/scripts/android/suite-runner.py <target> [options]` |
| **iOS full suite runner** (sim lease, Terminal monitor, overlay recovery, unified log digest) | `python3 .agents/skills/maestro-flow-runner/scripts/ios/suite-runner.py <target> [options]` |
| **Android layout/color check vs Figma (dp)** | `python3 .agents/skills/maestro-flow-runner/scripts/android/device.py [--device <serial>] check <spec.tsv>` |
| **iOS layout/color check vs Figma (pt)** | `python3 .agents/skills/maestro-flow-runner/scripts/ios/device.py [--device <UDID>] check <spec.tsv>` |
| **Maestro MCP layout-noise filter & 20-call circuit breaker** | `python3 .agents/skills/maestro-flow-runner/scripts/maestro-mcp-wrapper.py` |
| **Token usage tracker** | `python3 .agents/skills/maestro-flow-runner/scripts/token-usage.py <start\|report>` |
| **Sync / verify inherited Test Engine from twin Dev kits** | `python3 .agents/skills/maestro-flow-runner/scripts/sync_test_engine.py <--check\|--apply>` |

## Rules

1. **Frozen flows only**: If no `tc-*.yaml` (feature) or `bv-*.yaml` (issue) flows exist yet, stop and invoke `maestro-flow-author` (Prove-First via Maestro MCP) instead of writing blind YAML or tapping manually.
2. **Containment**: Write all results, screenshots, logs, digests, and token usage strictly inside `<WORKSPACE_ROOT>/` (`result/<feature>/<run-id>/<platform>/` or `result/issues/<issue-id>/<run-id>/`, and `e2e/token-usage/...`).
3. **1-Read Debug Budget**: On failure, read the single failure digest first (`debug/digest_*.md` or `result/<feature>/<run-id>/<platform>/logs/TC-XX.log`) before inspecting raw dumps or calling MCP.
   - `BLOCKED_BY_OVERLAY`: dismiss once via MCP, add a safe rule to `maestro/<Platform>/_shared/popups.json`, and re-run with `--resume --no-reset`.
   - `SELECTOR_NOT_FOUND`: fix selector from digest/live inspect and re-run only the failed TC.
   - `ASSERTION_FAILED` / `APP_CRASH`: **verify accuracy** against PRD/Figma (rule out stale selector/precondition), then **reproduce independently 2 consecutive times** from a clean app state (`run_suite.py` does this automatically via `--repro-on-fail 2`) before logging a defect using [issue-report-template.md](issue-report-template.md).
4. **Evidence & 2x Repro Required**: Every `TC-xx` in `results.json` must record `status` (`PASS` | `FAIL` | `BLOCKED`), concrete `observed` behavior/text, and a `screenshot` path. Every `FAIL` entry MUST also include `repro_runs` (`>= 2`) and `repro_failures` (`0..repro_runs`).

## References

- Android Figma spec guide: [references/design-spec-android.md](references/design-spec-android.md)
- iOS Figma spec guide: [references/design-spec-ios.md](references/design-spec-ios.md)
- Android Maestro reference: [references/maestro-flow-android.md](references/maestro-flow-android.md)
- iOS Maestro reference: [references/maestro-flow-ios.md](references/maestro-flow-ios.md)
- Issue template: [issue-report-template.md](issue-report-template.md)
