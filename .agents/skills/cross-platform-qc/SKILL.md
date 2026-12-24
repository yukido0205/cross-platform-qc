---
name: cross-platform-qc
description: >-
  Orchestrate black-box Shift-Left BDD & Cross-Platform Parity QC (Android vs iOS)
  from a single Gherkin .feature specification (or legacy QC-TEST-PLAN.md),
  running Discovery (Example Mapping), Formulation & Linting, parallel Android/iOS
  Maestro subagents with strict workspace containment, token-usage tracking,
  Living Documentation, and a 1-to-1 Parity Matrix with screenshot evidence and
  defect reports. Use when running cross-platform QC, BDD specification/discovery,
  parity checks, Android vs iOS comparison, or building a shared .feature / QC-TEST-PLAN.md
  from PRD and Figma.
---

# Cross-Platform Parity QC (Full Shift-Left BDD)

Run end-to-end black-box BDD & parity verification between Android and iOS using a single immutable Gherkin `.feature` specification (with full backward compatibility for `QC-TEST-PLAN.md`), parallel platform agents, strict workspace containment, Living Documentation, and side-by-side evidence comparison.

## Inputs Required

Before starting, confirm:
- `<feature>`: kebab-case feature slug (e.g. `checkout`, `saved-items`) — never use `token-usage` (reserved for `e2e/token-usage/`).
- Spec sources: PRD (local file or docs MCP), Figma URL/node (Figma MCP), and/or spec notes.
- Target devices (required from Phase 2 onward): run `mcp__maestro__list_devices` to resolve target device ID(s) — either **both** Android (e.g. `emulator-5554`) and iOS (e.g. `iPhone 16 Pro`) for Parallel Mode, or **a single platform** (Android-only or iOS-only) for Staged / Single-Platform Mode.
- Optional shared mirror path (e.g. `<SHARED_DIR>/<feature>/<feature>.feature`) so Android & iOS dev teams can implement directly against the signed-off BDD spec (Shift-Left).

## Execution Modes (Parallel vs Staged Single-Platform)

| Mode | When to Use | Phase 0 & 1 (Spec) | Phase 2 (Execution) | Phase 3 (Report) |
| :--- | :--- | :--- | :--- | :--- |
| **Parallel (Android + iOS)** | Both platforms/devices are ready at the same time. | Create `e2e/<feature>/<feature>.feature` (or reuse if already signed off). | Spawn **2 subagents in parallel** (`Android Parity QC` + `iOS Parity QC`). | Full 1-to-1 `PARITY-MATRIX.md` + `LIVING-DOCS.md` + visual audit + issues. |
| **Staged — Platform 1 (Single-Platform)** | Only 1 platform (Android OR iOS) is ready first. | Create **platform-agnostic** `e2e/<feature>/<feature>.feature` ONCE so Platform 2 reuses the exact same `@TC-01..@TC-N` later without rewriting test cases. | **Run directly on the main agent — DO NOT spawn a subagent.** Follow the single platform's containment & output contract. | Run `build_parity_matrix.py` with only `--android` OR `--ios` → emits `LIVING-DOCS.md`, `PARITY-MATRIX.md` (*Pending second platform*), and immediate `[Android]`/`[iOS]` issues for confirmed `FAIL`s. |
| **Staged — Platform 2 (Parity Completion)** | Platform 2 is ready later and `e2e/<feature>/<feature>.feature` already exists. | **Skip Phase 0 & 1** — reuse existing `e2e/<feature>/<feature>.feature` verbatim (never rewrite or renumber `@TC-xx`). | **Run directly on the main agent — DO NOT spawn a subagent.** Execute Platform 2 against the existing spec. | Pair Platform 2's `results.json` with Platform 1's latest (or specified) `results.json` in `build_parity_matrix.py` (supports same or different `<run-id>`s) → completes full 1-to-1 `PARITY-MATRIX.md`, `LIVING-DOCS.md`, combined token summary, and visual audit. |

## Phase 0 — Discovery (Three Amigos / Example Mapping — Recommended for New Features)

> Skip Phase 0 & Phase 1 automatically if `e2e/<feature>/<feature>.feature` (or `QC-TEST-PLAN.md`) already exists from a prior platform run or user sign-off — **never rewrite test cases when running the second platform**.

