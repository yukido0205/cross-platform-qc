#!/usr/bin/env python3
"""Automated verification tests for the verify-feature Shift-Left BDD pipeline & run_suite.py."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parents[1]
WORKSPACE_ROOT = Path(__file__).resolve().parents[5]
TEMPLATE_FEATURE = (
    WORKSPACE_ROOT
    / ".agents"
    / "skills"
    / "verify-feature"
    / "references"
    / "feature-template.feature"
)
EXTRACT_SH = (
    WORKSPACE_ROOT
    / ".agents"
    / "skills"
    / "maestro-flow-author"
    / "scripts"
    / "extract-acceptance.sh"
)
VALIDATE_FLOW_PY = (
    WORKSPACE_ROOT
    / ".agents"
    / "skills"
    / "maestro-flow-author"
    / "scripts"
    / "validate-flow.py"
)
RUN_SUITE_PY = WORKSPACE_ROOT / "maestro" / "common" / "run_suite.py"
BUILD_MATRIX_PY = SCRIPTS_DIR / "build_parity_matrix.py"
VALIDATE_FEATURE_PY = SCRIPTS_DIR / "validate_feature.py"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from bdd_parser import filter_tc_ids_by_tags, parse_spec_document
from validate_feature import lint_feature


SAMPLE_LEGACY_MD = """# Master QC Test Plan — Legacy Feature

### TC-01: Open saved items
- **Precondition**:
  - User is signed in.
- **Steps**:
  1. Tap "Saved" tab.
- **Expected Behavior (PRD)**:
  - Saved items list loads.
- **Expected UI/Copy (Figma)**:
  - Header shows "Saved Items".

### TC-02: Remove saved item
- **Precondition**:
  - At least 1 saved item exists.
- **Steps**:
  1. Tap "Remove" on first item.
- **Expected Behavior (PRD)**:
  - Item is removed from list.
- **Expected UI/Copy (Figma)**:
  - Toast shows "Removed".
"""


class TestBddPipeline(unittest.TestCase):
    def test_parse_template_feature_with_background_rules_and_outline(self) -> None:
        doc = parse_spec_document(TEMPLATE_FEATURE, strict_ids=True)
        self.assertEqual(doc.source_format, "gherkin")
        self.assertEqual(doc.feature_name, "Checkout with Wallet Balance")
        self.assertEqual(len(doc.background_steps), 2)
        self.assertEqual([s.tc_id for s in doc.specs], ["TC-01", "TC-02", "TC-03", "TC-04", "TC-05"])

        tc01, tc02, tc03, tc04, tc05 = doc.specs
        self.assertIn("Sufficient wallet balance", tc01.rule_name)
        self.assertIn("@P0", tc01.tags)
        self.assertIn("@AC-01", tc01.tags)
        self.assertIn("@E2E-Real", tc01.tags)
        self.assertIn("Order Confirmation", tc01.expected_prd)
        self.assertIn("Payment Successful", tc01.expected_figma)
        self.assertEqual(len(tc01.steps), 4)

        # Scenario Outline expansion + placeholder substitution
        self.assertIn("wallet balance $20", tc02.precondition)
        self.assertIn("Insufficient wallet balance", tc02.expected_figma)
        self.assertIn("EXPIRED2025", tc03.steps[0])
        self.assertIn("Promo code has expired", tc03.expected_figma)
        self.assertIn("@E2E-Stress", tc04.tags)
        self.assertIn("@E2E-Fault", tc05.tags)

    def test_tag_filtering(self) -> None:
        self.assertEqual(filter_tc_ids_by_tags(TEMPLATE_FEATURE, ["@P0"]), ["TC-01"])
        self.assertEqual(filter_tc_ids_by_tags(TEMPLATE_FEATURE, ["P1"]), ["TC-02", "TC-03", "TC-04", "TC-05"])
        self.assertEqual(
            filter_tc_ids_by_tags(TEMPLATE_FEATURE, ["@E2E-Real", "@P1"]),
            ["TC-02", "TC-03"],
        )

    def test_backward_compatible_markdown_parsing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            md_path = Path(tmp) / "QC-TEST-PLAN.md"
            md_path.write_text(SAMPLE_LEGACY_MD, encoding="utf-8")
            doc = parse_spec_document(md_path, strict_ids=True)
            self.assertEqual(doc.source_format, "markdown")
            self.assertEqual([s.tc_id for s in doc.specs], ["TC-01", "TC-02"])
            self.assertEqual(doc.specs[0].expected_figma, 'Header shows "Saved Items".')

    def test_validate_feature_clean_template(self) -> None:
        errors, warnings, count = lint_feature(TEMPLATE_FEATURE)
        self.assertEqual(errors, [])
        self.assertEqual(warnings, [])
        self.assertEqual(count, 5)

        proc = subprocess.run(
            [sys.executable, str(VALIDATE_FEATURE_PY), str(TEMPLATE_FEATURE), "--strict", "--require-ac"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_validate_feature_catches_errors_blackbox_leaks_and_confirmation_bias(self) -> None:
        bad_feature = """Feature: Bad Spec

  @TC-01 @P0 @E2E-Real
  Scenario: Leaks ViewModel and missing Then
    Given CheckoutViewModel is initialized with resource-id btn_pay
    When user sends POST /api/checkout

  @TC-01
  Scenario: Duplicate TC and missing mode tag
    When user taps button
    Then [PRD] something happens

  @TC-02 @P1 @E2E-Real
  Scenario: Another happy path only
    When user views home
    Then [PRD] home opens
    And [Figma] title "Home" is visible
