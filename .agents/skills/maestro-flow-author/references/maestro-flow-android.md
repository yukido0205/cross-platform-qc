# Maestro flow — behavior mode

Load this only when writing or fixing a flow.

## Semantic Directory Layout & Naming Conventions

Never use cryptic single-letter abbreviations like `s3`, `f3`, `s2s4`, `f5`. Folders and files must be **self-descriptive**, making it immediately obvious WHAT is being verified.

### Structure:
```
.maestro/
  _nav/<screen>.yaml                    # Reusable navigation subflows
  <TICKET_OR_EPIC>/                     # e.g., PROJ-123
    ├── <step_num>-<feature-slug>/      # Descriptive feature folder (e.g., 03-checkout-payment)
    │   ├── ac-01-<behavior-slug>.yaml # Acceptance flow (e.g., ac-01-submit-disabled-when-empty.yaml)
    │   ├── ac-02-<behavior-slug>.yaml
    │   └── design/
    │       └── <screen-state>.tsv
    ├── regression/                     # Regression suite for epic
    │   ├── r-01-<scenario-slug>.yaml
    │   └── r-02-<scenario-slug>.yaml
    └── e2e-runs/                       # Test logs & checkpoint.json
        └── issues/                     # Auto-generated defect reports
```

### Folder Naming Rules:
- ❌ **Forbidden (Cryptic):** `s3`, `f3`, `s2s4`, `s8`, `f5`
- ✅ **Standard (Semantic):**
  - `<index>-<feature-domain>`: `01-auth-login`, `02-cart-items`, `03-checkout-payment`, `04-order-history`
  - Or explicit prefixes: `slice-03-checkout-payment`, `fix-01-auth-prompt`

### File Naming Rules:
- Format: `<type>-<index>-<verbatim-intent-slug>.yaml`
- Examples:
  - `ac-01-submit-disabled-when-empty.yaml`
  - `ac-02-coupon-code-validation.yaml`
  - `r-05-removing-last-item-disables-checkout.yaml`
- Internal helper flows must start with an underscore `_` (e.g. `_seed_order.yaml`) so they are not executed as standalone tests.

`<RUN>` = `<TICKET>` when there is a ticket, else `yyMMdd-<kebab-slug>` (SKILL.md, "Run folder").

## Prove-First, Freeze-After Authoring

