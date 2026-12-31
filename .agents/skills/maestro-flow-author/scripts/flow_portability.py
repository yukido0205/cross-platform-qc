"""Line-based checks for validate-flow.py that need no YAML parser.

- `runflow_targets`: every `runFlow` file reference (inline, `{ file: }` and block form), so the
  validator can flag a `../_shared/_x.yaml` that does not exist before the flow ever runs.
- `account_portability_warnings`: selector text that looks tied to one account (email, phone), which
  breaks the flow on another simulator or QA account.

Stdlib only.
"""
import re
from typing import Optional

EMAIL_LITERAL = re.compile(r"[A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})")
PHONE_LITERAL = re.compile(r"(?<!\w)(?:\+?\d[\d\s().-]{7,}\d)(?!\w)")
UUID_LITERAL = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)
RECORD_ID_LITERAL = re.compile(
    r"(?<!\w)(?:#\d{5,}|(?:ORD|INV|TXN|TRX|PAY|REQ|USR|ACC|BK|JOB|ID)[-_]\d{4,})(?!\w)",
    re.IGNORECASE,
)
LONG_NUMERIC_ID = re.compile(r"(?<!\w)\d{7,}(?!\w)")
REGEX_HINT = re.compile(r"(\.\*|\.\+|\\d|\\w|\\s|\[[^\]]+\]|\^|\$)")
SAFE_EMAIL_DOMAINS = {"example.com", "example.org", "example.net", "test.local"}
LIST_CMD = re.compile(r"^(\s*)-\s*([A-Za-z0-9_]+)\s*:(.*)$")
TEXT_KEY = re.compile(r"^(\s*)text\s*:(.*)$")
# Typed or printed values, not selectors: a test account email typed into a field is fine.
NON_SELECTOR_COMMANDS = {"inputText", "echo", "eraseText", "setLocation", "evalScript"}
SELECTOR_SHORTHAND_COMMANDS = {"assertVisible", "assertNotVisible", "tapOn", "longPressOn", "doubleTapOn"}
PORTABILITY_HINT = (
    "Prefer structural `id` + `index: 0`, `copyTextFrom` + `${maestro.copiedText}`, a regex, "
    "or `${ENV_VAR}` so the flow runs on any QA account or simulator."
)


def strip_yaml_comment(raw: str) -> str:
    """Drops an unquoted `# comment` and surrounding quotes/whitespace from a scalar."""
    in_single = in_double = escaped = False
    out = []
    for ch in raw:
        if escaped:
            out.append(ch)
            escaped = False
            continue
        if ch == "\\" and in_double:
            out.append(ch)
            escaped = True
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "#" and not in_single and not in_double:
            break
        out.append(ch)
    cleaned = "".join(out).strip()
    if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in ("'", '"'):
        return cleaned[1:-1].strip()
    return cleaned


def _block_target(lines: list, start: int, base_indent: int) -> tuple:
    """Reads `file:` / `optional:` from a `- runFlow:` block. Returns (target, optional, next_index)."""
    target, optional, child_indent = "", False, None
    j = start
    while j < len(lines):
        sub = lines[j]
        stripped = sub.strip()
        if not stripped or stripped.startswith("#"):
            j += 1
            continue
        indent = len(sub) - len(sub.lstrip(" "))
        if indent <= base_indent:
            break
        if child_indent is None:
            child_indent = indent
        if indent == child_indent:
            key, _, val = stripped.partition(":")
            if key == "file":
                target = strip_yaml_comment(val)
            elif key == "optional":
                optional = strip_yaml_comment(val).lower() == "true"
        j += 1
    return target, optional, j


def runflow_targets(content: str) -> list:
    """(target_path, is_optional) for every `runFlow` that references a file."""
    results = []
    lines = content.splitlines()
    i = 0
    while i < len(lines):
        m = re.match(r"^(\s*)-\s*runFlow\s*:(.*)$", lines[i])
        if not m:
            i += 1
            continue
        rest = strip_yaml_comment(m.group(2))
        if rest.startswith("{"):
            file_m = re.search(r"\bfile\s*:\s*([^,}]+)", rest)
            opt_m = re.search(r"\boptional\s*:\s*(true|false)\b", rest, re.IGNORECASE)
            target = strip_yaml_comment(file_m.group(1)) if file_m else ""
            if target:
                results.append((target, bool(opt_m and opt_m.group(1).lower() == "true")))
            i += 1
        elif rest:
            results.append((rest, False))
            i += 1
        else:
            # Block form; a block with only `when:` + `commands:` has no file and is skipped.
            target, optional, i = _block_target(lines, i + 1, len(m.group(1)))
            if target:
                results.append((target, optional))
    return results


def _account_literal(value: str) -> Optional[str]:
    """A short reason when a selector value looks hardcoded to one account, else None."""
    if not value or "${" in value or ("<" in value and ">" in value) or REGEX_HINT.search(value):
        return None
    email_m = EMAIL_LITERAL.search(value)
    if email_m and email_m.group(1).lower() not in SAFE_EMAIL_DOMAINS:
        return f"hardcoded email '{email_m.group(0)}'"
    uuid_m = UUID_LITERAL.search(value)
    if uuid_m:
        return f"hardcoded UUID '{uuid_m.group(0)}'"
    rec_m = RECORD_ID_LITERAL.search(value)
    if rec_m:
        return f"hardcoded record ID '{rec_m.group(0)}'"
    for phone_m in PHONE_LITERAL.finditer(value):
        candidate = phone_m.group(0).strip()
        if ":" in candidate or candidate.count(".") >= 2:  # times, version strings
            continue
        if 9 <= len(re.sub(r"\D", "", candidate)) <= 15:
            return f"hardcoded phone-like literal '{candidate}'"
    num_id_m = LONG_NUMERIC_ID.search(value)
    if num_id_m:
        return f"hardcoded numeric record ID '{num_id_m.group(0)}'"
    return None


def account_portability_warnings(content: str) -> list:
    """Warns once per distinct literal found in a selector in the flow body (after `---`)."""
    lines = content.splitlines()
    in_body = not any(line.strip() == "---" for line in lines)
    current_cmd, cmd_indent = "", -1
    warnings, seen = [], set()

    def check(line_no: int, value: str) -> None:
        reason = _account_literal(value)
        if reason and reason not in seen:
            seen.add(reason)
            warnings.append(f"Line {line_no}: selector uses {reason}. {PORTABILITY_HINT}")

    for line_no, line in enumerate(lines, start=1):
        stripped = line.strip()
        if not in_body:
            in_body = stripped == "---"
            continue
        if not stripped or stripped.startswith("#"):
            continue
        cmd_m = LIST_CMD.match(line)
        if cmd_m:
            current_cmd, cmd_indent = cmd_m.group(2), len(cmd_m.group(1))
            raw_val = strip_yaml_comment(cmd_m.group(3))
            if current_cmd in SELECTOR_SHORTHAND_COMMANDS and raw_val and not raw_val.startswith("{"):
                check(line_no, raw_val)
            elif raw_val.startswith("{") and current_cmd not in NON_SELECTOR_COMMANDS:
                text_m = re.search(r"\btext\s*:\s*([^,}]+)", raw_val)
                if text_m:
                    check(line_no, strip_yaml_comment(text_m.group(1)))
            continue
        if len(line) - len(line.lstrip(" ")) <= cmd_indent:
            current_cmd, cmd_indent = "", -1
        if current_cmd in NON_SELECTOR_COMMANDS:
            continue
        text_m = TEXT_KEY.match(line)
        if text_m:
            check(line_no, strip_yaml_comment(text_m.group(2)))
    return warnings
