"""AC code, title, step title and tags for one Maestro flow, read from its path and header.

Title precedence: YAML `name:` (what Maestro itself reports) > `# AC-n: …` / `# Title:` comment >
the file slug > any other header comment. Metadata comments (`# Precondition:`, `# Target App:`,
`# Account Requirement:` …) are never used as a title.
"""
import os
import re
from pathlib import Path

METADATA_COMMENT_RE = re.compile(
    r"^(?:preconditions?|target\s*app|appid|account\s*requirements?|source|setup|requires|needs|note"
    r"|prd|author|helper|see|ref)\s*:",
    re.IGNORECASE,
)
AC_PREFIX_RE = re.compile(r"^((?:AC|TC|BV|R)[-_]?\d+)\s*(?:[:—\-]+\s*|\s+)(.+)$", re.IGNORECASE)


def format_semantic_name(raw_name):
    """Converts a kebab-case or snake_case name into a clean title."""
    return raw_name.replace("-", " ").replace("_", " ").strip().title()


def yaml_frontmatter_name(lines):
    """The `name:` scalar of the config section (before the first `---`), unquoted; "" if none."""
    for idx, raw_line in enumerate(lines):
        stripped = raw_line.strip()
        if stripped == "---":
            if idx == 0:
                continue
            break
        if not stripped or stripped.startswith("#"):
            continue
        m_name = re.match(r"^name\s*:\s*(.+?)\s*$", raw_line)  # top level only, not a nested key
        if not m_name:
            continue
        val = m_name.group(1).strip()
        if val[0] in ('"', "'"):
            quote = val[0]
            end_q = val.find(quote, 1)
            while end_q > 0 and quote == '"' and val[end_q - 1] == "\\":
                end_q = val.find(quote, end_q + 1)
            return val[1:end_q].strip() if end_q > 1 else val.strip(quote).strip()
        return re.sub(r"\s+#.*$", "", val).strip()
    return ""


def _step_from_path(yaml_path):
    """Semantic step / category from the folder hierarchy."""
    step_title = ""
    for part in Path(yaml_path).parts[:-1]:
        if part in (".maestro", "plans", "regression", "e2e-runs", "debug"):
            if part == "regression":
                step_title = "Regression Suite"
            continue
        m_num_sem = re.match(r"^(\d{2})[-_](.+)$", part)  # 03-checkout-payment
        if m_num_sem:
            return f"{m_num_sem.group(1)}: {format_semantic_name(m_num_sem.group(2))}"
        m_prefix = re.match(r"^(slice|step|fix)[-_]?(\d+)[-_]?(.*)$", part, re.IGNORECASE)
        if m_prefix:
            p_type, p_num = m_prefix.group(1).capitalize(), m_prefix.group(2)
            p_name = format_semantic_name(m_prefix.group(3))
            return f"{p_type} {p_num}: {p_name}" if p_name else f"{p_type} {p_num}"
        m_legacy_multi = re.match(r"^s(\d+)s(\d+)$", part, re.IGNORECASE)
        if m_legacy_multi:
            return f"Slice {m_legacy_multi.group(1)}-{m_legacy_multi.group(2)}"
        m_legacy_s = re.match(r"^s(\d+)$", part, re.IGNORECASE)
        if m_legacy_s:
            return f"Slice {int(m_legacy_s.group(1)):02d}"
        m_legacy_f = re.match(r"^f(\d+)$", part, re.IGNORECASE)
        if m_legacy_f:
            return f"Fix {int(m_legacy_f.group(1)):02d}"
        if not re.match(r"^[A-Z]+-\d+$", part, re.IGNORECASE) and not part.startswith("26"):
            step_title = format_semantic_name(part)
    return step_title


def parse_flow_metadata(yaml_path):
    """Returns {ac, title, step_title, tags, path} for semantic (03-x/ac-01-y.yaml) or legacy names."""
    base = os.path.basename(yaml_path)
    m_file = re.match(r"^((?:ac|tc|bv|r|smoke|test)[-_]?\d+)[-_]?(.*)\.(?:yaml|yml)$", base, re.IGNORECASE)
    fallback_title = ""
    if m_file:
        ac_code = m_file.group(1).upper().replace("_", "-")
        if m_file.group(2):
            fallback_title = format_semantic_name(m_file.group(2))
    else:
        ac_code = os.path.splitext(base)[0]
    step_title = _step_from_path(yaml_path)
    tags = []

    try:
        with open(yaml_path, "r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()[:40]
    except Exception:
        lines = []

    explicit_title = comment_title = ""
    for line in lines:
        line_clean = line.strip()
        if line_clean == "---":
            break  # comments below the header describe steps, not the flow
        if not line_clean.startswith("#"):
            continue
        comment = line_clean.lstrip("#").strip()
        tags.extend(re.findall(r"@[\w-]+", comment))

        m_step = re.search(r"(?:[A-Z]+-\d+\s+)?(?:step\s*(\d+)[:—\-]\s*(.+)|step[:—\-]\s*(.+))", comment, re.IGNORECASE)
        if m_step:
            if m_step.group(1) and m_step.group(2):
                step_title = f"Step {m_step.group(1)}: {m_step.group(2).strip()}"
            elif m_step.group(3):
                step_title = m_step.group(3).strip()
            continue

        # # AC-1: Title · # R-1: Title · # PROJ-123 AC-1 — Title
        ac_match = re.search(r"((?:AC|TC|BV|R)-\d+)\s*(?:\([^)]*\))?\s*[:—\-]\s*(.+)", comment, re.IGNORECASE)
        if ac_match:
            ac_code = ac_match.group(1).upper()
            explicit_title = explicit_title or ac_match.group(2).strip()
            continue
        if comment.lower().startswith("title:"):
            explicit_title = explicit_title or comment[6:].strip()
            continue
        if (not comment_title and len(comment) > 3 and not comment.startswith("@")
                and not comment.lower().startswith("step") and not METADATA_COMMENT_RE.match(comment)
                and not re.match(r"^[a-z]+-\d+", comment.lower())):
            comment_title = comment

    yaml_name = yaml_frontmatter_name(lines)
    if yaml_name:
        m_yn = AC_PREFIX_RE.match(yaml_name)
        title = m_yn.group(2).strip() if m_yn else yaml_name
    else:
        title = explicit_title or fallback_title or comment_title or base

    return {"ac": ac_code, "title": title, "step_title": step_title, "tags": tags, "path": yaml_path}