1. Gather requirements strictly from PRD, Figma, and Specs. **Never read Android or iOS dev source code.**
2. For new or complex features (or when ambiguities exist between PRD and Figma), author `e2e/<feature>/DISCOVERY.md` using [references/discovery-template.md](references/discovery-template.md):
   - Capture the **User Story**, **Business Rules (PRD)**, **Concrete Examples**, **UI/Copy Truth (Figma)**, **Ubiquitous Language Glossary**, and **Open Questions**.
   - Resolve open questions with the user/Three Amigos before formulating scenarios. (Skip Phase 0 if the user supplies a pre-approved `.feature` or `QC-TEST-PLAN.md`.)

## Phase 1 — Formulation & Sign-Off (Single Source of Truth)

1. Author `e2e/<feature>/<feature>.feature` using [references/feature-template.feature](references/feature-template.feature) (or use legacy `e2e/<feature>/QC-TEST-PLAN.md` per [references/test-plan-template.md](references/test-plan-template.md) if explicitly requested):
   - Use `Feature:`, optional `Background:`, and `Rule:` blocks to organize scenarios by business rule.
   - Assign immutable sequential IDs `@TC-01`, `@TC-02`, ..., `@TC-N` (for `Scenario Outline:`, include a `tc_id` column in `Examples:` so every row expands deterministically to its own `TC-xx`).
   - Tag every scenario with priority (`@P0`..`@P3`) and execution mode (`@E2E-Real` | `@E2E-Fault` | `@E2E-Stress` | `@Unit-Test-Delegated`) per [references/fault-and-stress-playbook.md](references/fault-and-stress-playbook.md).
   - Annotate `Then` / `And` outcomes with `[PRD]` (functional behavior) and `[Figma]` (exact UI/copy/layout).
2. Run the static BDD linter to verify structure, immutable IDs, tags, and black-box hygiene:
   ```bash
   python3 .agents/skills/cross-platform-qc/scripts/validate_feature.py e2e/<feature>/<feature>.feature
   ```
3. If the user requested a Shift-Left shared path, copy the exact `<feature>.feature` there so Android dev, iOS dev, and QC share identical scenarios and IDs.
4. Pause for Three Amigos / user sign-off on `e2e/<feature>/<feature>.feature` (unless the user explicitly asked to run straight through or supplied a pre-approved spec).

## Phase 2 — Automation & Execution (Parallel Subagents OR Direct Single-Platform)

