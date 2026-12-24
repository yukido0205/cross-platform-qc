# cross-platform-qc

Standalone **strict black-box** Cross-Platform QC workspace (Android vs iOS) powered by [Maestro](https://maestro.mobile.dev/), cleanly split into **two specialized workflows** sharing one Maestro engine and a `<20ms` mechanical PreToolUse guard:

- **`verify-feature`** *(Check New Feature — Compare & Break)*: Shift-Left BDD & Cross-Platform Parity workflow (`DISCOVERY.md` + optional `FIGMA-CACHE.md` + Slice-by-Slice authoring → `<feature>.feature` with `@AC-xx` & UI State Matrix → parallel or staged Android/iOS execution → `LIVING-DOCS.md` with AC Coverage Map, `PARITY-MATRIX.md`, visual audit & defect tickets).
- **`verify-issue`** *(Verify Bug / Issue Fix — Investigate & Lock-In)*: Strict black-box 5-step bug verification workflow (Intake & Fix-Shape Probes → Baseline Confirmation `FAIL → PASS` or explicit `SOFT_BASELINE` → Direct Fix + 2x Stability Check → Bug Variants → 0-token Targeted Regression around Blast Radius → `ISSUE-VERIFICATION-REPORT.md` & `@Regression` Lock-In).
- **`maestro-flow-author`** — Shared black-box Prove-First → Freeze-After Maestro flow authoring (`tc-NN-*.yaml` & `bv-NN-*.yaml`) with static validation.
- **`maestro-flow-runner`** — Shared zero-token batch runner (`run_suite.py`) plus platform-specific Android/iOS suite runners, overlay recovery, failure digests, and token tracking.
- **PreToolUse Mechanical Guard** (`.agents/hooks/pre-tool-guard.py`, `<20ms`, 0 tokens) — Automatically enforces workspace containment, strict black-box discipline (blocks reading app source code outside the workspace), Maestro YAML static gates (`tc-NN-*` / `bv-NN-*` naming, no `point:` taps, required assertions), and command safety (blocks raw `maestro test` and `adb uiautomator dump`).

All artifacts (flows, helpers, results, screenshots, logs, and token usage) are strictly contained inside this workspace.

## Prerequisites

- [Maestro CLI](https://docs.maestro.mobile.dev/getting-started/installing-maestro) (`maestro` in `PATH` or `~/.maestro/bin/maestro`)
- Python 3.9+
- **Android**: `adb` with a running emulator or connected device
- **iOS (macOS)**: Xcode Command Line Tools (`xcrun simctl`) with a booted iOS Simulator
- Target app pre-installed on each device (with a signed-in QA account if required)

## Two Workflows at a Glance

```mermaid
flowchart TD
    REQ["QC Request"]
    REQ -->|"New Feature / Epic (PRD + Figma)"| VF["verify-feature\nCompare & Break"]
    REQ -->|"Bug Fix / Defect / issues/*.md"| VI["verify-issue\nInvestigate & Lock-In"]

    VF --> VF1["Phase 0-1: Lean Discovery\nScreen Map + State Matrix + Edge Cases\n-> e2e/<feature>/<feature>.feature"]
    VF1 --> VF2["Phase 2: Parallel / Staged Maestro\nAndroid & iOS (2x Repro on FAIL)"]
    VF2 --> VF3["Phase 3: AC Coverage Map +\nLIVING-DOCS + PARITY-MATRIX + issues/"]

    VI --> VI1["Step 1-2: Intake (Fast/Full Track)\n+ Baseline Gate (1-Flow Fail -> Pass)"]
    VI1 --> VI2["Step 3-4: Direct Fix (+2x Stability)\n+ Fix-Shape Variants + 0-Token Regression"]
    VI2 --> VI3["Step 5: ISSUE-VERIFICATION-REPORT\n(Before vs After) + @Regression Lock-In"]
```

| Dimension | `verify-feature` (New Feature) | `verify-issue` (Bug / Issue Fix) |
| :--- | :--- | :--- |
| **Core Mindset** | Compare against PRD/Figma & try to break it | Prove `FAIL → PASS`, hunt variants, guard blast radius & lock in |
| **Inputs** | PRD, Figma (+ optional Dev `PLAN.md` §§ 1–3 only) | Bug ticket / `issues/<feature>/ISSUE-*.md` + optional user/dev behavioral root-cause & blast-radius summary |
| **Spec / State** | `e2e/<feature>/DISCOVERY.md` + `<feature>.feature` (+ optional `FIGMA-CACHE.md`) | `e2e/issues/<issue-id>/ISSUE-VERIFY.md` (single resumable state file) |
| **Flows** | `maestro/<Platform>/<feature>/tc-NN-<slug>.yaml` | `maestro/<Platform>/_issues/<issue-id>/bv-NN-<slug>.yaml` |
| **Key Evidence** | AC Coverage Map + State Matrix (`Loading/Content/Empty/Error`) + 1-to-1 Parity Matrix + Visual Audit | Before vs. After proof (`VERIFIED_FAIL` or disclosed `SOFT_BASELINE`) + Variants Matrix + Targeted Regression |
| **Report** | `result/<feature>/<run-id>/PARITY-MATRIX.md` & `LIVING-DOCS.md` | `result/issues/<issue-id>/<run-id>/ISSUE-VERIFICATION-REPORT.md` |

## Directory Structure

```text
cross-platform-qc/
├── AGENTS.md                                      # Workspace rules, routing, containment & contract
├── .agents/
│   ├── hooks.json                                 # Antigravity PreToolUse hook registration
│   ├── hooks/pre-tool-guard.py                    # <20ms 0-token mechanical QC guardrails
│   └── skills/
│       ├── verify-feature/                        # New Feature BDD + Parity orchestrator
│       │   ├── SKILL.md
│       │   ├── references/ (discovery-template.md, edge-case-checklist.md, feature-template.feature, ...)
│       │   └── scripts/ (bdd_parser.py, validate_feature.py, build_parity_matrix.py)
│       ├── verify-issue/                          # Bug Fix Verification & Lock-In orchestrator
│       │   ├── SKILL.md
│       │   ├── references/ (issue-verify-template.md, issue-subagent-prompts.md)
│       │   └── scripts/ (build_bug_report.py)
│       ├── maestro-flow-author/                   # Shared Prove-First -> Freeze-After authoring
│       └── maestro-flow-runner/                   # Shared Android & iOS suite runners + MCP wrapper
├── e2e/
│   ├── <feature>/                                 # DISCOVERY.md, optional FIGMA-CACHE.md, <feature>.feature
│   ├── issues/<issue-id>/                         # ISSUE-VERIFY.md (resumable verify-issue state)
│   └── token-usage/                               # <feature>/<run-id>/ & issues/<issue-id>/<run-id>/
├── maestro/
│   ├── common/run_suite.py                        # 0-token batch runner (--feature / --issue / --mode)
│   ├── Android/{_shared/, _issues/, <feature>/}
│   └── iOS/{_shared/, _issues/, <feature>/}
├── result/
│   ├── <feature>/<run-id>/                        # android/, ios/, LIVING-DOCS.md, PARITY-MATRIX.md
│   └── issues/<issue-id>/<run-id>/                # baseline/, post-fix/, ISSUE-VERIFICATION-REPORT.md
└── issues/<feature>/                              # Defect & Platform Divergence tickets
```

## Quick Start

### 1. Check a New Feature (`verify-feature`)
- **Parallel (both platforms ready):**
  > "Use `verify-feature` for feature `<feature>` using PRD `<link/doc>` and Figma `<url>`, on Android `<device-id>` and iOS `<device-id>`."
- **Staged — Platform 1 first (no subagent spawned, shared `.feature` created once):**
  > "Use `verify-feature` for `<feature>` on Android `<device-id>` first using PRD `<link/doc>` and Figma `<url>`."
- **Staged — Platform 2 later (reuses frozen `.feature` verbatim & pairs Parity Matrix):**
  > "Use `verify-feature` to verify `<feature>` on iOS `<device-id>` using the existing spec and complete the parity report with Android."

### 2. Verify a Bug Fix (`verify-issue`)
- **From an existing QC defect ticket:**
  > "Use `verify-issue` to verify `issues/checkout/ISSUE-TC-03-expired-promo.md` on Android `<device-id>` and iOS `<device-id>`. Dev summary: fixed promo validation guard on Checkout and Cart screens."
- **From an external Jira/Linear bug ticket:**
  > "Use `verify-issue` for `app-8092` (crash when entering negative amount on Checkout). Track: Full. Root cause summary: added input guard & state reset. Affected screens: Checkout, Wallet. Verify on Android `<device-id>`."

### 3. Zero-Token CLI Commands

```bash
# Validate a Gherkin BDD spec (0 tokens; add --require-ac to enforce @AC-xx traceability)
python3 .agents/skills/verify-feature/scripts/validate_feature.py e2e/<feature>/<feature>.feature

# Run frozen feature flows by tag (e.g. @P0 smoke or @Regression locked-in bugs)
python3 maestro/common/run_suite.py --feature <feature> --platform android --tag @P0 --screenshots fail
python3 maestro/common/run_suite.py --feature <feature> --platform ios --tag @Regression --screenshots fail

# Quick single-TC re-verify from an issues/ ticket (0 tokens)
python3 maestro/common/run_suite.py --feature <feature> --platform android --only TC-03 --screenshots all

# Verify-issue: confirm Baseline FAIL on pre-fix build (--mode repro), then verify PASS on fixed build
python3 maestro/common/run_suite.py --issue <issue-id> --platform android --mode repro --only BV-01 --screenshots all
python3 maestro/common/run_suite.py --issue <issue-id> --platform android --mode verify --screenshots all

# Build Feature Parity Matrix + Living Docs (with AC Coverage Map)
python3 .agents/skills/verify-feature/scripts/build_parity_matrix.py \
  --plan e2e/<feature>/<feature>.feature \
  --android result/<feature>/<run-id>/android/results.json \
  --ios result/<feature>/<run-id>/ios/results.json \
  --token-usage-dir e2e/token-usage/<feature>/<run-id> \
  --out result/<feature>/<run-id>/PARITY-MATRIX.md \
  --issues-dir issues/<feature> --overwrite-issues

# Build Anti-Red-Flag Issue Verification Report (Before vs After + Variants + Regression)
python3 .agents/skills/verify-issue/scripts/build_bug_report.py \
  --issue <issue-id> \
  --plan e2e/issues/<issue-id>/ISSUE-VERIFY.md \
  --android result/issues/<issue-id>/<run-id>/post-fix/android/issue-results.json \
  --ios result/issues/<issue-id>/<run-id>/post-fix/ios/issue-results.json \
  --token-usage-dir e2e/token-usage/issues/<issue-id>/<run-id> \
  --out result/issues/<issue-id>/<run-id>/ISSUE-VERIFICATION-REPORT.md
```

## Running Automated Self-Tests

```bash
python3 -m unittest discover -s .agents/skills/verify-feature/scripts/tests -v
python3 -m unittest discover -s .agents/skills/verify-issue/scripts/tests -v
python3 -m unittest discover -s .agents/hooks/tests -v
```

## License

[MIT](LICENSE)
