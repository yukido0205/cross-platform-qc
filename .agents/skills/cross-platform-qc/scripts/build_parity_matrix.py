#!/usr/bin/env python3
"""Validate Android & iOS QC results against a Master Test Plan and build PARITY-MATRIX.md."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from bdd_parser import SpecDocument, TestCaseSpec, parse_spec_document

VALID_STATUSES = {"PASS", "FAIL", "BLOCKED"}


@dataclass
class PlatformResult:
    tc_id: str
    status: str
    observed: str
    screenshot: str
    flow: str
    notes: str


def slugify(text: str, max_len: int = 40) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return (slug[:max_len].rstrip("-")) or "issue"


def escape_md(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ").strip()


def parse_master_plan(plan_path: Path) -> List[TestCaseSpec]:
    return parse_spec_document(plan_path, strict_ids=True).specs


def load_platform_results(
    json_path: Path, expected_ids: List[str], workspace_root: Path
) -> Tuple[dict, Dict[str, PlatformResult], List[str]]:
    raw = json.loads(json_path.read_text(encoding="utf-8"))
    errors: List[str] = []
    by_id: Dict[str, PlatformResult] = {}
    platform = raw.get("platform", json_path.parent.name)

    for entry in raw.get("results", []):
        tc_id = str(entry.get("tc_id", "")).strip()
        status = str(entry.get("status", "")).strip().upper()
        observed = str(entry.get("observed", "")).strip()
        screenshot = str(entry.get("screenshot", "")).strip()
        flow = str(entry.get("flow", "")).strip()
        notes = str(entry.get("notes", "")).strip()

        if not tc_id:
            errors.append(f"[{platform}] Entry missing tc_id in {json_path}")
            continue
        if tc_id in by_id:
            errors.append(f"[{platform}] Duplicate entry for {tc_id}")
            continue
        if status not in VALID_STATUSES:
            errors.append(f"[{platform}] {tc_id} has invalid status '{status}'")
        if not observed:
            errors.append(f"[{platform}] {tc_id} is missing 'observed' text")
        if status in {"PASS", "FAIL"}:
            if not screenshot:
                errors.append(f"[{platform}] {tc_id} is missing 'screenshot' path")
            else:
                shot_path = Path(screenshot)
                resolved = shot_path if shot_path.is_absolute() else workspace_root / shot_path
                if not resolved.exists():
                    errors.append(f"[{platform}] {tc_id} screenshot not found: {screenshot}")

        by_id[tc_id] = PlatformResult(
            tc_id=tc_id,
            status=status,
            observed=observed,
            screenshot=screenshot,
            flow=flow,
            notes=notes,
        )

    expected_set = set(expected_ids)
    actual_set = set(by_id.keys())
    for missing in [tc for tc in expected_ids if tc not in actual_set]:
        errors.append(f"[{platform}] Missing result for {missing}")
    for extra in sorted(actual_set - expected_set):
        errors.append(f"[{platform}] Unexpected TC ID not in Master Plan: {extra}")

    return raw, by_id, errors


def classify_case(
    android: Optional[PlatformResult], ios: Optional[PlatformResult]
) -> Tuple[str, str]:
    a_status = android.status if android else "MISSING"
    i_status = ios.status if ios else "MISSING"

    if a_status == "PASS" and i_status == "PASS":
        return "Match (Pending Visual Check)", "None (verify screenshots & copy)"
    if a_status == "FAIL" and i_status == "FAIL":
        return "Both Fail", "Both (Possible BE / Unimplemented)"
    if a_status == "PASS" and i_status == "FAIL":
        return "Platform Divergence", "iOS deviates from PRD/Figma"
    if a_status == "FAIL" and i_status == "PASS":
        return "Platform Divergence", "Android deviates from PRD/Figma"
    if "BLOCKED" in {a_status, i_status}:
        blocked_sides = [
            name for name, st in (("Android", a_status), ("iOS", i_status)) if st == "BLOCKED"
        ]
        return "Blocked", f"{' & '.join(blocked_sides)} blocked"
    return "Incomplete", "Missing platform result"


def rel_link(from_file: Path, target_str: str, workspace_root: Path) -> str:
    if not target_str:
        return "N/A"
    target = Path(target_str)
    resolved = target if target.is_absolute() else workspace_root / target
    return Path(os.path.relpath(resolved, from_file.parent)).as_posix()


def load_token_usage(token_dir: Optional[Path]) -> Dict[str, dict]:
    if not token_dir or not token_dir.exists():
        return {}
    loaded: Dict[str, dict] = {}
    for platform in ("android", "ios"):
        path = token_dir / f"{platform}.json"
        if path.exists():
            loaded[platform] = json.loads(path.read_text(encoding="utf-8"))
    return loaded


def fmt_num(val: object) -> str:
    if isinstance(val, (int, float)):
        return f"{int(val):,}" if float(val).is_integer() else f"{val:,.2f}"
    return "N/A"


def sum_metric(records: List[dict], key: str) -> Optional[float]:
    values = [r.get(key) for r in records if isinstance(r.get(key), (int, float))]
    return sum(values) if values else None


def render_token_usage_table(token_data: Dict[str, dict]) -> List[str]:
    if not token_data:
        return []
    lines = [
        "| Platform | Agent | Input | Output | Cached | Total Tokens | Tool Calls | Maestro Runs | Duration (s) |",
        "| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
    ]
    records: List[dict] = []
    for platform, default_agent in (("android", "android-parity-qc"), ("ios", "ios-parity-qc")):
        rec = token_data.get(platform)
        if not rec:
            lines.append(f"| {platform} | {default_agent} | N/A | N/A | N/A | N/A | N/A | N/A | N/A |")
            continue
        records.append(rec)
        lines.append(
            f"| {platform} | `{rec.get('agent', default_agent)}` "
            f"| {fmt_num(rec.get('input_tokens'))} | {fmt_num(rec.get('output_tokens'))} "
            f"| {fmt_num(rec.get('cached_tokens'))} | **{fmt_num(rec.get('total_tokens'))}** "
            f"| {fmt_num(rec.get('tool_calls'))} | {fmt_num(rec.get('maestro_runs'))} "
            f"| {fmt_num(rec.get('duration_seconds'))} |"
        )
    lines.append(
        f"| **Total** | — | {fmt_num(sum_metric(records, 'input_tokens'))} "
        f"| {fmt_num(sum_metric(records, 'output_tokens'))} "
        f"| {fmt_num(sum_metric(records, 'cached_tokens'))} "
        f"| **{fmt_num(sum_metric(records, 'total_tokens'))}** "
        f"| {fmt_num(sum_metric(records, 'tool_calls'))} "
        f"| {fmt_num(sum_metric(records, 'maestro_runs'))} "
        f"| {fmt_num(sum_metric(records, 'duration_seconds'))} |"
    )
    return lines


def write_token_usage_summary(
    token_dir: Path, feature: str, run_id: str, token_data: Dict[str, dict]
) -> Optional[Path]:
    if not token_data:
        return None
    token_dir.mkdir(parents=True, exist_ok=True)
    summary_path = token_dir / "summary.md"
    notes_lines = [
        f"- **{plat}**: {rec.get('notes')}"
        for plat, rec in token_data.items()
        if rec.get("notes")
    ]
    content = "\n".join(
        [
            f"# E2E Token Usage Summary — {feature}",
            "",
            f"- **Run ID**: `{run_id}`",
            "",
            *render_token_usage_table(token_data),
            *(["", "## Notes", "", *notes_lines] if notes_lines else []),
            "",
        ]
    )
    summary_path.write_text(content, encoding="utf-8")
    return summary_path


def render_parity_matrix(
    specs: List[TestCaseSpec],
    android_meta: dict,
    ios_meta: dict,
    android_map: Dict[str, PlatformResult],
    ios_map: Dict[str, PlatformResult],
    plan_path: Path,
    out_path: Path,
    workspace_root: Path,
    token_data: Dict[str, dict],
) -> Tuple[str, List[Tuple[TestCaseSpec, str, str]]]:
    rows: List[str] = []
    details: List[str] = []
    issue_candidates: List[Tuple[TestCaseSpec, str, str]] = []
    counts = {
        "Match (Pending Visual Check)": 0,
        "Platform Divergence": 0,
        "Both Fail": 0,
        "Blocked": 0,
        "Incomplete": 0,
    }

    for spec in specs:
        a = android_map.get(spec.tc_id)
        i = ios_map.get(spec.tc_id)
        verdict, deviating = classify_case(a, i)
        counts[verdict] = counts.get(verdict, 0) + 1

        if verdict in {"Platform Divergence", "Both Fail"}:
            issue_candidates.append((spec, verdict, deviating))

        a_shot = f"[Android]({rel_link(out_path, a.screenshot, workspace_root)})" if a and a.screenshot else "N/A"
        i_shot = f"[iOS]({rel_link(out_path, i.screenshot, workspace_root)})" if i and i.screenshot else "N/A"

        rows.append(
            f"| {spec.tc_id} | {escape_md(spec.title)} | {a.status if a else 'MISSING'} "
            f"| {i.status if i else 'MISSING'} | **{verdict}** | {escape_md(deviating)} "
            f"| {a_shot} / {i_shot} |"
        )

        details.append(
            "\n".join(
                [
                    f"### {spec.tc_id}: {spec.title}",
                    f"- **Verdict**: `{verdict}` — {deviating}",
                    f"- **Expected (PRD)**: {spec.expected_prd or 'See Master Test Plan'}",
                    f"- **Expected (Figma)**: {spec.expected_figma or 'See Master Test Plan'}",
                    f"- **Android (`{a.status if a else 'MISSING'}`)**: {a.observed if a else 'N/A'}"
                    + (f" _(Notes: {a.notes})_" if a and a.notes else ""),
                    f"- **iOS (`{i.status if i else 'MISSING'}`)**: {i.observed if i else 'N/A'}"
                    + (f" _(Notes: {i.notes})_" if i and i.notes else ""),
                    f"- **Screenshots**: {a_shot} | {i_shot}",
                    f"- **Flows**: Android `{a.flow if a and a.flow else 'N/A'}` | iOS `{i.flow if i and i.flow else 'N/A'}`",
                ]
            )
        )

    feature = android_meta.get("feature") or ios_meta.get("feature") or plan_path.parent.name
    run_id = android_meta.get("run_id") or ios_meta.get("run_id") or out_path.parent.name
    plan_rel = rel_link(out_path, str(plan_path), workspace_root)

    token_section = (
        ["", "## Token Usage Summary", "", *render_token_usage_table(token_data)]
        if token_data
        else []
    )

    md = "\n".join(
        [
            f"# Cross-Platform Parity Matrix — {feature}",
            "",
            f"- **Run ID**: `{run_id}`",
            f"- **Master Test Plan**: [{plan_path.name}]({plan_rel})",
            f"- **Android Device**: `{android_meta.get('device', 'unknown')}` (`{android_meta.get('app_id', '')}`)",
            f"- **iOS Device**: `{ios_meta.get('device', 'unknown')}` (`{ios_meta.get('app_id', '')}`)",
            "",
            "## Summary",
            "",
            "| Category | Count |",
            "| :--- | :---: |",
            f"| Match (Pending Visual Check) | {counts['Match (Pending Visual Check)']} |",
            f"| Platform Divergence | {counts['Platform Divergence']} |",
            f"| Both Fail | {counts['Both Fail']} |",
            f"| Blocked | {counts['Blocked']} |",
            f"| **Total** | **{len(specs)}** |",
            *token_section,
            "",
            "> **Visual Audit Reminder**: Inspect Android & iOS screenshots side-by-side for every `Match (Pending Visual Check)` row. Reclassify to `Platform Divergence` if copy, layout, state, or behavior differs.",
            "",
            "## 1-to-1 Parity Table",
            "",
            "| TC ID | Title | Android | iOS | Verdict | Deviating Side | Evidence |",
            "| :--- | :--- | :---: | :---: | :--- | :--- | :--- |",
            *rows,
            "",
            "## Detailed Case Comparison",
            "",
            "\n\n".join(details),
            "",
        ]
    )
    return md, issue_candidates


def status_badge(status: str) -> str:
    if status == "PASS":
        return "✅ PASS"
    if status == "FAIL":
        return "❌ FAIL"
    if status == "BLOCKED":
        return "⚠️ BLOCKED"
    return "⬜ MISSING"


def render_living_docs(
    doc: SpecDocument,
    android_meta: dict,
    ios_meta: dict,
    android_map: Dict[str, PlatformResult],
    ios_map: Dict[str, PlatformResult],
    out_path: Path,
    workspace_root: Path,
) -> str:
    feature_slug = android_meta.get("feature") or ios_meta.get("feature") or doc.source_path.parent.name
    run_id = android_meta.get("run_id") or ios_meta.get("run_id") or out_path.parent.name
    spec_rel = rel_link(out_path, str(doc.source_path), workspace_root)
    matrix_rel = rel_link(out_path, str(out_path.parent / "PARITY-MATRIX.md"), workspace_root)

    # Group scenarios by Rule (preserving order)
    rule_order: List[str] = []
    by_rule: Dict[str, List[TestCaseSpec]] = {}
    for spec in doc.specs:
        rule_key = spec.rule_name or "General Scenarios"
        if rule_key not in by_rule:
            rule_order.append(rule_key)
            by_rule[rule_key] = []
        by_rule[rule_key].append(spec)

    rule_summary_rows: List[str] = []
    rule_sections: List[str] = []

    for rule_name in rule_order:
        rule_specs = by_rule[rule_name]
        r_match = r_div = r_fail = r_blk = 0
        scenario_blocks: List[str] = []

        for spec in rule_specs:
            a = android_map.get(spec.tc_id)
            i = ios_map.get(spec.tc_id)
            verdict, deviating = classify_case(a, i)
            if verdict.startswith("Match"):
                r_match += 1
            elif verdict == "Platform Divergence":
                r_div += 1
            elif verdict == "Both Fail":
                r_fail += 1
            else:
                r_blk += 1

            a_status = a.status if a else "MISSING"
            i_status = i.status if i else "MISSING"
            a_shot = f"[Android]({rel_link(out_path, a.screenshot, workspace_root)})" if a and a.screenshot else "N/A"
            i_shot = f"[iOS]({rel_link(out_path, i.screenshot, workspace_root)})" if i and i.screenshot else "N/A"
            tag_line = " ".join(f"`{t}`" for t in spec.tags) if spec.tags else f"`@{spec.tc_id}`"

            step_lines: List[str] = []
            if spec.gherkin_steps:
                for kw, text in spec.gherkin_steps:
                    step_lines.append(f"  {kw} {text}")
            else:
                if spec.precondition:
                    step_lines.append(f"  Given {spec.precondition}")
                for idx, st in enumerate(spec.steps):
                    step_lines.append(f"  {'When' if idx == 0 else 'And'} {st}")
                if spec.expected_prd:
                    step_lines.append(f"  Then [PRD] {spec.expected_prd}")
                if spec.expected_figma:
                    step_lines.append(f"  And [Figma] {spec.expected_figma}")

            scenario_blocks.append(
                "\n".join(
                    [
                        f"### {spec.tc_id}: {spec.title}",
                        "",
                        f"- **Tags**: {tag_line}",
                        f"- **Status**: Android {status_badge(a_status)} | iOS {status_badge(i_status)} — **Verdict**: `{verdict}` ({deviating})",
                        "",
                        "```gherkin",
                        f"Scenario: {spec.title}",
                        *step_lines,
                        "```",
                        "",
                        f"- **Observed (Android)**: {a.observed if a else 'N/A'}"
                        + (f" _(Notes: {a.notes})_" if a and a.notes else ""),
                        f"- **Observed (iOS)**: {i.observed if i else 'N/A'}"
                        + (f" _(Notes: {i.notes})_" if i and i.notes else ""),
                        f"- **Evidence**: {a_shot} | {i_shot}",
                        f"- **Maestro Flows**: Android `{a.flow if a and a.flow else 'N/A'}` | iOS `{i.flow if i and i.flow else 'N/A'}`",
                    ]
                )
            )

        rule_summary_rows.append(
            f"| {escape_md(rule_name)} | {len(rule_specs)} | {r_match} | {r_div} | {r_fail} | {r_blk} |"
        )
        rule_sections.append(
            "\n".join([f"## Rule: {rule_name}", "", "\n\n---\n\n".join(scenario_blocks)])
        )

    bg_block: List[str] = []
    if doc.background_steps:
        bg_block = [
            "## Background",
            "",
            "```gherkin",
            "Background:",
            *[f"  {kw} {txt}" for kw, txt in doc.background_steps],
            "```",
            "",
        ]

    desc_block = (["", *[f"> {line}" for line in doc.description]] if doc.description else [])

    return "\n".join(
        [
            f"# Living Documentation — {doc.feature_name}",
            *desc_block,
            "",
            f"- **Feature Slug**: `{feature_slug}`",
            f"- **Run ID**: `{run_id}`",
            f"- **Source Specification**: [{doc.source_path.name}]({spec_rel})",
            f"- **Parity Matrix**: [PARITY-MATRIX.md]({matrix_rel})",
            f"- **Android Device**: `{android_meta.get('device', 'unknown')}` (`{android_meta.get('app_id', '')}`)",
            f"- **iOS Device**: `{ios_meta.get('device', 'unknown')}` (`{ios_meta.get('app_id', '')}`)",
            "",
            "## Coverage by Business Rule",
            "",
            "| Rule | Scenarios | Match (Pending Visual Check) | Divergence | Both Fail | Blocked / Other |",
            "| :--- | :---: | :---: | :---: | :---: | :---: |",
            *rule_summary_rows,
            "",
            *bg_block,
            "\n\n".join(rule_sections),
            "",
        ]
    )


def platform_tag_for_issue(verdict: str, deviating: str) -> str:
    if verdict == "Both Fail":
        return "Android & iOS"
    lower = deviating.lower()
    if lower.startswith("android"):
        return "Android"
    if lower.startswith("ios"):
        return "iOS"
    return "Android & iOS"


def write_issue_stubs(
    issues_dir: Path,
    issue_candidates: List[Tuple[TestCaseSpec, str, str]],
    android_meta: dict,
    ios_meta: dict,
    android_map: Dict[str, PlatformResult],
    ios_map: Dict[str, PlatformResult],
    plan_path: Path,
    workspace_root: Path,
    overwrite: bool,
) -> List[Path]:
    issues_dir.mkdir(parents=True, exist_ok=True)
    created: List[Path] = []
    feature = android_meta.get("feature") or ios_meta.get("feature") or plan_path.parent.name
    run_id = android_meta.get("run_id") or ios_meta.get("run_id") or "unknown"

    for spec, verdict, deviating in issue_candidates:
        issue_path = issues_dir / f"ISSUE-{spec.tc_id}-{slugify(spec.title)}.md"
        if issue_path.exists() and not overwrite:
            continue

        a = android_map.get(spec.tc_id)
        i = ios_map.get(spec.tc_id)
        tag = platform_tag_for_issue(verdict, deviating)
        a_link = f"[Android {spec.tc_id}]({rel_link(issue_path, a.screenshot, workspace_root)})" if a and a.screenshot else "N/A"
        i_link = f"[iOS {spec.tc_id}]({rel_link(issue_path, i.screenshot, workspace_root)})" if i and i.screenshot else "N/A"

        repro_lines: List[str] = []
        if spec.gherkin_steps:
            repro_lines.append("```gherkin")
            if spec.tags:
                repro_lines.append(" ".join(spec.tags))
            repro_lines.append(f"Scenario: {spec.title}")
            for bg in spec.background:
                repro_lines.append(f"  Given {bg}")
            for kw, txt in spec.gherkin_steps:
                repro_lines.append(f"  {kw} {txt}")
            repro_lines.append("```")
        else:
            if spec.precondition:
                repro_lines.append(f"1. Precondition: {spec.precondition}")
                offset = 2
            else:
                offset = 1
            if spec.steps:
                repro_lines.extend(f"{idx}. {step}" for idx, step in enumerate(spec.steps, start=offset))
            else:
                repro_lines.append(f"{offset}. Follow steps for `{spec.tc_id}` in `{plan_path.name}`.")

        expected_lines = []
        if spec.expected_prd:
            expected_lines.append(f"- **PRD**: {spec.expected_prd}")
        if spec.expected_figma:
            expected_lines.append(f"- **Figma**: {spec.expected_figma}")
        if not expected_lines:
            expected_lines.append(f"See `{spec.tc_id}` in `{plan_path.name}`.")

        actual_lines = [
            f"- **Android (`{android_meta.get('device', 'unknown')}` — {a.status if a else 'MISSING'})**: "
            f"{a.observed if a else 'N/A'}" + (f" ({a.notes})" if a and a.notes else ""),
            f"- **iOS (`{ios_meta.get('device', 'unknown')}` — {i.status if i else 'MISSING'})**: "
            f"{i.observed if i else 'N/A'}" + (f" ({i.notes})" if i and i.notes else ""),
            "",
            f"- **Evidence (Screenshots)**: Android: {a_link} | iOS: {i_link}",
            f"- **Maestro Flows**: Android: `{a.flow if a and a.flow else 'N/A'}` | iOS: `{i.flow if i and i.flow else 'N/A'}`",
        ]

        verify_lines = [
            "### Quick Verify (0 tokens)",
            "```bash",
            f"python3 maestro/common/run_suite.py --feature {feature} --platform android --only {spec.tc_id}",
            f"python3 maestro/common/run_suite.py --feature {feature} --platform ios --only {spec.tc_id}",
            "```",
        ]

        content = "\n".join(
            [
                "## Title",
                f"[{tag}] {spec.title} ({spec.tc_id})",
                "",
                "### Summary",
                f"{verdict} on `{feature}` ({spec.tc_id}, run `{run_id}`): {deviating}.",
                "",
                "### Steps to reproduce",
                *repro_lines,
                "",
                "### Expected result",
                *expected_lines,
                "",
                "### Actual result",
                *actual_lines,
                "",
                *verify_lines,
                "",
            ]
        )
        issue_path.write_text(content, encoding="utf-8")
        created.append(issue_path)
    return created


def main() -> int:
    parser = argparse.ArgumentParser(description="Build Cross-Platform Parity Matrix from Android & iOS QC results.")
    parser.add_argument("--plan", required=True, type=Path, help="Path to Master spec (.feature or QC-TEST-PLAN.md)")
    parser.add_argument("--android", required=True, type=Path, help="Path to android/results.json")
    parser.add_argument("--ios", required=True, type=Path, help="Path to ios/results.json")
    parser.add_argument("--out", required=True, type=Path, help="Output path for PARITY-MATRIX.md")
    parser.add_argument("--living-docs", type=Path, default=None, help="Output path for LIVING-DOCS.md (auto-enabled for .feature specs)")
    parser.add_argument("--no-living-docs", action="store_true", help="Disable LIVING-DOCS.md generation")
    parser.add_argument("--token-usage-dir", type=Path, default=None, help="Directory with android.json & ios.json token usage logs")
    parser.add_argument("--issues-dir", type=Path, default=None, help="Directory to emit ISSUE-TC-XX-*.md stubs")
    parser.add_argument("--workspace-root", type=Path, default=Path.cwd(), help="Workspace root for relative paths")
    parser.add_argument("--allow-partial", action="store_true", help="Write report even if validation errors occur")
    parser.add_argument("--overwrite-issues", action="store_true", help="Overwrite existing issue files")
    args = parser.parse_args()

    workspace_root = args.workspace_root.resolve()
    plan_resolved = args.plan.resolve()
    doc = parse_spec_document(plan_resolved, strict_ids=True)
    specs = doc.specs
    expected_ids = [s.tc_id for s in specs]

    android_meta, android_map, android_errors = load_platform_results(args.android.resolve(), expected_ids, workspace_root)
    ios_meta, ios_map, ios_errors = load_platform_results(args.ios.resolve(), expected_ids, workspace_root)
    all_errors = android_errors + ios_errors

    if all_errors:
        print("Validation issues found:", file=sys.stderr)
        for err in all_errors:
            print(f"  - {err}", file=sys.stderr)
        if not args.allow_partial:
            return 1

    token_dir = args.token_usage_dir.resolve() if args.token_usage_dir else None
    token_data = load_token_usage(token_dir)

    out_path = args.out.resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    md, issue_candidates = render_parity_matrix(
        specs=specs,
        android_meta=android_meta,
        ios_meta=ios_meta,
        android_map=android_map,
        ios_map=ios_map,
        plan_path=args.plan.resolve(),
        out_path=out_path,
        workspace_root=workspace_root,
        token_data=token_data,
    )
    out_path.write_text(md, encoding="utf-8")
    print(f"Wrote Parity Matrix: {out_path}")

    living_docs_path: Optional[Path] = None
    if not args.no_living_docs:
        if args.living_docs:
            living_docs_path = args.living_docs.resolve()
        elif doc.source_format == "gherkin":
            living_docs_path = out_path.parent / "LIVING-DOCS.md"

    if living_docs_path:
        living_docs_path.parent.mkdir(parents=True, exist_ok=True)
        living_md = render_living_docs(
            doc=doc,
            android_meta=android_meta,
            ios_meta=ios_meta,
            android_map=android_map,
            ios_map=ios_map,
            out_path=living_docs_path,
            workspace_root=workspace_root,
        )
        living_docs_path.write_text(living_md, encoding="utf-8")
        print(f"Wrote Living Documentation: {living_docs_path}")

    if token_dir and token_data:
        feature = android_meta.get("feature") or ios_meta.get("feature") or args.plan.parent.name
        run_id = android_meta.get("run_id") or ios_meta.get("run_id") or out_path.parent.name
        summary_path = write_token_usage_summary(token_dir, feature, run_id, token_data)
        if summary_path:
            print(f"Wrote Token Usage Summary: {summary_path}")

    if args.issues_dir and issue_candidates:
        created = write_issue_stubs(
            issues_dir=args.issues_dir.resolve(),
            issue_candidates=issue_candidates,
            android_meta=android_meta,
            ios_meta=ios_meta,
            android_map=android_map,
            ios_map=ios_map,
            plan_path=args.plan.resolve(),
            workspace_root=workspace_root,
            overwrite=args.overwrite_issues,
        )
        print(f"Generated {len(created)} issue stub(s) in {args.issues_dir.resolve()}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
