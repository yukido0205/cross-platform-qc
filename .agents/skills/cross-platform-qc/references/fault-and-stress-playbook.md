# Execution Modes, Concurrency Stress & Fault-Injection Playbook

Shared black-box guide for both **Android Parity QC** and **iOS Parity QC**. Because Maestro runs sequentially against a live backend by default, happy-path E2E alone misses async races and error states. Tag every `TC-xx` in `QC-TEST-PLAN.md` with an **Execution Mode** and handle gaps explicitly — never silently skip them.

## 1. Execution Modes

| Mode | Meaning | Valid Outcome |
| :--- | :--- | :--- |
| `E2E-Real` | Standard Maestro flow against the live/QA backend. | `PASS` / `FAIL` / `BLOCKED` |
| `E2E-Fault` | Error/resiliency flow using Tier 1 device network fault or Tier 2 existing QA/debug mock hook. | `PASS` / `FAIL` / `BLOCKED` |
| `E2E-Stress` | Rapid user interaction or lifecycle contention (double-tap, mid-flight interrupt, rapid switch). | `PASS` / `FAIL` / `BLOCKED` |
| `Unit-Test-Delegated` | Deterministic out-of-order async race or specific HTTP 4xx/5xx/corrupt-JSON payload that cannot be safely triggered in black-box E2E. | `BLOCKED` (with note: `Unit-Test-Delegated — verify in unit tests`) |

## 2. Concurrency & Interruption Stress (`E2E-Stress`)

1. **Double-submit / re-entrancy:** Fire rapid back-to-back taps (`repeat: { times: 3, commands: [tapOn: ...] }`) on submit, save, or refresh CTAs without waiting for idle. Assert no duplicate item/action and no crash.
2. **Mid-flight interruption:** Immediately navigate back, dismiss, or background/resume the app (`pressKey: Home` → `launchApp: { clearState: false }`) while a request is in flight. Assert no crash, no stale-state overwrite, and clean recovery.
3. **Rapid input / tab / filter switching:** Toggle filters, tabs, or search queries back-to-back before intermediate responses settle. Assert the UI reflects the **latest** selection only.
4. **Deterministic race boundary:** Out-of-order response ordering (Request A slower than Request B) is non-deterministic over real networks — mark `Unit-Test-Delegated` so engineering verifies it with controlled async unit tests.

## 3. Fault-Injection Tiers (`E2E-Fault`)

### Tier 1 — Device Network Faults
- **Android Emulator:** You may toggle connectivity (`adb shell svc wifi disable && adb shell svc data disable`) or inject delay/throttling (`adb emu network delay ...` / `adb emu network speed ...`) **only if** you always restore networking afterward (even on failure). Never leave an emulator offline.
- **iOS Simulator (Hard Limit):** iOS Simulators share the macOS host network and have no per-simulator `simctl` command to toggle Wi-Fi or inject packet delay without affecting the host Mac. Run live offline/throttle flows **only** if the user explicitly enabled Network Link Conditioner or a simulator-scoped proxy — and confirm teardown afterward.

### Tier 2 — Existing QA / Debug Hooks
If the installed debug build or `maestro/<Platform>/_shared/` already exposes a QA menu, mock toggle, or deep-link flag for offline / 4xx / 5xx / empty / dirty-payload states, use `_setup-<state>.yaml` and `_reset-<state>.yaml` helpers to prove those error TCs. Never edit app source code to add hooks.

### Tier 3 — Anti-Silent-Skip Escalation
If an error AC (offline, timeout, HTTP 500, 401 session expiry, malformed JSON) cannot be triggered safely by Tier 1 or Tier 2 on that platform:
- Keep the `TC-xx` row in `results.json` with `status: "BLOCKED"`.
- Record the exact gap in `notes` (e.g., `Unit-Test-Delegated: no simulator-scoped fault hook`).
- Never omit the TC or report an unqualified `PASS` when only happy-path ran.
- When reporting a run where core E2E passes but fault/race TCs are delegated, call out the **Coverage Gaps / Escalations** clearly in the final parity summary.
