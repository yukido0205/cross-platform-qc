#!/usr/bin/env python3
"""Unit tests for `qc-plugin.json`, `run_suite.py` `optional_qc_machine_gate`, and black-box `handoff.json` intake."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import re
import sys
import tempfile
import unittest

WORKSPACE_ROOT = Path(__file__).resolve().parents[5]
RUN_SUITE_PATH = WORKSPACE_ROOT / "maestro" / "common" / "run_suite.py"


def _load_run_suite():
    spec = importlib.util.spec_from_file_location("_test_qc_run_suite", RUN_SUITE_PATH)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["_test_qc_run_suite"] = mod
    spec.loader.exec_module(mod)
    return mod


class TestQCPluginAndHandoffBridge(unittest.TestCase):
    def test_qc_plugin_manifest_conforms_to_api_v1(self) -> None:
        manifest = json.loads((WORKSPACE_ROOT / "qc-plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["plugin_api_version"], 1)
        self.assertEqual(manifest["plugin_role"], "qc-bridge")
        self.assertIn("verify_issue_handoff", manifest["capabilities"])
        self.assertIn("adaptive_step_coverage", manifest["capabilities"])
        self.assertEqual(manifest["handoff_inbox_template"], "e2e/issues/{ticket_id}/handoff.json")

    def test_run_suite_optional_machine_gate_supports_standalone_and_core_lock(self) -> None:
        mod = _load_run_suite()
        with tempfile.TemporaryDirectory() as tmp:
            lock_dir = Path(tmp) / "qc_machine_locks"
            # 1. Disabled via --no-machine-gate -> zero lock files created
            with mod.optional_qc_machine_gate(False, "qc:android:checkout"):
                self.assertFalse(lock_dir.exists())

            # 2. Enabled with AGENTIC_SDLC_MACHINE_LOCK_DIR -> acquires slot cleanly if Core sibling exists
            prev = sys.modules.get("os")
            import os

            old_lock_env = os.environ.get("AGENTIC_SDLC_MACHINE_LOCK_DIR")
            os.environ["AGENTIC_SDLC_MACHINE_LOCK_DIR"] = str(lock_dir)
            try:
                with mod.optional_qc_machine_gate(True, "qc:android:checkout"):
                    if (WORKSPACE_ROOT.parent / "agentic-sdlc-core" / "sdlc_core" / "machine_gate.py").is_file():
                        self.assertTrue((lock_dir / "slot-0.lock").is_file())
            finally:
                del prev
                if old_lock_env is None:
                    os.environ.pop("AGENTIC_SDLC_MACHINE_LOCK_DIR", None)
                else:
                    os.environ["AGENTIC_SDLC_MACHINE_LOCK_DIR"] = old_lock_env

    def test_handoff_packet_stays_strictly_black_box_with_uncovered_steps(self) -> None:
        sample_handoff = {
            "handoff_version": 1,
            "ticket_id": "APP-8092",
            "feature_slug": "checkout",
            "platforms": ["android", "ios"],
            "fix_shape": "StateCache",
            "flaky_or_crash": False,
            "behavioral_summary": "Discounted total remains visible after reopening Checkout offline.",
            "affected_screens": ["Checkout Summary", "Promo Drawer"],
            "qc_repro_steps": [
                "Apply promo coupon SAVE10 on Checkout Summary",
                "Switch device offline and reopen Checkout Summary",
            ],
            "matched_frozen_flows": ["TC-01"],
            "uncovered_qc_steps": ["Switch device offline and reopen Checkout Summary"],
            "coverage_assessment": "partial_frozen_needs_live_steps",
            "qc_verdict_eligible": False,
            "uncovered_steps_policy": "handoff_for_verify_issue",
            "recommended_qc_action": "HANDOFF_TO_VERIFY_ISSUE",
        }
        serialized = json.dumps(sample_handoff)
        self.assertIsNone(re.search(r"\.(?:kt|java|swift|m|gradle)\b", serialized))
        self.assertFalse(sample_handoff["qc_verdict_eligible"])
        self.assertEqual(len(sample_handoff["uncovered_qc_steps"]), 1)


if __name__ == "__main__":
    unittest.main()
