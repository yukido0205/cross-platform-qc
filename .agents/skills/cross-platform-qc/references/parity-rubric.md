# Parity Classification Rubric & Issue Template (Step 3)

## Parity Verdicts

Every `TC-xx` in `PARITY-MATRIX.md` receives exactly one verdict:

| Verdict | Condition | Action |
| :--- | :--- | :--- |
| **Match (Same Pass)** | Both Android and iOS are `PASS` **AND** visual/semantic audit confirms identical PRD behavior and Figma UI/copy. | No defect. |
| **Both Fail** | Both Android and iOS are `FAIL` against PRD/Figma (likely Backend bug, missing API, or unimplemented feature). | Create `issues/<feature>/ISSUE-<TC-xx>-<slug>.md` tagged `[Both Platforms / Possible BE]`. |
| **Platform Divergence** | Either (a) one platform is `PASS` and the other is `FAIL`, **OR** (b) both are `PASS`/runnable, but copy, layout, state, or behavior differs between platforms. | Pinpoint **which platform deviates from PRD/Figma** (Android, iOS, or Both), attach both screenshots, and create `issues/<feature>/ISSUE-<TC-xx>-<slug>.md`. |
| **Blocked** | At least one platform is `BLOCKED` (environment, missing test data, crash on launch before step, device issue) and the other is not `FAIL`. | Document blocker and rerun once unblocked. |
| **Pass (Pending `<Other>`)** | Single-Platform Mode only: tested platform is `PASS`, second platform has not run yet. | Keep shared `.feature` frozen; upgrade to full parity verdict once second platform completes. |
| **`<Platform>` Fail (Pending `<Other>`)** | Single-Platform Mode only: tested platform is `FAIL` (verified accurate & reproduced 2x), second platform has not run yet. | Create `issues/<feature>/ISSUE-<TC-xx>-<slug>.md` tagged `[Android]` or `[iOS]` immediately so fixes can start without waiting for the second platform. |

---

## Mandatory Fail Accuracy & 2x Reproduction Gate

Before any `TC-xx` is finalized as `FAIL` (in Single-Platform or Full Parity mode):
1. **Verify accuracy**: Confirm the failure is not caused by an unexpected overlay (`BLOCKED_BY_OVERLAY`), a wrong/stale selector (`inspect_screen`), or missing test preconditions, and that observed behavior genuinely violates PRD/Figma.
2. **Reproduce 2 times**: Re-run the failing `TC-xx` **2 independent consecutive times** from a clean app state (`stopApp: true` + preconditions) and record `repro_runs: 2` and `repro_failures: <0..2>` in `results.json`:
   - `2/2` → **Confirmed** deterministic failure.
   - `1/2` → **Intermittent / Flaky** failure (flag explicitly in `notes` and issue report).
   - `0/2` → **Not reproduced** (investigate transient flake before filing a defect).

---

## Mandatory Same-Pass Visual & Semantic Audit Checklist

`build_parity_matrix.py` initially marks `PASS + PASS` as `Match (Pending Visual Check)`. Before finalizing `PARITY-MATRIX.md`, the Orchestrator MUST compare `observed` text AND inspect both screenshots (`read_file`) for:

1. **Copy & Formatting**: Exact wording, capitalization, punctuation, currency/number/date formatting, pluralization, error/empty copy.
2. **Layout & Visual Hierarchy**: Element order, alignment, truncation/clipping, badge/tag colors, disabled vs enabled visual state.
3. **State & Behavior**: Loading/empty/error states, navigation destination, persistence after refresh/re-entry, toast/dialog behavior.

If ANY material difference exists (beyond intentional OS-native chrome like iOS back chevron vs Android back arrow or system sheets), change the verdict to **`Platform Divergence`** and state clearly:
- **Deviating Platform**: `Android` | `iOS` | `Both (differ from each other & Figma/PRD)`
- **Divergence Type**: `Copy` | `Layout` | `State` | `Behavior`
- **Reference Truth**: Exact PRD/Figma expectation that was violated.

---

## Defect / Divergence Issue Template (`issues/<feature>/ISSUE-<TC-xx>-<slug>.md`)

Use platform prefix `[Android]`, `[iOS]`, or `[Android & iOS]` (for `Both Fail` / both-side divergence) in the title.

```markdown
## Title
[<Android | iOS | Android & iOS>] <Concise defect or divergence title>

### Summary
<Short, clear summary stating what fails or diverges on which platform, the user impact, and what PRD/Figma requires. Reference `TC-xx` and `<run-id>`.>

### Steps to reproduce
1. <Step 1 from QC-TEST-PLAN.md>
2. <Step 2>
3. <Step 3>

### Expected result
<Exact behavior from PRD and UI/copy from Figma.>

### Actual result
<Concrete observed behavior/copy/layout on the failing/deviating platform, plus comparison against the passing platform if Platform Divergence.>

- **Evidence (Screenshots)**: Android: [Android TC-xx](../../result/<feature>/<run-id>/android/screenshots/TC-xx.png) | iOS: [iOS TC-xx](../../result/<feature>/<run-id>/ios/screenshots/TC-xx.png)
- **Maestro Flows**: Android: `maestro/Android/<feature>/tc-xx-<slug>.yaml` | iOS: `maestro/iOS/<feature>/tc-xx-<slug>.yaml`
```
