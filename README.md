# cross-platform-qc

Standalone black-box Cross-Platform Parity QC workspace for verifying Android vs iOS apps with [Maestro](https://maestro.mobile.dev/). Bundles three self-contained skills:

- **`cross-platform-qc`** — Orchestrates the 4-phase Shift-Left BDD & parity workflow (`DISCOVERY.md` → `<feature>.feature` → parallel Android/iOS execution → `LIVING-DOCS.md`, `PARITY-MATRIX.md` & defect reports; legacy `QC-TEST-PLAN.md` also supported).
- **`maestro-flow-author`** — Black-box Prove-First → Freeze-After Maestro flow authoring with static validation.
- **`maestro-flow-runner`** — Zero-token batch runner plus platform-specific Android/iOS suite runners, overlay recovery, failure digests, and token tracking.

All artifacts (flows, helpers, results, screenshots, logs, and token usage) are strictly contained inside this workspace.

## Prerequisites

- [Maestro CLI](https://docs.maestro.mobile.dev/getting-started/installing-maestro) (`maestro` in `PATH` or `~/.maestro/bin/maestro`)
- Python 3.9+
- **Android**: `adb` with a running emulator or connected device
- **iOS (macOS)**: Xcode Command Line Tools (`xcrun simctl`) with a booted iOS Simulator
- Target app pre-installed on each device (with a signed-in QA account if required by your test plan)

## Workflow Overview

```mermaid
flowchart LR
    P0["Phase 0: Discovery\ne2e/<feature>/DISCOVERY.md\n(Example Mapping + Glossary)"]
    P1["Phase 1: Formulation\ne2e/<feature>/<feature>.feature\n(Gherkin @TC-01..@TC-N + Linter)"]
    P2A["Phase 2a: Android Parity QC\nmaestro/Android/ | result/.../android/\ne2e/token-usage/.../android.json"]
    P2B["Phase 2b: iOS Parity QC\nmaestro/iOS/ | result/.../ios/\ne2e/token-usage/.../ios.json"]
    P3["Phase 3: Living Docs & Parity\nLIVING-DOCS.md | PARITY-MATRIX.md\ne2e/token-usage/.../summary.md | issues/<feature>/"]

    P0 --> P1
    P1 --> P2A
    P1 --> P2B
    P2A --> P3
    P2B --> P3
```

## Directory Structure

```text
cross-platform-qc/
├── AGENTS.md                                      # Workspace rules, containment & directory contract
├── .agents/skills/
│   ├── cross-platform-qc/                         # Orchestrator skill + templates + script
│   │   ├── SKILL.md
│   │   ├── references/
│   │   │   ├── discovery-template.md              # Phase 0: Three Amigos Example Mapping
│   │   │   ├── feature-template.feature           # Phase 1: Primary Gherkin BDD spec
│   │   │   ├── test-plan-template.md              # Legacy Markdown test plan template
│   │   │   ├── subagent-prompts.md
│   │   │   ├── parity-rubric.md
│   │   │   └── fault-and-stress-playbook.md       # E2E-Real / Fault / Stress / Unit-Test-Delegated
│   │   └── scripts/
│   │       ├── bdd_parser.py                      # Unified .feature + .md parser
│   │       ├── validate_feature.py                # Static Gherkin & black-box linter
│   │       └── build_parity_matrix.py             # PARITY-MATRIX.md + LIVING-DOCS.md + issues
│   ├── maestro-flow-author/                       # Standalone black-box Prove-First → Freeze-After
│   │   ├── SKILL.md
│   │   ├── references/ (maestro-flow-android.md, maestro-flow-ios.md)
│   │   ├── templates/ (_template.yaml, popups.json)
│   │   └── scripts/ (validate-flow.py, flow_portability.py, extract-acceptance.sh)
│   └── maestro-flow-runner/                       # Standalone Android & iOS runner scripts
│       ├── SKILL.md
│       ├── issue-report-template.md
│       ├── references/ (design-spec-*.md, maestro-flow-*.md)
│       └── scripts/ (maestro-mcp-wrapper.py, token-usage.py, android/, ios/)
├── e2e/
│   ├── token-usage/
│   │   └── <feature>/<run-id>/
│   │       ├── android.json                       # Android Parity QC token usage
│   │       ├── ios.json                           # iOS Parity QC token usage
│   │       └── summary.md                         # Combined token usage summary
│   └── <feature>/
│   │       ├── DISCOVERY.md                       # Phase 0: Example Mapping & Glossary (optional)
│   │       └── <feature>.feature                  # Phase 1: Single Source of Truth (or QC-TEST-PLAN.md)
├── maestro/
│   ├── common/                                    # Cross-platform shared helpers & run_suite.py
│   ├── Android/
│   │   ├── _shared/                               # Android popups.json, _nav/, _setup-*, _reset-*
│   │   └── <feature>/                             # Android Maestro flows (tc-XX-*.yaml)
│   └── iOS/
│       ├── _shared/                               # iOS popups.json, _nav/, _setup-*, _reset-*
│       └── <feature>/                             # iOS Maestro flows (tc-XX-*.yaml)
├── result/
│   └── <feature>/<run-id>/
│       ├── android/{results.json,screenshots/,logs/,digests/}
│       ├── ios/{results.json,screenshots/,logs/,digests/}
│       ├── LIVING-DOCS.md                         # Phase 3: Living Documentation by Rule & Scenario
│       └── PARITY-MATRIX.md                       # Phase 3: 1-to-1 Parity Matrix
└── issues/
    └── <feature>/                                 # Divergence & Both-Fail defect tickets
```

## Quick Start

Ask your coding agent inside this workspace:

- **Parallel (both platforms ready):**
  > "Run cross-platform parity QC for feature `<feature>` using PRD `<link/doc>` and Figma `<url>`, on Android device `<device-id>` and iOS device `<device-id>`."
- **Staged — Platform 1 first (no subagent spawned, shared `.feature` created once):**
  > "Run QC for feature `<feature>` on Android `<device-id>` first using PRD `<link/doc>` and Figma `<url>`."
- **Staged — Platform 2 later (no subagent spawned, reuses existing `e2e/<feature>/<feature>.feature` & pairs Parity Matrix):**
  > "Now verify feature `<feature>` on iOS `<device-id>` using the existing spec and complete the parity report with Android."

Re-run frozen flows directly in Terminal (0 agent tokens; failed flows are automatically reproduced 2x via `--repro-on-fail 2`):

```bash
# Validate a Gherkin BDD spec before sign-off (0 tokens)
python3 .agents/skills/cross-platform-qc/scripts/validate_feature.py e2e/<feature>/<feature>.feature

# Run all frozen flows or filter by BDD tag (e.g. @P0 smoke suite)
python3 maestro/common/run_suite.py \
  --feature <feature> \
  --platform android \
  --device <android-device-id> \
  --tag @P0 \
  --screenshots fail
```

### Re-verify an Issue After Fix (0 tokens)

Every defect ticket generated under `issues/<feature>/` includes a `### Quick Verify (0 tokens)` section with the exact command for that test case. Run a single TC (or comma-separated list) directly in Terminal without spending agent tokens:

```bash
# Single issue on Android
python3 maestro/common/run_suite.py --feature <feature> --platform android --only TC-02

# Single issue on iOS (capture screenshot even on pass)
python3 maestro/common/run_suite.py --feature <feature> --platform ios --only TC-02 --screenshots all

# Multiple TCs at once (add --dry-run to preview matched flows first)
python3 maestro/common/run_suite.py --feature <feature> --platform android --only TC-02,TC-07
```

Results, logs, and screenshots are saved to `result/<feature>/<run-id>/<platform>/`.

Build a Single-Platform report (Pending second platform) or complete the 1-to-1 Parity Matrix once both platform `results.json` files exist (same or different `<run-id>`s):

```bash
# Single-Platform (e.g. Android first — iOS Pending)
python3 .agents/skills/cross-platform-qc/scripts/build_parity_matrix.py \
  --plan e2e/<feature>/<feature>.feature \
  --android result/<feature>/<run-id-1>/android/results.json \
  --token-usage-dir e2e/token-usage/<feature>/<run-id-1> \
  --out result/<feature>/<run-id-1>/PARITY-MATRIX.md \
  --issues-dir issues/<feature>

# Full Parity (Parallel OR Staged Platform 2 pairing across different run IDs)
python3 .agents/skills/cross-platform-qc/scripts/build_parity_matrix.py \
  --plan e2e/<feature>/<feature>.feature \
  --android result/<feature>/<run-id-1>/android/results.json \
  --ios result/<feature>/<run-id-2>/ios/results.json \
  --token-usage-dir e2e/token-usage/<feature>/<run-id-2> \
  --out result/<feature>/<run-id-2>/PARITY-MATRIX.md \
  --issues-dir issues/<feature> \
  --overwrite-issues
```

## License

[MIT](LICENSE)