"""
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "bad.feature"
            p.write_text(bad_feature, encoding="utf-8")
            errors, warnings, count = lint_feature(p)
            self.assertEqual(count, 3)
            joined_err = "\n".join(errors)
            joined_warn = "\n".join(warnings)
            self.assertIn("Missing 'Then'", joined_err)
            self.assertIn("Duplicate TC-01", joined_err)
            self.assertIn("Missing execution mode tag", joined_err)
            self.assertIn("black-box leak", joined_warn)
            self.assertIn("Confirmation Bias", joined_warn)

    def test_build_parity_matrix_living_docs_and_ac_coverage_map(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            feature = "checkout"
            run_id = "2026-12-24_2100"

            spec_path = ws / "e2e" / feature / f"{feature}.feature"
            spec_path.parent.mkdir(parents=True, exist_ok=True)
            spec_path.write_text(TEMPLATE_FEATURE.read_text(encoding="utf-8"), encoding="utf-8")

            tcs = ("TC-01", "TC-02", "TC-03", "TC-04", "TC-05")
            for plat in ("android", "ios"):
                shots = ws / "result" / feature / run_id / plat / "screenshots"
                shots.mkdir(parents=True, exist_ok=True)
                for tc in tcs:
                    (shots / f"{tc}.png").write_bytes(b"\x89PNG\r\n\x1a\n")

            def make_pass(plat: str, tc: str, obs: str) -> dict:
                plat_dir = "Android" if plat == "android" else "iOS"
                return {
                    "tc_id": tc,
                    "status": "PASS",
                    "observed": obs,
                    "screenshot": f"result/{feature}/{run_id}/{plat}/screenshots/{tc}.png",
                    "flow": f"maestro/{plat_dir}/{feature}/{tc.lower()}-flow.yaml",
                    "notes": "",
                }

            android_results = {
                "feature": feature,
                "platform": "android",
                "device": "emulator-5554",
                "app_id": "com.example.app",
                "plan_path": f"e2e/{feature}/{feature}.feature",
                "run_id": run_id,
                "results": [
                    make_pass("android", "TC-01", "Title 'Payment Successful', balance reduced to $50."),
                    make_pass("android", "TC-02", "Inline error 'Insufficient wallet balance' shown."),
                    {
                        "tc_id": "TC-03",
                        "status": "FAIL",
                        "observed": "Generic error 'Invalid code' instead of 'Promo code has expired'.",
                        "screenshot": f"result/{feature}/{run_id}/android/screenshots/TC-03.png",
                        "flow": f"maestro/Android/{feature}/tc-03-expired-promo.yaml",
                        "repro_runs": 2,
                        "repro_failures": 2,
                        "notes": "Wrong copy on Android, reproduced 2/2 times.",
                    },
                    make_pass("android", "TC-04", "CTA disabled while loading, 1 order created."),
                    make_pass("android", "TC-05", "Offline banner 'No internet connection' + Retry shown."),
                ],
            }
            ios_results = {
                "feature": feature,
                "platform": "ios",
                "device": "iPhone 16 Pro",
                "app_id": "com.example.ios",
                "plan_path": f"e2e/{feature}/{feature}.feature",
                "run_id": run_id,
                "results": [
                    make_pass("ios", "TC-01", "Title 'Payment Successful', balance reduced to $50."),
                    make_pass("ios", "TC-02", "Inline error 'Insufficient wallet balance' shown."),
                    make_pass("ios", "TC-03", "Inline error 'Promo code has expired' shown."),
                    make_pass("ios", "TC-04", "CTA disabled while loading, 1 order created."),
                    make_pass("ios", "TC-05", "Offline banner 'No internet connection' + Retry shown."),
                ],
            }

            a_json = ws / "result" / feature / run_id / "android" / "results.json"
            i_json = ws / "result" / feature / run_id / "ios" / "results.json"
            a_json.write_text(json.dumps(android_results), encoding="utf-8")
            i_json.write_text(json.dumps(ios_results), encoding="utf-8")

            tok_dir = ws / "e2e" / "token-usage" / feature / run_id
            tok_dir.mkdir(parents=True, exist_ok=True)
            (tok_dir / "android.json").write_text(
                json.dumps({"platform": "android", "total_tokens": 1200, "tool_calls": 4, "maestro_runs": 5, "duration_seconds": 30}),
                encoding="utf-8",
            )
            (tok_dir / "ios.json").write_text(
                json.dumps({"platform": "ios", "total_tokens": 1100, "tool_calls": 4, "maestro_runs": 5, "duration_seconds": 28}),
                encoding="utf-8",
            )

            out_matrix = ws / "result" / feature / run_id / "PARITY-MATRIX.md"
            issues_dir = ws / "issues" / feature

            proc = subprocess.run(
                [
                    sys.executable,
                    str(BUILD_MATRIX_PY),
                    "--plan",
                    str(spec_path),
                    "--android",
                    str(a_json),
                    "--ios",
                    str(i_json),
                    "--token-usage-dir",
                    str(tok_dir),
                    "--out",
                    str(out_matrix),
                    "--issues-dir",
                    str(issues_dir),
                    "--workspace-root",
                    str(ws),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

            living_docs = ws / "result" / feature / run_id / "LIVING-DOCS.md"
            self.assertTrue(out_matrix.is_file())
            self.assertTrue(living_docs.is_file())
            self.assertTrue((tok_dir / "summary.md").is_file())

            living_text = living_docs.read_text(encoding="utf-8")
            self.assertIn("# Living Documentation — Checkout with Wallet Balance", living_text)
            self.assertIn("## AC Coverage Map", living_text)
            self.assertIn("`AC-01`", living_text)
            self.assertIn("`AC-02`", living_text)
            self.assertIn("## State & Risk Coverage", living_text)
            self.assertIn("## Coverage by Business Rule", living_text)
            self.assertIn("Android ❌ FAIL | iOS ✅ PASS", living_text)

            issue_files = list(issues_dir.glob("ISSUE-TC-03-*.md"))
            self.assertEqual(len(issue_files), 1)
            issue_text = issue_files[0].read_text(encoding="utf-8")
            self.assertIn("```gherkin", issue_text)
            self.assertIn("### Quick Verify (0 tokens)", issue_text)
            self.assertIn("--only TC-03", issue_text)
            self.assertIn("verify-issue", issue_text)

    def test_extract_acceptance_on_feature_file(self) -> None:
        proc = subprocess.run(
            ["bash", str(EXTRACT_SH), str(TEMPLATE_FEATURE), "@P0"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("TC-01", proc.stdout)
        self.assertNotIn("TC-02", proc.stdout)

    def test_validate_flow_accepts_bv_issue_flow(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            flow = Path(tmp) / "bv-01-repro-negative-amount.yaml"
            flow.write_text(
                "appId: com.example.app\n---\n- launchApp:\n    stopApp: true\n- assertVisible: \"Checkout\"\n",
                encoding="utf-8",
            )
            proc = subprocess.run(
                [sys.executable, str(VALIDATE_FLOW_PY), str(flow)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_run_suite_tag_filter_and_issue_repro_dry_run(self) -> None:
        tmp_feature = "_tmp_bdd_test_feature"
        tmp_issue = "_tmp_bdd_test_issue"
        flows_dir = WORKSPACE_ROOT / "maestro" / "Android" / tmp_feature
        issue_flows_dir = WORKSPACE_ROOT / "maestro" / "Android" / "_issues" / tmp_issue
        spec_dir = WORKSPACE_ROOT / "e2e" / tmp_feature
        try:
            flows_dir.mkdir(parents=True, exist_ok=True)
            issue_flows_dir.mkdir(parents=True, exist_ok=True)
            spec_dir.mkdir(parents=True, exist_ok=True)
            (spec_dir / f"{tmp_feature}.feature").write_text(
                TEMPLATE_FEATURE.read_text(encoding="utf-8"), encoding="utf-8"
            )
            for name in ("tc-01-wallet.yaml", "tc-02-balance.yaml", "tc-03-promo.yaml"):
                (flows_dir / name).write_text("appId: com.example\n---\n- launchApp\n", encoding="utf-8")
            (issue_flows_dir / "bv-01-repro-crash.yaml").write_text(
                "appId: com.example\n---\n- launchApp\n", encoding="utf-8"
            )

            proc = subprocess.run(
                [
                    sys.executable,
                    str(RUN_SUITE_PY),
                    "--feature",
                    tmp_feature,
                    "--platform",
                    "android",
                    "--tag",
                    "@P0",
                    "--dry-run",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("flows=1", proc.stdout)
            self.assertIn("TC-01:", proc.stdout)
            self.assertNotIn("TC-02:", proc.stdout)

            proc_issue = subprocess.run(
                [
                    sys.executable,
                    str(RUN_SUITE_PY),
                    "--issue",
                    tmp_issue,
                    "--platform",
                    "android",
                    "--mode",
                    "repro",
                    "--only",
                    "BV-01",
                    "--dry-run",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc_issue.returncode, 0, proc_issue.stdout + proc_issue.stderr)
            self.assertIn("issue=_tmp_bdd_test_issue", proc_issue.stdout)
            self.assertIn("mode=repro", proc_issue.stdout)
            self.assertIn("baseline/android", proc_issue.stdout)
            self.assertIn("BV-01:", proc_issue.stdout)
        finally:
            for d in (flows_dir, issue_flows_dir, spec_dir):
                if d.exists():
                    for child in d.iterdir():
                        child.unlink()
                    d.rmdir()
            issues_parent = WORKSPACE_ROOT / "maestro" / "Android" / "_issues"
            if issues_parent.exists() and not any(issues_parent.iterdir()):
                issues_parent.rmdir()


if __name__ == "__main__":
    unittest.main()
