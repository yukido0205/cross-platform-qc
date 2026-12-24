"""Failure triage for suite-runner.py: overlay recovery and LIKELY_CAUSE classification.

Overlay rules = built-in iOS system alerts + `<work>/.maestro/_shared/popups.json`. Selectors are
`id` (resource-id = accessibilityIdentifier) and `text` (matched against text, accessibilityText
and value), both regexes. iOS has no Back key, so the only action is `tap` by id or text; actions
run through a throwaway Maestro flow because there is no adb-style `input tap`.
"""
import json
import os
import re
import subprocess
import time
from pathlib import Path

from maestro_commands import SELECTOR_CMDS, failed_command

# App-agnostic iOS system alerts that never belong to the behaviour under test.
SYSTEM_POPUP_RULES = [
    {
        "name": "ios-tracking-permission",
        "when_visible": {"id": "^kTCCServiceUserTracking-"},
        "actions": [{"type": "tap", "id": "^kTCCServiceUserTracking-deny-button$"}],
    },
    {
        "name": "ios-location-permission",
        "when_visible": {"text": "^Allow While Using App$"},
        "actions": [{"type": "tap", "text": "^Allow While Using App$"}],
    },
    {
        "name": "ios-notification-permission",
        "when_visible": {"text": "Would Like to Send You Notifications"},
        "actions": [{"type": "tap", "text": "^Allow$"}],
    },
    {
        "name": "ios-save-password",
        "when_visible": {"text": "^Save Password\\??$"},
        "actions": [{"type": "tap", "text": "^Not Now$"}],
    },
]

SAFE_CLOSE_HINT_RE = re.compile(
    r"^(close|dismiss|skip|later|maybe later|not now|got it|no thanks|no,? thank you|don.t allow|allow once"
    r"|allow while using app)$",
    re.IGNORECASE,
)
SAFE_CLOSE_ID_RE = re.compile(r"(?:^kTCCService|_(?:close|dismiss|skip)_button$|(?:btn|button)[_-]?(?:close|dismiss|skip))",
                              re.IGNORECASE)
SYSTEM_ALERT_TEXT_RE = re.compile(r"Would Like to|Allow While Using App|Allow Once|Don.t Allow", re.IGNORECASE)
# Text fallback when commands.json is missing. Assertion is checked first, and a bare "element" never
# counts: Maestro ends every failed assertion with "...verify the element state".
ASSERTION_ERROR_RE = re.compile(r"\bassertion\s+(?:is\s+false|failed|error)\b|^\s*(?:>\s*)?assert\s+that\b",
                                re.IGNORECASE | re.MULTILINE)
SELECTOR_ERROR_RE = re.compile(r"\belement\s+not\s+found\b|\bunable\s+to\s+find\s+element\b"
                               r"|\bno\s+(?:matching|visible)\s+(?:element|view)\b|\bnot\s+found\b|\btimed\s+out\b",
                               re.IGNORECASE)
CRASH_ERROR_RE = re.compile(r"app crashed|application crashed|crashed or stopped", re.IGNORECASE)


def load_popup_rules(target: str, maestro_root: Path) -> list[dict]:
    """Built-in rules + the first popups.json found (target's `.maestro` ancestor, then the work dir)."""
    rules = list(SYSTEM_POPUP_RULES)
    candidates = []
    for parent in [Path(target).resolve(), *Path(target).resolve().parents]:
        if parent.name == ".maestro":
            candidates.append(parent / "_shared" / "popups.json")
            break
    candidates.append(maestro_root / "_shared" / "popups.json")
    for cand in candidates:
        if not cand.is_file():
            continue
        try:
            for r in json.loads(cand.read_text(encoding="utf-8")).get("rules", []):
                if isinstance(r, dict) and r.get("enabled", True) is not False and r.get("when_visible") and r.get("actions"):
                    rules.append(r)
        except Exception as e:
            print(f"⚠️ Ignoring unreadable {cand}: {e}")
        break
    return rules


