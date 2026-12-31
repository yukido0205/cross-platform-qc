#!/usr/bin/env python3
"""Measures the screen currently on the connected device against a Figma spec, as numbers, so the
agent never has to look at a screenshot. Maestro MCP drives the device; it has no way to measure dp
or read a pixel colour, which is the only reason this script exists.

  device.py [--device <serial>] nodes [substr]          the screen as one line per usable node: id | text | x,y wxh dp | flags
  device.py [--device <serial>] check <spec.tsv>        compare a Figma spec against the screen; exit 1 on any diff
  device.py [--device <serial>] crop <id> <out.png>     save just that node's pixels, to look at only when check fails

Stdlib only. Uses `adb` from PATH, else the Android Studio SDK default; supports `--device` / `-s` or `ANDROID_SERIAL`
and allocates a non-colliding host TCP port per device when restarting the Maestro driver.
"""
from __future__ import annotations

import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
import zlib


# Agent shells often lack the SDK on PATH; Android Studio's default install location is the fallback.
SDK_ROOT = (
    os.environ.get("ANDROID_HOME")
    or os.environ.get("ANDROID_SDK_ROOT")
    or os.path.expanduser("~/Library/Android/sdk" if sys.platform == "darwin" else "~/Android/Sdk")
)
ADB = shutil.which("adb") or os.path.join(SDK_ROOT, "platform-tools", "adb")

TARGET_SERIAL: str | None = None
EXPLICIT_DRIVER_PORT: int | None = None
_RESOLVED_SERIAL: str | None = None

DRIVER = "dev.mobile.maestro"
DEVICE_DRIVER_PORT = 7001  # Maestro's on-device gRPC listener port (isolated per emulator guest OS)


def list_online_devices() -> list[str]:
    out = subprocess.run([ADB, "devices"], capture_output=True, text=True, check=True).stdout
    devices: list[str] = []
    for line in out.splitlines()[1:]:
        parts = line.strip().split()
        if len(parts) >= 2 and parts[1] == "device":
            devices.append(parts[0])
    return devices


def resolve_device_serial(explicit_serial: str | None = None) -> str:
    """Resolve target ADB serial from `--device`, `ANDROID_SERIAL`, or single connected device."""
    cand = (explicit_serial or TARGET_SERIAL or os.environ.get("ANDROID_SERIAL") or "").strip()
    if cand:
        return cand
    devices = list_online_devices()
    if not devices:
        sys.exit("device.py: no online Android device/emulator found via 'adb devices'")
    if len(devices) > 1:
        sys.exit(
            f"device.py: multiple devices connected ({', '.join(devices)}); "
            "pass --device <serial> (or -s <serial>) or set ANDROID_SERIAL"
        )
    return devices[0]


def get_target_serial() -> str:
    global _RESOLVED_SERIAL
    if not _RESOLVED_SERIAL:
        _RESOLVED_SERIAL = resolve_device_serial()
    return _RESOLVED_SERIAL


def adb_cmd(*args: str) -> list[str]:
    return [ADB, "-s", get_target_serial(), *args]


def adb(*args, binary=False):
    out = subprocess.run(adb_cmd(*args), capture_output=True, check=True).stdout
    return out if binary else out.decode("utf-8", "replace")


def density():
    # An override (set by `wm density`) is what layout uses, so it wins over the physical value.
    lines = adb("shell", "wm", "density").splitlines()
    vals = {l.split(":")[0].strip(): int(l.split(":")[1]) for l in lines if ":" in l}
    return vals.get("Override density") or vals["Physical density"]


def _list_adb_forwards() -> list[tuple[str, int, int]]:
    """Return `(serial, host_port, device_port)` tuples from `adb forward --list`."""
    res = subprocess.run([ADB, "forward", "--list"], capture_output=True, text=True, check=False)
    forwards: list[tuple[str, int, int]] = []
    for line in (res.stdout or "").splitlines():
        parts = line.strip().split()
        if len(parts) >= 3 and parts[1].startswith("tcp:") and parts[2].startswith("tcp:"):
            try:
                forwards.append((parts[0], int(parts[1][4:]), int(parts[2][4:])))
            except ValueError:
                continue
    return forwards


def _is_host_port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.05)
        return sock.connect_ex(("127.0.0.1", port)) != 0


