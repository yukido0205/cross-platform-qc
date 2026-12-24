"""External Terminal monitor for suite-runner.py: launcher script + block-wait on the child.

Terminal's `do script` / iTerm's `write text` go through a PTY whose input line is capped at
1024 bytes (MAX_CANON), so long worktree paths got cut before Enter. The window therefore runs only
`bash <launcher>`; the launcher holds the exports, cd and the real command. The launcher writes the
child's exit code to `<launcher>.done` (also from an EXIT trap if the window is closed), its PID to
`<launcher>.pid`, and the child writes its summary to `<launcher>.result`.
"""
import os
import shlex
import subprocess
import tempfile
import time
from pathlib import Path

LAUNCHER_DIR = Path.home() / ".cache" / "ios-test-runner"


def write_launcher(child_cmd: str, cwd: str, banner: str, title: str, env: dict, wait: bool) -> dict:
    """Writes the launcher; returns {launcher, done, pid, result} paths."""
    LAUNCHER_DIR.mkdir(parents=True, exist_ok=True)
    fd, launcher = tempfile.mkstemp(prefix="launch-", suffix=".sh", dir=LAUNCHER_DIR)
    paths = {"launcher": launcher, "done": f"{launcher}.done", "pid": f"{launcher}.pid", "result": f"{launcher}.result"}
    q = shlex.quote
    lines = ["#!/usr/bin/env bash"]
    if wait:
        lines += [
            f"SENTINEL={q(paths['done'])}",
            f"PIDFILE={q(paths['pid'])}",
            "CHILD_RC=130",
            "_cleanup() {",
            "  local rc=$?",
            '  if [ "$rc" -eq 0 ]; then rc=$CHILD_RC; fi',
            '  if [ ! -f "$SENTINEL" ]; then printf \'%s\\n\' "$rc" > "$SENTINEL"; fi',
            f'  rm -f {q(launcher)} "$PIDFILE"',
            "}",
            # Signal traps only exit; the EXIT trap then records 128+signal (closing the window = HUP).
            "trap '_cleanup' EXIT",
            "trap 'exit 129' HUP",
            "trap 'exit 130' INT",
            "trap 'exit 143' TERM",
            'echo $$ > "$PIDFILE"',
            f"export MAESTRO_SUITE_RESULT_FILE={q(paths['result'])}",
        ]
    else:
        lines.append(f"trap 'rm -f {q(launcher)}' EXIT")
    lines += [
        f"printf '\\033]0;%s\\007' {q(title)}",
        "clear",
        f"printf '\\033[1;36m%s\\033[0m\\n\\n' {q(banner)}",
    ]
    lines += [f"export {k}={q(str(v))}" for k, v in env.items()]
    lines += [f"cd {q(cwd)} || {{ CHILD_RC=1; exit 1; }}", child_cmd]
    if wait:
        lines += ["CHILD_RC=$?", 'printf \'%s\\n\' "$CHILD_RC" > "$SENTINEL"', 'exit "$CHILD_RC"']
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    os.chmod(launcher, 0o700)
    return paths


def cleanup(paths: dict, keys=("launcher", "done", "pid", "result")) -> None:
    for k in keys:
        try:
            os.unlink(paths[k])
        except OSError:
            pass


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def wait_for_child(paths: dict, timeout_s: float = 3600.0, startup_grace_s: float = 20.0):
    """Blocks until the Terminal child finishes. Returns (exit_code, result_text, child_started)."""
    start, child_pid = time.time(), None
    try:
        while not os.path.isfile(paths["done"]):
            if child_pid is None and os.path.isfile(paths["pid"]):
                raw = Path(paths["pid"]).read_text(encoding="utf-8").strip()
                child_pid = int(raw) if raw.isdigit() else None
            elapsed = time.time() - start
            if child_pid is None and elapsed >= startup_grace_s:
                return 1, "⚠️ External Terminal runner did not start within the startup grace period.", False
            if child_pid is not None and not _alive(child_pid):
                time.sleep(0.5)  # let the EXIT trap flush the sentinel
                if os.path.isfile(paths["done"]):
                    break
                return 130, "⚠️ External Terminal closed or the run was killed before completion.", True
            if elapsed >= timeout_s:
                return 124, f"⚠️ Timed out waiting for the external Terminal run after {int(timeout_s)}s.", True
            time.sleep(0.5)
    except KeyboardInterrupt:
        return 130, "⚠️ Wait interrupted (Ctrl+C). The Terminal run may still be active.", child_pid is not None

    raw_rc = Path(paths["done"]).read_text(encoding="utf-8").strip()
    rc = int(raw_rc) if raw_rc.lstrip("-").isdigit() else 1
    result = Path(paths["result"]).read_text(encoding="utf-8", errors="ignore").strip() if os.path.isfile(paths["result"]) else ""
    return rc, result, True


