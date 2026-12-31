"""Simulator lease + app install for suite-runner.py (formally verified in specs/tla/MultiAgentLocks.tla).

Two runs on one Mac must never drive the same simulator. Each run leases a booted simulator by
atomically replacing /tmp/ios_sim_locks/<udid>.lock under an OS-level exclusive fcntl.flock on a
persistent hidden .<udid>.gate file (never unlinked, avoiding UNIX flock-on-unlinked-inode races).
A lock whose PID is dead (past any bounded handoff_until grace window) or older than
STALE_LOCK_AGE_SECONDS is treated as free.

Hand-off: the --open-terminal parent marks a bounded handoff_until grace window on its lease first,
then the Terminal child atomically takes over the lease via MAESTRO_LOCK_PARENT_PID under its own PID.
"""
import atexit
import fcntl
import json
import os
import plistlib
import re
import signal
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Optional, Set, Tuple

LOCK_DIR = Path("/tmp/ios_sim_locks")
LOCK_TIMEOUT_SECONDS = 30
STALE_LOCK_AGE_SECONDS = 3600
HANDOFF_GRACE_SECONDS = 30.0  # Bounded grace lease during Parent -> Terminal.app child startup
DEFAULT_DERIVED_DATA = Path("/tmp/ios-sdlc-derived-data")


def _search_roots() -> list[Path]:
    roots: list[Path] = []
    env_dd = (
        os.environ.get("IOS_DERIVED_DATA_PATH", "").strip()
        or os.environ.get("IOS_APP_DERIVED_DATA", "").strip()
    )
    if env_dd:
        roots.append(Path(env_dd).expanduser())
    roots.append(DEFAULT_DERIVED_DATA)
    # Also scan per-repo isolated DerivedData folders under /tmp/ios-sdlc-dd/* or /tmp/*-unittest/DD
    tmp = Path("/tmp")
    if tmp.is_dir():
        roots.extend(sorted(tmp.glob("ios-sdlc-dd/*")))
        roots.extend(sorted(tmp.glob("*-unittest/DD")))
    xcode_dd = Path.home() / "Library" / "Developer" / "Xcode" / "DerivedData"
    if xcode_dd.is_dir():
        roots.append(xcode_dd)
    return roots


def _is_test_runner_bundle(app_path: Path) -> bool:
    name = app_path.name
    return name.endswith("Tests-Runner.app") or name.endswith("UITests-Runner.app") or "TestHost" in name


def _pid_alive(pid) -> bool:
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def _lock_file(udid: str) -> Path:
    return LOCK_DIR / f"{udid}.lock"


