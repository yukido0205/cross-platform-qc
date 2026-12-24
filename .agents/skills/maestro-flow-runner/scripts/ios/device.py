#!/usr/bin/env python3
"""Measures the screen on the booted iOS Simulator against a Figma spec, as numbers, so the agent
never has to look at a whole screenshot.

  device.py nodes [substr]          one line per usable node: id | text | x,y wxh pt | flags
  device.py check <spec.tsv>        compare a Figma spec against the screen; exit 1 on any diff
  device.py crop <id> <out.png>     save just that node's pixels, to look at only when check fails

Stdlib only. The view tree comes from `maestro hierarchy` (bounds in points); pixels from
`xcrun simctl io <udid> screenshot`. Target: SIMULATOR_UDID env, else the first booted simulator.
"""
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib

MAESTRO = shutil.which("maestro") or os.path.expanduser("~/.maestro/bin/maestro")


def udid():
    if os.environ.get("SIMULATOR_UDID"):
        return os.environ["SIMULATOR_UDID"]
    data = json.loads(subprocess.run(["xcrun", "simctl", "list", "devices", "booted", "-j"],
                                     capture_output=True, text=True, check=True).stdout)
    booted = [d["udid"] for devs in data["devices"].values() for d in devs if d.get("state") == "Booted"]
    if not booted:
        sys.exit("BLOCKED: no booted iOS Simulator")
    return booted[0]


def dump():
    out = subprocess.run([MAESTRO, "--device", udid(), "hierarchy"], capture_output=True, text=True).stdout
    start = out.find("{")  # maestro may print a banner before the JSON
    if start < 0:
        sys.exit("maestro hierarchy returned no JSON:\n" + out[-400:])
    return json.loads(out[start:])


def walk(node):
    yield node
    for child in node.get("children") or []:
        yield from walk(child)


def attrs(node):
    return node.get("attributes") or {}


def node_id(node):
    return attrs(node).get("resource-id", "")


def node_texts(node):
    a = attrs(node)
    return [v for v in (a.get("text"), a.get("accessibilityText"), a.get("value")) if v]


def bounds(node):
    nums = [float(x) for x in re.findall(r"-?\d+(?:\.\d+)?", attrs(node).get("bounds", ""))]
    return tuple(nums) if len(nums) == 4 else None


def find(root, rid):
    hits = [n for n in walk(root) if node_id(n) == rid and bounds(n)]
    return (hits[0] if hits else None), len(hits)


def covering_id(root, node, x, y):
    """Id of a node drawn after `node` (later in tree order, not inside it) that contains (x, y)."""
    skip = {id(n) for n in walk(node)} | {id(a) for a in ancestors(root, node)}
    all_b = [bb for bb in (bounds(n) for n in walk(root)) if bb]  # the root itself reports 0x0
    screen_w, screen_h = max(bb[2] for bb in all_b), max(bb[3] for bb in all_b)
    after = False
    for n in walk(root):
        if n is node:
            after = True
            continue
        b = bounds(n)
        if not (after and id(n) not in skip and node_id(n) and b):
            continue
        # UIKit lists full-screen wrappers (e.g. a "Toolbar" element) beside the content; they draw nothing.
        if b[2] - b[0] >= screen_w and b[3] - b[1] >= screen_h:
            continue
        if b[0] <= x <= b[2] and b[1] <= y <= b[3]:
            return node_id(n)
    return None


def ancestors(root, target, path=()):
    if root is target:
        return path
    for child in root.get("children") or []:
        found = ancestors(child, target, path + (root,))
        if found is not None:
            return found
    return None if path else ()


def screen_width_pt(root):
    widths = [b[2] for b in (bounds(n) for n in walk(root)) if b]
    return max(widths) if widths else 0


def screencap():
    """Returns (width, height, rgba bytes) of a fresh simulator screenshot."""
    path = os.path.join(tempfile.mkdtemp(), "screen.png")
    subprocess.run(["xcrun", "simctl", "io", udid(), "screenshot", path], capture_output=True, check=True)
    return decode_png(open(path, "rb").read())


