#!/usr/bin/env python3
"""Zero-token Maestro batch runner for `verify-feature` and `verify-issue`.

Runs matching `tc-*.yaml` (feature) or `bv-*.yaml` (issue) flows for a platform,
stores full logs on disk under `result/`, and writes a compact `results.json`
plus a short stdout summary (safe for direct Terminal/CI use or single-command
agent execution).
"""

import argparse
import contextlib
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Optional

WORKSPACE_ROOT = Path(__file__).resolve().parents[2]
BDD_SCRIPTS_DIR = WORKSPACE_ROOT / ".agents" / "skills" / "verify-feature" / "scripts"
RUNNER_SCRIPTS_DIR = WORKSPACE_ROOT / ".agents" / "skills" / "maestro-flow-runner" / "scripts"
if str(BDD_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(BDD_SCRIPTS_DIR))

PLATFORM_DIR = {"android": "Android", "ios": "iOS"}
FLOW_ID_RE = re.compile(r"^((?:tc|bv)-\d+)", re.IGNORECASE)


def _load_module_from(path: Path, mod_name: str):
    import importlib.util

    parent = str(path.parent)
    added = False
    if parent not in sys.path:
        sys.path.insert(0, parent)
        added = True
    try:
        spec = importlib.util.spec_from_file_location(mod_name, path)
        if spec is None or spec.loader is None:
            raise RuntimeError(f"Cannot load {path}")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    finally:
        if added and parent in sys.path:
            sys.path.remove(parent)


def acquire_platform_device_lease(
    platform: str,
    explicit_device: Optional[str],
    target_label: str,
) -> tuple[Optional[str], Optional[object]]:
    """Acquire TLA+-verified OS device/simulator lease via inherited Android/iOS runner modules."""
    if platform == "android":
        sr_path = RUNNER_SCRIPTS_DIR / "android" / "suite-runner.py"
        mod = _load_module_from(sr_path, "_qc_android_suite_runner")
        leased = mod.detect_device(device_arg=explicit_device, target=target_label, enable_lock=True)
        mod.setup_lock_cleanup(leased)
        return leased, lambda: mod.release_device_lock(leased)
    if platform == "ios":
        sl_path = RUNNER_SCRIPTS_DIR / "ios" / "sim_lease.py"
        mod = _load_module_from(sl_path, "_qc_ios_sim_lease")
        leased = mod.lease_simulator(device_arg=explicit_device, target=target_label, enable_lock=True)
        mod.register_cleanup(leased)
        return leased, lambda: mod.release(leased)
    return explicit_device, None


@contextlib.contextmanager
def optional_qc_machine_gate(enabled: bool, label: str):
    """Optionally acquire `agentic-sdlc-core` `machine_gate(stack='qc')` after device lease (`NoHoldAndWait`).

    100% standalone-safe: if `agentic-sdlc-core` is not present on the QA machine or `--no-machine-gate`
    is passed, yields immediately with zero overhead.
    """
    if not enabled or os.environ.get("AGENTIC_SDLC_DISABLE_CORE") == "1":
        yield
        return

    candidates: list[Path] = []
    env_core = os.environ.get("AGENTIC_SDLC_CORE_DIR", "").strip()
    if env_core:
        candidates.append(Path(env_core).expanduser().resolve())
    candidates.append((WORKSPACE_ROOT.parent / "agentic-sdlc-core").resolve())

    core_root = next((p for p in candidates if (p / "sdlc_core" / "machine_gate.py").is_file()), None)
    if core_root is None:
        yield
        return

    added = False
    if str(core_root) not in sys.path:
        sys.path.insert(0, str(core_root))
        added = True
    try:
        from sdlc_core import machine_gate as mg_mod

        lock_dir = Path(os.environ.get("AGENTIC_SDLC_MACHINE_LOCK_DIR", str(mg_mod.DEFAULT_LOCK_DIR)))
        slots = int(os.environ.get("AGENTIC_SDLC_MACHINE_SLOTS", "1"))
        with mg_mod.machine_gate("qc", label=label, lock_dir=lock_dir, slots=slots):
            yield
    finally:
        if added and str(core_root) in sys.path:
            sys.path.remove(str(core_root))


def resolve_spec_path(feature: str, explicit_spec: Optional[str]) -> Optional[Path]:
    if explicit_spec:
        p = Path(explicit_spec)
        return p if p.is_absolute() else WORKSPACE_ROOT / p
    feature_spec = WORKSPACE_ROOT / "e2e" / feature / f"{feature}.feature"
    if feature_spec.is_file():
        return feature_spec
    md_spec = WORKSPACE_ROOT / "e2e" / feature / "QC-TEST-PLAN.md"
    if md_spec.is_file():
        return md_spec
    return None


