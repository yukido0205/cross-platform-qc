---
name: maestro-flow-author
description: >-
  Standalone black-box Maestro authoring skill for `verify-feature` and `verify-issue` (Android & iOS).
  Proves test cases live via Maestro MCP (inspect_screen + run) without reading
  app source code, records random overlays in maestro/<Platform>/_shared/popups.json,
  freezes standalone tc-NN-<slug>.yaml / bv-NN-<slug>.yaml flows, and validates them statically.
---

# Maestro Flow Author (Standalone Black-Box QC — Android & iOS)

Self-contained Prove-First, Freeze-After authoring workflow for `cross-platform-qc`. Works standalone with **zero** application source code access.

## Workspace Layout

```text
maestro/
├── common/                        # Cross-platform helpers & run_suite.py
├── Android/
│   ├── _shared/                   # popups.json, _nav/, _setup-*.yaml, _reset-*.yaml
│   ├── _issues/<issue-id>/        # verify-issue flows (bv-01-repro-*.yaml, bv-02-variant-*.yaml)
│   └── <feature>/                 # verify-feature flows (tc-01-<slug>.yaml, ...)
└── iOS/
    ├── _shared/                   # popups.json, _nav/, _setup-*.yaml, _reset-*.yaml
    ├── _issues/<issue-id>/        # verify-issue flows (bv-01-repro-*.yaml, bv-02-variant-*.yaml)
    └── <feature>/                 # verify-feature flows (tc-01-<slug>.yaml, ...)
```

- Feature flow filenames: `tc-NN-<slug>.yaml` (matches immutable `@TC-NN` IDs in `e2e/<feature>/<feature>.feature`).
- Issue/Bug flow filenames: `bv-NN-<slug>.yaml` (matches `BV-01` repro + `BV-02..BV-k` variants in `e2e/issues/<issue-id>/ISSUE-VERIFY.md`). `ac-NN-<slug>.yaml` is also accepted by `validate-flow.py`.
- Helper filenames: start with `_` (`_nav-*.yaml`, `_setup-*.yaml`, `_reset-*.yaml`).

## Workflow (Prove-First → Freeze-After)

1. **Extract Test Cases & Preconditions**
   ```bash
   .agents/skills/maestro-flow-author/scripts/extract-acceptance.sh e2e/<feature>/QC-TEST-PLAN.md
   ```
   - Classify each TC's preconditions: UI state (normalize inside flow), seeded QA data (`# Account Requirement:`), and mutated persisted state (`onFlowComplete` `_reset-*`).
   - Glob `maestro/<Platform>/_shared/` first and reuse existing helpers.
   - Run `mcp__maestro__list_devices` and target the explicit `device_id`.

2. **Prove Live via Maestro MCP (Black-Box Only)**
   - **Never** read app source code.
   - Call `mcp__maestro__inspect_screen` at most once per newly visited screen to discover runtime `id` / `text` / `accessibilityText` / `value` selectors.
   - Tip: configure your MCP client to use `python3 .agents/skills/maestro-flow-runner/scripts/maestro-mcp-wrapper.py` to strip pure layout containers for both Android and iOS.
   - Batch an entire TC's steps + assertions into one `mcp__maestro__run` call.
   - When an unexpected overlay/popup appears, dismiss it AND record a specific rule in `maestro/<Platform>/_shared/popups.json` (see `templates/popups.json`).
     - Android: `id` / `text` / `content_desc`; actions `tap` or `back`.
     - iOS: `id` / `text` (matches text, accessibilityText, value); actions `tap` only (iOS has no Back key).

3. **Freeze Standalone YAML Flows**
   - Write passing flows to `maestro/<Platform>/<feature>/tc-NN-<slug>.yaml` using `templates/_template.yaml`.
   - Start each flow with `launchApp: { clearState: false, stopApp: true }` + `_nav`/`_setup` helpers so any flow can run standalone.
   - Never hardcode account-specific runtime values (emails, phone numbers, dynamic IDs); use structural selectors, `copyTextFrom`, or regex.
   - Never use coordinate taps (`point:`).

4. **Validate Statically**
   ```bash
   python3 .agents/skills/maestro-flow-author/scripts/validate-flow.py maestro/Android/<feature>/
   python3 .agents/skills/maestro-flow-author/scripts/validate-flow.py maestro/iOS/<feature>/
   ```
   Checks naming, coordinate-tap ban, assertions, standalone preconditions, `runFlow` target existence, account portability warnings, and `popups.json` rule safety.

## References

- Android Maestro patterns: [references/maestro-flow-android.md](references/maestro-flow-android.md)
- iOS Maestro patterns: [references/maestro-flow-ios.md](references/maestro-flow-ios.md)