def decode_png(data):
    # Minimal decoder for what simctl writes: 8-bit RGB/RGBA, non-interlaced.
    pos, idat = 8, b""
    w = h = bpp = 0
    while pos < len(data):
        length, tag = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + length]
        if tag == b"IHDR":
            w, h, depth, ctype = struct.unpack(">IIBB", body[:10])
            if depth != 8 or ctype not in (2, 6):
                sys.exit(f"unsupported PNG (depth {depth}, color type {ctype})")
            bpp = 4 if ctype == 6 else 3
        elif tag == b"IDAT":
            idat += body
        pos += 12 + length
    raw, stride = zlib.decompress(idat), w * bpp
    out, prev = bytearray(), bytearray(stride)
    for y in range(h):
        ftype, line = raw[y * (stride + 1)], bytearray(raw[y * (stride + 1) + 1:(y + 1) * (stride + 1)])
        for i in range(stride):
            a = line[i - bpp] if i >= bpp else 0
            b, c = prev[i], (prev[i - bpp] if i >= bpp else 0)
            if ftype == 1: line[i] = (line[i] + a) & 255
            elif ftype == 2: line[i] = (line[i] + b) & 255
            elif ftype == 3: line[i] = (line[i] + (a + b) // 2) & 255
            elif ftype == 4:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                line[i] = (line[i] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        prev = line
        if bpp == 4:
            out += line
        else:
            for i in range(0, stride, 3):
                out += line[i:i + 3] + b"\xff"
    return w, h, bytes(out)


def pixel(cap, x, y):
    w, _, px = cap
    i = (y * w + x) * 4
    return "#%02X%02X%02X" % tuple(px[i:i + 3])


def cmd_nodes(substr=""):
    seen = set()
    for n in walk(dump()):
        rid, b = node_id(n), bounds(n)
        label = " / ".join(dict.fromkeys(node_texts(n)))
        flags = [f for f in ("checked", "selected", "focused") if str(n.get(f)).lower() == "true"]
        if str(n.get("enabled")).lower() == "false":
            flags.append("disabled")
        # UIKit reports each scroll view's indicators as nodes; they are never a selector.
        if not b or not (rid or label) or "scroll bar" in label or (substr and substr not in rid + label):
            continue
        x1, y1, x2, y2 = b
        line = f"{rid or '-'} | {label[:60]} | {x1:g},{y1:g} {x2 - x1:g}x{y2 - y1:g} | {','.join(flags)}"
        if line not in seen:  # system alerts appear twice in the iOS tree
            seen.add(line)
            print(line)


def cmd_check(spec_path):
    root, cap = dump(), screencap()
    scale = cap[0] / (screen_width_pt(root) or cap[0])
    tol = 1 / scale  # one physical pixel, in points
    fails = 0
    print(f"scale @{scale:.0f}x, tolerance {tol:.2f}pt")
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
            got = r - l if prop == "w" else b - t
            ok = abs(got - float(expected)) <= tol
        elif prop.startswith(("gap_below:", "gap_right:", "inset_left:", "inset_top:")):
            kind, other_id = prop.split(":", 1)
            other, _ = find(root, other_id)
            if other is None:
                print(f"✗ {rid:28} {prop:18} no node '{other_id}'"); fails += 1; continue
            ol, ot, orr, ob = bounds(other)
            got = {"gap_below": ot - b, "gap_right": ol - r, "inset_left": l - ol, "inset_top": t - ot}[kind]
            ok = abs(got - float(expected)) <= tol
        elif prop.startswith("fill"):
            fx, fy = map(float, prop.split("@")[1].split(",")) if "@" in prop else (0.5, 0.5)
            px, py = l + (r - l) * fx, t + (b - t) * fy
            cover = covering_id(root, node, px, py)
            if cover:
                # The tree still lists a node that scrolled under a fixed bar; the pixel is the bar's.
                print(f"✗ {rid:28} {prop:18} covered by '{cover}' at {px:.0f},{py:.0f} — scroll it into view first")
                fails += 1
                continue
            got = pixel(cap, int(px * scale), int(py * scale))
            ok = got.upper() == expected.upper()
        elif prop == "text":
            got = " / ".join(node_texts(node))
            ok = expected in node_texts(node)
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
    scale = cap[0] / (screen_width_pt(root) or cap[0])
    l, t, r, b = (int(v * scale) for v in bounds(node))
    w, _, px = cap
    rows = b"".join(b"\0" + px[(y * w + l) * 4:(y * w + r) * 4] for y in range(t, b))
    chunk = lambda tag, data: struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", r - l, b - t, 8, 6, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b"")
    open(out, "wb").write(png)
    print(f"{out}  {r - l}×{b - t}px")


if __name__ == "__main__":
    cmds = {"nodes": cmd_nodes, "check": cmd_check, "crop": cmd_crop}
    if len(sys.argv) < 2 or sys.argv[1] not in cmds:
        sys.exit(__doc__)
    cmds[sys.argv[1]](*sys.argv[2:])
