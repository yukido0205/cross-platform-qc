#!/usr/bin/env python3
"""High-volume E2E test suite runner for Maestro flows on the iOS Simulator.

Designed for Dev & QC to execute large suites (~270 test cases) efficiently:
- Native Maestro execution (fast, no per-flow LLM calls — flat orchestration cost)
- Preflight health checks (device online, package installed, tokens/env, GPS mock)
- Real-time live console monitoring: `[n/total] AC-x: <title> - verified - m/total [time]`
- Instant on-failure defect reporting (screenshot, UI hierarchy, unified log slice, 1-read digest)
- Simulator lease (two runs never share a simulator), `--install` onto the leased simulator
- Known-overlay recovery (`<work>/.maestro/_shared/popups.json`) with one warm retry
- Automatic state teardown / reset hook (simctl terminate & launch) between tests
- Robust pass/fail detection (immune to Maestro shutdown/logging crashes)
- Checkpoint persistence and resume (`--resume`)
- Fail-fast support (`--fail-fast [N]`)
- Tag and keyword filtering (`--filter <tag>`)
- Semantic folder and flow naming support (e.g., `03-checkout-payment/ac-01-submit-disabled.yaml`)
"""
import argparse
import atexit
import datetime as dt
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

import sim_lease
import terminal_launch
from failure_digest import write_digest
from flow_metadata import parse_flow_metadata
import run_checkpoint
from failure_triage import classify_failure, load_popup_rules, try_dismiss_overlay
from workdir import maestro_dir, token_mark

MAESTRO_BIN_DIR = os.path.expanduser("~/.maestro/bin")
os.environ["PATH"] = f"{MAESTRO_BIN_DIR}:{os.environ.get('PATH', '')}"
MAESTRO = shutil.which("maestro") or os.path.join(MAESTRO_BIN_DIR, "maestro")
DEFAULT_BUNDLE_ID = os.environ.get("IOS_BUNDLE_ID", "")
APP_PROCESS = os.environ.get("IOS_APP_PROCESS", "")


def run_simctl(*args, binary=False, check=True):
    """Executes an `xcrun simctl` command."""
    res = subprocess.run(["xcrun", "simctl", *args], capture_output=True)
    if check and res.returncode != 0:
        err = res.stderr.decode("utf-8", "replace")
        raise RuntimeError(f"simctl failed ({' '.join(args)}): {err}")
    return res.stdout if binary else res.stdout.decode("utf-8", "replace")


APP_ID_RE = re.compile(r"^\s*appId\s*:\s*['\"]?([A-Za-z][\w-]*(?:\.[\w-]+)+)['\"]?\s*$")


def detect_bundle_id(flows):
    """First literal `appId:` in the flows' headers ('' when none, e.g. `appId: ${APP_ID}`)."""
    for flow in flows:
        try:
            with open(flow["path"], "r", encoding="utf-8", errors="ignore") as f:
                for line in f.readlines()[:30]:
                    m = APP_ID_RE.match(line)
                    if m:
                        return m.group(1)
        except Exception:
            continue
    return ""


def run_preflight_checks(device_id, bundle_id, required_envs=None, mock_gps=None):
    """Validates simulator, app installation, required tokens, and GPS before test execution."""
    print("\n🔍 Running Preflight Health Checks...")
    errors = []

    # 1. Simulator booted
    try:
        data = json.loads(run_simctl("list", "devices", "-j"))
        dev = next((d for devs in data.get("devices", {}).values() for d in devs if d.get("udid") == device_id), None)
        if not dev:
            errors.append(f"Simulator '{device_id}' not found.")
        elif dev.get("state") != "Booted":
            errors.append(f"Simulator '{dev.get('name')}' is '{dev.get('state')}' (expected 'Booted').")
        else:
            print(f"  ✅ Simulator booted: {dev.get('name')} ({device_id})")
    except Exception as e:
        errors.append(f"Cannot query simulator '{device_id}': {e}")

    # 2. App installed
    res = subprocess.run(["xcrun", "simctl", "get_app_container", device_id, bundle_id], capture_output=True, text=True)
    if res.returncode != 0:
        errors.append(
            f"App '{bundle_id}' is NOT installed on the simulator.\n"
            f"   👉 Build for the simulator and re-run with `--install <path/to/App.app>`\n"
            f"      (installs onto leased simulator {device_id} only)."
        )
    else:
        print(f"  ✅ App installed: {bundle_id}")

    # 3. Required Environment Variables / Tokens
    if required_envs:
        for var in required_envs:
            val = os.environ.get(var)
            if not val:
                errors.append(f"Missing required environment variable/token: '{var}' (e.g. export {var}=...)")
            else:
                masked = val[:4] + "..." + val[-3:] if len(val) > 8 else "***"
                print(f"  ✅ Environment variable found: {var} ({masked})")

    # 4. Simulated location
    if mock_gps:
        try:
            lat, lon = [x.strip() for x in mock_gps.split(",")]
            run_simctl("location", device_id, "set", f"{lat},{lon}")
            print(f"  ✅ Simulated location set: Lat {lat}, Lon {lon}")
        except Exception as e:
            print(f"  ⚠️ Warning: Failed to set simulated location: {e}")

    print("  🔒 Warning: Do NOT interact with the Simulator window during execution.")

    if errors:
        print("\n" + "!" * 70)
        print("❌ PREFLIGHT CHECKS FAILED:")
        for err in errors:
            print(f"   • {err}")
        print("!" * 70)
        sys.exit(1)

    print("✅ All Preflight Checks Passed!\n")


