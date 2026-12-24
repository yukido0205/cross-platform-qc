#!/usr/bin/env python3
"""Automated tests for .agents/hooks/pre-tool-guard.py mechanical QC guardrails."""

from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

HOOK_SCRIPT = Path(__file__).resolve().parents[1] / "pre-tool-guard.py"
WORKSPACE_ROOT = Path(__file__).resolve().parents[3]


def _invoke_hook(payload: dict) -> dict:
    proc = subprocess.run(
        [sys.executable, str(HOOK_SCRIPT)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(proc.stdout.strip())


class TestPreToolGuard(unittest.TestCase):
    def test_containment_blocks_writes_outside_workspace_and_allows_inside(self) -> None:
        denied = _invoke_hook(
            {
                "workspacePaths": [str(WORKSPACE_ROOT)],
                "toolCall": {
                    "name": "write_file",
                    "args": {"Path": "/tmp/evil.yaml", "Content": "test"},
                },
            }
        )
        self.assertEqual(denied["decision"], "deny")
        self.assertIn("workspace-containment-guard", denied["reason"])

        allowed = _invoke_hook(
            {
                "workspacePaths": [str(WORKSPACE_ROOT)],
                "toolCall": {
                    "name": "write_file",
                    "args": {
                        "Path": str(WORKSPACE_ROOT / "e2e/checkout/DISCOVERY.md"),
                        "Content": "# Discovery",
                    },
                },
            }
        )
        self.assertEqual(allowed["decision"], "allow")

        allowed_artifact = _invoke_hook(
            {
                "workspacePaths": [str(WORKSPACE_ROOT)],
                "artifactDirectoryPath": "/Users/test/.gemini/antigravity/brain/conv-1",
                "toolCall": {
                    "name": "write_file",
                    "args": {
                        "Path": "/Users/test/.gemini/antigravity/brain/conv-1/report.md",
                        "Content": "# Artifact",
                    },
                },
            }
        )
        self.assertEqual(allowed_artifact["decision"], "allow")

    def test_strict_blackbox_blocks_external_mobile_source_reads(self) -> None:
        for ext_path in (
            "/Users/dev/android-app/app/src/main/CheckoutViewModel.kt",
            "/Users/dev/ios-app/Sources/CheckoutView.swift",
            "/Users/dev/android-app/app/build.gradle.kts",
            "/Users/dev/ios-app/App/Info.plist",
        ):
            res = _invoke_hook(
                {
                    "workspacePaths": [str(WORKSPACE_ROOT)],
                    "toolCall": {"name": "read_file", "args": {"Path": ext_path}},
                }
            )
            self.assertEqual(res["decision"], "deny", ext_path)
            self.assertIn("strict-blackbox-guard", res["reason"])

        # Reading an external PRD markdown doc is allowed
        prd = _invoke_hook(
            {
                "workspacePaths": [str(WORKSPACE_ROOT)],
                "toolCall": {"name": "read_file", "args": {"Path": "/Users/dev/docs/checkout-prd.md"}},
            }
        )
        self.assertEqual(prd["decision"], "allow")

    def test_maestro_static_gate_enforces_naming_no_points_and_assertions(self) -> None:
        bad_name = _invoke_hook(
            {
                "workspacePaths": [str(WORKSPACE_ROOT)],
                "toolCall": {
                    "name": "write_file",
                    "args": {
                        "Path": str(WORKSPACE_ROOT / "maestro/Android/checkout/login_test.yaml"),
                        "Content": "appId: com.app\n---\n- assertVisible: 'OK'\n",
                    },
                },
            }
        )
        self.assertEqual(bad_name["decision"], "deny")
        self.assertIn("maestro-static-gate", bad_name["reason"])

        coord_tap = _invoke_hook(
            {
                "workspacePaths": [str(WORKSPACE_ROOT)],
                "toolCall": {
                    "name": "write_file",
                    "args": {
                        "Path": str(WORKSPACE_ROOT / "maestro/Android/_issues/app-1/bv-01-repro.yaml"),
                        "Content": "appId: com.app\n---\n- tapOn:\n    point: 120, 400\n- assertVisible: 'OK'\n",
                    },
                },
            }
        )
        self.assertEqual(coord_tap["decision"], "deny")
        self.assertIn("coordinate tap", coord_tap["reason"])

        no_assert = _invoke_hook(
            {
                "workspacePaths": [str(WORKSPACE_ROOT)],
                "toolCall": {
                    "name": "write_file",
                    "args": {
                        "Path": str(WORKSPACE_ROOT / "maestro/iOS/checkout/tc-01-pay.yaml"),
                        "Content": "appId: com.app\n---\n- launchApp\n- tapOn: 'Pay'\n",
                    },
                },
            }
        )
        self.assertEqual(no_assert["decision"], "deny")
        self.assertIn("Missing assertion", no_assert["reason"])

        valid_bv = _invoke_hook(
            {
                "workspacePaths": [str(WORKSPACE_ROOT)],
                "toolCall": {
                    "name": "write_file",
                    "args": {
                        "Path": str(WORKSPACE_ROOT / "maestro/Android/_issues/app-1/bv-01-repro-crash.yaml"),
                        "Content": "appId: com.app\n---\n- launchApp\n- assertVisible: 'Amount must be > 0'\n",
                    },
                },
            }
        )
        self.assertEqual(valid_bv["decision"], "allow")

        valid_helper = _invoke_hook(
            {
                "workspacePaths": [str(WORKSPACE_ROOT)],
                "toolCall": {
                    "name": "write_file",
                    "args": {
                        "Path": str(WORKSPACE_ROOT / "maestro/iOS/_shared/_nav-checkout.yaml"),
                        "Content": "appId: com.app\n---\n- tapOn: 'Checkout'\n",
                    },
                },
            }
        )
        self.assertEqual(valid_helper["decision"], "allow")

    def test_command_safety_guard(self) -> None:
        raw_maestro = _invoke_hook(
            {
                "toolCall": {
                    "name": "run_command",
                    "args": {"CommandLine": "maestro test maestro/Android/checkout/tc-01.yaml"},
                }
            }
        )
        self.assertEqual(raw_maestro["decision"], "deny")

        runner_ok = _invoke_hook(
            {
                "toolCall": {
                    "name": "run_command",
                    "args": {"CommandLine": "python3 maestro/common/run_suite.py --feature checkout --platform android"},
                }
            }
        )
        self.assertEqual(runner_ok["decision"], "allow")

        uiautomator = _invoke_hook(
            {
                "toolCall": {
                    "name": "run_command",
                    "args": {"CommandLine": "adb shell uiautomator dump /sdcard/window.xml"},
                }
            }
        )
        self.assertEqual(uiautomator["decision"], "deny")

        destructive = _invoke_hook(
            {
                "toolCall": {
                    "name": "run_command",
                    "args": {"CommandLine": "adb uninstall com.example.app"},
                }
            }
        )
        self.assertEqual(destructive["decision"], "force_ask")

    def test_fail_open_on_malformed_stdin(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(HOOK_SCRIPT)],
            input="{not valid json",
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(json.loads(proc.stdout.strip())["decision"], "allow")


if __name__ == "__main__":
    unittest.main()
