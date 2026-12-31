#!/usr/bin/env python3
"""
maestro-mcp-wrapper.py — Transparent Maestro MCP stdio proxy that strips junk layout nodes.

Sits between your AI client (Antigravity, Gemini CLI, Claude Code) and `maestro mcp`.
All MCP requests/responses pass through untouched EXCEPT view-hierarchy inspection calls
(`inspect_screen`, `inspect_view_hierarchy`, `get_view_hierarchy`), whose payloads are
filtered to keep ONLY actionable/informative UI nodes:
  - has `resource-id` / `id` / `testTag`
  - has `text`
  - has `content-desc` / `accessibilityText` / `hintText`
  - has `clickable="true"`

Pure layout containers (ViewGroup, FrameLayout, LinearLayout, ConstraintLayout, ComposeView,
etc.) without any of the above attributes are dropped while recursively preserving all
meaningful descendants. Cuts typical screen hierarchy payloads by 75–92% in tokens.

Modes:
  1. MCP stdio proxy (default):
       python3 scripts/maestro-mcp-wrapper.py
     MCP client config:
       { "command": "python3", "args": ["scripts/maestro-mcp-wrapper.py"] }
  2. Standalone CLI filter (XML, JSON, or Maestro CSV):
       python3 scripts/maestro-mcp-wrapper.py --filter dump.xml
       cat dump.xml | python3 scripts/maestro-mcp-wrapper.py --filter -

Environment variables:
  MAESTRO_BIN                  Override path to `maestro` binary (default: PATH or ~/.maestro/bin/maestro)
  MAESTRO_WRAPPER_MAX_NODES    Max kept nodes per screen (default: 120; 0 = unlimited)
  MAESTRO_WRAPPER_MAX_INSPECTS Max inspect_screen calls per MCP session (default: 20; 0 = unlimited)
  MAESTRO_WRAPPER_RAW          Set to "1" to bypass filtering and pass raw Maestro output through

Zero external dependencies (Python 3.8+ stdlib only).
"""

import argparse
import csv
import io
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

INSPECT_TOOL_NAMES = frozenset({
    "inspect_screen",
    "inspect_view_hierarchy",
    "get_view_hierarchy",
    "view_hierarchy",
})

DEFAULT_MAX_NODES = 120
DEFAULT_MAX_INSPECTS = 20
MAX_TEXT_LEN = 120

_TRUTHY = frozenset({"true", "1", "yes"})
_STATE_FLAGS = ("clickable", "scrollable", "checked", "selected", "focused")
_CSV_HEADER_HINTS = ("element_num", "depth", "bounds", "attributes")