def find_flows(target_path, filter_pattern=None):
    """Recursively finds all YAML flows, excluding helper folders like _nav."""
    flows = []
    target = Path(target_path)
    
    if target.is_file():
        if target.suffix in (".yaml", ".yml"):
            flows.append(str(target.resolve()))
    elif target.is_dir():
        for p in sorted(target.rglob("*.yaml")):
            if "_nav" in p.parts or p.name.startswith("_"):
                continue
            flows.append(str(p.resolve()))
        for p in sorted(target.rglob("*.yml")):
            if "_nav" in p.parts or p.name.startswith("_"):
                continue
            flows.append(str(p.resolve()))

    parsed_flows = [parse_flow_metadata(f) for f in flows]

    if filter_pattern:
        filt = filter_pattern.lower()
        parsed_flows = [
            f for f in parsed_flows
            if filt in f["path"].lower() or filt in f["title"].lower() or filt in f["step_title"].lower() or any(filt in t.lower() for t in f["tags"])
        ]

    # Sort naturally by step title then AC number
    def sort_key(item):
        m_step = re.search(r"(\d+)", item["step_title"])
        step_num = int(m_step.group(1)) if m_step else 0
        m_ac = re.search(r"(\d+)", item["ac"])
        ac_num = int(m_ac.group(1)) if m_ac else 999999
        return (step_num, ac_num, item["path"])

    parsed_flows.sort(key=sort_key)
    return parsed_flows


def flow_uses_launch_app(yaml_path):
    try:
        return bool(re.search(r"^\s*-\s*launchApp\b", Path(yaml_path).read_text(encoding="utf-8", errors="ignore"), re.M))
    except Exception:
        return False


def reset_app_state(bundle_id, device_id, skip_launch=False):
    """Terminates (and relaunches, unless the flow does `launchApp` itself) for a clean screen."""
    try:
        run_simctl("terminate", device_id, bundle_id, check=False)
        time.sleep(0.5)
        if not skip_launch:
            run_simctl("launch", device_id, bundle_id, check=False)
            time.sleep(1.5)
    except Exception:
        pass


def find_crash_report(since):
    """Newest app crash report written after `since` (epoch seconds), else ''."""
    if not APP_PROCESS:
        return ""
    reports_dir = Path.home() / "Library" / "Logs" / "DiagnosticReports"
    try:
        hits = [p for p in reports_dir.glob(f"{APP_PROCESS}*.ips") if p.stat().st_mtime >= since]
    except Exception:
        return ""
    return str(max(hits, key=lambda p: p.stat().st_mtime)) if hits else ""


def capture_failure_artifacts(device_id, output_debug_dir, ac_code, since=0.0):
    """Captures screenshot, Maestro view hierarchy and a unified-log slice upon test failure."""
    os.makedirs(output_debug_dir, exist_ok=True)
    ts = dt.datetime.now().strftime("%H%M%S")
    screenshot_path = os.path.join(output_debug_dir, f"screenshot_{ac_code}_{ts}.png")
    hierarchy_path = os.path.join(output_debug_dir, f"hierarchy_{ac_code}_{ts}.json")
    log_path = os.path.join(output_debug_dir, f"log_{ac_code}_{ts}.txt")

    run_simctl("io", device_id, "screenshot", screenshot_path, check=False)
    img_captured = os.path.exists(screenshot_path) and os.path.getsize(screenshot_path) > 1000

    try:
        res = subprocess.run([MAESTRO, "--device", device_id, "hierarchy"], capture_output=True, text=True, timeout=60)
        with open(hierarchy_path, "w", encoding="utf-8") as f:
            f.write(res.stdout)
    except Exception:
        pass

    try:
        out = run_simctl("spawn", device_id, "log", "show", "--last", "2m", "--style", "compact",
                         "--predicate", f'process == "{APP_PROCESS}"', check=False)
        with open(log_path, "w", encoding="utf-8") as f:
            f.write("\n".join(out.splitlines()[-250:]))
    except Exception:
        pass

    return {
        "screenshot": screenshot_path if img_captured else "",
        "hierarchy": hierarchy_path if os.path.exists(hierarchy_path) and os.path.getsize(hierarchy_path) > 0 else "",
        "logcat": log_path if os.path.exists(log_path) else "",
        "crash_report": find_crash_report(since) if since else "",
    }


def parse_yaml_steps_to_reproduce(yaml_path):
    """Translates Maestro YAML commands into human-readable steps to reproduce."""
    steps = ["Launch the application"]
    try:
        with open(yaml_path, "r", encoding="utf-8") as f:
            lines = f.readlines()
        for line in lines:
            line = line.strip()
            if not line.startswith("- "):
                continue
            cmd = line[2:].strip()
            if cmd.startswith("tapOn:"):
                target = cmd[6:].strip().strip("\"'")
                steps.append(f"Tap on element: {target}")
            elif cmd.startswith("inputText:"):
                val = cmd[10:].strip().strip("\"'")
                steps.append(f"Input text: '{val}'")
            elif cmd.startswith("scrollUntilVisible:"):
                steps.append(f"Scroll until visible: {cmd[19:].strip()}")
            elif cmd.startswith("assertVisible:"):
                target = cmd[14:].strip().strip("\"'")
                steps.append(f"Assert visible: '{target}'")
            elif cmd.startswith("back"):
                steps.append("Tap Back button")
            elif cmd.startswith("runFlow:"):
                steps.append(f"Execute subflow: {cmd[8:].strip()}")
            else:
                steps.append(f"Step: {cmd}")
            if len(steps) >= 8:
                break
    except Exception:
        steps.append("Follow the interactions specified in the test flow")
    return steps