def parse_hierarchy(path: str) -> list[dict]:
    """Flattens a `maestro hierarchy` JSON dump into [{id, text, value, clickable, bounds}]."""
    if not path or not os.path.isfile(path):
        return []
    try:
        raw = Path(path).read_text(encoding="utf-8", errors="ignore")
        root = json.loads(raw[raw.find("{"):]) if "{" in raw else {}
    except Exception:
        return []
    nodes, stack = [], [root]
    while stack:
        n = stack.pop(0)
        stack[0:0] = n.get("children") or []
        a = n.get("attributes") or {}
        nodes.append({
            "id": a.get("resource-id", "") or "",
            "text": a.get("text") or a.get("accessibilityText") or "",
            "value": a.get("value", "") or "",
            "clickable": a.get("clickable") == "true",
            "bounds": a.get("bounds", "") or "",
        })
    return nodes


def _node_matches(node: dict, matcher: dict) -> bool:
    keys = [k for k in ("id", "text") if matcher.get(k)]
    if not keys:
        return False
    for k in keys:
        hay = node["id"] if k == "id" else f"{node['text']}\n{node['value']}"
        if not hay or not re.search(matcher[k], hay, re.IGNORECASE | re.MULTILINE):
            return False
    return True


def _dismiss_with_maestro(maestro_bin, udid, bundle_id, actions, debug_dir, ac) -> bool:
    steps = []
    for act in actions:
        if act.get("type") != "tap":
            continue  # no Back key on iOS
        sel = {k: act[k] for k in ("id", "text") if act.get(k)}
        if sel:
            steps.append({"tapOn": sel})
    if not steps:
        return False
    flow = os.path.join(debug_dir, f"_dismiss_{ac}.yaml")
    lines = [f"appId: {bundle_id}", "---"]
    for s in steps:
        (key, val), = s["tapOn"].items()
        lines += ["- tapOn:", f"    {key}: {json.dumps(val)}"]
    Path(flow).write_text("\n".join(lines) + "\n", encoding="utf-8")
    try:
        res = subprocess.run([maestro_bin, "--device", udid, "test", flow], capture_output=True, text=True, timeout=90)
    except Exception:
        return False
    time.sleep(0.5)
    return res.returncode == 0


def try_dismiss_overlay(maestro_bin, udid, bundle_id, hierarchy_path, flow_path, rules, debug_dir, ac):
    """Dismisses only a known overlay. Returns (dismissed, rule_name). `@keep-dialogs` in a flow opts out."""
    try:
        if "@keep-dialogs" in Path(flow_path).read_text(encoding="utf-8", errors="ignore"):
            return False, ""
    except Exception:
        pass
    nodes = parse_hierarchy(hierarchy_path)
    if not nodes:
        return False, ""
    for rule in rules:
        if any(_node_matches(n, rule["when_visible"]) for n in nodes):
            if _dismiss_with_maestro(maestro_bin, udid, bundle_id, rule["actions"], debug_dir, ac):
                return True, rule.get("name", "known-rule")
    return False, ""


def _is_overlay_hint(n: dict) -> bool:
    return bool(SAFE_CLOSE_HINT_RE.match(n["text"]) or SAFE_CLOSE_ID_RE.search(n["id"])
                or SYSTEM_ALERT_TEXT_RE.search(n["text"]))


def classify_failure(error_summary: str, hierarchy_path: str, crash_report: str, debug_dir: str = ""):
    """Returns (LIKELY_CAUSE, overlay_hints, failed_cmd). Classes: APP_CRASH, BLOCKED_BY_OVERLAY,
    SELECTOR_NOT_FOUND, ASSERTION_FAILED."""
    if crash_report or CRASH_ERROR_RE.search(error_summary or ""):
        return "APP_CRASH", [], ""
    nodes = parse_hierarchy(hierarchy_path)
    if any(_is_overlay_hint(n) for n in nodes):
        hints = [f"{n['id'] or n['text']} {n['bounds']}" for n in nodes
                 if (n["id"] or n["text"]) and (_is_overlay_hint(n) or n["clickable"])][:8]
        return "BLOCKED_BY_OVERLAY", hints, ""
    cmd = failed_command(debug_dir)
    if cmd.lower().startswith("assert"):
        return "ASSERTION_FAILED", [], cmd
    if cmd.lower() in SELECTOR_CMDS:
        return "SELECTOR_NOT_FOUND", [], cmd
    text = error_summary or ""
    if ASSERTION_ERROR_RE.search(text):
        return "ASSERTION_FAILED", [], cmd
    if SELECTOR_ERROR_RE.search(text):
        return "SELECTOR_NOT_FOUND", [], cmd
    return "ASSERTION_FAILED", [], cmd