1. **Discover Helpers & Prove Live First (Maestro MCP):**
   - Glob `.maestro/**/_shared/` and `.maestro/_nav/` first so you reuse existing `_nav-*`, `_setup-*`, and `_reset-*` helpers rather than inventing duplicate names per ticket.
   - **Never run `adb shell uiautomator dump`** while Maestro is active (Maestro holds Android's `UiAutomation` service so `uiautomator dump` always fails). Always use `mcp__maestro__inspect_screen`.
   - Call `mcp__maestro__inspect_screen` **at most once per newly visited screen** to grab real runtime `id` / `text` selectors. Do NOT read application source code.
   - Batch an entire AC's interactions + assertions into a single `mcp__maestro__run` call and fix any selector mismatch on the spot.
   - If a random app overlay (user guide, promo, rating) blocks the screen, dismiss it and add a specific rule (`when_visible` + `actions`) to `maestro/Android/_shared/popups.json` (template: `.agents/skills/maestro-flow-author/templates/popups.json`).
2. **Freeze Standalone Flows:**
   - Write all passing ACs to `.maestro/<RUN>/<NN-domain>/ac-NN-<slug>.yaml` in batched `Write` calls, each with an active standalone precondition (`launchApp: { clearState: false, stopApp: true }` + `_nav-*` / `_setup-*` steps that actively establish required UI filter/toggle/tab/flag state rather than merely asserting warm state).
   - Use consistent helper naming (`_nav-<screen>.yaml`, `_setup-<state>.yaml`, `_reset-<state>.yaml`) and put reusable helpers in `.maestro/_shared/`. Beware that `launchApp.arguments` / intent extras can behave inconsistently across Android API levels (e.g., API 33 vs API 36, or requiring a second cold start after persisting a setting).
3. **Validate Statically + 1× File Smoke Check:**
   - Run `python3 .agents/skills/maestro-flow-author/scripts/validate-flow.py maestro/Android/<feature>/`, then run the frozen `.yaml` file(s) once from disk via 1 batch `mcp__maestro__run` call to verify `runFlow` paths, initial state normalization, and `onFlowComplete` hooks. Still do not re-run `suite-runner.py` in the same session.

## One flow = one acceptance line

```yaml
# <RUN> AC-n — PRD §<section>: <the acceptance line, verbatim>
# Account Requirement: <optional — e.g. signed-in account with >= 1 seeded order>
appId: com.example.app
name: "AC-n <the line as a sentence>"
---
- launchApp:
    clearState: false          # keep the session the emulator is already signed in with
    stopApp: true              # clear stale dialogs, bottom sheets, search text, and backstack
- runFlow: ../_nav/<screen>.yaml
- tapOn:
    id: "<resource-id>"        # id first (bare XML id or Compose testTag); text only when the node has no id
- assertVisible:
    id: "<resource-id>"
- assertNotVisible:
    text: "<what the PRD says must not show>"
- echo: "AC-n: <the line as a sentence> - verified"
```

## Initial UI State & Account Portability Patterns

1. **Pre-Seeded Data vs. UI State Setup (Default Division of Work):**
   - **Data tier (outside Maestro):** Assume QA test accounts already hold required backend fixtures (orders, roles, balances). If the device account lacks required data, document `# Account Requirement:` and stop with `BLOCKED` instead of having every test create data through UI.
   - **User override:** Only create/clean up data via `_setup-<entity>.yaml` / `_reset-<entity>.yaml` when the prompt explicitly asks to create test data or when the AC itself verifies a create/edit/delete flow.
   - **UI tier (always inside Maestro):** Flows must always normalize screen UI state (`stopApp: true`, tab selection, filters, toggles, search boxes) idempotently before asserting.

2. **Idempotent UI Normalization (`when` Guard — Never Blindly Toggle):**
   - Tapping a tab by `id` is idempotent. Tapping a switch/checkbox/filter chip blindly flips the wrong way if it was already enabled. Guard binary setups with `when`:
   ```yaml
   # Enable filter only if its active state/badge is not already visible
   - runFlow:
       when:
         notVisible:
           id: "chip_active_status_selected"
       commands:
         - tapOn:
             id: "chip_active_status"
   ```
   - If the AC mutates persisted UI state (sort order, saved filter, toggle), restore it with `onFlowComplete`:
   ```yaml
   onFlowComplete:
     - runFlow: ../_shared/_reset-filter-state.yaml
   ```

3. **Account- & Device-Agnostic Selectors (Never Hardcode Account Data):**
   - **Structural selection (`id` + `index: 0`):** Select dynamic list items by element ID/index rather than a user-specific item title:
   ```yaml
   - tapOn:
       id: "order_row_container"
       index: 0
   ```
   - **Cross-screen value match (`copyTextFrom`):** Capture runtime text on Screen A and verify it on Screen B without hardcoding account values:
   ```yaml
   - copyTextFrom:
       id: "order_code_text"
       index: 0
   - tapOn:
       id: "order_row_container"
       index: 0
   - assertVisible:
       text: "${maestro.copiedText}"
   ```
   - **Format / static resource assertions:** Use regex (`".*@.*\\..*"`) or `strings.xml` labels rather than real emails, phones, names, or account balances copied from `inspect_screen`.
   - **Explicit credentials (only when prompt requires login):** Pass via Maestro env vars (`${TEST_EMAIL}`, `${TEST_PASSWORD}`) — never commit plaintext credentials in YAML.

Rules:
- **Select by id.** XML views: the bare `android:id` name (e.g. `btn_submit` — avoids hardcoded flavor package prefixes). Compose: the `Modifier.testTag` string, verbatim (requires `testTagsAsResourceId = true`). On a Compose row the id sits on the tappable node and the label on its child: tap by id, assert the label by text.
- **Every flow cites `PRD §n`** in its header. When the PRD moves, grep `.maestro/` for that `§`.
- **Assert what the line claims, nothing else.** Extra assertions are extra failures to triage.
- **Never type credentials.** Flows assume an already signed-in emulator. Signed out → stop with
  `BLOCKED` (see SKILL.md, "When something is missing") so the user signs in by hand.
- **No `takeScreenshot` in flows**, and no `take_screenshot` calls while passing — an image only for a failure.
- A screen reachable only through a long tap path: write the path once in `_nav/`, never inline.

## Execution & Debugging

- **Standard Execution (Always Preferred):** Run authored YAML files in one continuous pass via `suite-runner.py`:
  ```bash
  python3 .agents/skills/maestro-flow-runner/scripts/android/suite-runner.py maestro/Android/<feature>/ -m step
  ```
- **Fallback Interactive Debugging (Maestro MCP):** Only when fixing a stubborn single flow where static selectors and `suite-runner.py` failure logs aren't enough, you may test inline steps with MCP `run` (`device_id` from `list_devices`), then persist to `.maestro/<RUN>/ac-<n>.yaml` and re-verify via `suite-runner.py`.
