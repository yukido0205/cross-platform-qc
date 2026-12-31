#!/usr/bin/env python3
"""Shared session transcript locator, user-intent parser, and sub-agent resolver.

Single source of truth used by:
  - hooks/scripts/pre-tool-guard.py
  - skills/test-runner/scripts/suite-runner.py
  - skills/test-runner/scripts/token-usage.py

Supports both Antigravity (`<appDataDir>/brain/<conv-id>/.system_generated/logs/transcript.jsonl`)
and Claude Code (`~/.claude/projects/<project-slug>/<session-id>.jsonl`).
"""
from __future__ import annotations

import collections
import datetime as dt
import glob
import json
import os
import pathlib
import re
from typing import Optional

UUID_RE = re.compile(
    r"\b([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})\b"
)
CONV_LINK_RE = re.compile(
    r"conversation://([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})"
)
CONV_ID_KV_RE = re.compile(
    r'["\']?(?:conversationId|conversation_id|subagentId|subagent_id)["\']?\s*[:=]\s*["\']?'
    r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})['\"]?"
)


def time_diff_minutes(path: str, now_ts: Optional[float] = None) -> float:
    """Minutes elapsed since `path` was last modified."""
    try:
        ref = dt.datetime.now().timestamp() if now_ts is None else now_ts
        return (ref - os.path.getmtime(path)) / 60.0
    except OSError:
        return 999999.0


def infer_transcript_format(path: str) -> str:
    """Infer whether an explicit transcript path uses Antigravity or Claude JSONL schema."""
    norm = path.replace("\\", "/")
    if "/.system_generated/logs/transcript" in norm or "/antigravity/brain/" in norm:
        return "antigravity"
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                obj = json.loads(line)
                if isinstance(obj, dict):
                    if "step_index" in obj or obj.get("type") in ("USER_INPUT", "PLANNER_RESPONSE", "GENERIC"):
                        return "antigravity"
                    if obj.get("type") in ("user", "assistant", "system") or "message" in obj:
                        return "claude"
                break
    except Exception:
        pass
    return "claude"


def claude_transcript(cwd: Optional[str] = None) -> tuple[Optional[str], str, Optional[str]]:
    """Locate active Claude Code session transcript and optional concurrent-session warning."""
    env_path = os.environ.get("CLAUDE_TRANSCRIPT_PATH")
    if env_path and os.path.isfile(env_path):
        return env_path, infer_transcript_format(env_path), None

    work_dir = cwd or os.getcwd()
    proj = os.path.expanduser("~/.claude/projects/" + re.sub(r"[^A-Za-z0-9]", "-", work_dir))
    for env_key in ("CLAUDE_SESSION_ID", "CLAUDE_CODE_SESSION_ID"):
        sid = os.environ.get(env_key)
        if sid:
            candidate = os.path.join(proj, f"{sid}.jsonl")
            if os.path.isfile(candidate):
                return candidate, "claude", None

    files = glob.glob(os.path.join(proj, "*.jsonl"))
    if files:
        files.sort(key=os.path.getmtime, reverse=True)
        chosen = files[0]
        chosen_mtime = os.path.getmtime(chosen)
        concurrent = [
            os.path.basename(f)
            for f in files[1:]
            if abs(chosen_mtime - os.path.getmtime(f)) < 300 and time_diff_minutes(f) < 15
        ]
        warn = None
        if concurrent:
            warn = (
                f"WARNING: multiple recently active transcripts in project folder "
                f"(picked {os.path.basename(chosen)}; also active: {', '.join(concurrent[:3])})"
            )
        return chosen, "claude", warn
    return None, "unknown", None


def antigravity_transcript() -> tuple[Optional[str], str, Optional[str]]:
    """Locate active Antigravity session transcript."""
    conv_id = os.environ.get("ANTIGRAVITY_CONVERSATION_ID")
    app_dir = os.environ.get("ANTIGRAVITY_APP_DATA_DIR", os.path.expanduser("~/.gemini/antigravity"))
    if conv_id and app_dir:
        cand = os.path.join(app_dir, "brain", conv_id, ".system_generated", "logs", "transcript.jsonl")
        if os.path.isfile(cand):
            return cand, "antigravity", None

    brain_pattern = os.path.join(app_dir, "brain", "*", ".system_generated", "logs", "transcript.jsonl")
    brain_glob = glob.glob(brain_pattern)
    if brain_glob:
        newest_brain = max(brain_glob, key=os.path.getmtime)
        if time_diff_minutes(newest_brain) < 30:
            return newest_brain, "antigravity", None

    return None, "unknown", None


