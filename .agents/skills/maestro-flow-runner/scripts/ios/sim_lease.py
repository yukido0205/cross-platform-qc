"""Simulator lease + app install for suite-runner.py.

Two runs on one Mac must never drive the same simulator. Each run leases a booted simulator by
writing /tmp/ios_sim_locks/<udid>.lock (owner PID); the check-and-write is serialized by an fcntl
flock on .mutex so two runs starting together cannot both pick the same UDID. A lock whose PID is
dead or older than STALE_LOCK_AGE_SECONDS is treated as free.

Hand-off: the --open-terminal parent leases first, then the Terminal child inherits the lease via
MAESTRO_LOCK_PARENT_PID and rewrites it under its own PID.
"""
import atexit
import fcntl
import json
import os
import plistlib
import signal
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Optional

LOCK_DIR = Path("/tmp/ios_sim_locks")
LOCK_TIMEOUT_SECONDS = 30
STALE_LOCK_AGE_SECONDS = 3600
# Optional DerivedData root(s) for auto-discovery when --install is passed without an explicit path.
_env_dd = os.environ.get("IOS_APP_DERIVED_DATA", "").strip()
APP_SEARCH_ROOTS = [Path(_env_dd)] if _env_dd else []
APP_NAME = os.environ.get("IOS_APP_NAME", "*.app")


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


@contextmanager
def _mutex():
    LOCK_DIR.mkdir(parents=True, exist_ok=True)
    with open(LOCK_DIR / ".mutex", "w") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def _lock_file(udid: str) -> Path:
    return LOCK_DIR / f"{udid}.lock"


def lock_info(udid: str) -> Optional[dict]:
    """Live lock data for udid, or None (stale locks are removed)."""
    lf = _lock_file(udid)
    if not lf.exists():
        return None
    try:
        data = json.loads(lf.read_text(encoding="utf-8"))
        if time.time() - data.get("acquired_at", 0) <= STALE_LOCK_AGE_SECONDS and _pid_alive(data.get("pid")):
            return data
    except Exception:
        pass
    lf.unlink(missing_ok=True)
    return None


def acquire(udid: str, target: str = "") -> None:
    data = {"udid": udid, "pid": os.getpid(), "target": target, "acquired_at": time.time()}
    _lock_file(udid).write_text(json.dumps(data, indent=2), encoding="utf-8")


def release(udid: str) -> None:
    """Removes the lock only if this process owns it (safe no-op after a hand-off)."""
    lf = _lock_file(udid)
    try:
        if json.loads(lf.read_text(encoding="utf-8")).get("pid") == os.getpid():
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
        with _mutex():
            for udid in candidates:
                info = lock_info(udid)
                if not info or info.get("pid") in owned:
                    acquire(udid, target)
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


def find_app(explicit: Optional[str] = None) -> Optional[Path]:
    """Explicit .app path, else the newest simulator .app under IOS_APP_DERIVED_DATA."""
    if explicit:
        p = Path(explicit).expanduser()
        return p.resolve() if p.is_dir() and p.suffix == ".app" else None
    found = [
        p for root in APP_SEARCH_ROOTS if root.is_dir()
        for p in root.glob(f"**/Products/*-iphonesimulator/{APP_NAME}") if p.is_dir()
    ]
    return max(found, key=lambda p: p.stat().st_mtime).resolve() if found else None


def app_bundle_id(app: Path) -> str:
    try:
        with open(app / "Info.plist", "rb") as fh:
            return plistlib.load(fh).get("CFBundleIdentifier", "")
    except Exception:
        return ""


def install_app(udid: str, install_arg: Optional[str]) -> Path:
    """`xcrun simctl install` onto the leased simulator only; exits BLOCKED with a clear reason."""
    explicit = install_arg if install_arg and install_arg != "auto" else None
    app = find_app(explicit)
    if not app:
        if explicit:
            sys.exit(f"BLOCKED: '{explicit}' is not a .app bundle. Pass the path to your simulator build's .app.")
        roots = ", ".join(str(r) for r in APP_SEARCH_ROOTS) or "<IOS_APP_DERIVED_DATA not set>"
        sys.exit(f"BLOCKED: No simulator {APP_NAME} found under {roots}. "
                 "Set IOS_APP_DERIVED_DATA or pass '--install <path/to/App.app>'.")
    print(f"\n📦 Installing onto leased simulator [{udid}]\n   • App: {app}", flush=True)
    res = subprocess.run(["xcrun", "simctl", "install", udid, str(app)], capture_output=True, text=True)
    if res.returncode != 0:
        sys.exit(f"BLOCKED: `simctl install` failed on {udid}: {res.stderr.strip()}")
    print("   ✅ Installed\n", flush=True)
    return app
