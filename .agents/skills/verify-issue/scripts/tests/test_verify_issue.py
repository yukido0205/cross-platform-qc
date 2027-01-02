#!/usr/bin/env python3
"""Automated unit tests for verify-issue's build_bug_report.py anti-Red-Flag gates."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parents[1]
BUILD_BUG_REPORT = SCRIPT_DIR / "build_bug_report.py"


def _write_png(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\x89PNG\r\n\x1a\n")


def _base_payload(ws: Path, issue_id: str, run_id: str, platform: str = "android") -> dict:
    before_shot = f"result/issues/{issue_id}/{run_id}/baseline/{platform}/screenshots/BV-01.png"
    after_shot = f"result/issues/{issue_id}/{run_id}/post-fix/{platform}/screenshots/BV-01.png"
    var_shot = f"result/issues/{issue_id}/{run_id}/post-fix/{platform}/screenshots/BV-02.png"
    _write_png(ws / before_shot)
    _write_png(ws / after_shot)
    _write_png(ws / var_shot)
    plat_dir = "Android" if platform == "android" else "iOS"
    return {
        "issue_id": issue_id,
        "feature": "checkout",
        "track": "full",
        "flaky_or_crash": False,
        "platform": platform,
        "device": "emulator-5554" if platform == "android" else "iPhone 16 Pro",
        "app_id": "com.example.app",
        "plan_path": f"e2e/issues/{issue_id}/ISSUE-VERIFY.md",
        "run_id": run_id,
        "baseline": {
            "status": "VERIFIED_FAIL",
            "before_evidence": before_shot,
            "before_observed": "App crashed when entering -5.",
            "notes": "Reproduced on pre-fix build.",
        },
        "direct_fix": {
            "id": "BV-01",
            "title": "Negative amount no longer crashes",
            "status": "PASS",
            "observed": "Inline error 'Amount must be > 0' shown, CTA disabled.",
            "screenshot": after_shot,
            "flow": f"maestro/{plat_dir}/_issues/{issue_id}/bv-01-repro-neg.yaml",
            "notes": "",
        },
        "variants": [
            {
                "id": "BV-02",
                "probe": "Data/Boundary",
                "title": "Zero amount rejected cleanly",
                "status": "PASS",
                "observed": "Inline error 'Amount must be > 0' shown.",
                "screenshot": var_shot,
                "flow": f"maestro/{plat_dir}/_issues/{issue_id}/bv-02-variant-zero.yaml",
                "notes": "",
            }
        ],
        "regression": [
            {
                "scope": "checkout @P0 suite (0-token)",
                "command": f"python3 maestro/common/run_suite.py --feature checkout --platform {platform} --tag @P0",
                "status": "PASS",
                "total": 4,
                "passed": 4,
                "failed": 0,
                "notes": "All P0 flows green.",
            }
        ],
    }


class TestVerifyIssueReport(unittest.TestCase):
    def _run_builder(self, ws: Path, issue_id: str, run_id: str, android_data=None, ios_data=None):
        cmd = [
            sys.executable,
            str(BUILD_BUG_REPORT),
            "--issue",
            issue_id,
            "--workspace-root",
            str(ws),
            "--out",
            str(ws / "result" / "issues" / issue_id / run_id / "ISSUE-VERIFICATION-REPORT.md"),
        ]
        if android_data is not None:
            p = ws / "result" / "issues" / issue_id / run_id / "post-fix" / "android" / "issue-results.json"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(android_data), encoding="utf-8")
            cmd += ["--android", str(p)]
        if ios_data is not None:
            p = ws / "result" / "issues" / issue_id / run_id / "post-fix" / "ios" / "issue-results.json"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(ios_data), encoding="utf-8")
            cmd += ["--ios", str(p)]
        return subprocess.run(cmd, capture_output=True, text=True, check=False)

    def test_verdict_uses_the_same_normalized_status_as_validation(self) -> None:
        cases = [
            ("direct_fix", " fAiL ", "FIX_FAILED"),
            ("direct_fix", " blocked ", "BLOCKED"),
            ("variants", " FAIL ", "VARIANT_FAILED"),
            ("variants", " blocked ", "BLOCKED"),
            ("regression", " fail ", "REGRESSION_DETECTED"),
            ("regression", " BLOCKED ", "BLOCKED"),
            ("baseline", " verified_fail ", "VERIFIED_FIXED"),
        ]
        for field, status, expected in cases:
            with self.subTest(field=field, status=status), tempfile.TemporaryDirectory() as tmp:
                ws = Path(tmp)
                data = _base_payload(ws, "app-8092", "run")
                entry = data[field][0] if field in ("variants", "regression") else data[field]
                entry["status"] = status
                if field in ("direct_fix", "variants") and status.strip().upper() == "FAIL":
                    entry.update(repro_runs=2, repro_failures=2)

                proc = self._run_builder(ws, "app-8092", "run", data)
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                self.assertIn(f"(Verdict: {expected})", proc.stdout)
                report = ws / "result/issues/app-8092/run/ISSUE-VERIFICATION-REPORT.md"
                self.assertIn(f"**{expected}**", report.read_text(encoding="utf-8"))

    def test_verified_fixed_cross_platform(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            a = _base_payload(ws, "app-8092", "2026-12-24_2200", "android")
            i = _base_payload(ws, "app-8092", "2026-12-24_2200", "ios")
            proc = self._run_builder(ws, "app-8092", "2026-12-24_2200", a, i)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("Verdict: VERIFIED_FIXED", proc.stdout)

            report = (ws / "result/issues/app-8092/2026-12-24_2200/ISSUE-VERIFICATION-REPORT.md").read_text(encoding="utf-8")
            self.assertIn("VERIFIED_FIXED", report)
            self.assertIn("## 1 · Before vs. After Summary", report)
            self.assertIn("## 2 · Bug Variants Matrix", report)
            self.assertIn("## 3 · Targeted Regression", report)
            self.assertIn("## 5 · Regression Lock-In", report)
            self.assertIn("--tag @Regression", report)

    def test_soft_baseline_caps_verdict(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            a = _base_payload(ws, "app-8093", "2026-12-24_2200", "android")
            a["baseline"] = {
                "status": "UNVERIFIED_NO_PREFIX_BUILD",
                "before_evidence": "",
                "before_observed": "",
                "notes": "Only post-fix build provided; verified BV-01 entered -5 in amount input.",
            }
            proc = self._run_builder(ws, "app-8093", "2026-12-24_2200", a)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("VERIFIED_FIXED_SOFT_BASELINE", proc.stdout)

    def test_variant_failed_and_regression_detected_verdicts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            a = _base_payload(ws, "app-8094", "2026-12-24_2200", "android")
            a["variants"][0]["status"] = "FAIL"
            a["variants"][0]["repro_runs"] = 2
            a["variants"][0]["repro_failures"] = 2
            proc = self._run_builder(ws, "app-8094", "2026-12-24_2200", a)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("Verdict: VARIANT_FAILED", proc.stdout)

            b = _base_payload(ws, "app-8095", "2026-12-24_2200", "android")
            b["regression"][0]["status"] = "FAIL"
            b["regression"][0]["failed"] = 1
            proc2 = self._run_builder(ws, "app-8095", "2026-12-24_2200", b)
            self.assertEqual(proc2.returncode, 0, proc2.stdout + proc2.stderr)
            self.assertIn("Verdict: REGRESSION_DETECTED", proc2.stdout)

    def test_fix_failed_allows_early_stop_with_2x_repro(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            a = _base_payload(ws, "app-8096", "2026-12-24_2200", "android")
            a["direct_fix"]["status"] = "FAIL"
            a["direct_fix"]["repro_runs"] = 2
            a["direct_fix"]["repro_failures"] = 2
            a["variants"] = []
            a["regression"] = []
            proc = self._run_builder(ws, "app-8096", "2026-12-24_2200", a)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("Verdict: FIX_FAILED", proc.stdout)

    def test_red_flag_gates_reject_incomplete_reports(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            bad = _base_payload(ws, "app-8097", "2026-12-24_2200", "android")
            bad["flaky_or_crash"] = True  # missing stability_runs >= 2
            bad["variants"] = []  # missing variants in full track
            bad["regression"] = []  # missing regression
            bad["baseline"]["before_evidence"] = "missing/file.png"
            proc = self._run_builder(ws, "app-8097", "2026-12-24_2200", bad)
            self.assertEqual(proc.returncode, 1)
            self.assertIn("before_evidence not found", proc.stderr)
            self.assertIn("flaky_or_crash=true requires >=2 clean stability passes", proc.stderr)
            self.assertIn("Missing 'variants'", proc.stderr)
            self.assertIn("Missing 'regression'", proc.stderr)


if __name__ == "__main__":
    unittest.main()
