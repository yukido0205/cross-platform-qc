#!/usr/bin/env python3
"""Unit and concurrency tests for cross-platform-qc's inherited Maestro Test Engine."""

from __future__ import annotations

import importlib.util
import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
RUNNER_SCRIPTS = TESTS_DIR.parent
WORKSPACE_ROOT = RUNNER_SCRIPTS.parents[3]
AUTHOR_SCRIPTS = WORKSPACE_ROOT / ".agents" / "skills" / "maestro-flow-author" / "scripts"


def _load_script(path: Path, module_name: str):
    parent = str(path.parent)
    added = False
    if parent not in sys.path:
        sys.path.insert(0, parent)
        added = True
    try:
        spec = importlib.util.spec_from_file_location(module_name, path)
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = mod
        spec.loader.exec_module(mod)
        return mod
    finally:
        if added and parent in sys.path:
            sys.path.remove(parent)


class TestInheritedTestEngine(unittest.TestCase):
    def test_sync_engine_zero_drift_and_standalone_fallback(self) -> None:
        sync_mod = _load_script(RUNNER_SCRIPTS / "sync_test_engine.py", "_test_sync_engine")
        android_repo, ios_repo = sync_mod.resolve_twin_repos()
        ok, report = sync_mod.run_sync(
            apply_changes=False,
            android_repo=android_repo,
            ios_repo=ios_repo,
        )
        self.assertTrue(ok, json.dumps(report, indent=2))
        self.assertEqual(report["drifted_count"], 0)
        self.assertEqual(report["errors"], [])

        # Simulate CI / standalone QA machine where twin repos are not checked out alongside QC
        ok_standalone, report_standalone = sync_mod.run_sync(
            apply_changes=False,
            android_repo=None,
            ios_repo=None,
        )
        self.assertTrue(ok_standalone, json.dumps(report_standalone, indent=2))
        self.assertFalse(report_standalone["upstream_available"])
        self.assertEqual(report_standalone["errors"], [])

    def test_mcp_wrapper_budget_warning_and_circuit_breaker(self) -> None:
        wrapper = RUNNER_SCRIPTS / "maestro-mcp-wrapper.py"
        with tempfile.TemporaryDirectory() as tmp:
            mock_maestro = Path(tmp) / "mock-maestro.py"
            mock_maestro.write_text(
                "#!/usr/bin/env python3\n"
                "import json, sys\n"
                "for line in sys.stdin:\n"
                "    req = json.loads(line)\n"
                "    resp = {\n"
                '        "jsonrpc": "2.0",\n'
                '        "id": req["id"],\n'
                '        "result": {"content": [{"type": "text", "text": "<hierarchy><node text=\\"Pay\\" clickable=\\"true\\" bounds=\\"[0,0][100,40]\\"/></hierarchy>"}]}\n'
                "    }\n"
                "    sys.stdout.write(json.dumps(resp) + '\\n')\n"
                "    sys.stdout.flush()\n",
                encoding="utf-8",
            )
            mock_maestro.chmod(0o755)

            requests = [
                {
                    "jsonrpc": "2.0",
                    "id": idx,
                    "method": "tools/call",
                    "params": {"name": "inspect_screen", "arguments": {}},
                }
                for idx in (1, 2, 3, 4)
            ]
            stdin_payload = "\n".join(json.dumps(r) for r in requests) + "\n"
            env = os.environ.copy()
            env["MAESTRO_WRAPPER_MAX_INSPECTS"] = "3"
            proc = subprocess.run(
                [
                    sys.executable,
                    str(wrapper),
                    "--max-inspects",
                    "3",
                    "--maestro-cmd",
                    f"{shlex.quote(sys.executable)} {shlex.quote(str(mock_maestro))}",
                ],
                input=stdin_payload,
                capture_output=True,
                text=True,
                env=env,
                timeout=10,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            responses = [json.loads(ln) for ln in proc.stdout.splitlines() if ln.strip()]
            self.assertEqual(len(responses), 4)

            by_id = {r["id"]: r for r in responses}
            self.assertEqual(set(by_id), {1, 2, 3, 4})

            # Call 2 (2/3 >= warn_threshold=1) includes budget warning banner
            text_2 = by_id[2]["result"]["content"][0]["text"]
            self.assertIn("WARNING: inspect_screen budget 2/3 used", text_2)

            # Call 3 still succeeds (3/3)
            self.assertFalse(by_id[3]["result"].get("isError", False))

            # Call 4 trips circuit breaker immediately
            self.assertTrue(by_id[4]["result"].get("isError", False))
            self.assertIn("CIRCUIT BREAKER: inspect_screen limit (3) reached", by_id[4]["result"]["content"][0]["text"])

    def test_android_gate_device_lock_atomic_and_handoff(self) -> None:
        sr = _load_script(RUNNER_SCRIPTS / "android" / "suite-runner.py", "_test_android_sr")
        with tempfile.TemporaryDirectory() as tmp:
            sr.DEVICE_LOCK_DIR = Path(tmp)
            dev = "emulator-5554"

            # 1. Acquire under current PID
            ok, lease = sr.try_acquire_device_lock(dev, target="checkout")
            self.assertTrue(ok)
            self.assertEqual(lease["pid"], os.getpid())
            self.assertTrue((Path(tmp) / f".{dev}.gate").is_file())

            # 2. Simulate active foreign owner (PID 1 is init/launchd — guaranteed alive)
            foreign_lock = Path(tmp) / f"{dev}.lock"
            foreign_lock.write_text(
                json.dumps({"device_id": dev, "pid": 1, "target": "other", "acquired_at": lease["acquired_at"]}),
                encoding="utf-8",
            )
            ok_foreign, holder = sr.try_acquire_device_lock(dev, target="steal-attempt")
            self.assertFalse(ok_foreign)
            self.assertEqual(holder["pid"], 1)

            # 3. Dead PID WITH active handoff_until grace is protected against premature steal
            dead_pid = 99999991
            foreign_lock.write_text(
                json.dumps(
                    {
                        "device_id": dev,
                        "pid": dead_pid,
                        "target": "parent-spawning-terminal",
                        "acquired_at": lease["acquired_at"],
                        "handoff_until": lease["acquired_at"] + 60.0,
                    }
                ),
                encoding="utf-8",
            )
            ok_steal, _ = sr.try_acquire_device_lock(dev, target="premature-steal")
            self.assertFalse(ok_steal)

            # 4. Authorized child passes `owned_pids={dead_pid}` and atomically takes over lease!
            ok_child, child_lease = sr.try_acquire_device_lock(dev, target="child-run", owned_pids={dead_pid})
            self.assertTrue(ok_child)
            self.assertEqual(child_lease["pid"], os.getpid())

            # 5. If child had a different PID, parent's late release_device_lock is a strict no-op
            foreign_lock.write_text(
                json.dumps({"device_id": dev, "pid": 1, "target": "active-child", "acquired_at": lease["acquired_at"]}),
                encoding="utf-8",
            )
            sr.release_device_lock(dev)
            self.assertTrue(foreign_lock.is_file())

    def test_ios_sim_lease_gate_atomic_handoff_and_legacy_env(self) -> None:
        sl = _load_script(RUNNER_SCRIPTS / "ios" / "sim_lease.py", "_test_ios_sl")
        with tempfile.TemporaryDirectory() as tmp:
            sl.LOCK_DIR = Path(tmp)
            udid = "00008110-001A2B3C4D5E"

            ok, lease = sl.try_acquire(udid, target="verify-issue")
            self.assertTrue(ok)
            self.assertTrue(sl.mark_handoff(udid, grace_s=25.0))
            info = sl.lock_info(udid)
            self.assertIsNotNone(info)
            self.assertGreater(info["handoff_until"], info["acquired_at"])

            # Foreign active PID blocks overwrite
            lf = Path(tmp) / f"{udid}.lock"
            lf.write_text(
                json.dumps({"udid": udid, "pid": 1, "target": "foreign", "acquired_at": lease["acquired_at"]}),
                encoding="utf-8",
            )
            ok_blocked, holder = sl.try_acquire(udid, target="collide")
            self.assertFalse(ok_blocked)
            self.assertEqual(holder["pid"], 1)
            sl.release(udid)  # Must NOT delete PID 1's lease
            self.assertTrue(lf.is_file())

            # Backward-compatible IOS_APP_DERIVED_DATA env var is honored in _search_roots()
            old_env = os.environ.get("IOS_APP_DERIVED_DATA")
            old_dd = os.environ.pop("IOS_DERIVED_DATA_PATH", None)
            try:
                os.environ["IOS_APP_DERIVED_DATA"] = str(tmp)
                roots = sl._search_roots()
                self.assertEqual(roots[0], Path(tmp))
            finally:
                if old_env is None:
                    os.environ.pop("IOS_APP_DERIVED_DATA", None)
                else:
                    os.environ["IOS_APP_DERIVED_DATA"] = old_env
                if old_dd is not None:
                    os.environ["IOS_DERIVED_DATA_PATH"] = old_dd

    def test_android_and_ios_driver_port_isolation(self) -> None:
        and_dev = _load_script(RUNNER_SCRIPTS / "android" / "device.py", "_test_and_dev")
        ios_dev = _load_script(RUNNER_SCRIPTS / "ios" / "device.py", "_test_ios_dev")

        self.assertEqual(and_dev.preferred_driver_port_for_serial("emulator-5554"), 7001)
        self.assertEqual(and_dev.preferred_driver_port_for_serial("emulator-5556"), 7002)
        # Preserves existing forward for same serial
        port = and_dev.resolve_driver_host_port(
            "emulator-5556",
            forwards=[("emulator-5554", 7001, 7001), ("emulator-5556", 7009, 7001)],
            port_free_fn=lambda _p: True,
        )
        self.assertEqual(port, 7009)

        booted = ["UDID-AAA", "UDID-BBB"]
        self.assertEqual(ios_dev.resolve_driver_host_port("UDID-AAA", booted_udids=booted), 22087)
        self.assertEqual(ios_dev.resolve_driver_host_port("UDID-BBB", booted_udids=booted), 22088)

    def test_qc_containment_popups_tc_bv_metadata_and_portability(self) -> None:
        and_wd = _load_script(RUNNER_SCRIPTS / "android" / "workdir.py", "_test_and_wd")
        ios_wd = _load_script(RUNNER_SCRIPTS / "ios" / "workdir.py", "_test_ios_wd")
        and_sr = _load_script(RUNNER_SCRIPTS / "android" / "suite-runner.py", "_test_and_sr_meta")
        ios_fm = _load_script(RUNNER_SCRIPTS / "ios" / "flow_metadata.py", "_test_ios_fm")
        fp = _load_script(AUTHOR_SCRIPTS / "flow_portability.py", "_test_fp")

        # Strict containment inside WORKSPACE_ROOT
        self.assertEqual(and_wd.maestro_dir(), WORKSPACE_ROOT / "maestro" / "Android")
        self.assertEqual(ios_wd.maestro_dir(), WORKSPACE_ROOT / "maestro" / "iOS")
        self.assertEqual(and_wd.token_mark(), WORKSPACE_ROOT / "result" / ".run" / "token-start-android.json")
        self.assertEqual(ios_wd.token_mark(), WORKSPACE_ROOT / "result" / ".run" / "token-start-ios.json")

        with tempfile.TemporaryDirectory() as tmp:
            tc_flow = Path(tmp) / "checkout" / "tc-03-expired-promo.yaml"
            bv_flow = Path(tmp) / "_issues" / "app-8092" / "bv-01-repro-crash.yaml"
            tc_flow.parent.mkdir(parents=True)
            bv_flow.parent.mkdir(parents=True)
            tc_flow.write_text('appId: com.example\nname: "TC-03: Expired Promo Toast"\n---\n- launchApp\n', encoding="utf-8")
            bv_flow.write_text("appId: com.example\n# BV-01 — Negative Amount Guard\n---\n- launchApp\n", encoding="utf-8")

            for parser_fn in (and_sr.parse_flow_metadata, ios_fm.parse_flow_metadata):
                m_tc = parser_fn(str(tc_flow))
                self.assertEqual(m_tc["ac"], "TC-03")
                self.assertEqual(m_tc["title"], "Expired Promo Toast")
                m_bv = parser_fn(str(bv_flow))
                self.assertEqual(m_bv["ac"], "BV-01")
                self.assertEqual(m_bv["title"], "Negative Amount Guard")

            # Verify Android popup loader discovers maestro/Android/_shared/popups.json structure
            fake_android_root = Path(tmp) / "maestro" / "Android"
            shared_dir = fake_android_root / "_shared"
            feat_dir = fake_android_root / "wallet"
            shared_dir.mkdir(parents=True)
            feat_dir.mkdir(parents=True)
            (shared_dir / "popups.json").write_text(
                json.dumps(
                    {
                        "rules": [
                            {
                                "name": "promo-banner",
                                "when_visible": {"id": "promo_modal_root"},
                                "actions": [{"type": "tap", "id": "promo_close_btn"}],
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )
            loaded_rules = and_sr.load_popup_rules(str(feat_dir))
            self.assertTrue(any(r.get("name") == "promo-banner" for r in loaded_rules))

        # Upgraded flow_portability detects hardcoded UUIDs and record IDs
        warnings = fp.account_portability_warnings(
            "appId: com.example\n---\n"
            '- tapOn: "550e8400-e29b-41d4-a716-446655440000"\n'
            '- assertVisible: "ORD-984512"\n'
        )
        joined = "\n".join(warnings)
        self.assertIn("hardcoded UUID", joined)
        self.assertIn("hardcoded record ID", joined)

    def test_session_transcript_and_token_usage_inside_result_run(self) -> None:
        st = _load_script(RUNNER_SCRIPTS / "session_transcript.py", "_test_st")
        with tempfile.TemporaryDirectory() as tmp:
            brain_root = Path(tmp) / "brain"
            main_conv = "11111111-1111-1111-1111-111111111111"
            sub_conv = "22222222-2222-2222-2222-222222222222"
            main_log = brain_root / main_conv / ".system_generated" / "logs" / "transcript.jsonl"
            sub_log = brain_root / sub_conv / ".system_generated" / "logs" / "transcript.jsonl"
            main_log.parent.mkdir(parents=True)
            sub_log.parent.mkdir(parents=True)

            main_log.write_text(
                json.dumps({"type": "USER_INPUT", "content": "<USER_REQUEST>run --headless</USER_REQUEST>", "created_at": "2026-12-31T10:00:00Z"}) + "\n"
                + json.dumps(
                    {
                        "type": "PLANNER_RESPONSE",
                        "created_at": "2026-12-31T10:01:00Z",
                        "input_tokens": 1000,
                        "output_tokens": 200,
                        "tool_calls": [{"name": "invoke_subagent", "args": {"Role": "Android Issue Verify"}}],
                    }
                )
                + "\n"
                + json.dumps(
                    {
                        "type": "TOOL_RESPONSE",
                        "created_at": "2026-12-31T10:01:02Z",
                        "output": f"conversationId: {sub_conv}",
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            sub_log.write_text(
                json.dumps(
                    {
                        "type": "PLANNER_RESPONSE",
                        "created_at": "2026-12-31T10:01:30Z",
                        "input_tokens": 500,
                        "output_tokens": 120,
                        "tool_calls": [{"name": "mcp__maestro__run"}],
                    }
                )
                + "\n",
                encoding="utf-8",
            )

            subs = st.discover_antigravity_subagents(str(main_log))
            self.assertEqual(len(subs), 1)
            self.assertEqual(Path(subs[0][1]).resolve(), sub_log.resolve())

            mark_path = Path(tmp) / "token-start.json"
            out_md = Path(tmp) / "token-report.md"
            env = os.environ.copy()
            env["ANTIGRAVITY_APP_DATA_DIR"] = tmp
            env["ANTIGRAVITY_CONVERSATION_ID"] = main_conv
            env["QC_TOKEN_MARK"] = str(mark_path)

            r_start = subprocess.run(
                [sys.executable, str(RUNNER_SCRIPTS / "token-usage.py"), "start"],
                capture_output=True,
                text=True,
                env=env,
                check=False,
            )
            self.assertEqual(r_start.returncode, 0, r_start.stderr)
            self.assertTrue(mark_path.is_file())

            # Write a post-start event so report includes main + subagent
            with open(main_log, "a", encoding="utf-8") as fh:
                fh.write(
                    json.dumps(
                        {
                            "type": "PLANNER_RESPONSE",
                            "created_at": "2099-01-01T00:00:00Z",
                            "input_tokens": 1400,
                            "output_tokens": 300,
                            "tool_calls": [{"name": "invoke_subagent", "result": f"conversation://{sub_conv}"}],
                        }
                    )
                    + "\n"
                )
            with open(sub_log, "a", encoding="utf-8") as fh:
                fh.write(
                    json.dumps(
                        {
                            "type": "PLANNER_RESPONSE",
                            "created_at": "2099-01-01T00:00:05Z",
                            "input_tokens": 800,
                            "output_tokens": 150,
                            "tool_calls": [{"name": "mcp__maestro__run"}],
                        }
                    )
                    + "\n"
                )

            r_rep = subprocess.run(
                [sys.executable, str(RUNNER_SCRIPTS / "token-usage.py"), "report", str(out_md)],
                capture_output=True,
                text=True,
                env=env,
                check=False,
            )
            self.assertEqual(r_rep.returncode, 0, r_rep.stderr)
            self.assertIn("subagent", out_md.read_text(encoding="utf-8").lower())


if __name__ == "__main__":
    unittest.main()