def generate_issue_report(flow_meta, error_msg, artifacts, issues_dir, likely_cause="ASSERTION_FAILED"):
    """Creates a markdown defect report matching issue-report-template.md immediately."""
    os.makedirs(issues_dir, exist_ok=True)
    
    existing_issues = sorted([f for f in os.listdir(issues_dir) if f.endswith(".md")])
    next_num = len(existing_issues) + 1
    slug = re.sub(r"[^a-z0-9]+", "-", flow_meta["title"].lower()).strip("-")
    slug = slug[:40] if slug else "defect"
    issue_filename = f"{next_num:02d}-{slug}.md"
    issue_filepath = os.path.join(issues_dir, issue_filename)

    steps = parse_yaml_steps_to_reproduce(flow_meta["path"])
    steps_formatted = "\n".join([f"{i}. {s}" for i, s in enumerate(steps, start=1)])
    summary_error = error_msg.splitlines()[0] if error_msg else "Assertion failed or element missing."

    screenshot = artifacts.get("screenshot", "")
    hierarchy = artifacts.get("hierarchy", "")
    logcat = artifacts.get("logcat", "")

    evidence_parts = [f"- Likely Cause: `{likely_cause}`"]
    if artifacts.get("digest"):
        evidence_parts.append(f"- Failure Digest (read first): `{artifacts['digest']}`")
    if artifacts.get("crash_report"):
        evidence_parts.append(f"- Crash report: `{artifacts['crash_report']}`")
    if screenshot:
        evidence_parts.append(f"- Screenshot: `{screenshot}`")
    if hierarchy:
        evidence_parts.append(f"- UI Hierarchy: `{hierarchy}`")
    if logcat:
        evidence_parts.append(f"- Unified log slice: `{logcat}`")
    evidence_block = "\n".join(evidence_parts) if evidence_parts else "None captured"

    report_content = f"""# Issue Report

## Title
[iOS] {flow_meta['title']} fails assertion on simulator

### Summary
During automated E2E execution of `{flow_meta['ac']}`, the flow encountered an assertion error: {summary_error}.
Flow file: `{flow_meta['path']}`.

### Steps to reproduce
{steps_formatted}

### Expected result
The flow should complete with all UI assertions passing per requirement `{flow_meta['ac']}` ({flow_meta['title']}).

### Actual result
Test failed at assertion:
```text
{error_msg}
```

### Evidence
{evidence_block}
"""

    with open(issue_filepath, "w", encoding="utf-8") as f:
        f.write(report_content)

    return issue_filepath


def run_maestro_flow(maestro_bin, device_id, flow_path, debug_dir):
    """Runs a single flow with Maestro CLI and detects pass/fail robustly.
    
    Prevents false negatives when Maestro passes assertions but crashes during shutdown/logging.
    """
    os.makedirs(debug_dir, exist_ok=True)
    cmd = [maestro_bin, "--device", device_id, "test", flow_path, "--debug-output", debug_dir]
    start = time.time()
    res = subprocess.run(cmd, capture_output=True, text=True)
    duration = time.time() - start
    output = (res.stdout or "") + "\n" + (res.stderr or "")

    # Robust pass/fail parsing
    has_passed_count = bool(re.search(r"Passed:\s*([1-9]\d*)", output, re.IGNORECASE))
    has_failed_count = bool(re.search(r"Failed:\s*([1-9]\d*)", output, re.IGNORECASE))
    has_passed_marker = "PASSED" in output or "✓" in output or "COMPLETED" in output
    has_failed_marker = "FAILED" in output or "✗" in output or "Assertion error" in output

    if res.returncode == 0:
        passed = not has_failed_count and not has_failed_marker
        warning = ""
    else:
        # Exit code != 0: check if assertions actually passed but runner crashed on log write
        if (has_passed_count or has_passed_marker) and not has_failed_count and not has_failed_marker:
            passed = True
            warning = f"⚠️ Assertions passed, but Maestro exited with code {res.returncode} (runner log crash ignored)."
        else:
            passed = False
            warning = ""

    # Extract clean error message if failed
    error_summary = ""
    if not passed:
        lines = [l.strip() for l in output.splitlines() if l.strip()]
        err_lines = [l for l in lines
                     if any(k in l.lower() for k in ("error", "fail", "assertion", "not found", "timed out"))]
        error_summary = "\n".join(err_lines[-4:]) if err_lines else output[-300:]

    return {
        "passed": passed,
        "warning": warning,
        "duration": duration,
        "output": output,
        "error_summary": error_summary,
    }


def start_token_tracking(track_enabled=True):
    """Starts or validates token tracking after all preconditions (flows, device, preflight, Maestro) pass.

    Returns a list of warning strings to be logged into progress.log.
    """
    if not track_enabled:
        return []
    mark = token_mark()
    # If spawned in an external Terminal by a parent suite-runner, reuse the fresh mark it just wrote
    if os.environ.get("MAESTRO_TOKEN_MARK_INHERITED") == "1" and mark.exists():
        try:
            data = json.loads(mark.read_text(encoding="utf-8"))
            if data.get("created_at"):
                return []
        except Exception:
            pass

    token_script = Path(__file__).with_name("token-usage.py")
    if not token_script.exists():
        msg = f"⚠️ Token tracking not started: script not found at {token_script}"
        print(msg)
        return [msg]

    warnings = []
    try:
        r = subprocess.run([sys.executable, str(token_script), "start"], capture_output=True, text=True)
        out_text = (r.stdout or "") + "\n" + (r.stderr or "")
        if r.returncode != 0:
            msg = f"⚠️ Token tracking failed to start (exit {r.returncode}): {out_text.strip()}"
            print(msg)
            warnings.append(msg)
        else:
            for line in out_text.splitlines():
                line_s = line.strip()
                if line_s.startswith("WARNING:"):
                    w_msg = f"⚠️ {line_s}"
                    print(w_msg)
                    warnings.append(w_msg)
    except Exception as e:
        msg = f"⚠️ Token tracking failed to start: {e}"
        print(msg)
        warnings.append(msg)
    return warnings


