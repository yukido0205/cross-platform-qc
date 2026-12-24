# BDD Discovery — Example Mapping & Ubiquitous Language (Phase 0)

Save to: `e2e/<feature>/DISCOVERY.md`

> **Purpose (Three Amigos — PM/BA, Android/iOS Dev, QC):**
> Align on user-observable rules, concrete examples, UI/copy truth, and open questions **before** formulating `e2e/<feature>/<feature>.feature` (and ideally before Android & iOS development starts).
> Keep 100% black-box: never reference internal classes, ViewModels, API paths, or database tables.

---

```markdown
# Discovery — <Feature Name>

- **Feature Slug**: `<feature>`
- **Date**: `YYYY-MM-DD`
- **Sources**:
  - **PRD**: `<link or doc path>`
  - **Figma**: `<Figma URL / node>`
  - **Spec / Notes**: `<additional notes or N/A>`
- **Participants (Three Amigos)**: PM/BA, Android Dev, iOS Dev, QC

## User Story

- **As a** `<user persona>`
- **I want to** `<goal / action>`
- **So that** `<business value / outcome>`

## Scope & Out of Scope

- **In Scope**: `<screens, states, user journeys covered>`
- **Out of Scope**: `<deferred items, backend-only tasks>`
- **Test Account / Seed Data Requirements**: `<e.g. QA account with balance >= 100,000 VND and >= 1 saved item>`

---

## Example Mapping

| Business Rule (PRD) | Concrete Examples (→ Scenarios) | UI / Copy Truth (Figma) | Open Questions |
| :--- | :--- | :--- | :--- |
| **Rule 1**: `<e.g. Wallet payment succeeds when balance >= order total>` | - `TC-01`: Balance 100k, order 50k → Paid, balance 50k | Title `"Payment Successful"`, green check icon, CTA `"View Order"` | Should balance update immediately or after pull-to-refresh? |
| **Rule 2**: `<e.g. Insufficient balance blocks checkout>` | - `TC-02`: Balance 20k, order 50k → Error banner, CTA disabled | Banner `"Insufficient balance"`, CTA `"Top Up"` | Does iOS show inline error or bottom sheet? |

---

## Ubiquitous Language Glossary

Use these exact domain terms and UI labels across PRD, Figma, `.feature` scenarios, Android, iOS, and defect tickets:

| Domain Term | Meaning | Exact UI Label (Figma) |
| :--- | :--- | :--- |
| `<e.g. Wallet Balance>` | Available spendable funds on the user account | `"Wallet Balance"` |
| `<e.g. Primary Checkout CTA>` | Button that submits the order | `"Confirm Payment"` |

---

## Open Questions Log (Resolve Before Sign-Off)

- [ ] **Q1**: `<Ambiguity between PRD and Figma or between Android & iOS behavior>` — _Owner: PM / Design_
- [ ] **Q2**: `<Edge case handling when offline or empty state>` — _Owner: PM / Dev_
```
