# Black-Box Mobile Edge Case Discovery Checklist

Run these probes against every user story during **Phase 0 (`DISCOVERY.md`)** of `verify-feature`. PRDs almost never list them explicitly; each relevant hit MUST become an Open Question (with an `Assumption in Force`) or an executable scenario in `<feature>.feature`.

> **Iron Rule:** Hits under **Network & Failure**, **Lifecycle & Navigation**, and **UI State Matrix** MUST become concrete test scenarios (`@E2E-Fault`, `@E2E-Stress`, `@State-*`, or `@Unit-Test-Delegated`). A risk bullet alone is not enough — nothing makes a risk bullet get executed.

## 1. State, Boundaries & Data
- **Empty & First-Run:** Zero items, brand-new account, empty search result. Does the exact Figma Empty State copy/illustration appear?
- **Scale & Pagination:** 1 item vs. dozens/hundreds — does the list paginate, scroll smoothly, and keep sticky headers/CTAs usable?
- **Text Extremes:** Very long names/addresses, multi-line input, leading/trailing spaces, emojis, special characters (`'`, `"`, `<`, `&`).
- **Numeric Extremes:** `0`, negative numbers, decimal rounding, currency formatting (`$1,000.00` vs `1.000,00`), very large amounts/IDs.
- **Missing / Unexpected Data (Safe Fallback):** When an optional field is absent or a status is unrecognized, does the UI fall back to a neutral safe state rather than displaying an optimistic/misleading badge or crashing?

## 2. User, Permissions & Multi-Account
- **Auth & Roles:** Guest / logged-out / expired session mid-flow; free vs. paid tier; role-gated actions.
- **OS Permissions:** Denied once, denied forever ("Don't ask again" / iOS Settings redirect), or revoked while the app is backgrounded (camera, photos, location, notifications).
- **Account Switch / Logout:** Switch from Account A to Account B — does any cached data or badge from Account A leak into Account B?

## 3. Network, Failure & Resiliency (`@E2E-Fault` / `@E2E-Stress`)
- **Connectivity:** Offline before opening the screen; goes offline right before submitting; slow/flaky connection (loading state visible, no frozen screen).
- **Error Recovery:** 4xx validation error vs. 5xx server error vs. timeout — is user input preserved so they can retry without re-typing?
- **Duplicate Submission (`@E2E-Stress`):** Spam tap / rapid double-tap on primary CTA (Pay, Submit, Save, Follow) — must not create duplicate records or crash.
- **Partial Failure:** Multi-step or batch action (e.g. uploading 3 images where 1 fails) — clear feedback and safe recovery.

## 4. Lifecycle, Persistence & Navigation (`@Integration` / `@E2E-Stress`)
- **Stored Data Invariant (`act → leave → reopen → observe`):** After creating, editing, or deleting data, leave the screen (and/or kill & relaunch the app with `stopApp: true`) and reopen — verify the new state truly persisted and did not revert.
- **Mid-Flight Interruption:** Tap Back, dismiss sheet, or background/resume (`Home` → relaunch) while a request is in flight — no crash, no stale overwrite.
- **Unsaved Work:** Press Back / swipe-back mid-form — does a discard confirmation appear as specified?
- **Multiple Entry Points:** Same screen opened from tab vs. deep link vs. notification — does Back return to the expected destination?
- **Display & System Changes:** Orientation/rotation (if supported), dark mode vs. light mode, system font scaling.

## 5. Abandonment & Armed State
Whenever a feature *configures* something that acts later (schedule, recurring payment, reminder, auto-renew, publish):
- If the user abandons halfway (Back / force-quit), does anything stay **armed** unintentionally?
- Confirm which exact step commits vs. notifies ("Save draft" ≠ "Publish / Send").

## 6. Entity Lifecycle & History
- **Delete / Remove with History:** Removing an item/participant that already has orders, replies, or logs — does history survive cleanly or leave broken/blank rows?
- **Edit Parent After Children Exist:** Editing a profile/address/rule after past records exist — do past records stay accurate while new ones use the update?

## 7. Time, Locale & Units
- **Time Boundaries:** Midnight rollover ("Today" / "Yesterday"), timezone differences, expiry timestamps.
- **Localization & Formatting:** Translated copy up to 2× longer (truncation/clipping check on smaller screens), currency/date/unit formatting parity between Android and iOS.

## 8. Accessibility & Visual Fidelity (Android vs iOS Parity)
- **Touch Targets:** Interactive controls comfortably tappable (≥ 48dp Android / ≥ 44pt iOS) without overlap.
- **Visual Hierarchy:** Truncation/ellipsis, disabled vs. enabled CTA contrast, badge/icon color parity, no meaning conveyed by color alone.