def write_token_report(out_dir, track_enabled=True):
    """Writes the token report at suite end when a session ran `token-usage.py start`.

    Done here rather than left to the session: with --open-terminal the suite runs in another
    process (and --no-wait returns at once), so a report left to the session gets skipped.
    """
    if not track_enabled:
        return ""
    mark = token_mark()
    if not mark.exists():
        line = "⚠️ No token-start mark — token usage not measured"
        print(line)
        return line
    out = out_dir / f"{dt.datetime.now().strftime('%y%m%d-%H%M')}-token-usage.md"
    until = dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z")
    script = Path(__file__).with_name("token-usage.py")
    r = subprocess.run([sys.executable, str(script), "report", str(out), "--until", until],
                       capture_output=True, text=True)
    text = (r.stdout + r.stderr).strip()
    line = f"🪙 Token usage: {text}" if r.returncode == 0 else f"⚠️ Token report not written: {text}"
    print(line)
    if r.returncode == 0:
        mark.unlink()  # one report per start; a second suite needs its own start
    return line


USER_HEADLESS_INTENT_RE = re.compile(r"(--headless|--no-terminal|\bheadless\b|\bno[- ]terminal\b)", re.IGNORECASE)


def _user_requested_headless():
    """Returns True if the user's latest chat prompt explicitly requested --headless / --no-terminal,
    False if the user prompt did not request it, or None if no session transcript is active."""
    if os.environ.get("SUITE_RUNNER_ALLOW_HEADLESS") == "1":
        return True
    try:
        import glob as _glob
        path, fmt = None, "unknown"
        env_path = os.environ.get("CLAUDE_TRANSCRIPT_PATH")
        if env_path and os.path.isfile(env_path):
            path, fmt = env_path, "claude"
        elif os.environ.get("CLAUDECODE") == "1":
            proj = os.path.expanduser("~/.claude/projects/" + re.sub(r"[^A-Za-z0-9]", "-", os.getcwd()))
            for k in ("CLAUDE_SESSION_ID", "CLAUDE_CODE_SESSION_ID"):
                sid = os.environ.get(k)
                if sid and os.path.isfile(os.path.join(proj, f"{sid}.jsonl")):
                    path, fmt = os.path.join(proj, f"{sid}.jsonl"), "claude"
                    break
            if not path:
                files = _glob.glob(proj + "/*.jsonl")
                if files:
                    path, fmt = max(files, key=os.path.getmtime), "claude"
        if not path:
            conv_id = os.environ.get("ANTIGRAVITY_CONVERSATION_ID")
            app_dir = os.environ.get("ANTIGRAVITY_APP_DATA_DIR", os.path.expanduser("~/.gemini/antigravity"))
            if conv_id and app_dir:
                cand = os.path.join(app_dir, "brain", conv_id, ".system_generated", "logs", "transcript.jsonl")
                if os.path.isfile(cand):
                    path, fmt = cand, "antigravity"
        if not path:
            brain_glob = _glob.glob(os.path.expanduser("~/.gemini/antigravity/brain/*/.system_generated/logs/transcript.jsonl"))
            if brain_glob:
                newest = max(brain_glob, key=os.path.getmtime)
                if (dt.datetime.now().timestamp() - os.path.getmtime(newest)) / 60.0 < 30:
                    path, fmt = newest, "antigravity"
        if not path or not os.path.isfile(path):
            return None

        latest_user_text = ""
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    o = json.loads(line)
                except Exception:
                    continue
                if fmt == "antigravity":
                    if o.get("type") == "USER_INPUT":
                        raw = o.get("content") or ""
                        m = re.search(r"<USER_REQUEST>(.*?)</USER_REQUEST>", raw, re.DOTALL)
                        latest_user_text = m.group(1).strip() if m else raw.strip()
                else:
                    if o.get("type") != "user":
                        continue
                    msg = o.get("message") or {}
                    c = msg.get("content")
                    text = (
                        c if isinstance(c, str)
                        else " ".join(b.get("text", "") for b in (c or []) if isinstance(b, dict) and b.get("type") == "text")
                    ).strip()
                    if not text:
                        continue
                    if text.startswith("Base directory for this skill"):
                        m_arg = re.search(r"^ARGUMENTS:\s*(.+)$", text, re.MULTILINE)
                        if m_arg:
                            latest_user_text = f"{latest_user_text} {m_arg.group(1)}".strip()
                        continue
                    if not o.get("isMeta") and ("<command-name>" in text or "<command-message>" in text or not text.startswith("<")):
                        latest_user_text = text
        if not latest_user_text:
            return None
        return bool(USER_HEADLESS_INTENT_RE.search(latest_user_text))
    except Exception:
        return None


