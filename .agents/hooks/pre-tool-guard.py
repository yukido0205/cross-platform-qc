#!/usr/bin/env python3
"""
pre-tool-guard.py — Fast (<20ms, 0-token) PreToolUse mechanical guardrails for cross-platform-qc.

Enforces 4 hard QC rules before a tool executes:
1. [workspace-containment-guard] Blocks write_file / edit_file outside <WORKSPACE_ROOT>
   (still permits the agent's artifactDirectoryPath when supplied by the host).
2. [strict-blackbox-guard] Blocks reading mobile application source code files outside
   <WORKSPACE_ROOT> (*.kt, *.java, *.swift, *.m, *.dart, build.gradle*, Podfile, Info.plist, etc.).
3. [maestro-static-gate] Blocks invalid Maestro YAML filenames (must match tc-NN-*, bv-NN-*,
   ac-NN-*, or _*.yaml), hardcoded coordinate taps (`point:`), and missing assertions on full writes.
4. [command-safety-guard] Blocks raw `maestro test` CLI calls and `adb uiautomator dump`,
   and prompts (`force_ask`) on destructive git / adb / simctl commands.

Compatible with both Antigravity (`toolCall`) and Claude Code (`tool_name` / `tool_input`) payloads.
Fails open on malformed stdin so it can never deadlock the agent loop.
"""

from __future__ import annotations

import json
import pathlib
import re
import sys

SCRIPT_WORKSPACE_ROOT = pathlib.Path(__file__).resolve().parents[2]

MAESTRO_FILE_RE = re.compile(r"^((?:tc|ac|bv)-\d{2}-[a-z0-9-]+\.yaml|_.*\.yaml)$")
COORD_TAP_RE = re.compile(r"point:\s*[\"']?\s*\d+\s*,\s*\d+", re.IGNORECASE)
ASSERTION_RE = re.compile(r"^\s*-\s*(assertVisible|assertTrue|assertNotVisible):", re.MULTILINE)

RAW_MAESTRO_TEST_RE = re.compile(r"(^|[;&|]\s*)maestro\s+test\b")
UIAUTOMATOR_DUMP_RE = re.compile(r"\badb\b[^\n;&|]*\buiautomator\s+dump\b", re.IGNORECASE)
DESTRUCTIVE_CMD_RE = re.compile(
    r"\b(git\s+reset\s+--hard|git\s+push\s+(-f|--force)|git\s+clean\s+-[a-z]*f"
    r"|adb(?:\s+-s\s+\S+)?\s+uninstall|xcrun\s+simctl\s+uninstall)\b"
)

APP_SOURCE_EXTS = {
    ".kt",
    ".kts",
    ".java",
    ".swift",
    ".m",
    ".mm",
    ".h",
    ".dart",
    ".tsx",
    ".jsx",
}
APP_SOURCE_FILENAMES = {
    "androidmanifest.xml",
    "info.plist",
    "podfile",
    "package.swift",
    "build.gradle",
    "build.gradle.kts",
    "settings.gradle",
    "settings.gradle.kts",
}


def reply(decision: str, reason: str = "") -> None:
    payload: dict[str, str] = {"decision": decision}
    if reason:
        payload["reason"] = reason
    print(json.dumps(payload))
    sys.exit(0)