def _is_true(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    if val is None:
        return False
    return str(val).strip().lower() in _TRUTHY


def _is_false(val: Any) -> bool:
    if isinstance(val, bool):
        return not val
    if val is None:
        return False
    return str(val).strip().lower() == "false"


def _strip_pkg_id(rid: str) -> str:
    rid = (rid or "").strip()
    if not rid:
        return ""
    if ":id/" in rid:
        return rid.split(":id/", 1)[-1]
    return rid


def _clean_text(val: str) -> str:
    cleaned = re.sub(r"\s+", " ", (val or "").strip())
    if len(cleaned) > MAX_TEXT_LEN:
        return cleaned[: MAX_TEXT_LEN - 1] + "…"
    return cleaned


def _normalize_node(attrs: Dict[str, Any]) -> Dict[str, Any]:
    """Normalize XML/JSON/CSV attribute dictionary into a compact canonical node."""
    rid_raw = (
        attrs.get("resource-id")
        or attrs.get("resourceId")
        or attrs.get("id")
        or attrs.get("testTag")
        or ""
    )
    text_raw = attrs.get("text") or ""
    desc_raw = (
        attrs.get("content-desc")
        or attrs.get("contentDesc")
        or attrs.get("accessibilityText")
        or attrs.get("hintText")
        or attrs.get("value")
        or ""
    )
    bounds_raw = attrs.get("bounds") or ""
    if isinstance(bounds_raw, dict):
        # Handle {"left": ..., "top": ..., "right": ..., "bottom": ...} or {"x":, "y":, "width":, "height":}
        if all(k in bounds_raw for k in ("left", "top", "right", "bottom")):
            bounds_str = f"[{bounds_raw['left']},{bounds_raw['top']}][{bounds_raw['right']},{bounds_raw['bottom']}]"
        elif all(k in bounds_raw for k in ("x", "y", "width", "height")):
            x, y = bounds_raw["x"], bounds_raw["y"]
            bounds_str = f"[{x},{y}][{x + bounds_raw['width']},{y + bounds_raw['height']}]"
        else:
            bounds_str = str(bounds_raw)
    else:
        bounds_str = str(bounds_raw).strip()

    clickable = _is_true(attrs.get("clickable"))
    flags = [f for f in _STATE_FLAGS if _is_true(attrs.get(f))]
    if _is_false(attrs.get("enabled")):
        flags.append("disabled")

    return {
        "id": _strip_pkg_id(str(rid_raw)),
        "text": _clean_text(str(text_raw)),
        "desc": _clean_text(str(desc_raw)),
        "clickable": clickable,
        "flags": flags,
        "bounds": bounds_str,
    }


def _is_meaningful(node: Dict[str, Any]) -> bool:
    """Keep nodes with resource-id, text, content-desc/accessibilityText, or clickable=true."""
    return bool(node["id"] or node["text"] or node["desc"] or node["clickable"])


def _parse_xml_hierarchy(raw: str) -> Optional[Tuple[int, List[Dict[str, Any]]]]:
    """Parse Android/Maestro XML hierarchy. Returns (total_nodes, kept_nodes) or None."""
    stripped = raw.lstrip()
    if not stripped.startswith("<") and "<hierarchy" not in raw:
        return None
    try:
        root = ET.fromstring(stripped)
    except ET.ParseError:
        m = re.search(r"<hierarchy\b.*</hierarchy>", raw, re.DOTALL)
        if not m:
            return None
        try:
            root = ET.fromstring(m.group(0))
        except ET.ParseError:
            return None

    total = 0
    kept: List[Dict[str, Any]] = []
    # Android hierarchy uses <node ...>; some XML dumps use class names as tags.
    for elem in root.iter():
        if elem is root and elem.tag.lower() == "hierarchy":
            continue
        total += 1
        node = _normalize_node(elem.attrib)
        if _is_meaningful(node):
            kept.append(node)
    if total == 0:
        return None
    return total, kept


def _collect_json_nodes(obj: Any, out_kept: List[Dict[str, Any]]) -> int:
    """Recursively traverse a Maestro JSON view hierarchy tree and collect meaningful nodes."""
    total = 0
    if isinstance(obj, list):
        for item in obj:
            total += _collect_json_nodes(item, out_kept)
        return total

    if not isinstance(obj, dict):
        return 0

    # Unwrap common top-level wrapper keys if present without node attributes
    for wrapper_key in ("viewHierarchy", "hierarchy", "tree", "root", "nodes", "elements"):
        if wrapper_key in obj and "attributes" not in obj and "clickable" not in obj and "resource-id" not in obj:
            inner = obj[wrapper_key]
            if isinstance(inner, (dict, list)):
                return _collect_json_nodes(inner, out_kept)
            if isinstance(inner, str):
                xml_res = _parse_xml_hierarchy(inner)
                if xml_res is not None:
                    out_kept.extend(xml_res[1])
                    return xml_res[0]

    attrs_dict: Dict[str, Any] = {}
    if isinstance(obj.get("attributes"), dict):
        attrs_dict.update(obj["attributes"])
    # Also merge top-level attributes (some Maestro formats flatten fields directly on the node)
    for key in (
        "resource-id", "resourceId", "id", "testTag",
        "text", "content-desc", "contentDesc", "accessibilityText", "hintText", "value",
        "clickable", "scrollable", "checked", "selected", "focused", "enabled", "bounds",
    ):
        if key in obj and key not in attrs_dict:
            attrs_dict[key] = obj[key]

    looks_like_node = (
        isinstance(obj.get("attributes"), dict)
        or "children" in obj
        or any(k in obj for k in ("resource-id", "resourceId", "accessibilityText", "clickable", "bounds", "class"))
    )
    if looks_like_node:
        total += 1
        node = _normalize_node(attrs_dict)
        if _is_meaningful(node):
            out_kept.append(node)

    children = obj.get("children")
    if isinstance(children, list):
        for child in children:
            total += _collect_json_nodes(child, out_kept)
    return total


def _parse_json_hierarchy(raw: str) -> Optional[Tuple[int, List[Dict[str, Any]]]]:
    stripped = raw.strip()
    if not stripped or stripped[0] not in ("{", "["):
        return None
    try:
        data = json.loads(stripped)
    except Exception:
        return None
    kept: List[Dict[str, Any]] = []
    total = _collect_json_nodes(data, kept)
    if total == 0:
        return None
    return total, kept


def _parse_kv_attributes(attr_str: str) -> Dict[str, Any]:
    """Parse Maestro CSV attribute strings (JSON object or `k=v; k2=v2`)."""
    attrs: Dict[str, Any] = {}
    if not attr_str:
        return attrs
    s = attr_str.strip()
    if s.startswith("{") and s.endswith("}"):
        try:
            parsed = json.loads(s)
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            pass
    # Support both `; ` separated and `, ` separated key=value pairs
    parts = re.split(r";\s*", s)
    if len(parts) == 1 and "=" in parts[0]:
        # Try splitting key=value tokens separated by comma when keys are known identifiers
        kv_matches = re.findall(
            r"(resource-id|resourceId|id|testTag|text|content-desc|contentDesc|accessibilityText|hintText|clickable|scrollable|checked|selected|focused|enabled|bounds|class)\s*=\s*([^,;]+)",
            attr_str,
        )
        if kv_matches:
            for k, v in kv_matches:
                attrs[k.strip()] = v.strip().strip("\"'")
            return attrs
    for part in parts:
        if "=" not in part:
            continue
        k, v = part.split("=", 1)
        attrs[k.strip()] = v.strip().strip("\"'")
    return attrs


def _parse_csv_hierarchy(raw: str) -> Optional[Tuple[int, List[Dict[str, Any]]]]:
    """Parse Maestro MCP CSV hierarchy (`element_num,depth,bounds,attributes` or column-based CSV)."""
    lines = [ln for ln in raw.splitlines() if ln.strip()]
    if len(lines) < 2:
        return None
    header_lower = lines[0].lower()
    if not (
        all(h in header_lower for h in ("bounds", "attributes"))
        or all(h in header_lower for h in ("element_num", "bounds"))
        or ("resource-id" in header_lower and "text" in header_lower)
    ):
        return None

    reader = csv.DictReader(io.StringIO("\n".join(lines)))
    if not reader.fieldnames:
        return None

    total = 0
    kept: List[Dict[str, Any]] = []
    for row in reader:
        if not row:
            continue
        total += 1
        merged: Dict[str, Any] = {}
        for k, v in row.items():
            if k is None or v is None:
                continue
            kl = k.strip().lower()
            if kl == "attributes":
                merged.update(_parse_kv_attributes(v))
            else:
                merged[k.strip()] = v.strip()
        node = _normalize_node(merged)
        if _is_meaningful(node):
            kept.append(node)
    if total == 0:
        return None
    return total, kept


def _cap_nodes(nodes: List[Dict[str, Any]], max_nodes: int) -> Tuple[List[Dict[str, Any]], int]:
    """If kept nodes exceed max_nodes, prioritize labeled/id/clickable nodes while preserving screen order."""
    if max_nodes <= 0 or len(nodes) <= max_nodes:
        return nodes, 0

    tail_start = max(0, len(nodes) - 10)
    buckets: List[List[int]] = [[], [], [], []]
    for idx, n in enumerate(nodes):
        has_label = bool(n["id"] or n["text"] or n["desc"])
        if has_label and n["clickable"]:
            buckets[0].append(idx)
        elif has_label:
            buckets[1].append(idx)
        elif idx >= tail_start:
            buckets[2].append(idx)
        else:
            buckets[3].append(idx)

    chosen: List[int] = []
    seen: Set[int] = set()
    for bucket in buckets:
        for idx in bucket:
            if idx not in seen:
                seen.add(idx)
                chosen.append(idx)
                if len(chosen) >= max_nodes:
                    break
        if len(chosen) >= max_nodes:
            break

    chosen.sort()
    omitted = len(nodes) - len(chosen)
    return [nodes[i] for i in chosen], omitted


def _format_nodes(total: int, kept: List[Dict[str, Any]], max_nodes: int) -> str:
    dropped = max(0, total - len(kept))
    selected, omitted = _cap_nodes(kept, max_nodes)
    header = f"# Filtered UI hierarchy: kept {len(selected)} of {total} nodes (dropped {dropped} layout wrappers"
    if omitted > 0:
        header += f", capped {omitted} lower-priority nodes"
    header += ")"

    out_lines = [header]
    for n in selected:
        parts: List[str] = []
        if n["id"]:
            parts.append(f"id={n['id']}")
        if n["text"]:
            parts.append(f'text="{n["text"]}"')
        if n["desc"] and n["desc"] != n["text"]:
            parts.append(f'desc="{n["desc"]}"')
        if n["flags"]:
            parts.append(",".join(n["flags"]))
        if n["bounds"]:
            parts.append(f"bounds={n['bounds']}")
        out_lines.append(" | ".join(parts))
    return "\n".join(out_lines)


def filter_hierarchy_payload(raw_text: str, max_nodes: Optional[int] = None) -> str:
    """Filter raw XML/JSON/CSV view hierarchy text into compact actionable lines.

    Fails open: returns `raw_text` unchanged if raw mode is enabled or input is not a hierarchy.
    """
    if not raw_text or os.environ.get("MAESTRO_WRAPPER_RAW", "").strip() == "1":
        return raw_text

    if max_nodes is None:
        env_cap = os.environ.get("MAESTRO_WRAPPER_MAX_NODES", "").strip()
        if env_cap.isdigit():
            max_nodes = int(env_cap)
        else:
            max_nodes = DEFAULT_MAX_NODES

    for parser_fn in (_parse_xml_hierarchy, _parse_json_hierarchy, _parse_csv_hierarchy):
        parsed = parser_fn(raw_text)
        if parsed is not None:
            total, kept = parsed
            return _format_nodes(total, kept, max_nodes)

    return raw_text


def _is_inspect_tool(tool_name: str) -> bool:
    low = (tool_name or "").strip().lower()
    if low in INSPECT_TOOL_NAMES:
        return True
    return low.endswith("_inspect_screen") or low.endswith("_inspect_view_hierarchy")


def _filter_mcp_response_obj(msg: Dict[str, Any], max_nodes: Optional[int] = None) -> Dict[str, Any]:
    """Filter text blocks inside an MCP JSON-RPC `tools/call` response in place."""
    result = msg.get("result")
    if not isinstance(result, dict) or result.get("isError") is True:
        return msg
    content = result.get("content")
    if not isinstance(content, list):
        return msg
    for item in content:
        if isinstance(item, dict) and item.get("type") == "text" and isinstance(item.get("text"), str):
            item["text"] = filter_hierarchy_payload(item["text"], max_nodes=max_nodes)
    return msg


def resolve_maestro_cmd(explicit_bin: Optional[str] = None, explicit_cmd: Optional[str] = None) -> List[str]:
    if explicit_cmd:
        return shlex.split(explicit_cmd)
    candidates = [
        explicit_bin,
        os.environ.get("MAESTRO_BIN"),
        shutil.which("maestro"),
        os.path.expanduser("~/.maestro/bin/maestro"),
    ]
    for cand in candidates:
        if cand and os.path.isfile(cand):
            return [cand, "mcp"]
    return ["maestro", "mcp"]


def _resolve_max_inspects(explicit: Optional[int] = None) -> int:
    if explicit is not None:
        return max(0, int(explicit))
    env_val = os.environ.get("MAESTRO_WRAPPER_MAX_INSPECTS")
    if env_val is not None:
        try:
            return max(0, int(env_val))
        except ValueError:
            pass
    return DEFAULT_MAX_INSPECTS


def _append_inspect_budget_warning(msg: Dict[str, Any], count: int, limit: int) -> None:
    """Prepend a compact 1-line budget warning to an inspect_screen text response."""
    result = msg.get("result")
    if not isinstance(result, dict) or result.get("isError") is True:
        return
    content = result.get("content")
    if not isinstance(content, list):
        return
    banner = (
        f"[maestro-mcp-wrapper] WARNING: inspect_screen budget {count}/{limit} used in this session. "
        "Batch actions into mcp__maestro__run and avoid re-inspecting visited screens.\n"
    )
    for item in content:
        if isinstance(item, dict) and item.get("type") == "text" and isinstance(item.get("text"), str):
            item["text"] = banner + item["text"]
            return


def run_mcp_proxy(
    cmd: List[str],
    max_nodes: Optional[int] = None,
    max_inspects: Optional[int] = None,
) -> int:
    """Spawn child Maestro MCP server and transparently filter inspect tool responses."""
    inspect_limit = _resolve_max_inspects(max_inspects)
    warn_threshold = max(1, (inspect_limit * 6) // 10) if inspect_limit > 0 else 0

    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=sys.stderr,
            bufsize=1,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except FileNotFoundError:
        print(
            f"maestro-mcp-wrapper: could not launch {cmd!r}. "
            "Install Maestro CLI or set MAESTRO_BIN.",
            file=sys.stderr,
            flush=True,
        )
        return 127

    pending_lock = threading.Lock()
    stdout_lock = threading.Lock()
    pending_inspect_counts: Dict[Any, int] = {}
    inspect_count = 0

    def _write_stdout(out_line: str) -> None:
        with stdout_lock:
            sys.stdout.write(out_line)
            sys.stdout.flush()

    def _forward_client_to_child() -> None:
        nonlocal inspect_count
        assert proc.stdin is not None
        try:
            for line in sys.stdin:
                stripped = line.strip()
                blocked_resp: Optional[Dict[str, Any]] = None
                if stripped.startswith("{"):
                    try:
                        req = json.loads(stripped)
                        if (
                            isinstance(req, dict)
                            and req.get("method") == "tools/call"
                            and "id" in req
                            and isinstance(req.get("params"), dict)
                            and _is_inspect_tool(str(req["params"].get("name", "")))
                        ):
                            with pending_lock:
                                inspect_count += 1
                                current_count = inspect_count
                                if inspect_limit > 0 and current_count > inspect_limit:
                                    blocked_resp = {
                                        "jsonrpc": "2.0",
                                        "id": req["id"],
                                        "result": {
                                            "isError": True,
                                            "content": [
                                                {
                                                    "type": "text",
                                                    "text": (
                                                        f"[maestro-mcp-wrapper] CIRCUIT BREAKER: inspect_screen limit "
                                                        f"({inspect_limit}) reached for this MCP session. Stop exploratory "
                                                        "loops, batch remaining actions into mcp__maestro__run, or start a "
                                                        "fresh session (override with MAESTRO_WRAPPER_MAX_INSPECTS=0)."
                                                    ),
                                                }
                                            ],
                                        },
                                    }
                                else:
                                    pending_inspect_counts[req["id"]] = current_count
                    except Exception:
                        pass
                if blocked_resp is not None:
                    _write_stdout(json.dumps(blocked_resp, ensure_ascii=False) + "\n")
                    continue
                proc.stdin.write(line)
                proc.stdin.flush()
        except (BrokenPipeError, OSError):
            pass
        finally:
            try:
                proc.stdin.close()
            except Exception:
                pass

    def _forward_child_to_client() -> None:
        assert proc.stdout is not None
        try:
            for line in proc.stdout:
                out_line = line
                stripped = line.strip()
                if stripped.startswith("{"):
                    try:
                        resp = json.loads(stripped)
                        if isinstance(resp, dict) and "id" in resp:
                            req_id = resp["id"]
                            call_num: Optional[int] = None
                            with pending_lock:
                                call_num = pending_inspect_counts.pop(req_id, None)
                            if call_num is not None and "error" not in resp:
                                _filter_mcp_response_obj(resp, max_nodes=max_nodes)
                                if inspect_limit > 0 and call_num >= warn_threshold:
                                    _append_inspect_budget_warning(resp, call_num, inspect_limit)
                                out_line = json.dumps(resp, ensure_ascii=False) + "\n"
                    except Exception:
                        out_line = line
                _write_stdout(out_line)
        except (BrokenPipeError, OSError):
            pass

    def _handle_signal(signum: int, _frame: Any) -> None:
        try:
            proc.terminate()
        except Exception:
            pass

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    t_in = threading.Thread(target=_forward_client_to_child, daemon=True)
    t_out = threading.Thread(target=_forward_child_to_client, daemon=True)
    t_in.start()
    t_out.start()

    rc = proc.wait()
    t_out.join(timeout=2.0)
    return rc


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Maestro MCP stdio proxy & standalone view-hierarchy junk-node filter."
    )
    parser.add_argument(
        "--filter",
        dest="filter_target",
        default=None,
        help="Standalone mode: filter an XML/JSON/CSV hierarchy file (or '-' for stdin) and print to stdout.",
    )
    parser.add_argument(
        "--max-nodes",
        type=int,
        default=None,
        help=f"Max kept nodes per screen (default: {DEFAULT_MAX_NODES}; 0 = unlimited).",
    )
    parser.add_argument(
        "--max-inspects",
        type=int,
        default=None,
        help=f"Max inspect_screen calls per MCP session (default: {DEFAULT_MAX_INSPECTS}; 0 = unlimited).",
    )
    parser.add_argument(
        "--maestro-bin",
        default=None,
        help="Path to the maestro CLI binary (default: MAESTRO_BIN, PATH, or ~/.maestro/bin/maestro).",
    )
    parser.add_argument(
        "--maestro-cmd",
        default=None,
        help="Full command line to spawn instead of `maestro mcp` (useful for custom flags or testing).",
    )
    args = parser.parse_args(argv)

    if args.filter_target is not None:
        if args.filter_target == "-":
            raw = sys.stdin.read()
        else:
            raw = Path(args.filter_target).read_text(encoding="utf-8", errors="replace")
        sys.stdout.write(filter_hierarchy_payload(raw, max_nodes=args.max_nodes) + "\n")
        return 0

    cmd = resolve_maestro_cmd(explicit_bin=args.maestro_bin, explicit_cmd=args.maestro_cmd)
    return run_mcp_proxy(cmd, max_nodes=args.max_nodes, max_inspects=args.max_inspects)


if __name__ == "__main__":
    sys.exit(main())
