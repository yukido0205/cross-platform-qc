# Master Test Plan Template (Legacy Markdown Format)

> **Note (BDD Primary Format):** For new features, prefer the Gherkin BDD specification template at [feature-template.feature](feature-template.feature) saved to `e2e/<feature>/<feature>.feature` (validated by `validate_feature.py` and auto-rendered to `LIVING-DOCS.md`). This Markdown template remains 100% supported for backward compatibility and pre-existing plans.

Save to: `e2e/<feature>/QC-TEST-PLAN.md`  
Optional shared mirror: `<SHARED_DIR>/<feature>/QC-TEST-PLAN.md`

> **Rules for Step 1:**
> - **100% Black-Box**: Do NOT inspect Android/iOS source code, accessibility IDs, ViewModels, or API implementations.
> - **Fixed IDs**: Number every case sequentially `TC-01`, `TC-02`, `TC-03`... Once frozen, IDs never change during Step 2 or Step 3.
> - **Atomic & Verifiable**: Each `TC-xx` tests one concrete user-observable scenario with unambiguous expected behavior (from PRD) and expected UI/copy (from Figma).

---

```markdown
# Master QC Test Plan — <Feature Name>

- **Feature Slug**: `<feature>`
- **Version / Date**: `YYYY-MM-DD`
- **Sources**:
  - **PRD**: `<link or doc path>`
  - **Figma**: `<Figma URL / node>`
  - **Spec / Notes**: `<additional spec or N/A>`
- **Shared Mirror**: `<path or N/A>`
- **Test Account / Seed Data Requirements**:
  - `<e.g. Signed-in QA account with active token balance and >= 1 usage record>`

---

## Test Case Index

| ID | Area / Screen | Title | Priority |
| :--- | :--- | :--- | :--- |
| TC-01 | `<Screen>` | `<Short scenario title>` | P0 |
| TC-02 | `<Screen>` | `<Short scenario title>` | P1 |

---

## Detailed Test Cases

### TC-01: <Short Scenario Title>

- **Precondition**:
  - User is signed in with `<account/data state>`.
  - App is on `<entry screen>`.
- **Steps**:
  1. `<Action 1 — user-visible label/control, never code ID>`
  2. `<Action 2>`
  3. `<Action 3>`
- **Expected Behavior (PRD)**:
  - `<Exact functional behavior, state transition, calculation, or navigation expected by PRD>`
- **Expected UI/Copy (Figma)**:
  - `<Exact titles, labels, button copy, badge/icon states, number formatting, empty/error copy, and key layout expectations from Figma>`

### TC-02: <Short Scenario Title>

- **Precondition**:
  - ...
- **Steps**:
  1. ...
- **Expected Behavior (PRD)**:
  - ...
- **Expected UI/Copy (Figma)**:
  - ...
```
