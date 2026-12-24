# Lean Discovery — Source Reconciliation, State Matrix & Slicing (Phase 0)

Save to: `e2e/<feature>/DISCOVERY.md`
Optional raw Figma extract (for large multi-screen designs): `e2e/<feature>/FIGMA-CACHE.md`

> **Purpose (Three Amigos — PM/BA, Android/iOS Dev, QC):**
> Reconcile PRD and Figma, lock the 4-state UI Matrix (`Loading`, `Content`, `Empty`, `Error`), identify Integration Points and Edge Cases (using `references/edge-case-checklist.md`), and optionally slice large Epics **before** writing `e2e/<feature>/<feature>.feature`.
> Keep 100% black-box: never reference internal classes, ViewModels, API paths, or database tables.
> **Chat-Only Slack Snippets:** Output copy-pasteable PM/Design clarification messages in chat (`👉 [A]` vs `👉 [B]`, UX/Visual terms only) — never bloat `DISCOVERY.md` with Slack drafts.

---

```markdown
# Discovery — <Feature Name>

- **Feature Slug**: `<feature>`
- **Date**: `YYYY-MM-DD`
- **Authoring Mode**: `Single-Pass (≤ 12 TCs)` | `Slice-by-Slice (Large Epic)`
- **Sources**:
  - **PRD**: `<link or doc path>`
  - **Figma**: `<Figma URL / node>` *(raw copy/tokens cached in `FIGMA-CACHE.md` if multi-screen)*
  - **Dev PLAN.md (Optional, §§ 1–3 only)**: `<path or N/A — never read CONTRACT.md or source code>`
  - **Test Account / Seed Data Requirements**: `<e.g. QA account with balance >= $100 and >= 1 saved item>`

## 1 · Scope & Screen Map

- **User Story**: As a `<persona>`, I want to `<goal>`, so that `<business value>`.
- **In Scope**: `<screens, states, user journeys covered>`
- **Out of Scope**: `<deferred items, backend-only tasks>`

| Screen | Figma Node ID | Owning Slice | Known Traps / Stale Frames |
| :--- | :--- | :--- | :--- |
| `<e.g. Checkout>` | `<node_id>` | `slice-01` | `<e.g. Node 1:23 is outdated; use 4:56 / FIGMA-CACHE.md#checkout>` |

---

## 2 · Open Questions & Assumptions in Force (PRD vs Figma Reconciliation)

> Every ambiguity carries a defensive `Assumption in Force` so test design is never blocked. Tag dependent scenarios with `@Assumption` in `<feature>.feature`.

| Q-ID | Conflict / Gap (PRD vs Figma) | Risk if Wrong | Assumption in Force | Owner | Impact |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `Q-01` | PRD §2.1 says inline banner; Figma `4:56` shows bottom sheet | Android & iOS diverge on error UI | Follow Figma `4:56` bottom sheet until PM rules otherwise | PM / Design | `@AC-02` / `TC-02` |

<details>
<summary>Resolved Questions (0)</summary>

| Q-ID | Final Ruling | Superseded Assumption | Impact |
| :--- | :--- | :--- | :--- |
| — | — | — | — |

</details>

---

## 3 · UI State Matrix & Integration Points (Mandatory)

### 3.1 UI State Matrix (Loading / Content / Empty / Error)
| Screen / Flow | Loading (`@State-Loading`) | Content (`@State-Content`) | Empty (`@State-Empty`) | Error (`@State-Error`) |
| :--- | :--- | :--- | :--- | :--- |
| `<e.g. Checkout>` | Button spinner + CTA disabled (`TC-04`) | Shows wallet balance & items (`TC-01`) | N/A — Cart blocks empty checkout | Inline error / network retry (`TC-02`, `TC-05`) |

### 3.2 Integration & Compatibility Points (`@Integration`)
- **Entry Points & Navigation**: `<e.g. reachable from Cart tab AND Buy-Now deep link; back returns to Cart>`
- **Permissions / Tiers / Roles**: `<e.g. guest user redirected to Login; unverified account sees KYC prompt>`
- **Cross-Feature & Persistence Invariants (`act → leave → reopen`)**: `<e.g. wallet balance updates on Home/Profile after payment and survives app restart>`

---

## 4 · Example Mapping & Slices Overview

> For small features (≤ 12 TCs), use one slice (`slice-01`). For large Epics, formulate `<feature>.feature` one slice at a time (`@slice-01`, `@slice-02`, ...) to prevent attention dilution.

| Slice | AC IDs | Business Rule (PRD) | Concrete Examples (Happy + Anomaly Triangle) | UI / Copy Truth (Figma) | Status |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `slice-01` | `@AC-01` | Sufficient wallet balance completes checkout | - `TC-01` (`@P0`): Balance $100, order $50 → Paid, balance $50 persists after reopen | Title `"Payment Successful"`, green check, CTA `"View Order"` | `READY` |
| `slice-01` | `@AC-02` | Invalid or insufficient inputs rejected cleanly | - `TC-02`: Balance $20 → blocked<br>- `TC-03`: Expired promo → inline error | `"Insufficient wallet balance"` / `"Promo code has expired"` | `READY` |
| `slice-01` | `@AC-03` | Resilient under double-tap & network failure | - `TC-04` (`@E2E-Stress`): Rapid 3x tap Confirm → single order only<br>- `TC-05` (`@E2E-Fault`): Offline submit → error + retry | Retry banner `"No internet connection"` | `READY` |

---

## 5 · Ubiquitous Language Glossary

Use these exact domain terms and UI labels across PRD, Figma, `.feature`, Android, iOS, and issue reports:

| Domain Term | Meaning | Exact UI Label (Figma) |
| :--- | :--- | :--- |
| `Wallet Balance` | Available spendable funds on the user account | `"Wallet Balance"` |
| `Primary Checkout CTA` | Button that submits the order | `"Confirm Payment"` |
```
