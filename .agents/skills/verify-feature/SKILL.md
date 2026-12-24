---
name: verify-feature
description: >-
  Orchestrate black-box Shift-Left BDD & Cross-Platform Parity QC (Android vs iOS)
  for NEW FEATURES from a single Gherkin .feature specification (or legacy QC-TEST-PLAN.md).
  Supports Lean Discovery (Screen Map, optional FIGMA-CACHE.md, Assumption in Force,
  UI State Matrix, Edge Case Checklist, Slice-by-Slice authoring for large Epics),
  AC Coverage Mapping (@AC-xx), parallel or staged Android/iOS Maestro execution,
  Same-Pass Visual Audit, Living Documentation, and 1-to-1 Parity Matrix.
  Use when verifying a new feature or epic against PRD and Figma. For verifying a bug fix
  or issue ticket, use the `verify-issue` skill instead.
---

# Verify Feature — Shift-Left BDD & Cross-Platform Parity QC

Run end-to-end black-box verification for **new features and epics** across Android and iOS using a single immutable Gherkin `.feature` specification (with backward compatibility for `QC-TEST-PLAN.md`), strict workspace containment, AC Coverage Mapping, Living Documentation, and side-by-side visual parity audit.

> **Mental Model (Compare & Break):**
> Prove the feature matches 100% of PRD Acceptance Criteria and Figma UI/UX, covers the full UI State Matrix (`Loading`, `Content`, `Empty`, `Error`), survives real-world edge cases & stress, and integrates cleanly with existing flows on both Android and iOS.
> _Need to verify a bug fix, Jira defect, or `issues/<feature>/ISSUE-*.md` ticket? Switch to **`verify-issue`** instead — never use `verify-feature` to verify a bug fix._

## Inputs Required

Before starting, confirm:
- `<feature>`: kebab-case feature slug (e.g. `checkout`, `saved-items`) — never use `token-usage`, `issues`, or `bugs` (reserved).
- Spec sources: PRD (local file or docs MCP), Figma URL/node (Figma MCP), and/or spec notes.
- Optional Shift-Left Dev Plan (`plans/<EPIC>/PLAN.md`): if the dev team used `/plan-feature` or `/plan-slicing`, you may read **only §§ 1–3 (`Screen Map`, `Open Questions`, `User Stories` / Compact Gherkin) and the `Key Acceptance` column of §4** to accelerate test design. **Strictly ignore** `CONTRACT.md`, `<details>Technical Decisions</details>`, and all app source code to preserve 100% black-box independence.
- Target devices (required from Phase 2 onward): run `mcp__maestro__list_devices` to resolve target device ID(s) — either **both** Android and iOS for Parallel Mode, or **a single platform** for Staged / Single-Platform Mode.
- Optional shared mirror path (e.g. `<SHARED_DIR>/<feature>/<feature>.feature`) so Android & iOS dev teams can implement directly against the signed-off BDD spec.

## Execution Modes (Parallel vs Staged Single-Platform)

| Mode | When to Use | Phase 0 & 1 (Spec) | Phase 2 (Execution) | Phase 3 (Report) |
| :--- | :--- | :--- | :--- | :--- |
| **Parallel (Android + iOS)** | Both platforms/devices are ready at the same time. | Create `e2e/<feature>/<feature>.feature` (or reuse if already signed off). | Spawn **2 subagents in parallel** (`Android Parity QC` + `iOS Parity QC`). | Full 1-to-1 `PARITY-MATRIX.md` + `LIVING-DOCS.md` (with AC Coverage Map) + visual audit + issues. |
| **Staged — Platform 1 (Single-Platform)** | Only 1 platform (Android OR iOS) is ready first. | Create **platform-agnostic** `e2e/<feature>/<feature>.feature` ONCE so Platform 2 reuses the exact same `@TC-01..@TC-N` later without rewriting test cases. | **Run directly on the main agent — DO NOT spawn a subagent.** Follow the single platform's containment & output contract. | Run `build_parity_matrix.py` with only `--android` OR `--ios` → emits `LIVING-DOCS.md`, `PARITY-MATRIX.md` (*Pending second platform*), and immediate `[Android]`/`[iOS]` issues for confirmed `FAIL`s. |
| **Staged — Platform 2 (Parity Completion)** | Platform 2 is ready later and `e2e/<feature>/<feature>.feature` already exists. | **Skip Phase 0 & 1** — reuse existing `e2e/<feature>/<feature>.feature` verbatim (never rewrite or renumber `@TC-xx`). | **Run directly on the main agent — DO NOT spawn a subagent.** Execute Platform 2 against the existing spec. | Pair Platform 2's `results.json` with Platform 1's latest (or specified) `results.json` in `build_parity_matrix.py` (supports same or different `<run-id>`s) → completes full 1-to-1 `PARITY-MATRIX.md`, `LIVING-DOCS.md`, combined token summary, and visual audit. |