def detect_transcript(
    explicit_path: Optional[str] = None,
    cwd: Optional[str] = None,
) -> tuple[Optional[str], str, Optional[str]]:
    """Detect active transcript across Antigravity and Claude Code, returning `(path, fmt, warning)`."""
    cand_explicit = explicit_path or os.environ.get("CLAUDE_TRANSCRIPT_PATH")
    if cand_explicit and os.path.isfile(cand_explicit):
        return cand_explicit, infer_transcript_format(cand_explicit), None

    if os.environ.get("CLAUDECODE") == "1":
        return claude_transcript(cwd=cwd)

    agy_path, agy_fmt, agy_warn = antigravity_transcript()
    if agy_path:
        return agy_path, agy_fmt, agy_warn

    return claude_transcript(cwd=cwd)


def extract_latest_user_prompt(path: str, fmt: str) -> str:
    """Return the latest explicit user request text from `path`, or `''` if none found."""
    if not path or not os.path.isfile(path):
        return ""

    latest_user_text = ""
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    o = json.loads(line)
                except Exception:
                    continue
                if not isinstance(o, dict):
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
                        c
                        if isinstance(c, str)
                        else " ".join(
                            b.get("text", "") for b in (c or []) if isinstance(b, dict) and b.get("type") == "text"
                        )
                    ).strip()
                    if not text:
                        continue
                    if text.startswith("Base directory for this skill"):
                        m_arg = re.search(r"^ARGUMENTS:\s*(.+)$", text, re.MULTILINE)
                        if m_arg:
                            latest_user_text = f"{latest_user_text} {m_arg.group(1)}".strip()
                        continue
                    if not o.get("isMeta") and (
                        "<command-name>" in text or "<command-message>" in text or not text.startswith("<")
                    ):
                        latest_user_text = text
    except Exception:
        return ""

    return latest_user_text


def user_requested_headless(
    intent_re: re.Pattern[str],
    explicit_path: Optional[str] = None,
    cwd: Optional[str] = None,
) -> Optional[bool]:
    """Return True if the latest user prompt requested headless mode, False if not, or None if unknown."""
    if os.environ.get("SUITE_RUNNER_ALLOW_HEADLESS") == "1":
        return True

    path, fmt, _ = detect_transcript(explicit_path=explicit_path, cwd=cwd)
    if not path or not os.path.isfile(path):
        return None

    latest_user_text = extract_latest_user_prompt(path, fmt)
    if not latest_user_text:
        return None
    return bool(intent_re.search(latest_user_text))


def _clean_arg_str(val: object) -> str:
    if val is None:
        return ""
    s = str(val).strip()
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        try:
            parsed = json.loads(s)
            if isinstance(parsed, str):
                return parsed.strip()
        except Exception:
            return s[1:-1].strip()
    return s


def _resolve_brain_root(transcript_path: pathlib.Path) -> Optional[pathlib.Path]:
    """Given `<brain_root>/<conv_id>/.system_generated/logs/transcript.jsonl`, return `<brain_root>`."""
    p = transcript_path.resolve()
    if p.parent.name == "logs" and p.parent.parent.name == ".system_generated":
        return p.parents[3]
    app_dir = os.environ.get("ANTIGRAVITY_APP_DATA_DIR", os.path.expanduser("~/.gemini/antigravity"))
    cand = pathlib.Path(app_dir) / "brain"
    return cand if cand.is_dir() else None