def preferred_driver_port_for_serial(serial: str) -> int:
    """Derive deterministic base host port (emulator-5554 -> 7001, emulator-5556 -> 7002, etc.)."""
    m = re.fullmatch(r"emulator-(\d+)", serial.strip())
    if m:
        console_port = int(m.group(1))
        if console_port >= 5554:
            return DEVICE_DRIVER_PORT + max(0, (console_port - 5554) // 2)
    return DEVICE_DRIVER_PORT


def resolve_driver_host_port(
    serial: str,
    explicit_port: int | None = None,
    forwards: list[tuple[str, int, int]] | None = None,
    port_free_fn=_is_host_port_free,
) -> int:
    """Select a non-colliding host TCP port for `<serial>`'s Maestro gRPC forward."""
    if explicit_port is not None:
        return int(explicit_port)
    if EXPLICIT_DRIVER_PORT is not None:
        return int(EXPLICIT_DRIVER_PORT)
    env_port = (os.environ.get("MAESTRO_DRIVER_HOST_PORT") or "").strip()
    if env_port:
        return int(env_port)

    active_forwards = _list_adb_forwards() if forwards is None else forwards
    # Preserve an existing forward already established for THIS serial (keeps Maestro MCP gRPC channel alive)
    for fwd_serial, host_p, dev_p in active_forwards:
        if fwd_serial == serial and dev_p == DEVICE_DRIVER_PORT:
            return host_p

    taken_by_others = {host_p for fwd_serial, host_p, _ in active_forwards if fwd_serial != serial}
    preferred = preferred_driver_port_for_serial(serial)
    if preferred not in taken_by_others and port_free_fn(preferred):
        return preferred

    for cand in range(DEVICE_DRIVER_PORT, DEVICE_DRIVER_PORT + 100):
        if cand not in taken_by_others and port_free_fn(cand):
            return cand
    return preferred


def driver_running():
    return any(l.split()[-1] == DRIVER for l in adb("shell", "ps", "-A").splitlines() if l.strip())


def restart_driver():
    # The Maestro MCP keeps its gRPC channel open and does not respawn a killed driver: every `run`
    # after a force-stop fails with "Device server died ... UNAVAILABLE". So whoever stops the driver
    # starts it again, the way `maestro` itself does: forward the port, then run the driver instrumentation.
    serial = get_target_serial()
    host_port = resolve_driver_host_port(serial)
    adb("forward", f"tcp:{host_port}", f"tcp:{DEVICE_DRIVER_PORT}")
    if driver_running():
        return
    subprocess.Popen(
        adb_cmd(
            "shell", "am", "instrument", "-w", "-e", "debug", "false", "-e", "class",
            f"{DRIVER}.MaestroDriverService#grpcServer",
            f"{DRIVER}.test/androidx.test.runner.AndroidJUnitRunner",
        ),
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
    )
    for _ in range(20):
        time.sleep(0.5)
        if driver_running():
            time.sleep(1)  # the process is up a moment before its gRPC server accepts
            return
    sys.exit("device.py: the Maestro driver did not come back; Maestro `run` will fail with UNAVAILABLE")


def dump():
    # Maestro's on-device driver holds the UiAutomation connection, and `uiautomator dump` dies
    # (exit 137) while it does. So stop it for the dump and always bring it back, even if the dump fails.
    adb("shell", "am", "force-stop", DRIVER)
    adb("shell", "am", "force-stop", f"{DRIVER}.test")
    try:
        adb("shell", "uiautomator", "dump", "/sdcard/test-runner.xml")
        return ET.fromstring(adb("exec-out", "cat", "/sdcard/test-runner.xml"))
    finally:
        restart_driver()


def short_id(node):
    # XML views publish "pkg:id/name"; Compose test tags publish the bare name.
    rid = node.get("resource-id", "")
    return rid.split(":id/")[-1] if rid else ""


def bounds(node):
    l, t, r, b = map(int, node.get("bounds").replace("][", ",").strip("[]").split(","))
    return l, t, r, b


def texts(node):
    # Compose puts a row's label on a child node, not on the node carrying the id.
    return [n.get("text") or n.get("content-desc") for n in node.iter() if n.get("text") or n.get("content-desc")]


def find(root, rid):
    if rid == "root":  # the whole window, for insets measured from the screen edge
        return root.find("node"), 1
    hits = [n for n in root.iter("node") if short_id(n) == rid]
    return (hits[0], len(hits)) if hits else (None, 0)


def screencap():
    # Raw RGBA, not PNG: a fixed header then w*h*4 bytes, so a pixel is an offset, no decoding.
    raw = adb("exec-out", "screencap", binary=True)
    w, h = struct.unpack_from("<II", raw)
    header = len(raw) - w * h * 4
    return w, raw[header:]


def pixel(cap, x, y):
    w, px = cap
    i = (y * w + x) * 4
    return "#%02X%02X%02X" % tuple(px[i:i + 3])


def cmd_nodes(substr=""):
    # Keeps only what a selector or an assertion can use: the id, the visible text, the bounds in
    # dp, and the state flags that differ from the default. Layout-only containers are dropped.
    root, dpi = dump(), density()
    d = lambda v: round(v * 160 / dpi)
    for n in root.iter("node"):
        rid, txt, desc = short_id(n), n.get("text", ""), n.get("content-desc", "")
        flags = [f for f in ("clickable", "scrollable", "checked", "selected", "focused") if n.get(f) == "true"]
        if n.get("enabled") == "false":
            flags.append("disabled")
        if not (rid or txt or desc or flags) or (substr and substr not in rid + txt + desc):
            continue
        l, t, r, b = bounds(n)
        label = " ".join(x for x in (txt, f"[{desc}]" if desc and desc != txt else "") if x)
        print(f"{rid or '-'} | {label[:60]} | {d(l)},{d(t)} {d(r - l)}x{d(b - t)} | {','.join(flags)}")


def cmd_check(spec_path):
    root, dpi, cap = dump(), density(), screencap()
    dp = lambda px: px * 160 / dpi
    # Layout snaps every edge to whole pixels, so one physical pixel is the error a correct build
    # can still show against a Figma value.
    tol = 160 / dpi
    fails = 0
    print(f"density {dpi}dpi, tolerance {tol:.2f}dp")
    for line in open(spec_path):
        if not line.strip() or line.startswith("#"):
            continue
        rid, prop, expected, *_ = line.rstrip("\n").split("\t")
        node, count = find(root, rid)
        if node is None:
            print(f"✗ {rid:28} {prop:18} no node on screen"); fails += 1; continue
        l, t, r, b = bounds(node)
        got, ok = None, False
        if prop in ("w", "h"):
            got = dp(r - l if prop == "w" else b - t)
            ok = abs(got - float(expected)) <= tol
        elif prop.startswith(("gap_below:", "gap_right:", "inset_left:", "inset_top:")):
            kind, other_id = prop.split(":", 1)
            other, _ = find(root, other_id)
            if other is None:
                print(f"✗ {rid:28} {prop:18} no node '{other_id}'"); fails += 1; continue
            ol, ot, orr, ob = bounds(other)
            got = dp({"gap_below": ot - b, "gap_right": ol - r, "inset_left": l - ol, "inset_top": t - ot}[kind])
            ok = abs(got - float(expected)) <= tol
        elif prop.startswith("fill"):
            fx, fy = map(float, prop.split("@")[1].split(",")) if "@" in prop else (0.5, 0.5)
            got = pixel(cap, int(l + (r - l) * fx), int(t + (b - t) * fy))
            ok = got.upper() == expected.upper()
        elif prop == "text":
            got = " / ".join(texts(node))
            ok = expected in texts(node)
        else:
            print(f"? {rid:28} {prop:18} unknown prop"); fails += 1; continue
        shown = f"{got:.1f}" if isinstance(got, float) else got
        note = f"  ({count} matches, first used)" if count > 1 else ""
        print(f"{'✓' if ok else '✗'} {rid:28} {prop:18} figma {expected:10} device {shown}{note}")
        fails += not ok
    sys.exit(1 if fails else 0)


def cmd_crop(rid, out):
    root, cap = dump(), screencap()
    node, _ = find(root, rid)
    if node is None:
        sys.exit(f"no node '{rid}'")
    l, t, r, b = bounds(node)
    w, px = cap
    rows = b"".join(b"\0" + px[(y * w + l) * 4:(y * w + r) * 4] for y in range(t, b))
    chunk = lambda tag, data: struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", r - l, b - t, 8, 6, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b"")
    open(out, "wb").write(png)
    print(f"{out}  {r - l}×{b - t}px")


def parse_cli_args(argv: list[str]) -> tuple[str | None, int | None, list[str]]:
    """Extract `--device`/`-s` and `--driver-port` anywhere in `argv`, returning `(serial, port, rest)`."""
    serial: str | None = None
    driver_port: int | None = None
    rest: list[str] = []
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg in ("--device", "-s"):
            if i + 1 >= len(argv):
                sys.exit(f"device.py: {arg} requires a device serial")
            serial = argv[i + 1]
            i += 2
        elif arg.startswith("--device="):
            serial = arg.split("=", 1)[1]
            i += 1
        elif arg == "--driver-port":
            if i + 1 >= len(argv):
                sys.exit("device.py: --driver-port requires a TCP port")
            driver_port = int(argv[i + 1])
            i += 2
        elif arg.startswith("--driver-port="):
            driver_port = int(arg.split("=", 1)[1])
            i += 1
        else:
            rest.append(arg)
            i += 1
    return serial, driver_port, rest


if __name__ == "__main__":
    cmds = {"nodes": cmd_nodes, "check": cmd_check, "crop": cmd_crop}
    TARGET_SERIAL, EXPLICIT_DRIVER_PORT, pos_args = parse_cli_args(sys.argv[1:])
    _RESOLVED_SERIAL = None
    if not pos_args or pos_args[0] not in cmds:
        sys.exit(__doc__)
    cmds[pos_args[0]](*pos_args[1:])
