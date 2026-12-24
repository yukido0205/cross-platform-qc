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

## Authoring & Recovery Reference

- **First-time AC authoring:** `maestro-flow-author` (prove live via Maestro MCP `inspect_screen` + `run`, then freeze standalone `.yaml` flows and validate with `validate-flow.py`).
- **Overlay registry (`<work>/.maestro/_shared/popups.json`):** when a flow fails on a known overlay (a `popups.json` rule or a built-in ATT / location / notification / Save Password alert), `suite-runner.py` taps it away and warm-retries the flow once, without terminating the app. An unknown overlay stops that flow with `LIKELY_CAUSE: BLOCKED_BY_OVERLAY` and no issue file. Put `@keep-dialogs` in a flow's header comment when the flow itself tests a dialog.

## One flow = one acceptance line

```yaml
# <RUN> AC-n — PRD §<section>: <the acceptance line, verbatim>
appId: com.example.app
name: "AC-n <the line as a sentence>"
---
- launchApp:
    clearState: false          # keep the session the simulator is already signed in with
    stopApp: true              # drop stale alerts, sheets and the nav stack
- runFlow: ../../_nav/<screen>.yaml   # relative to this file: <RUN>/<NN-domain>/ → .maestro/_nav/
- tapOn:
    id: "<resource-id>"        # id first (accessibilityIdentifier); text only when the node has no id
- assertVisible:
    id: "<resource-id>"
- assertNotVisible:
    text: "<what the PRD says must not show>"
- echo: "AC-n: <the line as a sentence> - verified"
```

Rules:
- **Select by id.** Use the element's `accessibilityIdentifier`. For list rows, use a regex (`saved_items_row_.*`) or `index:`. State lives in `accessibilityValue` (`selected` / `not_selected`), never in the id. If a screen has no accessibility IDs, report the gap rather than falling back to coordinates.
- **Every flow cites `PRD §n`** in its header. When the PRD moves, grep `<work>/.maestro/` for that `§`.
- **Assert what the line claims, nothing else.** Extra assertions are extra failures to triage.
- **Never type credentials.** Flows assume an already signed-in simulator. Signed out → stop with
  `BLOCKED` (see SKILL.md, "When something is missing") so the user signs in by hand.
- **No `takeScreenshot` in flows**, and no `take_screenshot` calls while passing — an image only for a failure.
- A screen reachable only through a long tap path: write the path once in `_nav/`, never inline.

## Execution & Debugging

- **Standard execution:** frozen YAML in one pass via `suite-runner.py` (`-m step` runs every flow of the step and block-waits for the external Terminal's summary):
  ```bash
  python3 .agents/skills/maestro-flow-runner/scripts/ios/suite-runner.py maestro/iOS/<feature>/ -m step
  ```
- **1-read failure triage:** read the failed flow's `debug/digest_<ac>_<ts>.md` first (`LIKELY_CAUSE`, Maestro error, flow YAML, prioritized visible nodes, filtered unified log). If `BLOCKED_BY_OVERLAY` or `SELECTOR_NOT_FOUND` needs live confirmation, use **at most 1–2 MCP calls** (`inspect_screen`), update `<work>/.maestro/_shared/popups.json` or the YAML selector, and resume with `suite-runner.py <target> --resume --no-reset`.
