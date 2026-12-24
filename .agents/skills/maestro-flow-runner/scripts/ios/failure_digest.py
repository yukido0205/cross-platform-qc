"""1-read failure digest: debug/digest_<ac>_<ts>.md with LIKELY_CAUSE, Maestro error, flow YAML,
prioritized visible nodes and a filtered unified-log slice, PII-redacted. Never raises."""
import datetime as dt
import os
import re
from pathlib import Path

from failure_triage import SAFE_CLOSE_HINT_RE, SAFE_CLOSE_ID_RE, parse_hierarchy

PII_EMAIL_RE = re.compile(r"\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b")
PII_BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9._~+/=-]{8,}", re.IGNORECASE)
PII_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]*\b")
# ':' in the guards keeps unified-log timestamps ("2026-11-23 10:00:00") from reading as phones.
PII_PHONE_RE = re.compile(r"(?<![\d.:])\+?\(?(?:\d[\s().-]{0,2}){9,14}\d(?![\d.:])")
# `log show --style compact` type column: E = Error, F = Fault.
LOG_INTERESTING_RE = re.compile(r"\s(E|F)\s|error|exception|fatal|crash|assert", re.IGNORECASE)
STOP_TOKENS = {"not", "found", "element", "visible", "timed", "out", "assertion", "failed", "error",
               "text", "true", "false", "id"}


def redact_pii(text: str) -> str:
    if not text:
        return ""
    out = PII_EMAIL_RE.sub("<email>", text)
    out = PII_BEARER_RE.sub(r"\1<redacted>", out)
    out = PII_JWT_RE.sub("<jwt>", out)
    return PII_PHONE_RE.sub("<phone>", out)


def select_nodes(nodes: list[dict], error_summary: str, max_nodes: int = 45) -> list[dict]:
    """Error-matching / close-hint nodes first, then clickables, then the last 12, then the rest."""
    meaningful = [n for n in nodes if n["id"] or n["text"] or n["value"] or n["clickable"]]
    if len(meaningful) <= max_nodes:
        return meaningful
    tokens = {t.lower() for t in re.findall(r"[A-Za-z0-9_./-]{3,}", error_summary or "")} - STOP_TOKENS
    tail_start = len(meaningful) - 12

    def rank(item):
        idx, n = item
        hay = f"{n['id']} {n['text']} {n['value']}".lower()
        if SAFE_CLOSE_HINT_RE.match(n["text"]) or SAFE_CLOSE_ID_RE.search(n["id"]) or any(t in hay for t in tokens):
            return 0
        if n["clickable"]:
            return 1
        return 2 if idx >= tail_start else 3

    chosen = sorted(enumerate(meaningful), key=lambda it: (rank(it), it[0]))[:max_nodes]
    return [n for _, n in sorted(chosen, key=lambda it: it[0])]


def filter_log(log_path: str, max_lines: int = 25) -> list[str]:
    try:
        lines = [l.rstrip() for l in Path(log_path).read_text(encoding="utf-8", errors="ignore").splitlines() if l.strip()]
    except Exception:
        return []
    picked = [l for l in lines if LOG_INTERESTING_RE.search(l)]
    picked = picked[-max_lines:] if picked else lines[-min(10, max_lines):]
    return [redact_pii(l)[:300] for l in picked]


def _flow_snippet(flow_path: str, limit: int = 60) -> str:
    try:
        lines = Path(flow_path).read_text(encoding="utf-8", errors="ignore").splitlines()
    except Exception:
        return "# (unavailable)"
    extra = f"\n# ... ({len(lines) - limit} more lines)" if len(lines) > limit else ""
    return "\n".join(lines[:limit]) + extra


def write_digest(flow_meta: dict, error_summary: str, artifacts: dict, debug_dir: str, likely_cause: str) -> str:
    try:
        os.makedirs(debug_dir, exist_ok=True)
        safe_ac = re.sub(r"[^A-Za-z0-9._-]+", "_", str(flow_meta.get("ac", "flow")))
        path = os.path.join(debug_dir, f"digest_{safe_ac}_{dt.datetime.now().strftime('%H%M%S')}.md")
        nodes = parse_hierarchy(artifacts.get("hierarchy", ""))
        chosen = select_nodes(nodes, error_summary)
        node_lines = [
            f'id={n["id"] or "-"} | text="{redact_pii(n["text"].replace(chr(10), " "))[:60]}" | '
            f'value="{redact_pii(n["value"])[:30]}" | clickable={"Y" if n["clickable"] else "N"} | bounds={n["bounds"]}'
            for n in chosen
        ]
        log_lines = filter_log(artifacts.get("logcat", ""))
        flow_path = flow_meta.get("path", "")
        body = [
            f"# Failure Digest — {flow_meta.get('ac', 'FLOW')}: {flow_meta.get('title', '')}",
            "",
            f"- **Flow:** `{flow_path}`",
            f"- **Likely Cause:** `{likely_cause}`",
            f"- **Failed Command:** `{artifacts.get('failed_command') or 'unknown'}`",
            f"- **Crash report:** `{artifacts.get('crash_report') or 'none'}`",
            f"- **Raw Artifacts:** screenshot=`{artifacts.get('screenshot') or 'none'}`, "
            f"hierarchy=`{artifacts.get('hierarchy') or 'none'}`, log=`{artifacts.get('logcat') or 'none'}`",
            "",
            "## Maestro Error", "```text", redact_pii(error_summary or "Assertion failed or element missing."), "```",
            "",
            "## Flow YAML", "```yaml", _flow_snippet(flow_path), "```",
            "",
            f"## Visible UI Nodes (prioritized: {len(chosen)} of {len(nodes)})", "```text",
            "\n".join(node_lines) or "(no view hierarchy captured)", "```",
            "",
            f"## Filtered Unified Log ({len(log_lines)} lines)", "```text",
            "\n".join(log_lines) or "(no relevant log lines captured)", "```",
            "",
        ]
        Path(path).write_text("\n".join(body), encoding="utf-8")
        return path
    except Exception:
        return ""