---

## Phase 0 — Lean Discovery & Source Reconciliation

> Skip Phase 0 & Phase 1 automatically if `e2e/<feature>/<feature>.feature` (or `QC-TEST-PLAN.md`) already exists from a prior platform run or user sign-off — **never rewrite test cases when running the second platform**.

1. **Strict Black-Box Source Reconciliation:** Gather requirements from PRD, Figma, and Specs (plus optional Dev `PLAN.md` §§ 1–3 only). **Never read Android or iOS application source code.** Cross-check PRD and Figma against each other; catch contradictions ("Existing X" copied from another platform, PRD contradicting itself, Figma drawing what PRD forbids).
2. **Author `e2e/<feature>/DISCOVERY.md`** using [references/discovery-template.md](references/discovery-template.md):
   - **Screen Map + Optional `FIGMA-CACHE.md`:** Record `Screen | Figma Node ID | Slice | Known Traps / Stale Frames`. For large multi-screen Figma files, cache extracted copy, states, and key layout expectations once in `e2e/<feature>/FIGMA-CACHE.md` so Phase 1 and Phase 3 (Visual Audit) do not re-query Figma repeatedly.
   - **Open Questions with `Assumption in Force`:** Never block on minor ambiguities. Record every conflict/gap in the dense table with a defensive `Assumption in Force` (and fold resolved answers into `<details>Resolved Questions</details>`). Output copy-pasteable persona-aware Slack snippets (`👉 [A]` vs `👉 [B]`, UX/Visual language only) **in chat only** — never store Slack messages inside `DISCOVERY.md`.
   - **UI State Matrix (Mandatory):** Account for all 4 core UI states (`Loading`, `Content`, `Empty`, `Error`) per screen/flow — explicitly mark `N/A` with reason if a state does not exist.
   - **Integration & Compatibility Points:** List navigation entry points, permissions/roles, backward compatibility, and interactions with existing features.
   - **Edge Case Probes:** Run [references/edge-case-checklist.md](references/edge-case-checklist.md) against each user story. Any hit under **Network & Failure** or **Lifecycle & Navigation** MUST become an executable scenario (a risk bullet alone does not get tested).
