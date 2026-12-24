#!/usr/bin/env python3
"""Zero-dependency BDD (.feature) and Markdown (QC-TEST-PLAN.md) spec parser.

Provides a single unified TestCaseSpec model for:
- build_parity_matrix.py (PARITY-MATRIX.md + LIVING-DOCS.md + ISSUE stubs)
- validate_feature.py (Gherkin structure, immutable @TC-XX, and black-box hygiene)
- maestro/common/run_suite.py (--tag filtering on .feature specs)
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

TC_HEADER_RE = re.compile(r"^###\s+(TC-\d+)(?::\s*(.+))?$", re.MULTILINE)
TC_TAG_RE = re.compile(r"^@?(TC-\d+)$", re.IGNORECASE)
TAG_TOKEN_RE = re.compile(r"@[^\s@]+")
STEP_RE = re.compile(r"^(Given|When|Then|And|But|\*)\s+(.+)$")
PRD_PREFIX_RE = re.compile(r"^\[PRD\]\s*", re.IGNORECASE)
FIGMA_PREFIX_RE = re.compile(r"^\[Figma\]\s*", re.IGNORECASE)
PLACEHOLDER_RE = re.compile(r"<([^<>]+)>")


@dataclass
class TestCaseSpec:
    tc_id: str
    title: str
    precondition: str
    steps: List[str]
    expected_prd: str
    expected_figma: str
    feature_name: str = ""
    rule_name: str = ""
    tags: List[str] = field(default_factory=list)
    background: List[str] = field(default_factory=list)
    gherkin_steps: List[Tuple[str, str]] = field(default_factory=list)
    source_line: int = 0


@dataclass
class SpecDocument:
    source_path: Path
    source_format: str  # "gherkin" | "markdown"
    feature_name: str
    description: List[str]
    feature_tags: List[str]
    background_steps: List[Tuple[str, str]]
    specs: List[TestCaseSpec]


def _dedupe_tags(*tag_lists: List[str]) -> List[str]:
    seen: set[str] = set()
    out: List[str] = []
    for tags in tag_lists:
        for tag in tags:
            key = tag.lower()
            if key not in seen:
                seen.add(key)
                out.append(tag)
    return out


def extract_tc_id_from_tags(tags: List[str]) -> Optional[str]:
    for tag in tags:
        m = TC_TAG_RE.match(tag.strip())
        if m:
            return m.group(1).upper()
    return None


def _parse_table_row(line: str) -> List[str]:
    stripped = line.strip()
    if stripped.startswith("|"):
        stripped = stripped[1:]
    if stripped.endswith("|"):
        stripped = stripped[:-1]
    return [cell.strip() for cell in stripped.split("|")]


def _substitute_placeholders(text: str, row_map: Dict[str, str]) -> str:
    def _repl(match: re.Match[str]) -> str:
        key = match.group(1).strip()
        if key in row_map:
            return row_map[key]
        lower_map = {k.lower(): v for k, v in row_map.items()}
        return lower_map.get(key.lower(), match.group(0))

    return PLACEHOLDER_RE.sub(_repl, text)


def _classify_gherkin_steps(
    background_steps: List[Tuple[str, str]],
    scenario_steps: List[Tuple[str, str]],
) -> Tuple[str, List[str], str, str]:
    preconditions: List[str] = []
    when_steps: List[str] = []
    prd_expected: List[str] = []
    figma_expected: List[str] = []

    for kw, text in background_steps:
        preconditions.append(text)

    current_section = "given"
    for kw, text in scenario_steps:
        if kw == "Given":
            current_section = "given"
        elif kw == "When":
            current_section = "when"
        elif kw == "Then":
            current_section = "then"
        # And / But / * inherit current_section

        if current_section == "given":
            preconditions.append(text)
        elif current_section == "when":
            when_steps.append(text)
        elif current_section == "then":
            if FIGMA_PREFIX_RE.match(text):
                figma_expected.append(FIGMA_PREFIX_RE.sub("", text).strip())
            elif PRD_PREFIX_RE.match(text):
                prd_expected.append(PRD_PREFIX_RE.sub("", text).strip())
            else:
                prd_expected.append(text)

    return (
        "; ".join(preconditions),
        when_steps,
        " ".join(prd_expected),
        " ".join(figma_expected),
    )


def _finalize_scenario(
    *,
    kind: str,
    title: str,
    source_line: int,
    feature_name: str,
    rule_name: str,
    tags: List[str],
    background_steps: List[Tuple[str, str]],
    steps: List[Tuple[str, str]],
    examples_blocks: List[Tuple[List[str], List[str], List[Tuple[int, List[str]]]]],
) -> List[TestCaseSpec]:
    if kind == "scenario":
        tc_id = extract_tc_id_from_tags(tags) or ""
        precond, when_steps, exp_prd, exp_figma = _classify_gherkin_steps(
            background_steps, steps
        )
        return [
            TestCaseSpec(
                tc_id=tc_id,
                title=title,
                precondition=precond,
                steps=when_steps,
                expected_prd=exp_prd,
                expected_figma=exp_figma,
                feature_name=feature_name,
                rule_name=rule_name,
                tags=tags,
                background=[t for _, t in background_steps],
                gherkin_steps=list(steps),
                source_line=source_line,
            )
        ]

    # Scenario Outline
    expanded: List[TestCaseSpec] = []
    if not examples_blocks:
        tc_id = extract_tc_id_from_tags(tags) or ""
        precond, when_steps, exp_prd, exp_figma = _classify_gherkin_steps(
            background_steps, steps
        )
        expanded.append(
            TestCaseSpec(
                tc_id=tc_id,
                title=title,
                precondition=precond,
                steps=when_steps,
                expected_prd=exp_prd,
                expected_figma=exp_figma,
                feature_name=feature_name,
                rule_name=rule_name,
                tags=tags,
                background=[t for _, t in background_steps],
                gherkin_steps=list(steps),
                source_line=source_line,
            )
        )
        return expanded

    for ex_tags, headers, rows in examples_blocks:
        tc_col_idx: Optional[int] = None
        for idx, h in enumerate(headers):
            if h.strip().lower() in {"tc_id", "tc-id", "tcid"}:
                tc_col_idx = idx
                break

        for row_num, (row_line, cells) in enumerate(rows, start=1):
            row_map = {
                headers[i]: (cells[i] if i < len(cells) else "")
                for i in range(len(headers))
            }
            sub_title = _substitute_placeholders(title, row_map)
            if sub_title == title:
                non_tc_vals = [
                    v
                    for k, v in row_map.items()
                    if k.strip().lower() not in {"tc_id", "tc-id", "tcid"} and v
                ]
                if non_tc_vals:
                    sub_title = f"{title} ({', '.join(non_tc_vals[:2])})"

            sub_bg = [
                (kw, _substitute_placeholders(text, row_map))
                for kw, text in background_steps
            ]
            sub_steps = [
                (kw, _substitute_placeholders(text, row_map))
                for kw, text in steps
            ]

            row_tags = _dedupe_tags(tags, ex_tags)
            tc_id = ""
            if tc_col_idx is not None and tc_col_idx < len(cells):
                raw_tc = cells[tc_col_idx].strip()
                m = TC_TAG_RE.match(raw_tc)
                base_non_tc = [t for t in row_tags if not TC_TAG_RE.match(t.strip())]
                if m:
                    tc_id = m.group(1).upper()
                    row_tags = _dedupe_tags([f"@{tc_id}"], base_non_tc)
                else:
                    tc_id = raw_tc.upper()
                    row_tags = base_non_tc
            else:
                base_tc = extract_tc_id_from_tags(row_tags)
                if base_tc:
                    tc_id = f"{base_tc}-{row_num}"

            precond, when_steps, exp_prd, exp_figma = _classify_gherkin_steps(
                sub_bg, sub_steps
            )
            expanded.append(
                TestCaseSpec(
                    tc_id=tc_id,
                    title=sub_title,
                    precondition=precond,
                    steps=when_steps,
                    expected_prd=exp_prd,
                    expected_figma=exp_figma,
                    feature_name=feature_name,
                    rule_name=rule_name,
                    tags=row_tags,
                    background=[t for _, t in sub_bg],
                    gherkin_steps=sub_steps,
                    source_line=row_line,
                )
            )
    return expanded


def parse_feature_document(
    feature_path: Path, *, strict_ids: bool = True
) -> SpecDocument:
    raw_lines = feature_path.read_text(encoding="utf-8").splitlines()

    feature_name = ""
    feature_desc: List[str] = []
    feature_tags: List[str] = []
    feature_bg: List[Tuple[str, str]] = []

    rule_name = ""
    rule_tags: List[str] = []
    rule_bg: List[Tuple[str, str]] = []

    pending_tags: List[str] = []
    specs: List[TestCaseSpec] = []

    # State machine
    # section: "header" | "feature_desc" | "background" | "rule_desc" | "scenario" | "examples"
    section = "header"
    bg_scope = "feature"
    cur_kind = ""  # "scenario" | "outline"
    cur_title = ""
    cur_line = 0
    cur_tags: List[str] = []
    cur_bg: List[Tuple[str, str]] = []
    cur_steps: List[Tuple[str, str]] = []
    cur_examples: List[Tuple[List[str], List[str], List[Tuple[int, List[str]]]]] = []
    cur_ex_tags: List[str] = []
    cur_ex_headers: Optional[List[str]] = None
    cur_ex_rows: List[Tuple[int, List[str]]] = []
    in_docstring = False
    docstring_delim = ""

    def flush_examples() -> None:
        nonlocal cur_ex_headers, cur_ex_rows, cur_ex_tags
        if cur_ex_headers is not None:
            cur_examples.append((list(cur_ex_tags), list(cur_ex_headers), list(cur_ex_rows)))
        cur_ex_headers = None
        cur_ex_rows = []
        cur_ex_tags = []

    def flush_scenario() -> None:
        nonlocal cur_kind, cur_title, cur_line, cur_tags, cur_bg, cur_steps, cur_examples
        flush_examples()
        if cur_kind:
            specs.extend(
                _finalize_scenario(
                    kind=cur_kind,
                    title=cur_title,
                    source_line=cur_line,
                    feature_name=feature_name,
                    rule_name=rule_name,
                    tags=cur_tags,
                    background_steps=cur_bg,
                    steps=cur_steps,
                    examples_blocks=cur_examples,
                )
            )
        cur_kind = ""
        cur_title = ""
        cur_line = 0
        cur_tags = []
        cur_bg = []
        cur_steps = []
        cur_examples = []

    for line_no, raw in enumerate(raw_lines, start=1):
        stripped = raw.strip()

        if in_docstring:
            if stripped.startswith(docstring_delim):
                in_docstring = False
            elif cur_steps:
                kw, prev = cur_steps[-1]
                cur_steps[-1] = (kw, f"{prev} {stripped}".strip())
            continue

        if not stripped or stripped.startswith("#"):
            continue

        if stripped.startswith('"""') or stripped.startswith("```"):
            in_docstring = True
            docstring_delim = stripped[:3]
            continue

        if stripped.startswith("@"):
            pending_tags.extend(TAG_TOKEN_RE.findall(stripped))
            continue

        if stripped.startswith("Feature:"):
            flush_scenario()
            feature_name = stripped[len("Feature:") :].strip()
            feature_tags = list(pending_tags)
            pending_tags = []
            section = "feature_desc"
            continue

        if stripped.startswith("Rule:"):
            flush_scenario()
            rule_name = stripped[len("Rule:") :].strip()
            rule_tags = list(pending_tags)
            rule_bg = []
            pending_tags = []
            section = "rule_desc"
            continue

        if stripped.startswith("Background:"):
            flush_scenario()
            pending_tags = []
            section = "background"
            bg_scope = "rule" if rule_name else "feature"
            continue

        if stripped.startswith("Scenario Outline:") or stripped.startswith("Scenario Template:"):
            flush_scenario()
            prefix = "Scenario Outline:" if stripped.startswith("Scenario Outline:") else "Scenario Template:"
            cur_kind = "outline"
            cur_title = stripped[len(prefix) :].strip()
            cur_line = line_no
            cur_tags = _dedupe_tags(feature_tags, rule_tags, pending_tags)
            cur_bg = list(feature_bg) + list(rule_bg)
            pending_tags = []
            section = "scenario"
            continue

        if stripped.startswith("Scenario:") or stripped.startswith("Example:"):
            flush_scenario()
            prefix = "Scenario:" if stripped.startswith("Scenario:") else "Example:"
            cur_kind = "scenario"
            cur_title = stripped[len(prefix) :].strip()
            cur_line = line_no
            cur_tags = _dedupe_tags(feature_tags, rule_tags, pending_tags)
            cur_bg = list(feature_bg) + list(rule_bg)
            pending_tags = []
            section = "scenario"
            continue

        if stripped.startswith("Examples:") or stripped.startswith("Scenarios:"):
            flush_examples()
            cur_ex_tags = list(pending_tags)
            pending_tags = []
            section = "examples"
            continue

        if section == "examples" and stripped.startswith("|"):
            cells = _parse_table_row(stripped)
            if cur_ex_headers is None:
                cur_ex_headers = cells
            else:
                cur_ex_rows.append((line_no, cells))
            continue

        step_match = STEP_RE.match(stripped)
        if step_match:
            kw, text = step_match.group(1), step_match.group(2).strip()
            if section == "background":
                if bg_scope == "rule":
                    rule_bg.append((kw, text))
                else:
                    feature_bg.append((kw, text))
            elif section == "scenario":
                cur_steps.append((kw, text))
            continue

        if section == "scenario" and stripped.startswith("|") and cur_steps:
            # Inline step data table: append compact representation to previous step
            kw, prev = cur_steps[-1]
            cur_steps[-1] = (kw, f"{prev} {' | '.join(_parse_table_row(stripped))}")
            continue

        if section == "feature_desc":
            feature_desc.append(stripped)

    flush_scenario()

    if strict_ids:
        if not specs:
            raise ValueError(f"No Scenarios found in Gherkin feature file: {feature_path}")
        seen: set[str] = set()
        for spec in specs:
            if not spec.tc_id or not TC_TAG_RE.match(spec.tc_id):
                raise ValueError(
                    f"Scenario '{spec.title}' (line {spec.source_line}) is missing a valid @TC-XX tag or tc_id column in {feature_path}"
                )
            if spec.tc_id in seen:
                raise ValueError(f"Duplicate {spec.tc_id} in feature file: {feature_path}")
            seen.add(spec.tc_id)

    return SpecDocument(
        source_path=feature_path,
        source_format="gherkin",
        feature_name=feature_name or feature_path.stem,
        description=feature_desc,
        feature_tags=feature_tags,
        background_steps=feature_bg,
        specs=specs,
    )


