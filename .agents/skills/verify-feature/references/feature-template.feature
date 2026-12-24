# Master BDD Specification Template (Single Source of Truth — verify-feature Phase 1)
# Save to: e2e/<feature>/<feature>.feature
# Optional Shift-Left mirror for Android & iOS dev teams: <SHARED_DIR>/<feature>/<feature>.feature
#
# Rules:
#   - 100% Black-Box: describe user-observable behavior & Figma UI/copy only (no ViewModel, API paths, resource-id, or pixel coordinates).
#   - Immutable IDs: every Scenario carries @TC-01..@TC-N; every Scenario Outline Examples table MUST include a `tc_id` column.
#   - Required tags: @TC-XX, priority (@P0..@P3), and execution mode (@E2E-Real | @E2E-Fault | @E2E-Stress | @Unit-Test-Delegated).
#   - Recommended tags: @AC-XX (enables automatic AC Coverage Map in LIVING-DOCS.md), @State-Loading/@State-Empty/@State-Error, @Integration, @slice-NN.
#   - Annotate Then/And assertions with [PRD] (functional behavior) and [Figma] (exact UI/copy/layout) for Phase 3 Parity Audit.
#   - Validate before sign-off:
#       python3 .agents/skills/verify-feature/scripts/validate_feature.py e2e/<feature>/<feature>.feature

@feature-checkout @slice-01
Feature: Checkout with Wallet Balance
  PRD: <PRD link or doc path>
  Figma: <Figma URL / node>
  Spec / Notes: <additional spec or N/A>
  Test Account: Signed-in QA account with wallet balance >= $100 and 1 item in Cart

  Background:
    Given the user is signed in with a verified QA account
    And the app is on the "Cart" screen with 1 item priced at "$50"

  Rule: Sufficient wallet balance completes checkout and persists updated balance

    @TC-01 @AC-01 @P0 @E2E-Real @State-Content @Integration
    Scenario: Complete checkout with sufficient wallet balance and verify persisted balance
      Given the user has a wallet balance of at least "$100"
      When the user taps "Checkout"
      And selects payment method "Wallet"
      And taps "Confirm Payment"
      And reopens the "Wallet" screen after returning home
      Then [PRD] the order is created, the app navigates to Order Confirmation, and the wallet balance remains decreased by "$50" after reopening
      And [Figma] the confirmation screen shows title "Payment Successful", a green check icon, and primary button "View Order"

  Rule: Invalid or insufficient payment inputs are rejected with clear guidance

    @AC-02 @P1 @E2E-Real @State-Error
    Scenario Outline: Reject checkout when promo code or wallet balance is invalid
      Given the user is on the Checkout payment step with "<precondition_state>"
      When the user enters "<input_value>" and taps "Confirm Payment"
      Then [PRD] checkout does not submit and the user remains on the Checkout screen
      And [Figma] an inline error "<expected_copy>" is displayed below the input

      Examples:
        | tc_id | precondition_state       | input_value | expected_copy              |
        | TC-02 | wallet balance $20       | Wallet      | Insufficient wallet balance |
        | TC-03 | expired promo code field | EXPIRED2025 | Promo code has expired     |

  Rule: Checkout remains safe under rapid double-submit and offline failures

    @TC-04 @AC-03 @P1 @E2E-Stress @State-Loading
    Scenario: Rapid double-tap on Confirm Payment does not create duplicate orders
      Given the user is on the Checkout payment step with wallet balance "$100"
      When the user taps "Confirm Payment" 3 times rapidly
      Then [PRD] the CTA enters a loading disabled state and only 1 order is created
      And [Figma] a loading indicator appears inside "Confirm Payment" while submitting

    @TC-05 @AC-03 @P1 @E2E-Fault @State-Error
    Scenario: Offline checkout preserves user state and allows retry
      Given the user is on the Checkout payment step and network connectivity is disabled
      When the user taps "Confirm Payment"
      Then [PRD] no order is created and the selected payment method remains preserved for retry
      And [Figma] an error banner "No internet connection" with a "Retry" action is shown
