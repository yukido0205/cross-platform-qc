"""Reads the failing command from the commands.json Maestro writes under --debug-output.

The command name is structured data, so it beats the CLI text: Maestro ends every failed assertion
with a generic "...verify the element state" hint that text matching mistook for a selector problem.
"""
import json
from pathlib import Path

# Wrappers fail together with the command inside them; the inner leaf is the one that matters.
WRAPPER_CMDS = frozenset({
    "runflowcommand", "runflow", "repeatcommand", "repeat", "retrycommand", "retry",
    "applyconfigurationcommand",
})

SELECTOR_CMDS = frozenset({
    "tapon", "taponelement", "taponelementcommand",
    "doubletapon", "doubletaponelement", "doubletaponelementcommand",
    "longpresson", "longpressonelement", "longpressonelementcommand",
    "scrolluntilvisible", "scrolluntilvisiblecommand",
    "extendedwaituntil", "extendedwaituntilcommand",
    "copytextfrom", "copytextfromcommand",
})


def _command_name(entry: dict) -> str:
    for key in ("evaluatedCommand", "command"):
        val = entry.get(key)
        if isinstance(val, dict) and val:
            return next(iter(val.keys()))
        if isinstance(val, str) and val.strip():
            return val.strip()
    cmd_type = entry.get("type")
    return cmd_type.strip() if isinstance(cmd_type, str) else ""


def _collect_failed(entries, out: list) -> None:
    if not isinstance(entries, list):
        return
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        meta = entry.get("metadata")
        status = meta.get("status") if isinstance(meta, dict) else entry.get("status")
        if str(status or "").upper() == "FAILED":
            name = _command_name(entry)
            if name:
                out.append(name)
        for nested in ("commands", "subCommands"):
            _collect_failed(entry.get(nested), out)


def failed_command(debug_dir: str) -> str:
    """Leaf FAILED command of the newest commands JSON under debug_dir (the warm retry, if any), or ''."""
    root = Path(debug_dir) if debug_dir else None
    if not root or not root.is_dir():
        return ""
    candidates = [*root.rglob("commands-*.json"), *root.rglob("commands.json")]
    if not candidates:
        return ""
    try:
        newest = max(candidates, key=lambda p: p.stat().st_mtime)
        data = json.loads(newest.read_text(encoding="utf-8", errors="ignore"))
    except Exception:
        return ""
    entries = data if isinstance(data, list) else data.get("commands") if isinstance(data, dict) else None
    failed: list = []
    _collect_failed(entries, failed)
    if not failed:
        return ""
    leaf = [c for c in failed if c.lower() not in WRAPPER_CMDS]
    return leaf[-1] if leaf else failed[-1]