def main():
    parser = argparse.ArgumentParser(description="High-Volume E2E Test Suite Runner for Dev & QC")
    parser.add_argument("target", help="Folder of YAML flows, ticket folder, or single YAML file")
    parser.add_argument("-m", "--mode", choices=["repro", "step", "regression", "smoke"], help="Execution mode preset (repro, step, regression, smoke)")
    parser.add_argument(
        "--install", nargs="?", const="auto", default=None, metavar="APP_PATH",
        help="Install the app .app bundle onto the leased simulator first (pass path or set IOS_APP_DERIVED_DATA)",
    )
    parser.add_argument("--resume", action="store_true", help="Resume from previous checkpoint")
    parser.add_argument("--fail-fast", nargs="?", const=1, type=int, help="Stop after N failures (default 1)")
    parser.add_argument("--filter", help="Filter flows by keyword or tag (e.g. @smoke)")
    parser.add_argument("--device", help="Simulator UDID (default: lease a free booted one)")
    parser.add_argument("--no-reset", action="store_true", help="Skip app terminate/relaunch between tests")
    parser.add_argument("--headless", "--no-terminal", dest="headless", action="store_true",
                        help="Run in the current shell without the external Terminal (only when the user asked)")

    # Advanced / backward-compatible flags, hidden to keep --help lean
    parser.add_argument("--repro", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--bundle-id", dest="app_pkg", default=None, help=argparse.SUPPRESS)
    parser.add_argument("--require-env", help=argparse.SUPPRESS)
    parser.add_argument("--mock-gps", help=argparse.SUPPRESS)
    parser.add_argument("--skip-preflight", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--output-dir", help=argparse.SUPPRESS)
    parser.add_argument("--dry-run", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--open-terminal", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--new-terminal", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--no-wait", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--_terminal-child", dest="terminal_child", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--no-token-track", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--no-device-lock", action="store_true", help=argparse.SUPPRESS)

    args = parser.parse_args()

    # Guard against unprompted AI Agent `--headless` calls (honor `--headless` when run directly by user in TTY or requested in prompt)
    if args.headless and not args.dry_run and not args.terminal_child:
        is_agent_call = (
            os.environ.get("CLAUDECODE") == "1"
            or bool(os.environ.get("ANTIGRAVITY_CONVERSATION_ID"))
            or not sys.stdout.isatty()
        )
        if is_agent_call and _user_requested_headless() is False:
            print("⚠️ [guard] Ignoring unrequested `--headless` flag (user prompt did not request headless). Enforcing live Terminal window...")
            args.headless = False

    # 1. Resolve Mode & Preset Defaults
    mode = args.mode
    if not mode and args.repro:
        mode = "repro"

    is_auto_detected = False
    if not mode:
        # Context-aware fallback: auto-detect from target if no mode was explicitly passed
        target_lower = args.target.lower()
        if "regression" in target_lower:
            mode = "regression"
            is_auto_detected = True
        elif "repro" in target_lower:
            mode = "repro"
            is_auto_detected = True
        else:
            mode = "step"
            is_auto_detected = True

    # Apply Mode Presets (explicit user flags always have higher precedence)
    if mode == "repro":
        if args.filter is None:
            args.filter = "repro"
        if args.fail_fast is None:
            args.fail_fast = 1
        if not args.headless and not args.terminal_child and not args.open_terminal:
            args.open_terminal = True
    elif mode == "regression":
        args.resume = True
        if not args.headless and not args.terminal_child and not args.open_terminal:
            args.open_terminal = True
    elif mode == "step":
        # Run every flow of the step so all failures surface in one pass (`--fail-fast 1` still works).
        if not args.headless and not args.terminal_child and not args.open_terminal:
            args.open_terminal = True
    elif mode == "smoke":
        if args.filter is None:
            args.filter = "@smoke"
        if args.fail_fast is None:
            args.fail_fast = 1
        if not args.headless and not args.terminal_child and not args.open_terminal:
            args.open_terminal = True

    # If --headless or internal --_terminal-child is active, disable --open-terminal
    if args.headless or args.terminal_child:
        args.open_terminal = False

    # Print Configuration Banner for complete visibility
    mode_label = (mode.upper() + (" (auto-detected)" if is_auto_detected else "")) if mode else "CUSTOM"
    if args.open_terminal:
        term_label = "EXTERNAL TERMINAL"
    elif args.terminal_child:
        term_label = "LIVE TERMINAL MONITOR"
    else:
        term_label = "IN-PROCESS (CURRENT SHELL)"
    ff_label = f"STOP AFTER {args.fail_fast} FAILURE(S)" if args.fail_fast else "RUN ALL"
    filter_label = f"'{args.filter}'" if args.filter else "NONE (ALL FLOWS)"
    install_label = f"YES ({args.install})" if args.install else "NO (PRE-INSTALLED)"
    run_time_str = dt.datetime.now().strftime("%H:%M:%S")

    print("=" * 70)
    print(f"⚙️  SUITE CONFIGURATION [{run_time_str}]:")
    print(f"   • Target:    {args.target}")
    print(f"   • Mode:      {mode_label}")
    print(f"   • Terminal:  {term_label}")
    print(f"   • Fail-Fast: {ff_label}")
    print(f"   • Filter:    {filter_label}")
    print(f"   • Install:   {install_label}")
    print("=" * 70)

    # Smart target resolution (e.g. plans/<TICKET>/REGRESSION.md -> .maestro/<TICKET>/regression)
    target_str = args.target
    p_target = Path(target_str)
    if p_target.suffix == ".md" or "plans" in p_target.parts or re.match(r"^[A-Z]+-\d+$", target_str, re.IGNORECASE):
        m_epic = re.search(r"([A-Z]+-\d+)", target_str, re.IGNORECASE)
        if m_epic:
            epic_code = m_epic.group(1).upper()
            cand_reg = maestro_dir() / epic_code / "regression"
            cand_epic = maestro_dir() / epic_code
            if "regression" in target_str.lower() and cand_reg.exists():
                target_str = str(cand_reg)
                print(f"💡 Resolved plan target to regression suite: {target_str}")
            elif cand_epic.exists():
                target_str = str(cand_epic)
                print(f"💡 Resolved plan target to epic folder: {target_str}")

    # Discover flows before starting token tracking or opening external Terminal
    flows = find_flows(target_str, args.filter)
    if not flows:
        sys.exit(f"No valid YAML flows found in '{args.target}' (resolved='{target_str}', filter='{args.filter or ''}')")

    if not args.app_pkg:
        detected = detect_bundle_id(flows)
        if detected:
            print(f"📦 Bundle id from flows: {detected}")
        args.app_pkg = detected

    if args.dry_run:
        print(f"Discovered {len(flows)} flows in {args.target}:")
        for i, f in enumerate(flows, start=1):
            tag_str = f" [{' '.join(f['tags'])}]" if f["tags"] else ""
            step_str = f" [{f['step_title']}]" if f.get("step_title") else ""
            print(f"  {i:03d}.{step_str} {f['ac']}: {f['title']}{tag_str} ({f['path']})")
        sys.exit(0)

    # Lease a simulator & run preflight before starting token tracking or spawning external Terminal
    enable_lock = not args.no_device_lock
    inherited_pid = None
    if args.terminal_child:
        raw_parent = os.environ.get("MAESTRO_LOCK_PARENT_PID", "").strip()
        inherited_pid = int(raw_parent) if raw_parent.isdigit() else None
    device_id = sim_lease.lease_simulator(args.device, str(args.target), enable_lock, inherited_pid)
    os.environ["SIMULATOR_UDID"] = device_id  # device.py and helpers follow the leased simulator
    lock_handed_off = False
    if enable_lock:
        atexit.register(lambda: None if lock_handed_off else sim_lease.release(device_id))

    if args.install:
        app = sim_lease.install_app(device_id, args.install)
        if not args.app_pkg:
            args.app_pkg = sim_lease.app_bundle_id(app)
    if not args.app_pkg:
        args.app_pkg = DEFAULT_BUNDLE_ID
    if not args.app_pkg:
        sys.exit("BLOCKED: No bundle id detected. Set literal `appId:` in flows, pass --bundle-id, or set IOS_BUNDLE_ID.")

    if not args.skip_preflight:
        req_envs = [e.strip() for e in args.require_env.split(",")] if args.require_env else None
        run_preflight_checks(device_id, args.app_pkg, req_envs, args.mock_gps)

    # Determine Maestro binary
    maestro_bin = MAESTRO
    if not os.path.exists(maestro_bin) and not shutil.which("maestro"):
        sys.exit(f"BLOCKED: Maestro CLI binary not found at '{maestro_bin}' or on PATH. Please install Maestro or verify ~/.maestro/bin/maestro.")

    # Auto token tracking: start only AFTER flows, device, preflight, and Maestro are verified,
    # and BEFORE spawning external Terminal so CLAUDECODE / ANTIGRAVITY_CONVERSATION_ID env vars are captured.
    track_tokens = not args.no_token_track
    token_start_warnings = start_token_tracking(track_tokens)

    # --open-terminal: run the suite in an external macOS Terminal window and block-wait for it
    # (unless --no-wait), so the caller gets the summary + digest paths without polling progress.log.
    if args.open_terminal:
        # The child must not re-install (already done above) nor re-open a window.
        child_args, skip_next, raw_argv = [], False, sys.argv[1:]
        for i, a in enumerate(raw_argv):
            if skip_next:
                skip_next = False
                continue
            if a in ("--open-terminal", "--new-terminal", "--no-wait", "--headless", "--no-terminal") \
                    or a.startswith("--install="):
                continue
            if a == "--install":
                skip_next = i + 1 < len(raw_argv) and not raw_argv[i + 1].startswith("-")
                continue
            child_args.append(a)
        child_args += ["--_terminal-child", "--skip-preflight", "--bundle-id", args.app_pkg]
        if "--device" not in child_args:
            child_args += ["--device", device_id]
        child_cmd = f"python3 {shlex.quote(os.path.abspath(sys.argv[0]))} {shlex.join(child_args)}"

        divider = "═" * 70
        wait_for_child = not args.no_wait
        launched, rc, result_text, child_started = terminal_launch.launch_and_wait(
            child_cmd, os.getcwd(),
            banner=f"{divider}\n🔄 [{dt.datetime.now().strftime('%H:%M:%S')}] E2E RUN ({device_id}): {args.target}\n{divider}",
            title=f"iOS Test Monitor [{device_id[:8]}]",
            env={
                "MAESTRO_LOCK_PARENT_PID": os.getpid(),
                "MAESTRO_TOKEN_MARK_INHERITED": 1,
                "SIMULATOR_UDID": device_id,
                "PATH": f"{MAESTRO_BIN_DIR}:{os.environ.get('PATH', '')}",
                # Terminal starts a fresh shell, so Maestro ${TEST_EMAIL} would otherwise be empty.
                **{
                    key: os.environ[key]
                    for key in ("TEST_EMAIL", "TEST_PASSWORD")
                    if os.environ.get(key)
                },
            },
            wait=wait_for_child,
            prefer_new=args.new_terminal,
            timeout_s=float(os.environ.get("SUITE_RUNNER_WAIT_TIMEOUT", "3600")),
            startup_grace_s=float(os.environ.get("SUITE_RUNNER_STARTUP_GRACE", "20")),
        )
        if launched:
            lock_handed_off = True
            if not wait_for_child:
                return 0
            if enable_lock:
                sim_lease.release(device_id)  # no-op once the child took the lease over
            if not child_started:
                lock_handed_off = False
            if result_text:
                print("\n" + result_text, flush=True)
            return rc

    # In-process or Terminal-child run: (re)write the lease under this PID and release it on exit.
    if enable_lock:
        sim_lease.acquire(device_id, str(args.target))
        sim_lease.register_cleanup(device_id)

    # Output directory setup
    if args.output_dir:
        out_dir = Path(args.output_dir)
    else:
        target_p = Path(target_str)
        base_dir = target_p if target_p.is_dir() else target_p.parent
        out_dir = base_dir / "e2e-runs"
    
    out_dir.mkdir(parents=True, exist_ok=True)
    issues_dir = out_dir.parent / "issues" if out_dir.name == "e2e-runs" else out_dir / "issues"
    checkpoint_file = out_dir / "checkpoint.json"
    progress_log = out_dir / f"{dt.datetime.now().strftime('%y%m%d-%H%M')}-progress.log"
    if token_start_warnings:
        with open(progress_log, "a", encoding="utf-8") as f:
            for w in token_start_warnings:
                f.write(f"{w}\n")

    # Checkpoint handling
    checkpoint_data = {"completed": {}, "passed": 0, "failed": 0}
    if args.resume and checkpoint_file.exists():
        try:
            with open(checkpoint_file, "r", encoding="utf-8") as f:
                checkpoint_data = json.load(f)
            print(f"Resuming from checkpoint: {len(checkpoint_data.get('completed', {}))} already processed.")
        except Exception as e:
            print(f"Warning: could not read checkpoint ({e}), starting clean.")

    total = len(flows)
    active_paths = {f["path"] for f in flows}
    verified_count, failed_count = run_checkpoint.recompute_counts(checkpoint_data, active_paths)
    session_failed_count = 0  # fail-fast counts this session only, not failures carried in by --resume

    print("=" * 70)
    print(f"🚀 E2E SUITE RUNNER: {total} flows loaded on [{device_id}]")
    if args.filter:
        print(f"🎯 Filter: '{args.filter}'")
    if args.resume:
        print(f"🔄 Resume enabled: skipping already verified cases")
    if args.fail_fast:
        print(f"🛑 Fail-fast enabled: will stop after {args.fail_fast} failure(s)")
    print("=" * 70)

    start_suite_time = time.time()
    is_tty = sys.stdout.isatty()
    current_step = ""
    interrupted = False
    failed_summaries = []
    popup_rules = load_popup_rules(target_str, maestro_dir())
    overlay_line = (f"🛡️ Overlay rules active ({len(popup_rules)}): "
                    f"{', '.join(r.get('name', 'unnamed') for r in popup_rules)}")
    print(overlay_line, flush=True)
    with open(progress_log, "a", encoding="utf-8") as f:
        f.write(f"{overlay_line}\n")

    # ANSI color codes for rich live Terminal streaming
    CLR_LINE = "\033[2K\r"
    C_RESET = "\033[0m" if is_tty else ""
    C_GREEN = "\033[1;32m" if is_tty else ""
    C_RED = "\033[1;31m" if is_tty else ""
    C_YELLOW = "\033[1;33m" if is_tty else ""
    C_CYAN = "\033[1;36m" if is_tty else ""
    C_DIM = "\033[2m" if is_tty else ""

    try:
        for idx, flow in enumerate(flows, start=1):
            ac = flow["ac"]
            title = flow["title"]
            step_title = flow.get("step_title", "")
            flow_path = flow["path"]

            # Step header banner whenever step/category changes
            if step_title and step_title != current_step:
                current_step = step_title
                banner = f"\n━━━ 📌 {current_step} ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
                print(f"{C_CYAN}{banner}{C_RESET}" if is_tty else banner, flush=True)
                with open(progress_log, "a", encoding="utf-8") as f:
                    f.write(f"\n{banner}\n")

            step_prefix = f"[{current_step}] " if current_step else ""

            # Check if already completed in resume mode
            prev_result = checkpoint_data.get("completed", {}).get(flow_path)
            if args.resume and prev_result and prev_result.get("status") == "PASSED":
                skip_msg = f"{step_prefix}[{idx:03d}/{total:03d}] ⏩ {ac}: {title} - skipped (already verified)"
                print(f"{C_DIM}{skip_msg}{C_RESET}" if is_tty else skip_msg, flush=True)
                continue

            # Real-time ANSI stream: running status
            if is_tty:
                print(f"{CLR_LINE}{step_prefix}[{idx:03d}/{total:03d}] {C_YELLOW}🔄 Running {ac}: {title}...{C_RESET}", end="", flush=True)
            else:
                print(f"{step_prefix}[{idx:03d}/{total:03d}] 🔄 Running {ac}: {title}...", flush=True)

            # Teardown / Reset before executing flow (no extra launch when the flow does launchApp)
            if not args.no_reset:
                reset_app_state(args.app_pkg, device_id, skip_launch=flow_uses_launch_app(flow_path))

            debug_dir = os.path.join(out_dir, "debug", f"{idx:03d}_{ac}")
            flow_start = time.time()
            run_res = run_maestro_flow(maestro_bin, device_id, flow_path, debug_dir)
            duration_s = int(round(run_res["duration"]))

            # Known overlay → dismiss + ONE warm retry, never a terminate (keeps "seen" flags intact).
            artifacts, dismiss_note, dismissed_rule = None, "", ""
            if not run_res["passed"]:
                artifacts = capture_failure_artifacts(device_id, debug_dir, ac, since=flow_start)
                dismissed, rule_name = try_dismiss_overlay(
                    maestro_bin, device_id, args.app_pkg, artifacts.get("hierarchy", ""),
                    flow_path, popup_rules, debug_dir, ac)
                if dismissed:
                    dismissed_rule = rule_name
                    overlay_log = f"          🔄 Dismissed overlay [rule={rule_name}], warm-retrying {ac}..."
                    print(f"\n{overlay_log}", flush=True)
                    with open(progress_log, "a", encoding="utf-8") as f:
                        f.write(f"{overlay_log}\n")
                    run_res = run_maestro_flow(maestro_bin, device_id, flow_path, debug_dir)
                    duration_s += int(round(run_res["duration"]))
                    dismiss_note = f" (overlay dismissed: {rule_name})"
                    artifacts = None

            if run_res["passed"]:
                cp_entry = {"status": "PASSED", "step": current_step, "ac": ac, "title": title, "duration": duration_s}
                if dismissed_rule:
                    cp_entry["overlay_dismissed"] = dismissed_rule
                checkpoint_data.setdefault("completed", {})[flow_path] = cp_entry
                verified_count, failed_count = run_checkpoint.recompute_counts(checkpoint_data, active_paths)
                warn_extra = f" {run_res['warning']}" if run_res.get("warning") else ""
                log_line = f"{step_prefix}[{idx:03d}/{total:03d}] ✅ {ac}: {title} - verified - {verified_count}/{total} [{duration_s}s]{warn_extra}{dismiss_note}"
                if is_tty:
                    print(f"{CLR_LINE}{C_GREEN}{log_line}{C_RESET}", flush=True)
                else:
                    print(f"{log_line}", flush=True)
            else:
                session_failed_count += 1
                if artifacts is None:
                    artifacts = capture_failure_artifacts(device_id, debug_dir, ac, since=flow_start)
                likely_cause, overlay_hints, failed_cmd = classify_failure(
                    run_res["error_summary"], artifacts.get("hierarchy", ""), artifacts.get("crash_report", ""),
                    debug_dir)
                artifacts["failed_command"] = failed_cmd
                digest_path = write_digest(flow, run_res["error_summary"], artifacts, debug_dir, likely_cause)
                if digest_path:
                    artifacts["digest"] = digest_path

                log_line = f"{step_prefix}[{idx:03d}/{total:03d}] ❌ {ac}: {title} - FAILED [{likely_cause}] [{duration_s}s]{dismiss_note}"
                if is_tty:
                    print(f"{CLR_LINE}{C_RED}{log_line}{C_RESET}", flush=True)
                else:
                    print(f"{log_line}", flush=True)

                print(f"          ├── 🔎 Likely Cause: {likely_cause}")
                if failed_cmd:
                    print(f"          ├── 🧩 Failed Command: {failed_cmd}")
                if dismissed_rule:
                    print(f"          ├── 🛡️ Overlay dismissed before retry: {dismissed_rule}")
                if digest_path:
                    print(f"          ├── 📄 Digest (1-read): {digest_path}")
                if artifacts.get("screenshot"):
                    print(f"          ├── 📸 Snapshot: {artifacts['screenshot']}")
                if artifacts.get("hierarchy"):
                    print(f"          ├── 🔍 UI Hierarchy: {artifacts['hierarchy']}")

                issue_path = ""
                if likely_cause == "BLOCKED_BY_OVERLAY":
                    print("          ├── 🚧 Blocked by an unknown overlay/alert — no defect report written.")
                    if overlay_hints:
                        print(f"          ├── 🖱️  Overlay nodes: {' | '.join(overlay_hints[:5])}")
                    print("          └── 💡 Next: inspect once via MCP, add a rule to <work>/.maestro/_shared/popups.json, "
                          "then `--resume --no-reset`.", flush=True)
                else:
                    issue_path = generate_issue_report(flow, run_res["error_summary"], artifacts, str(issues_dir),
                                                       likely_cause=likely_cause)
                    print(f"          └── 📝 ISSUE LOGGED: {issue_path}", flush=True)

                summary_parts = [f"❌ {ac}: {title} [{likely_cause}]"]
                if digest_path:
                    summary_parts.append(f"digest={digest_path}")
                if issue_path:
                    summary_parts.append(f"issue={issue_path}")
                failed_summaries.append(" | ".join(summary_parts))

                cp_entry = {
                    "status": "FAILED",
                    "likely_cause": likely_cause,
                    "step": current_step,
                    "ac": ac,
                    "title": title,
                    "duration": duration_s,
                    "evidence": artifacts,
                }
                if dismissed_rule:
                    cp_entry["overlay_dismissed"] = dismissed_rule
                if issue_path:
                    cp_entry["issue"] = issue_path
                checkpoint_data.setdefault("completed", {})[flow_path] = cp_entry
                verified_count, failed_count = run_checkpoint.recompute_counts(checkpoint_data, active_paths)

            # Append to progress log
            with open(progress_log, "a", encoding="utf-8") as f:
                f.write(f"{log_line}\n")

            # Save checkpoint atomically
            with open(checkpoint_file, "w", encoding="utf-8") as f:
                json.dump(checkpoint_data, f, indent=2)

            if args.fail_fast and session_failed_count >= args.fail_fast:
                print("\n" + "!" * 70)
                print(f"🛑 Fail-fast threshold reached ({session_failed_count} failure(s) this run). Stopping suite early.")
                print("!" * 70)
                break
    except KeyboardInterrupt:
        interrupted = True
        msg = "\n🛑 Suite interrupted by user (Ctrl+C). Writing summary and token report..."
        print(msg, flush=True)
        with open(progress_log, "a", encoding="utf-8") as f:
            f.write(f"{msg.strip()}\n")

    total_suite_duration = time.time() - start_suite_time
    mins, secs = divmod(int(total_suite_duration), 60)

    # Print Final Summary Banner
    print("\n" + "=" * 70)
    status_label = "INTERRUPTED" if interrupted else "COMPLETED"
    final_banner = f"🏁 {status_label}: ✅ {verified_count} Passed | ❌ {failed_count} Failed | Total: {total} | Duration: {mins}m {secs}s"
    if is_tty:
        c_final = C_GREEN if (failed_count == 0 and not interrupted) else C_RED
        print(f"{c_final}{final_banner}{C_RESET}")
    else:
        print(final_banner)
    print(f"📁 Checkpoint: {checkpoint_file}")
    print(f"📝 Issues: {issues_dir}")
    print("=" * 70)

    # Write Markdown Summary Report
    summary_md_path = out_dir / f"{dt.datetime.now().strftime('%y%m%d-%H%M')}-epic-summary.md"
    run_checkpoint.write_summary(
        summary_md_path, checkpoint_data, active_paths,
        header=(f"## E2E Suite Run — ✅ {verified_count} passed · ❌ {failed_count} failed · Total {total}\n\n"
                f"Device: `{device_id}` · Duration: {mins}m {secs}s\n\n"))
    
    print(f"📊 Summary report: {summary_md_path}")
    token_line = write_token_report(out_dir, track_tokens)

    with open(progress_log, "a", encoding="utf-8") as f:
        if token_line:
            f.write(f"{token_line}\n")
        f.write(f"{final_banner}\n")
        f.write(f"📊 Summary report: {summary_md_path}\n")

    # The block-waiting parent prints this file: with --open-terminal our stdout is another window.
    result_file = os.environ.get("MAESTRO_SUITE_RESULT_FILE")
    if result_file:
        lines = [final_banner]
        if failed_summaries:
            lines.append("Failed flows (read the digest first):")
            lines += [f"  - {line}" for line in failed_summaries]
        lines += [f"📊 Summary report: {summary_md_path}", f"📜 Progress log: {progress_log}"]
        if token_line:
            lines.append(token_line)
        try:
            Path(result_file).write_text("\n".join(lines) + "\n", encoding="utf-8")
        except Exception:
            pass

    if enable_lock:
        sim_lease.release(device_id)
    if interrupted:
        return 130
    return 0 if failed_count == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