@contextmanager
def _device_gate(udid: str):
    """OS-level exclusive flock mutex serializing all lease transactions for `udid`.

    Locks a persistent hidden `.gate` file (never unlinked, eliminating UNIX flock-on-unlinked-inode
    races) while keeping `<udid>.lock` as an atomically replaced JSON file for `queue-monitor.py`
    and cross-tree `Parent -> Terminal.app` child handoffs.
    """
    LOCK_DIR.mkdir(parents=True, exist_ok=True)
    safe_id = re.sub(r"[^A-Za-z0-9_.-]", "_", udid)
    gate_path = LOCK_DIR / f".{safe_id}.gate"
    fd = os.open(gate_path, os.O_CREAT | os.O_RDWR, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass
        try:
            os.close(fd)
        except OSError:
            pass


def _write_lease_atomic_unlocked(lock_file: Path, data: Dict[str, Any]) -> None:
    """Atomically replace `<udid>.lock` so lock-free readers never observe partial JSON."""
    tmp_path = lock_file.parent / f".{lock_file.name}.tmp.{os.getpid()}"
    try:
        tmp_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.replace(tmp_path, lock_file)
    finally:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass


def _read_active_lease_unlocked(lock_file: Path, now: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """Read active lease under `_device_gate`; auto-cleans dead/expired leases."""
    if not lock_file.exists():
        return None
    ts = time.time() if now is None else now
    try:
        data = json.loads(lock_file.read_text(encoding="utf-8"))
        pid = int(data.get("pid") or 0)
        acquired_at = float(data.get("acquired_at") or 0.0)
        handoff_until = float(data.get("handoff_until") or 0.0)
        expired = (ts - acquired_at) > STALE_LOCK_AGE_SECONDS
        alive_or_in_handoff = _pid_alive(pid) or (ts < handoff_until)
        if expired or not alive_or_in_handoff:
            try:
                lock_file.unlink(missing_ok=True)
            except OSError:
                pass
            return None
        return data
    except Exception:
        try:
            lock_file.unlink(missing_ok=True)
        except OSError:
            pass
        return None


def lock_info(udid: str) -> Optional[Dict[str, Any]]:
    """Live lock data for `udid`, or None (stale locks are removed atomically)."""
    lf = _lock_file(udid)
    if not LOCK_DIR.exists() and not lf.exists():
        return None
    with _device_gate(udid):
        return _read_active_lease_unlocked(lf)


def try_acquire(
    udid: str,
    target: str = "",
    owned_pids: Optional[Set[int]] = None,
    handoff_grace_s: float = 0.0,
) -> Tuple[bool, Optional[Dict[str, Any]]]:
    """Atomically checks and claims `udid` iff free, stale, or owned by `owned_pids`.

    Eliminates check-then-write TOCTOU races and refuses to overwrite active foreign leases.
    Returns `(True, new_lease)` on success, or `(False, current_holder_lease)` if busy.
    """
    caller_pid = os.getpid()
    allowed: Set[int] = set(owned_pids) if owned_pids else set()
    allowed.add(caller_pid)
    lf = _lock_file(udid)

    try:
        with _device_gate(udid):
            now = time.time()
            cur = _read_active_lease_unlocked(lf, now=now)
            if cur is not None and int(cur.get("pid") or 0) not in allowed:
                return False, cur

            data: Dict[str, Any] = {
                "udid": udid,
                "pid": caller_pid,
                "target": target,
                "acquired_at": now,
            }
            if handoff_grace_s > 0:
                data["handoff_until"] = now + handoff_grace_s
            _write_lease_atomic_unlocked(lf, data)
            return True, data
    except Exception as exc:
        print(f"Warning: Failed atomic simulator lock transaction for {udid}: {exc}")
        return False, None


def acquire(udid: str, target: str = "", owned_pids: Optional[Set[int]] = None) -> bool:
    """Acquires or refreshes lock for `udid` under current PID without overwriting foreign owners."""
    acquired, _ = try_acquire(udid, target=target, owned_pids=owned_pids)
    return acquired


def mark_handoff(udid: str, grace_s: float = HANDOFF_GRACE_SECONDS) -> bool:
    """Extends the current PID's lease with a bounded handoff window for Terminal.app child startup."""
    caller_pid = os.getpid()
    lf = _lock_file(udid)
    try:
        with _device_gate(udid):
            now = time.time()
            cur = _read_active_lease_unlocked(lf, now=now)
            if cur is None or int(cur.get("pid") or 0) != caller_pid:
                return False
            cur["handoff_until"] = now + max(5.0, float(grace_s))
            _write_lease_atomic_unlocked(lf, cur)
            return True
    except Exception:
        return False


def release(udid: str) -> None:
    """Atomically removes the lock iff this process still owns it (safe no-op after a hand-off)."""
    lf = _lock_file(udid)
    if not LOCK_DIR.exists() and not lf.exists():
        return
    try:
        with _device_gate(udid):
            if not lf.exists():
                return
            data = json.loads(lf.read_text(encoding="utf-8"))
            if int(data.get("pid") or 0) == os.getpid():
                lf.unlink(missing_ok=True)
    except Exception:
        pass


def register_cleanup(udid: str) -> None:
    atexit.register(lambda: release(udid))

    def _on_signal(signum, _frame):
        release(udid)
        sys.exit(128 + signum)

    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        try:
            signal.signal(sig, _on_signal)
        except Exception:
            pass


def booted_simulators() -> list[dict]:
    res = subprocess.run(["xcrun", "simctl", "list", "devices", "booted", "-j"], capture_output=True, text=True)
    if res.returncode != 0:
        sys.exit(f"BLOCKED: `xcrun simctl list devices booted` failed ({res.stderr.strip()}). Is Xcode installed?")
    data = json.loads(res.stdout or "{}")
    return [d for devs in data.get("devices", {}).values() for d in devs if d.get("state") == "Booted"]


def lease_simulator(device_arg=None, target="", enable_lock=True, inherited_pid=None) -> str:
    """Returns the UDID to run on: --device / SIMULATOR_UDID if given, else the first free booted one."""
    booted = booted_simulators()
    if not booted:
        sys.exit("BLOCKED: No booted iOS Simulator. Boot one: `xcrun simctl boot \"<iPhone name>\"`.")
    udids = [d["udid"] for d in booted]
    explicit = device_arg or os.environ.get("SIMULATOR_UDID", "").strip() or None
    if explicit and explicit not in udids:
        sys.exit(f"BLOCKED: Simulator '{explicit}' is not booted. Booted: {udids}")
    if not enable_lock:
        return explicit or udids[0]

    owned = {os.getpid()} | ({int(inherited_pid)} if inherited_pid else set())
    candidates = [explicit] if explicit else udids
    start = time.time()
    while True:
        for udid in candidates:
            acquired, _ = try_acquire(udid, target=target, owned_pids=owned)
            if acquired:
                if len(udids) > 1 and not explicit:
                    print(f"🤖 {len(udids)} booted simulators; leased free one: {udid}")
                return udid
        waited = int(time.time() - start)
        if waited >= LOCK_TIMEOUT_SECONDS:
            busy = ", ".join(f"{u} (PID {(lock_info(u) or {}).get('pid')})" for u in candidates)
            sys.exit(f"BLOCKED: Simulator(s) busy: [{busy}] after {LOCK_TIMEOUT_SECONDS}s. "
                     "Wait, boot another simulator, or pass --device <UDID>.")
        print(f"⏳ Simulator(s) busy, waiting for a free one ({waited}/{LOCK_TIMEOUT_SECONDS}s)...", flush=True)
        time.sleep(2)


def find_app(explicit: Optional[str] = None, bundle_id: Optional[str] = None) -> Optional[Path]:
    """Explicit .app path, else the newest simulator *.app under DerivedData (matching bundle_id if known)."""
    if explicit:
        p = Path(explicit).expanduser()
        return p.resolve() if p.is_dir() and p.suffix == ".app" else None
    app_name_env = os.environ.get("IOS_APP_NAME", "").strip()
    pattern = f"**/Products/*-iphonesimulator/{app_name_env}" if app_name_env else "**/Products/*-iphonesimulator/*.app"
    found = [
        p for root in _search_roots() if root.is_dir()
        for p in root.glob(pattern)
        if p.is_dir() and not _is_test_runner_bundle(p)
    ]
    if bundle_id:
        matching = [p for p in found if app_bundle_id(p) == bundle_id]
        if matching:
            return max(matching, key=lambda p: p.stat().st_mtime).resolve()
    return max(found, key=lambda p: p.stat().st_mtime).resolve() if found else None


def app_bundle_id(app: Path) -> str:
    try:
        with open(app / "Info.plist", "rb") as fh:
            return plistlib.load(fh).get("CFBundleIdentifier", "")
    except Exception:
        return ""


def app_process_name(app: Path) -> str:
    try:
        with open(app / "Info.plist", "rb") as fh:
            exe = plistlib.load(fh).get("CFBundleExecutable", "")
            if exe:
                return str(exe)
    except Exception:
        pass
    return app.stem


def install_app(udid: str, install_arg: Optional[str], bundle_id: Optional[str] = None) -> Path:
    """`xcrun simctl install` onto the leased simulator only; exits BLOCKED with a clear reason."""
    explicit = install_arg if install_arg and install_arg != "auto" else None
    app = find_app(explicit, bundle_id=bundle_id)
    if not app:
        if explicit:
            sys.exit(f"BLOCKED: '{explicit}' is not a valid simulator .app bundle.")
        sys.exit(
            "BLOCKED: No simulator .app bundle found under DerivedData.\n"
            "Build for the simulator with `-derivedDataPath /tmp/ios-sdlc-derived-data` (or via `scripts/xcode-build.py`), "
            "or pass `--install <path/to/YourApp.app>`."
        )
    print(f"\n📦 Installing onto leased simulator [{udid}]\n   • App: {app}", flush=True)
    res = subprocess.run(["xcrun", "simctl", "install", udid, str(app)], capture_output=True, text=True)
    if res.returncode != 0:
        sys.exit(f"BLOCKED: `simctl install` failed on {udid}: {res.stderr.strip()}")
    print("   ✅ Installed\n", flush=True)
    return app