3. **Choose Authoring Granularity (1-Pass vs Slice-by-Slice):**
   - **Small / Single-Story Feature (≤ 12 TCs):** Proceed directly to Phase 1 and write `e2e/<feature>/<feature>.feature` in one pass.
   - **Large Epic / Multi-Story Feature (2+ stories or > 12 TCs):** Fill the `Slices Overview` table in `DISCOVERY.md` (`slice-01`, `slice-02`, ...) and formulate `<feature>.feature` **one vertical slice at a time** (reading only that slice's PRD section + `FIGMA-CACHE.md` entries, appending its `Rule:` blocks tagged `@slice-01`, `@slice-02`, ...). You may suggest `/clear` between slices on very large epics to prevent attention dilution.

---

## Phase 1 — Formulation, Linting & Sign-Off (Single Source of Truth)

1. Author `e2e/<feature>/<feature>.feature` using [references/feature-template.feature](references/feature-template.feature) (or legacy `e2e/<feature>/QC-TEST-PLAN.md` if explicitly requested):
   - **Zero Happy-Path Bloat & Anomaly Triangle:** Write **1 crisp `@P0` E2E Happy Path** per core flow, then focus scenario density on:
     1. **UI State Matrix:** `@State-Loading`, `@State-Empty`, `@State-Error` (plus `@State-Content` via Happy Path).
     2. **Anomaly Triangle:** Missing/unknown data → safe neutral state; failures/timeouts/retry (`@E2E-Fault`); concurrency/spam-tap/interruption (`@E2E-Stress`); and **Stored Invariants** (`act → leave → reopen → observe`).
     3. **Integration & Compatibility:** `@Integration` scenarios verifying interaction with existing flows, navigation, and permissions.
   - **Immutable IDs & AC Traceability:** Assign sequential `@TC-01..@TC-N` (and a `tc_id` column in `Scenario Outline:` `Examples:` tables — prefer `Scenario Outline` for data/boundary variants to keep specs compact). Tag each scenario with `@AC-01..@AC-M` (matching PRD Acceptance Criteria) so `LIVING-DOCS.md` automatically renders an **AC Coverage Map**.
   - **Required Tags:** `@TC-XX`, priority (`@P0`..`@P3`), execution mode (`@E2E-Real` | `@E2E-Fault` | `@E2E-Stress` | `@Unit-Test-Delegated`) per [references/fault-and-stress-playbook.md](references/fault-and-stress-playbook.md), plus optional `@Assumption` if relying on an unresolved Assumption in Force.
   - **Dual Truth Assertions:** Annotate `Then` / `And` outcomes with `[PRD]` (functional behavior) and `[Figma]` (exact UI/copy/layout).
2. Run the static BDD linter to verify structure, immutable IDs, tags, coverage cues, and black-box hygiene:
   ```bash
   python3 .agents/skills/verify-feature/scripts/validate_feature.py e2e/<feature>/<feature>.feature
   ```
3. If the user requested a Shift-Left shared path, copy the exact `<feature>.feature` there so Android dev, iOS dev, and QC share identical scenarios and IDs.
4. **Pause for Sign-Off with a 3-Line Executive Summary First:**
   - `[Sources]`: `PRD only` / `PRD + Figma` / `PRD + Figma + Dev PLAN.md`
   - `[Red Flags]`: Any PRD vs Figma conflicts or open `@Assumption` items? (`Yes/No` + 1 sentence)
   - `[Coverage & Readiness]`: `<N> TCs covering <M> ACs | State Matrix (Loading/Content/Empty/Error) + Stress + Integration | Ready for execution: Yes/No`
   _(Skip pause only if the user explicitly asked to run straight through or supplied a pre-approved spec.)_

---

## Phase 2 — Automation & Execution (Parallel Subagents OR Direct Single-Platform)

1. Choose `<run-id>` (`YYYY-MM-DD_HHMM`; in Staged Platform 2 you may either reuse Platform 1's `<run-id>` or create a new `<run-id>`) and pre-create disjoint, workspace-contained directories inside `<WORKSPACE_ROOT>/` for the active platform(s):
   - Android: `maestro/Android/<feature>/`, `maestro/Android/_shared/`, `result/<feature>/<run-id>/android/{screenshots,logs,digests}/`
   - iOS: `maestro/iOS/<feature>/`, `maestro/iOS/_shared/`, `result/<feature>/<run-id>/ios/{screenshots,logs,digests}/`
   - Token usage: `e2e/token-usage/<feature>/<run-id>/`
2. Dispatch according to Execution Mode:
   - **Parallel Mode (both Android + iOS)**: Launch the **Android Parity QC** and **iOS Parity QC** subagents (`TypeName: "self"`) **in parallel in the same turn** via `invoke_subagent`, using [references/subagent-prompts.md](references/subagent-prompts.md). Stop calling tools and wait for both completion messages.
   - **Single-Platform Mode (Android-only OR iOS-only)**: **DO NOT call `invoke_subagent`.** Execute the single platform directly on the main agent following the exact same rules, `maestro-flow-author` + `maestro-flow-runner` skills, and output contract in [references/subagent-prompts.md](references/subagent-prompts.md).
3. Enforce strict containment, isolation & fail verification:
   - **ALL files/folders created MUST stay inside `<WORKSPACE_ROOT>/`** (also enforced mechanically by `.agents/hooks/pre-tool-guard.py`).
   - Both platforms use the exact same `<feature>.feature` and MUST NOT rename, renumber, split, or drop any `TC-xx`.
   - Never read app source code, and never read the other platform's folders during execution.
   - Map each `@TC-XX` scenario 1-to-1 to `maestro/<Platform>/<feature>/tc-XX-<slug>.yaml` (with `# Spec: @TC-XX — <Scenario title>`), write `results.json`, `screenshots/TC-XX.png`, logs/digests, AND `e2e/token-usage/<feature>/<run-id>/<platform>.json`.
   - **Mandatory Fail Accuracy Verification & 2x Reproduction**: For EVERY `TC-xx` that fails:
     1. Verify accuracy first — rule out random overlays (`BLOCKED_BY_OVERLAY`), stale/wrong selectors (`inspect_screen`), or unmet preconditions; confirm actual app behavior genuinely contradicts PRD/Figma.
     2. **Reproduce independently 2 consecutive times** from a clean app state (`stopApp: true` + preconditions, or via `run_suite.py --repro-on-fail 2`).
     3. Record `"repro_runs": 2` and `"repro_failures": <0..2>` in `results.json`.

---

## Phase 3 — Living Documentation (AC Coverage Map), Parity Matrix & Defect Reports

1. Verify token-usage log(s) exist under `e2e/token-usage/<feature>/<run-id>/`.
2. Run the deterministic validator, parity matrix builder, Living Documentation + AC Coverage Map generator, and token-usage aggregator:
   - **Full Parity (Parallel OR Staged Platform 2 Completion — same or different `<run-id>`s):**
     ```bash
     python3 .agents/skills/verify-feature/scripts/build_parity_matrix.py \
       --plan e2e/<feature>/<feature>.feature \
       --android result/<feature>/<android-run-id>/android/results.json \
       --ios result/<feature>/<ios-run-id>/ios/results.json \
       --token-usage-dir e2e/token-usage/<feature>/<latest-run-id> \
       --out result/<feature>/<latest-run-id>/PARITY-MATRIX.md \
       --living-docs result/<feature>/<latest-run-id>/LIVING-DOCS.md \
       --issues-dir issues/<feature> \
       --overwrite-issues
     ```
   - **Single-Platform (Staged Platform 1 — Pending Second Platform):** omit the pending platform flag (`--android` or `--ios`):
     ```bash
     python3 .agents/skills/verify-feature/scripts/build_parity_matrix.py \
       --plan e2e/<feature>/<feature>.feature \
       --android result/<feature>/<run-id>/android/results.json \
       --token-usage-dir e2e/token-usage/<feature>/<run-id> \
       --out result/<feature>/<run-id>/PARITY-MATRIX.md \
       --living-docs result/<feature>/<run-id>/LIVING-DOCS.md \
       --issues-dir issues/<feature>
     ```
   If validation reports missing `TC-xx` IDs, missing screenshots, or a `FAIL` missing 2x reproduction (`repro_runs < 2`), fix and re-run (or message the responsible subagent in Parallel Mode via `send_message`).
3. **Audit Same-Pass cases for hidden divergence (Full Parity)**: For every `TC-xx` marked `Match (Pending Visual Check)`, compare `observed` fields and inspect both Android & iOS screenshots via `read_file` against `FIGMA-CACHE.md` (if present) and [references/parity-rubric.md](references/parity-rubric.md). Reclassify any copy, layout, state, or behavior mismatch to `Platform Divergence`, naming which platform deviates from PRD/Figma.
4. Refine generated defect files in `issues/<feature>/ISSUE-<TC-xx>-<slug>.md` for every `Platform Divergence`, `Both Fail`, or single-platform confirmed `FAIL` case (ensuring each includes its 2x reproduction outcome and `### Quick Verify (0 tokens)`).
5. Present a concise summary linking `<feature>.feature`, `LIVING-DOCS.md` (highlighting AC Coverage Map & any Coverage Gaps / `@Unit-Test-Delegated` escalations), `PARITY-MATRIX.md`, `summary.md`, and any `issues/<feature>/` files. When issues are later fixed by dev, hand them off to **`verify-issue`** for full Baseline → Direct Fix → Variants → Regression verification.