def _osascript(script: str) -> bool:
    try:
        subprocess.run(["osascript", "-e", script], check=True)
        return True
    except Exception:
        return False


def dispatch(title: str, cmd: str, force_new: bool) -> bool:
    """Types `cmd` into the `title` monitor (iTerm2 when it is the host, else Terminal.app)."""
    escaped = cmd.replace("\\", "\\\\").replace('"', '\\"')
    force = "true" if force_new else "false"
    if "iterm" in os.environ.get("TERM_PROGRAM", "").lower() and _osascript(f'''
        tell application "iTerm"
            activate
            set targetSession to missing value
            if not {force} then
                repeat with w in windows
                    repeat with t in tabs of w
                        repeat with s in sessions of t
                            try
                                if name of s contains "{title}" or name of w contains "{title}" then
                                    set targetSession to s
                                    select w
                                    select t
                                    select s
                                    exit repeat
                                end if
                            end try
                        end repeat
                        if targetSession is not missing value then exit repeat
                    end repeat
                    if targetSession is not missing value then exit repeat
                end repeat
            end if
            if targetSession is not missing value then
                tell targetSession to write text "{escaped}"
            else
                set newWindow to (create window with default profile)
                tell current session of newWindow to write text "{escaped}"
            end if
        end tell'''):
        return True
    if _osascript(f'''
        tell application "Terminal"
            activate
            set targetTab to missing value
            if not {force} then
                repeat with w in windows
                    try
                        if name of w contains "{title}" and not (busy of selected tab of w) then
                            set targetTab to selected tab of w
                            set index of w to 1
                            exit repeat
                        end if
                    end try
                end repeat
            end if
            if targetTab is not missing value then
                do script "{escaped}" in targetTab
            else
                do script "{escaped}"
            end if
        end tell'''):
        return True
    print("Warning: Could not launch a Terminal window. Running in the current process instead...")
    return False


def launch_and_wait(child_cmd: str, cwd: str, banner: str, title: str, env: dict, wait: bool,
                    prefer_new: bool, timeout_s: float, startup_grace_s: float = 20.0):
    """Runs the child in the monitor window and block-waits on it. Returns (launched, rc, result, started).

    A reused tab can swallow the typed command (stale prompt, tab busy in another program), so when
    the child never starts within the grace period the launch is retried once in a new window.
    """
    for attempt in range(2):
        force_new = prefer_new or attempt > 0
        paths = write_launcher(child_cmd, cwd, banner=banner, title=title, env=env, wait=wait)
        if not dispatch(title, f"bash {shlex.quote(paths['launcher'])}", force_new):
            cleanup(paths)
            return False, 0, "", False
        where = "new window" if force_new else "reused existing"
        print(f"🚀 Launched live monitor in external Terminal ({where}) [{title}]", flush=True)
        print(f"👉 Command executing: {child_cmd}", flush=True)
        if not wait:
            print("⏳ Running in the external Terminal (--no-wait); summary lands in the progress log.", flush=True)
            return True, 0, "", False
        print("⏳ Waiting for the external Terminal run to finish (do not poll progress.log)...", flush=True)
        rc, result_text, started = wait_for_child(paths, timeout_s=timeout_s, startup_grace_s=startup_grace_s)
        cleanup(paths, keys=("done", "pid", "result"))
        if not started:
            cleanup(paths, keys=("launcher",))  # a stalled tab that wakes up later finds nothing to run
            if attempt == 0:
                print("🔄 The Terminal tab did not start the run within the grace period; retrying once in a new window...",
                      flush=True)
                continue
        return True, rc, result_text, started
