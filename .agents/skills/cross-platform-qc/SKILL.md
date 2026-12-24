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
- Target devices (required from Phase 2 onward): run `mcp__maestro__list_devices` to resolve one Android device ID (e.g. `emulator-5554`) and one iOS Simulator/device ID (e.g. `iPhone 16 Pro`).
- Optional shared mirror path (e.g. `<SHARED_DIR>/<feature>/<feature>.feature`) so Android & iOS dev teams can implement directly against the signed-off BDD spec (Shift-Left).

## Phase 0 — Discovery (Three Amigos / Example Mapping — Recommended for New Features)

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

## Phase 2 — Automation & Parallel Execution (Android + iOS Subagents)

1. Create a `<run-id>` timestamp (`YYYY-MM-DD_HHMM`) and pre-create disjoint, workspace-contained directories inside `<WORKSPACE_ROOT>/`:
   - Android: `maestro/Android/<feature>/`, `maestro/Android/_shared/`, `result/<feature>/<run-id>/android/{screenshots,logs,digests}/`
   - iOS: `maestro/iOS/<feature>/`, `maestro/iOS/_shared/`, `result/<feature>/<run-id>/ios/{screenshots,logs,digests}/`
   - Token usage: `e2e/token-usage/<feature>/<run-id>/`
2. Launch the **Android QC subagent** and **iOS QC subagent** (`TypeName: "self"`) **in parallel in the same turn** via `invoke_subagent`, using the exact prompts and containment map in [references/subagent-prompts.md](references/subagent-prompts.md).
3. Enforce strict containment & isolation:
   - **ALL files/folders created by both agents MUST stay inside `<WORKSPACE_ROOT>/`** (explicitly overriding any external `<work>/`, repo, or `/tmp` default paths).
   - Both receive the exact same `<feature>.feature` (or `QC-TEST-PLAN.md`) and MUST NOT rename, renumber, split, or drop any `TC-xx`.
   - Neither agent reads dev source code or the other platform's folders.
   - Each agent maps each `@TC-XX` scenario 1-to-1 to `maestro/<Platform>/<feature>/tc-XX-<slug>.yaml` (with a `# Spec: @TC-XX — <Scenario title>` header), writes `results.json`, `screenshots/TC-XX.png`, logs/digests, AND its token-usage log (`e2e/token-usage/<feature>/<run-id>/<platform>.json`).
4. Stop calling tools after dispatching both subagents and wait for both completion messages.

## Phase 3 — Living Documentation, Parity Matrix & Defect Reports

1. Verify both `e2e/token-usage/<feature>/<run-id>/{android,ios}.json` files exist (if a subagent omitted usage numbers, record reported/observed metrics there before running the script).
2. Run the deterministic validator, parity matrix builder, Living Documentation generator, and token-usage aggregator:
   ```bash
   python3 .agents/skills/cross-platform-qc/scripts/build_parity_matrix.py \
     --plan e2e/<feature>/<feature>.feature \
     --android result/<feature>/<run-id>/android/results.json \
     --ios result/<feature>/<run-id>/ios/results.json \
     --token-usage-dir e2e/token-usage/<feature>/<run-id> \
     --out result/<feature>/<run-id>/PARITY-MATRIX.md \
     --living-docs result/<feature>/<run-id>/LIVING-DOCS.md \
     --issues-dir issues/<feature>
   ```
   _(Legacy plans using `e2e/<feature>/QC-TEST-PLAN.md` work with the exact same command.)_
   If validation reports missing `TC-xx` IDs or missing screenshots, message the responsible subagent (`send_message`) to fix and re-run.
3. **Audit Same-Pass cases for hidden divergence**: For every `TC-xx` marked `Match (Pending Visual Check)`, compare `observed` fields and inspect both Android & iOS screenshots via `read_file` against [references/parity-rubric.md](references/parity-rubric.md). Reclassify any copy, layout, state, or behavior mismatch to `Platform Divergence`, naming which platform deviates from PRD/Figma.
4. Refine generated defect files in `issues/<feature>/ISSUE-<TC-xx>-<slug>.md` for every `Platform Divergence` and `Both Fail` case.
5. Present a concise summary linking [<feature>.feature](e2e/<feature>/<feature>.feature), [LIVING-DOCS.md](result/<feature>/<run-id>/LIVING-DOCS.md), [PARITY-MATRIX.md](result/<feature>/<run-id>/PARITY-MATRIX.md), [summary.md](e2e/token-usage/<feature>/<run-id>/summary.md), and any `issues/<feature>/` files.
