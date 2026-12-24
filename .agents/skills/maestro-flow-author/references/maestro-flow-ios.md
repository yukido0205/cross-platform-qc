# Maestro flow — behavior mode

Load this only when writing or fixing a flow.

## Semantic Directory Layout & Naming Conventions

Never use cryptic single-letter abbreviations like `s3`, `f3`, `s2s4`, `f5`. Folders and files must be **self-descriptive**, making it immediately obvious WHAT is being verified.

### Structure:
```
<work>/.maestro/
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

1. **Discover helpers & prove live first (Maestro MCP):**
   - Glob `<work>/.maestro/**/_shared/` and `<work>/.maestro/_nav/` first and reuse existing `_nav/`, `_setup-*`, `_reset-*` helpers instead of inventing per-ticket duplicates.
   - Inspect with `mcp__maestro__inspect_screen` **at most once per newly visited screen** to get the runtime `id` / `text` selectors. No ad-hoc `maestro hierarchy` dumps or screenshots. Do NOT read application source code.
   - Put a whole AC's interactions + assertions in **one `mcp__maestro__run`** and fix a selector mismatch on the spot.
   - A random overlay (coachmark, promo, rating, system alert) blocks the screen → dismiss it and add a specific rule (`when_visible` + tap `actions`, `id` / `text` regexes) to `maestro/iOS/_shared/popups.json` (template: `.agents/skills/maestro-flow-author/templates/popups.json`).
2. **Freeze standalone flows:**
   - Write every passing AC to `<work>/.maestro/<RUN>/<NN-domain>/ac-NN-<slug>.yaml` in batched `Write` calls, each with an active standalone precondition: `launchApp: { clearState: false, stopApp: true }` + `_nav/` / `_setup-*` steps that establish the tab/filter/toggle/flag state rather than assert a warm state, so `suite-runner.py` can run each flow alone.
   - Flags, experiment variants or mock switches: `_setup-<state>.yaml` / `_reset-<state>.yaml` helpers in `_shared/`, never a manually pre-toggled simulator.
3. **Validate statically + 1× file check:**
   - `python3 .agents/skills/maestro-flow-author/scripts/validate-flow.py maestro/iOS/<feature>/`, then run the frozen file(s) once from disk in one `mcp__maestro__run` call (`files:`) to prove `runFlow` paths, cold-launch state setup and `onFlowComplete` hooks. Still no `suite-runner.py` in the same session.

## One flow = one acceptance line

```yaml
# <RUN> AC-n — PRD §<section>: <the acceptance line, verbatim>
# Account Requirement: <optional — e.g. signed-in account with >= 1 saved item>
appId: com.example.app
name: "AC-n <the line as a sentence>"
---
- launchApp:
    clearState: false          # keep the session the simulator is already signed in with
    stopApp: true              # drop stale alerts, sheets, search text and the nav stack
- runFlow: ../../_nav/<screen>.yaml   # relative to this file: <RUN>/<NN-domain>/ → .maestro/_nav/
- tapOn:
    id: "<resource-id>"        # id first (accessibilityIdentifier); text only when the node has no id
- assertVisible:
    id: "<resource-id>"
- assertNotVisible:
    text: "<what the PRD says must not show>"
- echo: "AC-n: <the line as a sentence> - verified"
```

## Initial UI state & account portability

1. **Seeded data vs UI state (default split):**
   - **Data (outside Maestro):** the QA account already holds the records, items, or role the AC needs. Missing on this simulator → `# Account Requirement:` in the header and stop with `BLOCKED`; don't make every flow create data through the UI.
   - **Exception:** create/clean data with `_setup-<entity>.yaml` / `_reset-<entity>.yaml` only when the user asks for it or the AC itself is a create/edit/delete flow.
   - **UI state (always inside Maestro):** normalize tab, filter, toggle and search box idempotently before asserting (`stopApp: true` already clears the nav stack and open sheets).
2. **Idempotent setup — guard, never blindly toggle.** Tapping a tab by id is idempotent; tapping a switch or filter chip flips it the wrong way when it was already on. State should live in `isSelected` / `accessibilityValue`, never in the id, so guard on the state:
   ```yaml
   - runFlow:
       when:
         notVisible:
           id: "saved_items_filter_chip"
           selected: true            # UIKit isSelected
       commands:
         - tapOn:
             id: "saved_items_filter_chip"
   ```
   An AC that changes persisted state (saved filter, sort, toggle) restores it:
   ```yaml
   onFlowComplete:
     - runFlow: ../_shared/_reset-filter.yaml
   ```
3. **Account- & simulator-agnostic selectors (never hardcode account data):**
   - Structural: `id: "saved_items_row_.*"` + `index: 0`, not a specific user/item name.
   - Cross-screen match:
     ```yaml
     - copyTextFrom:
         id: "saved_items_title_label"
         index: 0
     - tapOn:
         id: "saved_items_row_.*"
         index: 0
     - assertVisible:
         text: "${maestro.copiedText}"
     ```
   - Format or static copy: a regex (`".*@.*\\..*"`) or static UI label, never a real email, phone, name, or count copied from `inspect_screen`.
   - Credentials, only when the prompt requires a login: `${TEST_EMAIL}` / `${TEST_PASSWORD}` env vars, never plaintext in YAML.

Rules:
- **Select by id.** Use the element's `accessibilityIdentifier`. For list rows, use a regex (`saved_items_row_.*`) or `index:`. State lives in `accessibilityValue` (`selected` / `not_selected`), never in the id. If a screen has no accessibility IDs, report the gap rather than falling back to coordinates.
- **Every flow cites `PRD §n`** in its header. When the PRD moves, grep `<work>/.maestro/` for that `§`.
- **Assert what the line claims, nothing else.** Extra assertions are extra failures to triage.
- **Never type credentials.** Flows assume an already signed-in simulator. Signed out → stop with
  `BLOCKED` (see SKILL.md, "When something is missing") so the user signs in by hand.
- **No `takeScreenshot` in flows**, and no `take_screenshot` calls while passing — an image only for a failure.
- A screen reachable only through a long tap path: write the path once in `_nav/`, never inline.

## Execution & Debugging

- **Regression / re-runs:** frozen flows run in one pass in a fresh session:
  ```bash
  python3 .agents/skills/maestro-flow-runner/scripts/ios/suite-runner.py maestro/iOS/<feature>/ -m step
  ```
- **A frozen flow fails:** read its `debug/digest_<ac>_<ts>.md` first (see ios-test-runner). Live confirmation, if needed, is at most 1–2 MCP calls (`inspect_screen`), then fix the YAML or `popups.json` and resume with `--resume --no-reset`.
