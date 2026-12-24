# Issue Verification State & Plan — `<issue-id>`

Save to: `e2e/issues/<issue-id>/ISSUE-VERIFY.md`

> **Single Resumable State File (`verify-issue`):**
> Tracks Intake, Baseline status, Fix-Shape Probes, 3-Tier Verification Matrix, and Loop Log in one file so sessions can `/clear` between pre-fix baseline and post-fix verification without losing context.
> Keep **100% Strict Black-Box**: record user/dev root-cause summaries in behavioral/screen terms only — never read app source code.

---

```markdown
# Issue Verification — <ISSUE-ID>: <Short Bug Title>

- **Phase**: `1 (Intake)` | `2 (Baseline)` | `3-4 (Post-Fix & Regression)` | `5 (Report & Lock-In)`
- **Gate Passed**: `0` | `1` | `2`
- **Track**: `Fast` | `Full`
- **Target Platforms**: `Android & iOS` | `Android Only` | `iOS Only`
- **Crash / Flaky / Race Bug?**: `Yes (require 2x clean stability pass)` | `No`
- **Source Ticket**: `<Jira/Linear URL or issues/<feature>/ISSUE-TC-XX-*.md>`
- **Owning Feature (for Lock-in & Regression)**: `<feature-slug>`

---

## 1 · Bug Summary & User/Dev Fix Context (Black-Box Input)

- **Reported Symptom (Actual before fix)**: `<Exact error/crash/wrong copy/wrong state>`
- **Expected Behavior (PRD / Figma)**: `<What MUST happen after fix>`
- **Root Cause Summary (from user/dev — no source read)**: `<1–3 bullets in behavioral terms>`
- **Fix Shape Classification**: `[ ] Data/Validation` · `[ ] Bypass/Guard` · `[ ] State/Cache` · `[ ] Timing/Async` · `[ ] UI/Copy`
- **Reported Blast Radius (Affected Screens / Shared Components)**: `<Screens or modules dev/user flagged>`

---

## 2 · Baseline Strategy (Before vs. After Proof)

- **Baseline Mode**: `VERIFIED_FAIL` *(pre-fix build or prior `result/` FAIL artifact)* | `TICKET_EVIDENCE_ONLY` | `UNVERIFIED_NO_PREFIX_BUILD`
- **Prior Evidence Path (if any)**: `<e.g. result/<feature>/<old-run-id>/android/screenshots/TC-03.png or N/A>`
- **Triggering Precondition Proof**: `<How BV-01 guarantees it enters the exact failing condition>`

---

## 3 · 3-Tier Verification Matrix

### Tier 1 — Direct Fix (`@Direct-Fix`)
| ID | Title | Precondition & Steps | Expected Behavior (Asserted in Flow) | Flow File |
| :--- | :--- | :--- | :--- | :--- |
| `BV-01` | Exact bug reproduction | `<Given ... When ...>` | `<Then [PRD]/[Figma] expected fixed result>` | `bv-01-repro-<slug>.yaml` |

### Tier 2 — Bug Variants (`@Bug-Variant`, derived from Fix-Shape Probes)
| ID | Fix-Shape Probe | Variant Scenario | Expected Behavior | Flow File |
| :--- | :--- | :--- | :--- | :--- |
| `BV-02` | `Data/Boundary` | `<e.g. enter 0 / negative / huge value>` | `<Safe validation, no crash>` | `bv-02-variant-<slug>.yaml` |
| `BV-03` | `Shared Screen / State` | `<e.g. same input on Screen B or after reopen>` | `<Consistent fixed behavior>` | `bv-03-variant-<slug>.yaml` |

### Tier 3 — Targeted Regression & Lifecycle Invariants (`@Targeted-Regression`)
| Scope | Target Suite / Flow | Execution Method | Why in Blast Radius |
| :--- | :--- | :--- | :--- |
| Existing Feature `@P0` | `maestro/<Platform>/<feature>/` (`--tag @P0`) | **0-token** `run_suite.py` | Core flows sharing state/screen |
| Adjacent Screen / Lifecycle | `<e.g. kill & relaunch via stopApp: true / Screen B>` | Frozen flow or smoke check | Verify no side-effect breakage |

---

## 4 · Lock-In Plan (After `VERIFIED_FIXED`)

- **Target Feature Spec**: `e2e/<feature>/<feature>.feature` (append next sequential `@TC-NN @Regression @Issue-<issue-id>`)
- **Flows to Promote**: `bv-01-repro-<slug>.yaml` *(+ selected variant if high-value)*
- **Lock-In Status**: `PENDING` | `LOCKED_IN` | `SKIPPED (reason)`

---

## 5 · Loop Log

- `YYYY-MM-DD HH:MM`: `<Phase / result summary / findings>`
```