def find_maestro() -> str:
    found = shutil.which("maestro")
    if found:
        return found
    fallback = Path.home() / ".maestro" / "bin" / "maestro"
    try:
        if fallback.is_file() and os.access(fallback, os.X_OK):
            return str(fallback)
    except OSError:
        pass
    return "maestro"


def extract_tc_id(flow_path: Path) -> str:
    m = FLOW_ID_RE.match(flow_path.name)
    return m.group(1).upper() if m else flow_path.stem.upper()


def extract_error_line(output: str) -> str:
    lines = [ln.strip() for ln in output.splitlines() if ln.strip()]
    for ln in reversed(lines):
        if any(k in ln.lower() for k in ("assert", "fail", "error", "timeout", "not visible", "unable", "exception")):
            return ln[:240]
    return lines[-1][:240] if lines else "Non-zero exit code"


def capture_screenshot(platform: str, device: Optional[str], out_path: Path) -> bool:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if platform == "android":
        cmd = ["adb"]
        if device:
            cmd += ["-s", device]
        cmd += ["exec-out", "screencap", "-p"]
        try:
            proc = subprocess.run(cmd, capture_output=True, timeout=15)
            if proc.returncode == 0 and proc.stdout:
                out_path.write_bytes(proc.stdout)
                return True
        except (OSError, subprocess.SubprocessError):
            return False
    elif platform == "ios":
        target = device or "booted"
        try:
            proc = subprocess.run(
                ["xcrun", "simctl", "io", target, "screenshot", str(out_path)],
                capture_output=True,
                timeout=15,
            )
            return proc.returncode == 0 and out_path.is_file()
        except (OSError, subprocess.SubprocessError):
            return False
    return False


