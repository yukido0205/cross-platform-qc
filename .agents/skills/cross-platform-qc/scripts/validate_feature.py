#!/usr/bin/env python3
"""Static BDD linter for Gherkin .feature specifications in cross-platform-qc.

Validates:
- Valid Feature / Scenario structure (Given / When / Then)
- Unique, sequential immutable @TC-01..@TC-N IDs (including Scenario Outline Examples `tc_id` column)
- Required execution mode tags (@E2E-Real | @E2E-Fault | @E2E-Stress | @Unit-Test-Delegated)
- Priority tags (@P0..@P3) and [Figma] UI/copy expectations on @E2E-Real scenarios
- Strict black-box hygiene (warns on white-box/implementation leakage in steps)
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import List, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from bdd_parser import TC_TAG_RE, parse_feature_document

VALID_MODE_TAGS = {
    "@e2e-real",
    "@e2e-fault",
    "@e2e-stress",
    "@unit-test-delegated",
}
PRIORITY_TAG_RE = re.compile(r"^@P[0-3]$", re.IGNORECASE)

# Patterns that indicate white-box / implementation leakage inside black-box Gherkin steps
LEAKAGE_PATTERNS: List[Tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b(ViewModel|Fragment|Activity|UIViewController|SwiftUI|Composable)\b"), "mobile code symbol"),
    (re.compile(r"\b(resource-id|accessibilityIdentifier|testTag|contentDescription)\b", re.IGNORECASE), "internal view ID"),
    (re.compile(r"\b(SELECT|INSERT\s+INTO|UPDATE\s+\w+\s+SET|DELETE\s+FROM)\b"), "SQL statement"),
    (re.compile(r"\b(GET|POST|PUT|PATCH|DELETE)\s+/api/"), "raw HTTP endpoint"),
    (re.compile(r"https?://"), "hardcoded URL"),
    (re.compile(r"\b[xy]\s*=\s*\d+\b|\b\d+px\b", re.IGNORECASE), "raw pixel/coordinate reference"),
]


def lint_feature(feature_path: Path) -> Tuple[List[str], List[str], int]:
    errors: List[str] = []
    warnings: List[str] = []

    if not feature_path.is_file():
        return [f"File not found: {feature_path}"], [], 0
    if feature_path.suffix.lower() != ".feature":
        errors.append(f"Expected a .feature file, got: {feature_path.name}")

    doc = parse_feature_document(feature_path, strict_ids=False)

    if not doc.feature_name or doc.feature_name == feature_path.stem:
        raw_text = feature_path.read_text(encoding="utf-8")
        if not re.search(r"^\s*Feature:\s*\S+", raw_text, re.MULTILINE):
            errors.append("Missing 'Feature: <Title>' header.")

    if not doc.specs:
        errors.append("No 'Scenario:' or 'Scenario Outline:' found.")
        return errors, warnings, 0

    seen_ids: dict[str, int] = {}
    numeric_ids: List[int] = []

    for spec in doc.specs:
        loc = f"line {spec.source_line}"
        label = f"{spec.tc_id or '<no-TC-ID>'} ({spec.title}, {loc})"

        # 1. Immutable TC-XX ID check
        if not spec.tc_id or not TC_TAG_RE.match(spec.tc_id):
            errors.append(
                f"[{label}] Missing valid @TC-XX tag (or valid 'tc_id' column in Scenario Outline Examples)."
            )
        else:
            if spec.tc_id in seen_ids:
                errors.append(
                    f"[{label}] Duplicate {spec.tc_id} (first defined at line {seen_ids[spec.tc_id]})."
                )
            else:
                seen_ids[spec.tc_id] = spec.source_line
                numeric_ids.append(int(spec.tc_id.split("-")[1]))

        # 2. Execution mode tag check
        lower_tags = {t.lower() for t in spec.tags}
        mode_matches = lower_tags & VALID_MODE_TAGS
        if not mode_matches:
            errors.append(
                f"[{label}] Missing execution mode tag (one of @E2E-Real, @E2E-Fault, @E2E-Stress, @Unit-Test-Delegated)."
            )
        elif len(mode_matches) > 1:
            warnings.append(
                f"[{label}] Multiple execution mode tags found: {', '.join(sorted(mode_matches))}."
            )

        # 3. Priority tag check
        if not any(PRIORITY_TAG_RE.match(t) for t in spec.tags):
            warnings.append(f"[{label}] Missing priority tag (@P0, @P1, @P2, or @P3).")

        # 4. Step structure check (When + Then)
        has_when = bool(spec.steps)
        has_then = bool(spec.expected_prd or spec.expected_figma)
        if not has_when:
            errors.append(f"[{label}] Missing 'When' action step.")
        if not has_then:
            errors.append(f"[{label}] Missing 'Then' expected outcome step.")

        # 5. Figma expectation reminder on @E2E-Real
        if "@e2e-real" in lower_tags and not spec.expected_figma:
            warnings.append(
                f"[{label}] @E2E-Real scenario has no '[Figma]' UI/copy assertion in Then/And steps."
            )

        # 6. Black-box hygiene check
        all_step_texts = [(kw, txt) for kw, txt in spec.gherkin_steps]
        for kw, txt in all_step_texts:
            for pattern, kind in LEAKAGE_PATTERNS:
                if pattern.search(txt):
                    warnings.append(
                        f"[{label}] Possible black-box leak ({kind}) in '{kw} {txt}'."
                    )

    # 7. Sequential numbering check (TC-01..TC-N)
    if numeric_ids:
        expected_seq = list(range(1, len(numeric_ids) + 1))
        if sorted(numeric_ids) != expected_seq:
            warnings.append(
                f"TC IDs are not sequential 1..{len(numeric_ids)}: got {sorted(numeric_ids)}."
            )

    return errors, warnings, len(doc.specs)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Validate Gherkin .feature specifications for cross-platform-qc."
    )
    parser.add_argument("feature_files", nargs="+", type=Path, help="Path(s) to .feature file(s)")
    parser.add_argument("--strict", action="store_true", help="Treat warnings as errors")
    args = parser.parse_args()

    exit_code = 0
    for path in args.feature_files:
        resolved = path.resolve()
        errors, warnings, count = lint_feature(resolved)
        status = "OK"
        if errors or (args.strict and warnings):
            status = "FAIL"
            exit_code = 1
        elif warnings:
            status = "WARN"

        print(f"[{status}] {path} ({count} scenario(s), {len(errors)} error(s), {len(warnings)} warning(s))")
        for err in errors:
            print(f"  ERROR: {err}", file=sys.stderr)
        for warn in warnings:
            print(f"  WARN:  {warn}")

    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