1. Choose `<run-id>` (`YYYY-MM-DD_HHMM`; in Staged Platform 2 you may either reuse Platform 1's `<run-id>` if verifying in the same cycle, or create a new `<run-id>`) and pre-create disjoint, workspace-contained directories inside `<WORKSPACE_ROOT>/` for the active platform(s):
   - Android: `maestro/Android/<feature>/`, `maestro/Android/_shared/`, `result/<feature>/<run-id>/android/{screenshots,logs,digests}/`
   - iOS: `maestro/iOS/<feature>/`, `maestro/iOS/_shared/`, `result/<feature>/<run-id>/ios/{screenshots,logs,digests}/`
   - Token usage: `e2e/token-usage/<feature>/<run-id>/`
2. Dispatch according to Execution Mode:
   - **Parallel Mode (both Android + iOS)**: Launch the **Android QC subagent** and **iOS QC subagent** (`TypeName: "self"`) **in parallel in the same turn** via `invoke_subagent`, using the exact prompts and containment map in [references/subagent-prompts.md](references/subagent-prompts.md). Stop calling tools and wait for both completion messages.
   - **Single-Platform Mode (Android-only OR iOS-only)**: **DO NOT call `invoke_subagent`.** Execute the single platform directly on the main agent following the exact same rules, `maestro-flow-author` + `maestro-flow-runner` skills, and output contract in [references/subagent-prompts.md](references/subagent-prompts.md).
3. Enforce strict containment, isolation & fail verification:
   - **ALL files/folders created MUST stay inside `<WORKSPACE_ROOT>/`** (explicitly overriding any external `<work>/`, repo, or `/tmp` default paths).
   - Both platforms use the exact same `<feature>.feature` (or `QC-TEST-PLAN.md`) and MUST NOT rename, renumber, split, or drop any `TC-xx`.
   - Never read dev source code, and never read the other platform's folders during execution.
   - Map each `@TC-XX` scenario 1-to-1 to `maestro/<Platform>/<feature>/tc-XX-<slug>.yaml` (with a `# Spec: @TC-XX — <Scenario title>` header), write `results.json`, `screenshots/TC-XX.png`, logs/digests, AND the token-usage log (`e2e/token-usage/<feature>/<run-id>/<platform>.json`).
   - **Mandatory Fail Accuracy Verification & 2x Reproduction**: For EVERY `TC-xx` that fails:
     1. Verify accuracy first — rule out random overlays (`BLOCKED_BY_OVERLAY`), stale/wrong selectors (`inspect_screen`), or unmet preconditions; confirm actual app behavior genuinely contradicts PRD/Figma.
     2. **Reproduce independently 2 consecutive times** from a clean app state (`stopApp: true` + preconditions, or via `run_suite.py --repro-on-fail 2`).
     3. Record `"repro_runs": 2` and `"repro_failures": <0..2>` in `results.json` (and note if intermittent/flaky when `1/2`). Do not log an unverified 1-off failure as a confirmed `FAIL`.

## Phase 3 — Living Documentation, Parity Matrix & Defect Reports

1. Verify token-usage log(s) exist under `e2e/token-usage/<feature>/<run-id>/` (if omitted, record reported/observed metrics before running the script).
2. Run the deterministic validator, parity matrix builder, Living Documentation generator, and token-usage aggregator:
   - **Full Parity (Parallel OR Staged Platform 2 Completion — same or different `<run-id>`s):**
     ```bash
     python3 .agents/skills/cross-platform-qc/scripts/build_parity_matrix.py \
       --plan e2e/<feature>/<feature>.feature \
       --android result/<feature>/<android-run-id>/android/results.json \
       --ios result/<feature>/<ios-run-id>/ios/results.json \
       --token-usage-dir e2e/token-usage/<feature>/<latest-run-id> \
       --out result/<feature>/<latest-run-id>/PARITY-MATRIX.md \
       --living-docs result/<feature>/<latest-run-id>/LIVING-DOCS.md \
       --issues-dir issues/<feature> \
       --overwrite-issues
     ```
     _(When pairing across different `<run-id>`s, token usage is auto-resolved from each platform's `e2e/token-usage/<feature>/<platform-run-id>/<platform>.json`, or can be passed explicitly via `--android-token-usage` / `--ios-token-usage`.)_
   - **Single-Platform (Staged Platform 1 — Pending Second Platform):** omit the pending platform flag (e.g., pass only `--android` or only `--ios`):
     ```bash
     python3 .agents/skills/cross-platform-qc/scripts/build_parity_matrix.py \
       --plan e2e/<feature>/<feature>.feature \
       --android result/<feature>/<run-id>/android/results.json \
       --token-usage-dir e2e/token-usage/<feature>/<run-id> \
       --out result/<feature>/<run-id>/PARITY-MATRIX.md \
       --living-docs result/<feature>/<run-id>/LIVING-DOCS.md \
       --issues-dir issues/<feature>
     ```
   _(Legacy plans using `e2e/<feature>/QC-TEST-PLAN.md` work with the exact same command.)_
   If validation reports missing `TC-xx` IDs, missing screenshots, or a `FAIL` missing 2x reproduction (`repro_runs < 2`), fix and re-run (or message the responsible subagent in Parallel Mode via `send_message`).
3. **Audit Same-Pass cases for hidden divergence (Full Parity)**: For every `TC-xx` marked `Match (Pending Visual Check)`, compare `observed` fields and inspect both Android & iOS screenshots via `read_file` against [references/parity-rubric.md](references/parity-rubric.md). Reclassify any copy, layout, state, or behavior mismatch to `Platform Divergence`, naming which platform deviates from PRD/Figma.
4. Refine generated defect files in `issues/<feature>/ISSUE-<TC-xx>-<slug>.md` for every `Platform Divergence`, `Both Fail`, or single-platform confirmed `FAIL` case (ensuring each includes its 2x reproduction outcome).
5. Present a concise summary linking [<feature>.feature](e2e/<feature>/<feature>.feature), [LIVING-DOCS.md](result/<feature>/<run-id>/LIVING-DOCS.md), [PARITY-MATRIX.md](result/<feature>/<run-id>/PARITY-MATRIX.md), [summary.md](e2e/token-usage/<feature>/<run-id>/summary.md), and any `issues/<feature>/` files. In Staged Platform 1 mode, explicitly remind the user that `e2e/<feature>/<feature>.feature` is already frozen and ready for the second platform.