def run_maestro_once(cmd: list[str], timeout: int) -> tuple[str, str, str, float]:
    t0 = time.monotonic()
    error_msg = ""
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        combined = (proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")
        status = "PASS" if proc.returncode == 0 else "FAIL"
        if status == "FAIL":
            error_msg = extract_error_line(combined)
    except subprocess.TimeoutExpired as exc:
        combined = f"TIMEOUT after {timeout}s\n{exc.stdout or ''}\n{exc.stderr or ''}"
        status = "FAIL"
        error_msg = f"TIMEOUT after {timeout}s"
    duration = round(time.monotonic() - t0, 1)
    return status, combined, error_msg, duration


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Maestro TC or Issue (BV) suite in batch mode.")
    target_group = parser.add_mutually_exclusive_group(required=True)
    target_group.add_argument("--feature", default=None, help="Feature folder name, e.g. checkout")
    target_group.add_argument("--issue", default=None, help="Issue folder name under maestro/<Platform>/_issues/, e.g. app-8092")
    parser.add_argument("--platform", required=True, choices=["android", "ios"], help="Target platform")
    parser.add_argument("--mode", choices=["verify", "repro"], default="verify", help="verify (expect PASS) or repro (expect FAIL on pre-fix build to confirm baseline)")
    parser.add_argument("--device", default=None, help="Device ID (e.g. emulator-5554 or iOS simulator UDID)")
    parser.add_argument("--run-id", default=None, help="Run ID folder (default: YYYY-MM-DD_HHMM)")
    parser.add_argument("--only", default=None, help="Comma-separated IDs to run, e.g. TC-02,TC-07 or BV-01")
    parser.add_argument("--tag", action="append", default=[], help="Filter flows by Gherkin tag from .feature spec, e.g. --tag @P0 (repeatable or comma-separated)")
    parser.add_argument("--spec", default=None, help="Optional path to .feature or QC-TEST-PLAN.md (default: auto-detect under e2e/<feature>/)")
    parser.add_argument("--screenshots", choices=["none", "fail", "all"], default="fail", help="When to capture screenshots")
    parser.add_argument("--timeout", type=int, default=180, help="Per-flow timeout in seconds (default: 180)")
    parser.add_argument("--repro-on-fail", type=int, default=2, help="Independent clean reproduction runs when a flow fails in verify mode (default: 2; 0 to disable)")
    parser.add_argument("--no-device-lock", action="store_true", help="Skip OS-level emulator/simulator mutex lease acquisition")
    parser.add_argument("--no-machine-gate", action="store_true", help="Skip cross-stack machine_gate coordination when agentic-sdlc-core is co-installed")
    parser.add_argument("--env", action="append", default=[], help="Extra Maestro env var KEY=VAL (repeatable)")
    parser.add_argument("--dry-run", action="store_true", help="Print planned flows without executing Maestro")
    args = parser.parse_args()

    is_issue = bool(args.issue)
    target_slug = args.issue if is_issue else args.feature
    if is_issue:
        flows_dir = WORKSPACE_ROOT / "maestro" / PLATFORM_DIR[args.platform] / "_issues" / args.issue
        flow_glob = "bv-*.yaml"
        spec_path = (
            (Path(args.spec) if Path(args.spec).is_absolute() else WORKSPACE_ROOT / args.spec)
            if args.spec
            else (WORKSPACE_ROOT / "e2e" / "issues" / args.issue / "ISSUE-VERIFY.md")
        )
        if not spec_path.is_file():
            spec_path = None
    else:
        flows_dir = WORKSPACE_ROOT / "maestro" / PLATFORM_DIR[args.platform] / args.feature
        flow_glob = "tc-*.yaml"
        spec_path = resolve_spec_path(args.feature, args.spec)

    if not flows_dir.is_dir():
        print(f"ERROR: Flows directory not found: {flows_dir}", file=sys.stderr)
        return 2

    flows = sorted(flows_dir.glob(flow_glob))

    if args.tag:
        if is_issue:
            print("ERROR: --tag is only supported with --feature and a Gherkin .feature spec.", file=sys.stderr)
            return 2
        raw_tags = [t.strip() for item in args.tag for t in item.split(",") if t.strip()]
        if not spec_path or spec_path.suffix.lower() != ".feature":
            print(
                f"ERROR: --tag requires a Gherkin .feature spec (checked e2e/{args.feature}/{args.feature}.feature or --spec).",
                file=sys.stderr,
            )
            return 2
        from bdd_parser import filter_tc_ids_by_tags

        tagged_ids = set(filter_tc_ids_by_tags(spec_path, raw_tags))
        if not tagged_ids:
            print(f"ERROR: No scenarios matched tag(s) {', '.join(raw_tags)} in {spec_path}", file=sys.stderr)
            return 2
        flows = [f for f in flows if extract_tc_id(f) in tagged_ids]

    if args.only:
        wanted = {t.strip().upper() for t in args.only.split(",") if t.strip()}
        flows = [f for f in flows if extract_tc_id(f) in wanted]
        missing = wanted - {extract_tc_id(f) for f in flows}
        if missing:
            print(f"ERROR: Missing flows for: {', '.join(sorted(missing))}", file=sys.stderr)
            return 2

    if not flows:
        print(f"ERROR: No matching {flow_glob} flows found in {flows_dir}", file=sys.stderr)
        return 2

    run_id = args.run_id or dt.datetime.now().strftime("%Y-%m-%d_%H%M")
    if is_issue:
        phase_dir = "baseline" if args.mode == "repro" else "post-fix"
        out_dir = WORKSPACE_ROOT / "result" / "issues" / args.issue / run_id / phase_dir / args.platform
    else:
        out_dir = WORKSPACE_ROOT / "result" / args.feature / run_id / args.platform
    logs_dir = out_dir / "logs"
    shots_dir = out_dir / "screenshots"
    maestro_bin = find_maestro()

    if args.dry_run:
        target_label = f"issue={args.issue}" if is_issue else f"feature={args.feature}"
        print(f"[DRY-RUN] {args.platform} | {target_label} | mode={args.mode} | run_id={run_id} | flows={len(flows)}")
        print(f"[DRY-RUN] maestro={maestro_bin} | output={out_dir.relative_to(WORKSPACE_ROOT)}")
        for f in flows:
            print(f"  - {extract_tc_id(f)}: {f.relative_to(WORKSPACE_ROOT)}")
        return 0

    logs_dir.mkdir(parents=True, exist_ok=True)
    if args.screenshots != "none":
        shots_dir.mkdir(parents=True, exist_ok=True)

    active_device = args.device
    release_lease_fn = None
    if not args.no_device_lock:
        active_device, release_lease_fn = acquire_platform_device_lease(
            args.platform,
            args.device,
            f"qc:{target_slug}",
        )

    results = []
    suite_start = time.monotonic()
    pass_count = fail_count = 0

    _mg_stack = contextlib.ExitStack()
    try:
        _mg_stack.enter_context(
            optional_qc_machine_gate(not args.no_machine_gate, f"qc:{args.platform}:{target_slug}")
        )
        for flow in flows:
            tc_id = extract_tc_id(flow)
            log_file = logs_dir / f"{tc_id}.log"
            shot_file = shots_dir / f"{tc_id}.png"

            cmd = [maestro_bin]
            if active_device:
                cmd += ["--device", active_device]
            cmd += ["test", str(flow)]
            for kv in args.env:
                cmd += ["-e", kv]

            try:
                status, combined, error_msg, duration = run_maestro_once(cmd, args.timeout)
            except FileNotFoundError:
                print(f"ERROR: Maestro binary not found: {maestro_bin}", file=sys.stderr)
                return 2

            log_file.write_text(combined, encoding="utf-8")

            shot_rel = ""
            if args.screenshots == "all" or (args.screenshots == "fail" and status == "FAIL"):
                if capture_screenshot(args.platform, active_device, shot_file):
                    shot_rel = str(shot_file.relative_to(WORKSPACE_ROOT))

            repro_runs = 0
            repro_failures = 0
            repro_status = ""
            repro_logs = []

            if status == "FAIL" and args.mode == "verify" and args.repro_on_fail > 0:
                repro_runs = args.repro_on_fail
                for idx in range(1, repro_runs + 1):
                    r_status, r_combined, _r_err, _r_dur = run_maestro_once(cmd, args.timeout)
                    r_log = logs_dir / f"{tc_id}.repro{idx}.log"
                    r_log.write_text(r_combined, encoding="utf-8")
                    repro_logs.append(str(r_log.relative_to(WORKSPACE_ROOT)))
                    if r_status == "FAIL":
                        repro_failures += 1
                if repro_failures == repro_runs:
                    repro_status = "confirmed"
                elif repro_failures > 0:
                    repro_status = "flaky"
                else:
                    repro_status = "recovered"

            if status == "PASS":
                pass_count += 1
                if args.mode == "repro":
                    print(f"[BASELINE NOT REPRODUCED - PASS] {tc_id} ({duration}s)")
                else:
                    print(f"[PASS] {tc_id} ({duration}s)")
            else:
                fail_count += 1
                if args.mode == "repro":
                    print(f"[BASELINE CONFIRMED - FAIL] {tc_id} ({duration}s) — {error_msg}")
                else:
                    repro_tag = ""
                    if repro_runs > 0:
                        if repro_status == "confirmed":
                            repro_tag = f" [repro {repro_failures}/{repro_runs}]"
                        elif repro_status == "flaky":
                            repro_tag = f" [FLAKY repro {repro_failures}/{repro_runs}]"
                        else:
                            repro_tag = f" [RECOVERED repro 0/{repro_runs}]"
                    print(f"[FAIL] {tc_id} ({duration}s){repro_tag} — {error_msg}")

            entry = {
                "tc_id": tc_id,
                "status": status,
                "duration_seconds": duration,
                "flow": str(flow.relative_to(WORKSPACE_ROOT)),
                "log": str(log_file.relative_to(WORKSPACE_ROOT)),
                "screenshot": shot_rel,
                "observed": "" if status == "PASS" else error_msg,
            }
            if status == "FAIL" and repro_runs > 0:
                entry["repro_runs"] = repro_runs
                entry["repro_failures"] = repro_failures
                entry["repro_status"] = repro_status
                entry["repro_logs"] = repro_logs
            results.append(entry)
    finally:
        _mg_stack.close()
        if callable(release_lease_fn):
            release_lease_fn()

    total_duration = round(time.monotonic() - suite_start, 1)
    default_plan = (
        f"e2e/issues/{args.issue}/ISSUE-VERIFY.md"
        if is_issue
        else f"e2e/{args.feature}/QC-TEST-PLAN.md"
    )
    plan_rel = (
        str(spec_path.relative_to(WORKSPACE_ROOT))
        if spec_path and spec_path.is_relative_to(WORKSPACE_ROOT)
        else (str(spec_path) if spec_path else default_plan)
    )
    payload = {
        "feature": target_slug if not is_issue else "",
        "issue_id": args.issue or "",
        "mode": args.mode,
        "platform": args.platform,
        "device": active_device or "default",
        "plan_path": plan_rel,
        "run_id": run_id,
        "executed_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "duration_seconds": total_duration,
        "summary": {
            "total": len(results),
            "pass": pass_count,
            "fail": fail_count,
            "blocked": 0,
        },
        "results": results,
    }

    results_path = out_dir / "results.json"
    results_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    failed_ids = [r["tc_id"] for r in results if r["status"] != "PASS"]
    fail_note = f" ({', '.join(failed_ids)})" if failed_ids else ""
    print("-" * 60)
    if args.mode == "repro":
        print(
            f"REPRO MODE — CONFIRMED FAIL: {fail_count} | UNEXPECTED PASS: {pass_count} | "
            f"Duration: {total_duration}s | Results: {results_path.relative_to(WORKSPACE_ROOT)}"
        )
        return 0 if pass_count == 0 and fail_count > 0 else 1
    print(
        f"PASS: {pass_count} | FAIL: {fail_count}{fail_note} | "
        f"Duration: {total_duration}s | Results: {results_path.relative_to(WORKSPACE_ROOT)}"
    )
    return 0 if fail_count == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
