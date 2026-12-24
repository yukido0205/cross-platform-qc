# Master BDD Specification Template (Single Source of Truth — Phase 1)
# Save to: e2e/<feature>/<feature>.feature
# Optional Shift-Left mirror for Android & iOS dev teams: <SHARED_DIR>/<feature>/<feature>.feature
#
# Rules:
#   - 100% Black-Box: describe user-observable behavior & Figma UI/copy only (no ViewModel, API paths, resource-id, or pixel coordinates).
#   - Immutable IDs: every Scenario carries @TC-01..@TC-N; every Scenario Outline Examples table MUST include a `tc_id` column.
#   - Required tags: @TC-XX, priority (@P0..@P3), and execution mode (@E2E-Real | @E2E-Fault | @E2E-Stress | @Unit-Test-Delegated).
#   - Annotate Then/And assertions with [PRD] (functional behavior) and [Figma] (exact UI/copy/layout) for Step 3 Parity Audit.
#   - Validate before sign-off:
#       python3 .agents/skills/cross-platform-qc/scripts/validate_feature.py e2e/<feature>/<feature>.feature

@feature-checkout
Feature: Checkout with Wallet Balance
  PRD: <PRD link or doc path>
  Figma: <Figma URL / node>
  Spec / Notes: <additional spec or N/A>
  Test Account: Signed-in QA account with wallet balance >= 100,000 VND and 1 item in Cart

  Background:
    Given the user is signed in with a verified QA account
    And the app is on the "Cart" screen with 1 item priced at "50,000 VND"

  Rule: Sufficient wallet balance completes checkout immediately

    @TC-01 @P0 @E2E-Real
    Scenario: Complete checkout with sufficient wallet balance
      Given the user has a wallet balance of at least "100,000 VND"
      When the user taps "Checkout"
      And selects payment method "Wallet"
      And taps "Confirm Payment"
      Then [PRD] the order is created, wallet balance decreases by "50,000 VND", and the app navigates to the Order Confirmation screen
      And [Figma] the screen shows title "Payment Successful", a green check icon, and primary button "View Order"

  Rule: Invalid or insufficient payment inputs are rejected with clear guidance

    @P1 @E2E-Real
    Scenario Outline: Reject checkout when promo code or wallet balance is invalid
      Given the user is on the Checkout payment step with "<precondition_state>"
      When the user enters "<input_value>" and taps "Confirm Payment"
      Then [PRD] checkout does not submit and the user remains on the Checkout screen
      And [Figma] an inline error "<expected_copy>" is displayed below the input

      Examples:
        | tc_id | precondition_state       | input_value | expected_copy              |
        | TC-02 | wallet balance 20,000 VND | Wallet      | Insufficient wallet balance |
        | TC-03 | expired promo code field | EXPIRED2025 | Promo code has expired     |