def _is_within(path: pathlib.Path, root: pathlib.Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def _allowed_roots(hook_data: dict) -> list[pathlib.Path]:
    roots: list[pathlib.Path] = [SCRIPT_WORKSPACE_ROOT]
    for ws in hook_data.get("workspacePaths") or []:
        if isinstance(ws, str) and ws.strip():
            p = pathlib.Path(ws).resolve()
            if p not in roots:
                roots.append(p)
    return roots


def _resolve_target_path(raw_path: str, hook_data: dict) -> pathlib.Path:
    p = pathlib.Path(raw_path).expanduser()
    if p.is_absolute():
        return p.resolve()
    cwd_str = hook_data.get("cwd")
    base = pathlib.Path(cwd_str).resolve() if isinstance(cwd_str, str) and cwd_str else SCRIPT_WORKSPACE_ROOT
    return (base / p).resolve()


def _extract_edit_texts(args: dict) -> list[str]:
    texts: list[str] = []
    for key in ("Content", "Replacement", "content", "new_string"):
        val = args.get(key)
        if isinstance(val, str):
            texts.append(val)
    edits = args.get("Edits") or args.get("edits")
    if isinstance(edits, list):
        for item in edits:
            if isinstance(item, dict):
                rep = item.get("Replacement") or item.get("replacement") or item.get("new_string")
                if isinstance(rep, str):
                    texts.append(rep)
    return texts


def check_file_modification(tool_name: str, args: dict, hook_data: dict) -> None:
    raw_path = args.get("Path") or args.get("TargetFile") or args.get("file_path") or ""
    if not isinstance(raw_path, str) or not raw_path.strip():
        reply("allow")

    resolved = _resolve_target_path(raw_path, hook_data)
    allowed = _allowed_roots(hook_data)
    art_dir = hook_data.get("artifactDirectoryPath")
    if isinstance(art_dir, str) and art_dir.strip():
        allowed.append(pathlib.Path(art_dir).resolve())

    # 1. Strict Workspace Containment
    if not any(_is_within(resolved, root) for root in allowed):
        reply(
            "deny",
            f"[workspace-containment-guard] Blocked write/edit outside workspace root: '{raw_path}'. "
            f"All QC flows, results, screenshots, logs, and reports must stay inside '{SCRIPT_WORKSPACE_ROOT}'.",
        )

    # 2. Maestro Static Gate (for YAML flows under maestro/)
    norm_path = resolved.as_posix()
    if "/maestro/" in norm_path and norm_path.endswith((".yaml", ".yml")):
        if "/templates/" not in norm_path:
            filename = resolved.name
            is_helper = filename.startswith("_")

            if not MAESTRO_FILE_RE.match(filename):
                reply(
                    "deny",
                    f"[maestro-static-gate] Invalid Maestro filename '{filename}'. "
                    "Use 'tc-NN-<slug>.yaml' (verify-feature), 'bv-NN-<slug>.yaml' (verify-issue), "
                    "'ac-NN-<slug>.yaml', or '_*.yaml' for shared helpers.",
                )

            new_texts = _extract_edit_texts(args)
            combined = "\n".join(new_texts)

            if COORD_TAP_RE.search(combined):
                reply(
                    "deny",
                    f"[maestro-static-gate] Prohibited coordinate tap (`point:`) detected in '{filename}'. "
                    "Use semantic selectors (`id:` or `text:`) instead.",
                )

            if tool_name in ("write_file", "Write") and not is_helper and combined.strip():
                if not ASSERTION_RE.search(combined):
                    reply(
                        "deny",
                        f"[maestro-static-gate] Missing assertion in '{filename}'. "
                        "Every non-helper Maestro flow must include at least one "
                        "`assertVisible`, `assertTrue`, or `assertNotVisible`.",
                    )

    reply("allow")


def check_file_read(args: dict, hook_data: dict) -> None:
    raw_path = args.get("Path") or args.get("AbsolutePath") or args.get("file_path") or ""
    if not isinstance(raw_path, str) or not raw_path.strip():
        reply("allow")

    resolved = _resolve_target_path(raw_path, hook_data)
    allowed = _allowed_roots(hook_data)

    # Reads inside the QC workspace itself are always permitted
    if any(_is_within(resolved, root) for root in allowed):
        reply("allow")

    # Block reading mobile application source code outside the QC workspace (Strict Black-Box)
    suffix = resolved.suffix.lower()
    fname = resolved.name.lower()
    if suffix in APP_SOURCE_EXTS or fname in APP_SOURCE_FILENAMES:
        reply(
            "deny",
            f"[strict-blackbox-guard] Blocked reading application source file '{raw_path}'. "
            "Strict Black-Box QC forbids reading Android/iOS source code. Derive expectations from "
            "PRD, Figma, bug ticket, or user/dev behavioral summaries, and inspect live UI via Maestro MCP.",
        )

    reply("allow")


def check_run_command(args: dict) -> None:
    cmd = args.get("CommandLine") or args.get("command") or ""
    if not isinstance(cmd, str) or not cmd.strip():
        reply("allow")

    # 4a. Block raw `maestro test` CLI invocations (use run_suite.py / suite-runner.py / Maestro MCP)
    if RAW_MAESTRO_TEST_RE.search(cmd) and "run_suite.py" not in cmd and "suite-runner.py" not in cmd:
        reply(
            "deny",
            "[command-safety-guard] Do not run raw `maestro test` in the shell — it floods the context "
            "with verbose logs. Use `python3 maestro/common/run_suite.py` (or `suite-runner.py`) for frozen "
            "flows, or Maestro MCP (`mcp__maestro__run`) during live authoring.",
        )

    # 4b. Block `adb uiautomator dump` (conflicts with Maestro UiAutomation)
    if UIAUTOMATOR_DUMP_RE.search(cmd):
        reply(
            "deny",
            "[command-safety-guard] Do not run `adb uiautomator dump` — it collides with Maestro "
            "UiAutomation and dumps raw layout noise. Use `mcp__maestro__inspect_screen` instead.",
        )

    # 4c. Require explicit confirmation on destructive git / adb / simctl commands
    match = DESTRUCTIVE_CMD_RE.search(cmd)
    if match:
        reply(
            "force_ask",
            f"[command-safety-guard] Destructive command detected (`{match.group(1)}`). "
            "Requires explicit user confirmation before executing.",
        )

    reply("allow")


def main() -> None:
    try:
        data = json.load(sys.stdin)
    except Exception:
        # Fail-open on malformed stdin so we never deadlock the agent loop
        reply("allow")

    if not isinstance(data, dict):
        reply("allow")

    tool_call = data.get("toolCall") or {}
    tool_name = tool_call.get("name") or data.get("tool_name") or ""
    args = tool_call.get("args") or data.get("tool_input") or {}
    if not isinstance(args, dict):
        reply("allow")

    if tool_name in ("write_file", "edit_file", "Write", "Edit", "MultiEdit"):
        check_file_modification(tool_name, args, data)
    elif tool_name in ("read_file", "view_file", "Read"):
        check_file_read(args, data)
    elif tool_name in ("run_command", "Bash"):
        check_run_command(args)
    else:
        reply("allow")


if __name__ == "__main__":
    main()