def _load_full_steps_if_needed(transcript_path: pathlib.Path, step_indices: set[int]) -> dict[int, str]:
    """Read specific `step_index` entries from sibling `transcript_full.jsonl` when compact entries were truncated."""
    if not step_indices:
        return {}
    full_path = transcript_path.with_name("transcript_full.jsonl")
    if not full_path.is_file():
        return {}
    found: dict[int, str] = {}
    try:
        with open(full_path, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    o = json.loads(line)
                except Exception:
                    continue
                idx = o.get("step_index")
                if isinstance(idx, int) and idx in step_indices:
                    found[idx] = json.dumps(o)
                    if len(found) == len(step_indices):
                        break
    except Exception:
        pass
    return found


def _scan_single_antigravity_transcript(
    transcript_path: pathlib.Path,
    brain_root: pathlib.Path,
) -> list[tuple[str, str, pathlib.Path]]:
    """Return `[(conv_id, label, sub_transcript_path), ...]` referenced by `transcript_path`."""
    own_conv_id = transcript_path.resolve().parents[2].name.lower()
    pending_roles: collections.deque[str] = collections.deque()
    role_by_conv: dict[str, str] = {}
    ordered_convs: list[str] = []
    truncated_pending_steps: list[tuple[int, str]] = []

    def _register_conv(cid_raw: str, preferred_label: str = "") -> Optional[pathlib.Path]:
        cid_norm = cid_raw.lower()
        if cid_norm == own_conv_id:
            return None
        sub_t = brain_root / cid_raw / ".system_generated" / "logs" / "transcript.jsonl"
        if not sub_t.is_file():
            sub_t_lower = brain_root / cid_norm / ".system_generated" / "logs" / "transcript.jsonl"
            if not sub_t_lower.is_file():
                return None
            sub_t = sub_t_lower
            cid_raw = cid_norm
        if cid_norm not in role_by_conv:
            ordered_convs.append(cid_norm)
            role_by_conv[cid_norm] = preferred_label or f"subagent-{cid_norm[:8]}"
        elif preferred_label and role_by_conv[cid_norm].startswith("subagent-"):
            role_by_conv[cid_norm] = preferred_label
        return sub_t

    sub_paths: dict[str, pathlib.Path] = {}
    try:
        with open(transcript_path, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    o = json.loads(line)
                except Exception:
                    continue
                if not isinstance(o, dict):
                    continue

                entry_type = o.get("type")
                if entry_type == "PLANNER_RESPONSE":
                    pending_roles.clear()
                    for tc in o.get("tool_calls") or []:
                        if not isinstance(tc, dict):
                            continue
                        t_name = tc.get("name", "")
                        args = tc.get("args") if isinstance(tc.get("args"), dict) else {}
                        if t_name == "invoke_subagent":
                            role = _clean_arg_str(args.get("Role")) or _clean_arg_str(args.get("TypeName")) or "subagent"
                            slug = re.sub(r"[^A-Za-z0-9_-]+", "-", role).strip("-").lower() or "subagent"
                            pending_roles.append(slug)
                        elif t_name == "send_message":
                            rec = _clean_arg_str(args.get("Recipient"))
                            if UUID_RE.fullmatch(rec):
                                sp = _register_conv(rec)
                                if sp is not None:
                                    sub_paths[rec.lower()] = sp
                    continue

                raw_blob = json.dumps(o)
                matched_in_step = False
                if pending_roles:
                    label = pending_roles[0]
                    cids = CONV_ID_KV_RE.findall(raw_blob) or CONV_LINK_RE.findall(raw_blob) or UUID_RE.findall(raw_blob)
                    for cid in cids:
                        sp = _register_conv(cid, preferred_label=label)
                        if sp is not None:
                            sub_paths[cid.lower()] = sp
                            matched_in_step = True
                            break
                    if matched_in_step:
                        pending_roles.popleft()
                    elif o.get("truncated_fields") and isinstance(o.get("step_index"), int):
                        truncated_pending_steps.append((o["step_index"], pending_roles.popleft()))

                # Also capture explicit conversation:// links or conversationId fields in wakeup notifications
                for cid in CONV_ID_KV_RE.findall(raw_blob) + CONV_LINK_RE.findall(raw_blob):
                    sp = _register_conv(cid)
                    if sp is not None:
                        sub_paths[cid.lower()] = sp
    except Exception:
        return []

    if truncated_pending_steps:
        full_blobs = _load_full_steps_if_needed(transcript_path, {idx for idx, _ in truncated_pending_steps})
        for idx, label in truncated_pending_steps:
            blob = full_blobs.get(idx, "")
            if not blob:
                continue
            cids = CONV_ID_KV_RE.findall(blob) or CONV_LINK_RE.findall(blob) or UUID_RE.findall(blob)
            for cid in cids:
                sp = _register_conv(cid, preferred_label=label)
                if sp is not None:
                    sub_paths[cid.lower()] = sp
                    break

    return [(cid, f"{role_by_conv[cid]} ({cid[:8]})", sub_paths[cid]) for cid in ordered_convs if cid in sub_paths]


def discover_antigravity_subagents(main_path: str) -> list[tuple[str, str]]:
    """Discover all sub-agent transcripts (recursively) spawned or messaged from `main_path`.

    Returns `[(agent_label, sub_transcript_path), ...]` in discovery order without duplicates.
    """
    if not main_path or not os.path.isfile(main_path):
        return []
    root_t = pathlib.Path(main_path).resolve()
    brain_root = _resolve_brain_root(root_t)
    if brain_root is None or not brain_root.is_dir():
        return []

    visited: set[pathlib.Path] = {root_t}
    queue: collections.deque[pathlib.Path] = collections.deque([root_t])
    discovered: list[tuple[str, str]] = []

    while queue:
        cur = queue.popleft()
        for _, label, sub_t in _scan_single_antigravity_transcript(cur, brain_root):
            resolved = sub_t.resolve()
            if resolved in visited:
                continue
            visited.add(resolved)
            discovered.append((label, str(sub_t)))
            queue.append(resolved)

    return discovered