def _extract_md_section_lines(block: str, heading: str) -> List[str]:
    pattern = re.compile(
        rf"-\s+\*\*{re.escape(heading)}\*\*:\s*(.*?)(?=\n-\s+\*\*|\Z)",
        re.DOTALL,
    )
    match = pattern.search(block)
    if not match:
        return []
    result: List[str] = []
    for raw_line in match.group(1).strip().splitlines():
        cleaned = re.sub(r"^(?:[-*]|\d+\.)\s+", "", raw_line.strip()).strip()
        if cleaned:
            result.append(cleaned)
    return result


def _extract_md_section_bullet(block: str, heading: str) -> str:
    return " ".join(_extract_md_section_lines(block, heading))


def parse_markdown_document(plan_path: Path) -> SpecDocument:
    content = plan_path.read_text(encoding="utf-8")
    matches = list(TC_HEADER_RE.finditer(content))
    specs: List[TestCaseSpec] = []
    seen: set[str] = set()

    title_match = re.search(r"^#\s+(.+)$", content, re.MULTILINE)
    feature_name = title_match.group(1).strip() if title_match else plan_path.parent.name

    for idx, match in enumerate(matches):
        tc_id = match.group(1).strip().upper()
        if tc_id in seen:
            raise ValueError(f"Duplicate {tc_id} in Master Test Plan: {plan_path}")
        seen.add(tc_id)

        title = (match.group(2) or tc_id).strip()
        start = match.end()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(content)
        block = content[start:end]
        line_no = content[: match.start()].count("\n") + 1

        specs.append(
            TestCaseSpec(
                tc_id=tc_id,
                title=title,
                precondition=_extract_md_section_bullet(block, "Precondition"),
                steps=_extract_md_section_lines(block, "Steps"),
                expected_prd=_extract_md_section_bullet(block, "Expected Behavior (PRD)"),
                expected_figma=_extract_md_section_bullet(block, "Expected UI/Copy (Figma)"),
                feature_name=feature_name,
                source_line=line_no,
            )
        )

    if not specs:
        raise ValueError(f"No '### TC-XX: ...' test cases found in {plan_path}")

    return SpecDocument(
        source_path=plan_path,
        source_format="markdown",
        feature_name=feature_name,
        description=[],
        feature_tags=[],
        background_steps=[],
        specs=specs,
    )


def parse_spec_document(spec_path: Path, *, strict_ids: bool = True) -> SpecDocument:
    suffix = spec_path.suffix.lower()
    if suffix == ".feature":
        return parse_feature_document(spec_path, strict_ids=strict_ids)
    return parse_markdown_document(spec_path)


def parse_spec(spec_path: Path) -> List[TestCaseSpec]:
    return parse_spec_document(spec_path, strict_ids=True).specs


def filter_tc_ids_by_tags(spec_path: Path, required_tags: List[str]) -> List[str]:
    """Return TC IDs whose tags match ALL normalized required_tags (case-insensitive)."""
    doc = parse_spec_document(spec_path, strict_ids=True)
    normalized = [
        t.strip().lower() if t.strip().startswith("@") else f"@{t.strip().lower()}"
        for t in required_tags
        if t.strip()
    ]
    if not normalized:
        return [s.tc_id for s in doc.specs]

    matched: List[str] = []
    for spec in doc.specs:
        spec_tags = {t.lower() for t in spec.tags}
        if all(req in spec_tags for req in normalized):
            matched.append(spec.tc_id)
    return matched
