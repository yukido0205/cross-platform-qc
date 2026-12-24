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
    repro_runs: Optional[int] = None
    repro_failures: Optional[int] = None


def parse_optional_int(val: object) -> Optional[int]:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, int):
        return val
    if isinstance(val, str) and val.strip().isdigit():
        return int(val.strip())
    return None


def format_repro(res: Optional[PlatformResult]) -> str:
    if not res or res.status != "FAIL":
        return ""
    if res.repro_runs is None:
        return "Unverified repro"
    if res.repro_failures is None:
        return f"Repro runs: {res.repro_runs}"
    if res.repro_runs >= 2 and res.repro_failures == res.repro_runs:
        return f"Confirmed ({res.repro_failures}/{res.repro_runs} repros failed)"
    if 0 < res.repro_failures < res.repro_runs:
        return f"⚠️ Intermittent ({res.repro_failures}/{res.repro_runs} repros failed)"
    if res.repro_failures == 0:
        return f"⚠️ Not reproduced (0/{res.repro_runs} repros failed — possible flake)"
    return f"{res.repro_failures}/{res.repro_runs} repros failed"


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
        repro_runs = parse_optional_int(entry.get("repro_runs"))
        repro_failures = parse_optional_int(entry.get("repro_failures"))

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
        if status == "FAIL":
            if repro_runs is None or repro_runs < 2:
                errors.append(
                    f"[{platform}] {tc_id} is FAIL but missing 2x reproduction verification "
                    f"(repro_runs={repro_runs!r}; expected >= 2)"
                )
            elif repro_failures is not None and (repro_failures < 0 or repro_failures > repro_runs):
                errors.append(
                    f"[{platform}] {tc_id} has invalid repro_failures={repro_failures} for repro_runs={repro_runs}"
                )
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
            repro_runs=repro_runs,
            repro_failures=repro_failures,
        )

    expected_set = set(expected_ids)
    actual_set = set(by_id.keys())
    for missing in [tc for tc in expected_ids if tc not in actual_set]:
        errors.append(f"[{platform}] Missing result for {missing}")
    for extra in sorted(actual_set - expected_set):
        errors.append(f"[{platform}] Unexpected TC ID not in Master Plan: {extra}")

    return raw, by_id, errors


def classify_case(
    android: Optional[PlatformResult],
    ios: Optional[PlatformResult],
    has_android: bool = True,
    has_ios: bool = True,
) -> Tuple[str, str]:
    a_status = android.status if android else ("MISSING" if has_android else "PENDING")
    i_status = ios.status if ios else ("MISSING" if has_ios else "PENDING")

    if has_android and not has_ios:
        if a_status == "PASS":
            return "Pass (Pending iOS)", "Pending iOS verification"
        if a_status == "FAIL":
            return "Android Fail (Pending iOS)", "Android deviates from PRD/Figma"
        if a_status == "BLOCKED":
            return "Blocked", "Android blocked (iOS pending)"
        return "Incomplete", "Missing Android result"

    if has_ios and not has_android:
        if i_status == "PASS":
            return "Pass (Pending Android)", "Pending Android verification"
        if i_status == "FAIL":
            return "iOS Fail (Pending Android)", "iOS deviates from PRD/Figma"
        if i_status == "BLOCKED":
            return "Blocked", "iOS blocked (Android pending)"
        return "Incomplete", "Missing iOS result"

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


def is_issue_verdict(verdict: str) -> bool:
    return verdict in {
        "Platform Divergence",
        "Both Fail",
        "Android Fail (Pending iOS)",
        "iOS Fail (Pending Android)",
    }


def format_run_id_display(
    android_meta: dict,
    ios_meta: dict,
    has_android: bool,
    has_ios: bool,
    fallback: str,
) -> str:
    a_run = android_meta.get("run_id") if has_android else None
    i_run = ios_meta.get("run_id") if has_ios else None
    if has_android and has_ios:
        if a_run and i_run and a_run != i_run:
            return f"Android `{a_run}` | iOS `{i_run}`"
        return f"`{a_run or i_run or fallback}`"
    return f"`{a_run or i_run or fallback}`"


def rel_link(from_file: Path, target_str: str, workspace_root: Path) -> str:
    if not target_str:
        return "N/A"
    target = Path(target_str)
    resolved = target if target.is_absolute() else workspace_root / target
    return Path(os.path.relpath(resolved, from_file.parent)).as_posix()


def load_token_usage(
    token_dir: Optional[Path],
    android_token_path: Optional[Path] = None,
    ios_token_path: Optional[Path] = None,
    workspace_root: Optional[Path] = None,
    feature: Optional[str] = None,
    android_meta: Optional[dict] = None,
    ios_meta: Optional[dict] = None,
) -> Dict[str, dict]:
    loaded: Dict[str, dict] = {}
    explicit = {"android": android_token_path, "ios": ios_token_path}
    metas = {"android": android_meta or {}, "ios": ios_meta or {}}

    for platform in ("android", "ios"):
        candidates: List[Path] = []
        if explicit[platform]:
            candidates.append(explicit[platform].resolve())
        if token_dir:
            candidates.append(token_dir / f"{platform}.json")
        plat_run_id = metas[platform].get("run_id")
        if workspace_root and feature and plat_run_id:
            candidates.append(
                workspace_root / "e2e" / "token-usage" / feature / str(plat_run_id) / f"{platform}.json"
            )
        for cand in candidates:
            if cand.exists():
                loaded[platform] = json.loads(cand.read_text(encoding="utf-8"))
                break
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
    has_android: bool = True,
    has_ios: bool = True,
    android_results_path: Optional[Path] = None,
    ios_results_path: Optional[Path] = None,
) -> Tuple[str, List[Tuple[TestCaseSpec, str, str]]]:
    rows: List[str] = []
    details: List[str] = []
    issue_candidates: List[Tuple[TestCaseSpec, str, str]] = []
    counts: Dict[str, int] = {}
    is_single_platform = not (has_android and has_ios)

    for spec in specs:
        a = android_map.get(spec.tc_id) if has_android else None
        i = ios_map.get(spec.tc_id) if has_ios else None
        verdict, deviating = classify_case(a, i, has_android=has_android, has_ios=has_ios)
        counts[verdict] = counts.get(verdict, 0) + 1

        if is_issue_verdict(verdict):
            issue_candidates.append((spec, verdict, deviating))

        a_status = a.status if a else ("MISSING" if has_android else "PENDING")
        i_status = i.status if i else ("MISSING" if has_ios else "PENDING")
        a_shot = f"[Android]({rel_link(out_path, a.screenshot, workspace_root)})" if a and a.screenshot else ("Pending" if not has_android else "N/A")
        i_shot = f"[iOS]({rel_link(out_path, i.screenshot, workspace_root)})" if i and i.screenshot else ("Pending" if not has_ios else "N/A")
        a_repro = format_repro(a)
        i_repro = format_repro(i)

        rows.append(
            f"| {spec.tc_id} | {escape_md(spec.title)} | {a_status} "
            f"| {i_status} | **{verdict}** | {escape_md(deviating)} "
            f"| {a_shot} / {i_shot} |"
        )

        a_obs = a.observed if a else ("Pending Android verification" if not has_android else "N/A")
        i_obs = i.observed if i else ("Pending iOS verification" if not has_ios else "N/A")
        a_extra = ""
        if a_repro:
            a_extra += f" _[{a_repro}]_"
        if a and a.notes:
            a_extra += f" _(Notes: {a.notes})_"
        i_extra = ""
        if i_repro:
            i_extra += f" _[{i_repro}]_"
        if i and i.notes:
            i_extra += f" _(Notes: {i.notes})_"

        details.append(
            "\n".join(
                [
                    f"### {spec.tc_id}: {spec.title}",
                    f"- **Verdict**: `{verdict}` — {deviating}",
                    f"- **Expected (PRD)**: {spec.expected_prd or 'See Master Test Plan'}",
                    f"- **Expected (Figma)**: {spec.expected_figma or 'See Master Test Plan'}",
                    f"- **Android (`{a_status}`)**: {a_obs}{a_extra}",
                    f"- **iOS (`{i_status}`)**: {i_obs}{i_extra}",
                    f"- **Screenshots**: {a_shot} | {i_shot}",
                    f"- **Flows**: Android `{a.flow if a and a.flow else ('Pending' if not has_android else 'N/A')}` | iOS `{i.flow if i and i.flow else ('Pending' if not has_ios else 'N/A')}`",
                ]
            )
        )

    feature = android_meta.get("feature") or ios_meta.get("feature") or plan_path.parent.name
    run_id_display = format_run_id_display(android_meta, ios_meta, has_android, has_ios, out_path.parent.name)
    plan_rel = rel_link(out_path, str(plan_path), workspace_root)
    android_dev_line = (
        f"`{android_meta.get('device', 'unknown')}` (`{android_meta.get('app_id', '')}`)"
        if has_android
        else "`Pending` (not yet verified)"
    )
    ios_dev_line = (
        f"`{ios_meta.get('device', 'unknown')}` (`{ios_meta.get('app_id', '')}`)"
        if has_ios
        else "`Pending` (not yet verified)"
    )

    if is_single_platform:
        tested_name = "Android" if has_android else "iOS"
        pending_name = "iOS" if has_android else "Android"
        summary_rows = [
            f"| Pass (Pending {pending_name}) | {counts.get(f'Pass (Pending {pending_name})', 0)} |",
            f"| {tested_name} Fail (Pending {pending_name}) | {counts.get(f'{tested_name} Fail (Pending {pending_name})', 0)} |",
            f"| Blocked | {counts.get('Blocked', 0)} |",
            f"| **Total** | **{len(specs)}** |",
        ]
        plan_ws = rel_link(workspace_root / "README.md", str(plan_path), workspace_root)
        existing_flag = "--android" if has_android else "--ios"
        missing_flag = "--ios" if has_android else "--android"
        existing_res = android_results_path if has_android else ios_results_path
        existing_res_ws = (
            rel_link(workspace_root / "README.md", str(existing_res), workspace_root)
            if existing_res
            else f"result/{feature}/<run-id-1>/{'android' if has_android else 'ios'}/results.json"
        )
        callout_lines = [
            f"> [!NOTE]",
            f"> **Single-Platform Mode ({tested_name} only — {pending_name} Pending).** Shared spec `{plan_ws}` is frozen and ready for {pending_name} (no need to rewrite test cases). Once {pending_name} finishes, pair both results with:",
            f"> `python3 .agents/skills/verify-feature/scripts/build_parity_matrix.py --plan {plan_ws} {existing_flag} {existing_res_ws} {missing_flag} result/{feature}/<run-id-2>/{'ios' if has_android else 'android'}/results.json --out result/{feature}/<run-id-2>/PARITY-MATRIX.md --issues-dir issues/{feature} --overwrite-issues`",
        ]
    else:
        summary_rows = [
            f"| Match (Pending Visual Check) | {counts.get('Match (Pending Visual Check)', 0)} |",
            f"| Platform Divergence | {counts.get('Platform Divergence', 0)} |",
            f"| Both Fail | {counts.get('Both Fail', 0)} |",
            f"| Blocked | {counts.get('Blocked', 0)} |",
            f"| **Total** | **{len(specs)}** |",
        ]
        callout_lines = [
            "> **Visual Audit Reminder**: Inspect Android & iOS screenshots side-by-side for every `Match (Pending Visual Check)` row. Reclassify to `Platform Divergence` if copy, layout, state, or behavior differs."
        ]

    token_section = (
        ["", "## Token Usage Summary", "", *render_token_usage_table(token_data)]
        if token_data
        else []
    )

    title_suffix = f" ({'Android Only — iOS Pending' if has_android and not has_ios else 'iOS Only — Android Pending'})" if is_single_platform else ""

    md = "\n".join(
        [
            f"# Cross-Platform Parity Matrix — {feature}{title_suffix}",
            "",
            f"- **Run ID**: {run_id_display}",
            f"- **Master Test Plan**: [{plan_path.name}]({plan_rel})",
            f"- **Android Device**: {android_dev_line}",
            f"- **iOS Device**: {ios_dev_line}",
            "",
            "## Summary",
            "",
            "| Category | Count |",
            "| :--- | :---: |",
            *summary_rows,
            *token_section,
            "",
            *callout_lines,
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
    if status == "PENDING":
        return "⏳ PENDING"
    return "⬜ MISSING"


def render_living_docs(
    doc: SpecDocument,
    android_meta: dict,
    ios_meta: dict,
    android_map: Dict[str, PlatformResult],
    ios_map: Dict[str, PlatformResult],
    out_path: Path,
    workspace_root: Path,
    has_android: bool = True,
    has_ios: bool = True,
) -> str:
    feature_slug = android_meta.get("feature") or ios_meta.get("feature") or doc.source_path.parent.name
    run_id_display = format_run_id_display(android_meta, ios_meta, has_android, has_ios, out_path.parent.name)
    spec_rel = rel_link(out_path, str(doc.source_path), workspace_root)
    matrix_rel = rel_link(out_path, str(out_path.parent / "PARITY-MATRIX.md"), workspace_root)
    is_single_platform = not (has_android and has_ios)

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
            a = android_map.get(spec.tc_id) if has_android else None
            i = ios_map.get(spec.tc_id) if has_ios else None
            verdict, deviating = classify_case(a, i, has_android=has_android, has_ios=has_ios)
            if verdict.startswith("Match") or verdict.startswith("Pass (Pending"):
                r_match += 1
            elif verdict == "Platform Divergence":
                r_div += 1
            elif verdict in {"Both Fail", "Android Fail (Pending iOS)", "iOS Fail (Pending Android)"}:
                r_fail += 1
            else:
                r_blk += 1

            a_status = a.status if a else ("MISSING" if has_android else "PENDING")
            i_status = i.status if i else ("MISSING" if has_ios else "PENDING")
            a_shot = f"[Android]({rel_link(out_path, a.screenshot, workspace_root)})" if a and a.screenshot else ("Pending" if not has_android else "N/A")
            i_shot = f"[iOS]({rel_link(out_path, i.screenshot, workspace_root)})" if i and i.screenshot else ("Pending" if not has_ios else "N/A")
            tag_line = " ".join(f"`{t}`" for t in spec.tags) if spec.tags else f"`@{spec.tc_id}`"
            a_repro = format_repro(a)
            i_repro = format_repro(i)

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

            a_obs = a.observed if a else ("Pending Android verification" if not has_android else "N/A")
            i_obs = i.observed if i else ("Pending iOS verification" if not has_ios else "N/A")
            a_extra = (f" _[{a_repro}]_" if a_repro else "") + (f" _(Notes: {a.notes})_" if a and a.notes else "")
            i_extra = (f" _[{i_repro}]_" if i_repro else "") + (f" _(Notes: {i.notes})_" if i and i.notes else "")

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
                        f"- **Observed (Android)**: {a_obs}{a_extra}",
                        f"- **Observed (iOS)**: {i_obs}{i_extra}",
                        f"- **Evidence**: {a_shot} | {i_shot}",
                        f"- **Maestro Flows**: Android `{a.flow if a and a.flow else ('Pending' if not has_android else 'N/A')}` | iOS `{i.flow if i and i.flow else ('Pending' if not has_ios else 'N/A')}`",
                    ]
                )
            )

        if is_single_platform:
            rule_summary_rows.append(
                f"| {escape_md(rule_name)} | {len(rule_specs)} | {r_match} | {r_fail} | {r_blk} |"
            )
        else:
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
    android_dev_line = (
        f"`{android_meta.get('device', 'unknown')}` (`{android_meta.get('app_id', '')}`)"
        if has_android
        else "`Pending` (not yet verified)"
    )
    ios_dev_line = (
        f"`{ios_meta.get('device', 'unknown')}` (`{ios_meta.get('app_id', '')}`)"
        if has_ios
        else "`Pending` (not yet verified)"
    )

    if is_single_platform:
        tested_name = "Android" if has_android else "iOS"
        pending_name = "iOS" if has_android else "Android"
        table_header = [
            f"| Rule | Scenarios | Pass (Pending {pending_name}) | {tested_name} Fail | Blocked / Other |",
            "| :--- | :---: | :---: | :---: | :---: |",
        ]
    else:
        table_header = [
            "| Rule | Scenarios | Match (Pending Visual Check) | Divergence | Both Fail | Blocked / Other |",
            "| :--- | :---: | :---: | :---: | :---: | :---: |",
        ]

    # Build AC Coverage Map when @AC-XX tags are present
    ac_tag_re = re.compile(r"^@AC-\d+$", re.IGNORECASE)
    ac_order: List[str] = []
    by_ac: Dict[str, List[TestCaseSpec]] = {}
    for spec in doc.specs:
        for tag in spec.tags:
            if ac_tag_re.match(tag):
                ac_key = tag.upper().lstrip("@")
                if ac_key not in by_ac:
                    ac_order.append(ac_key)
                    by_ac[ac_key] = []
                if spec not in by_ac[ac_key]:
                    by_ac[ac_key].append(spec)

    ac_coverage_block: List[str] = []
    if ac_order:
        ac_rows: List[str] = []
        for ac_key in sorted(ac_order, key=lambda x: int(x.split("-")[1])):
            ac_specs = by_ac[ac_key]
            tc_list = ", ".join(f"`{s.tc_id}`" for s in ac_specs)
            verdicts = [
                classify_case(
                    android_map.get(s.tc_id) if has_android else None,
                    ios_map.get(s.tc_id) if has_ios else None,
                    has_android=has_android,
                    has_ios=has_ios,
                )[0]
                for s in ac_specs
            ]
            if any(v in {"Both Fail", "Platform Divergence", "Android Fail (Pending iOS)", "iOS Fail (Pending Android)"} for v in verdicts):
                ac_status = "❌ Issue Found"
            elif any(v == "Blocked" for v in verdicts):
                ac_status = "⚠️ Partial / Blocked"
            elif is_single_platform:
                ac_status = f"✅ Covered (Pending {'iOS' if has_android else 'Android'})"
            else:
                ac_status = "✅ Covered (Pending Visual Check)"
            ac_rows.append(f"| `{ac_key}` | {tc_list} | {len(ac_specs)} | {ac_status} |")
        ac_coverage_block = [
            "## AC Coverage Map",
            "",
            "| AC ID | Mapped Scenarios | Count | Status |",
            "| :--- | :--- | :---: | :--- |",
            *ac_rows,
            "",
        ]

    # Build State & Risk Tag Coverage summary
    coverage_tags = [
        ("@State-Loading", "Loading State"),
        ("@State-Content", "Content State"),
        ("@State-Empty", "Empty State"),
        ("@State-Error", "Error State"),
        ("@E2E-Fault", "Fault Injection"),
        ("@E2E-Stress", "Concurrency / Stress"),
        ("@Integration", "Integration / Compatibility"),
        ("@Unit-Test-Delegated", "Delegated to Unit Tests"),
    ]
    cov_rows: List[str] = []
    for tag_key, label in coverage_tags:
        matched = [s.tc_id for s in doc.specs if any(t.lower() == tag_key.lower() for t in s.tags)]
        if matched:
            cov_rows.append(f"| {label} (`{tag_key}`) | {len(matched)} | {', '.join(f'`{t}`' for t in matched)} |")
    risk_coverage_block: List[str] = []
    if cov_rows:
        risk_coverage_block = [
            "## State & Risk Coverage",
            "",
            "| Dimension | Scenarios | Mapped TCs |",
            "| :--- | :---: | :--- |",
            *cov_rows,
            "",
        ]

    return "\n".join(
        [
            f"# Living Documentation — {doc.feature_name}",
            *desc_block,
            "",
            f"- **Feature Slug**: `{feature_slug}`",
            f"- **Run ID**: {run_id_display}",
            f"- **Source Specification**: [{doc.source_path.name}]({spec_rel})",
            f"- **Parity Matrix**: [PARITY-MATRIX.md]({matrix_rel})",
            f"- **Android Device**: {android_dev_line}",
            f"- **iOS Device**: {ios_dev_line}",
            "",
            *ac_coverage_block,
            *risk_coverage_block,
            "## Coverage by Business Rule",
            "",
            *table_header,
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
    has_android: bool = True,
    has_ios: bool = True,
) -> List[Path]:
    issues_dir.mkdir(parents=True, exist_ok=True)
    created: List[Path] = []
    feature = android_meta.get("feature") or ios_meta.get("feature") or plan_path.parent.name
    run_id_display = format_run_id_display(android_meta, ios_meta, has_android, has_ios, "unknown")

    for spec, verdict, deviating in issue_candidates:
        issue_path = issues_dir / f"ISSUE-{spec.tc_id}-{slugify(spec.title)}.md"
        if issue_path.exists() and not overwrite:
            continue

        a = android_map.get(spec.tc_id) if has_android else None
        i = ios_map.get(spec.tc_id) if has_ios else None
        tag = platform_tag_for_issue(verdict, deviating)
        a_link = f"[Android {spec.tc_id}]({rel_link(issue_path, a.screenshot, workspace_root)})" if a and a.screenshot else ("Pending" if not has_android else "N/A")
        i_link = f"[iOS {spec.tc_id}]({rel_link(issue_path, i.screenshot, workspace_root)})" if i and i.screenshot else ("Pending" if not has_ios else "N/A")
        a_repro = format_repro(a)
        i_repro = format_repro(i)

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

        actual_lines: List[str] = []
        if has_android:
            a_suffix = (f" — **{a_repro}**" if a_repro else "") + (f" ({a.notes})" if a and a.notes else "")
            actual_lines.append(
                f"- **Android (`{android_meta.get('device', 'unknown')}` — {a.status if a else 'MISSING'})**: "
                f"{a.observed if a else 'N/A'}{a_suffix}"
            )
        else:
            actual_lines.append("- **Android**: Pending verification")

        if has_ios:
            i_suffix = (f" — **{i_repro}**" if i_repro else "") + (f" ({i.notes})" if i and i.notes else "")
            actual_lines.append(
                f"- **iOS (`{ios_meta.get('device', 'unknown')}` — {i.status if i else 'MISSING'})**: "
                f"{i.observed if i else 'N/A'}{i_suffix}"
            )
        else:
            actual_lines.append("- **iOS**: Pending verification")

        actual_lines.extend(
            [
                "",
                f"- **Evidence (Screenshots)**: Android: {a_link} | iOS: {i_link}",
                f"- **Maestro Flows**: Android: `{a.flow if a and a.flow else ('Pending' if not has_android else 'N/A')}` | iOS: `{i.flow if i and i.flow else ('Pending' if not has_ios else 'N/A')}`",
            ]
        )

        verify_cmds: List[str] = []
        if has_android and (tag in {"Android", "Android & iOS"} or not has_ios):
            verify_cmds.append(
                f"python3 maestro/common/run_suite.py --feature {feature} --platform android --only {spec.tc_id}"
            )
        if has_ios and (tag in {"iOS", "Android & iOS"} or not has_android):
            verify_cmds.append(
                f"python3 maestro/common/run_suite.py --feature {feature} --platform ios --only {spec.tc_id}"
            )
        verify_lines = [
            "### Quick Verify (0 tokens)",
            "```bash",
            *verify_cmds,
            "```",
            "",
            "> **Full Post-Fix Verification (Baseline + Variants + Targeted Regression + Lock-in):** Invoke the `verify-issue` skill with this ticket after the fix build is ready.",
        ]

        content = "\n".join(
            [
                "## Title",
                f"[{tag}] {spec.title} ({spec.tc_id})",
                "",
                "### Summary",
                f"{verdict} on `{feature}` ({spec.tc_id}, run {run_id_display}): {deviating}.",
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
    parser = argparse.ArgumentParser(
        description="Build Cross-Platform Parity Matrix (or Single-Platform Pending Parity report) from Android/iOS QC results."
    )
    parser.add_argument("--plan", required=True, type=Path, help="Path to Master spec (.feature or QC-TEST-PLAN.md)")
    parser.add_argument("--android", default=None, type=Path, help="Path to android/results.json (optional if --ios is given)")
    parser.add_argument("--ios", default=None, type=Path, help="Path to ios/results.json (optional if --android is given)")
    parser.add_argument("--out", required=True, type=Path, help="Output path for PARITY-MATRIX.md")
    parser.add_argument("--living-docs", type=Path, default=None, help="Output path for LIVING-DOCS.md (auto-enabled for .feature specs)")
    parser.add_argument("--no-living-docs", action="store_true", help="Disable LIVING-DOCS.md generation")
    parser.add_argument("--token-usage-dir", type=Path, default=None, help="Directory with android.json / ios.json token usage logs (and output for summary.md)")
    parser.add_argument("--android-token-usage", type=Path, default=None, help="Explicit path to android.json token usage (useful when pairing across different run IDs)")
    parser.add_argument("--ios-token-usage", type=Path, default=None, help="Explicit path to ios.json token usage (useful when pairing across different run IDs)")
    parser.add_argument("--issues-dir", type=Path, default=None, help="Directory to emit ISSUE-TC-XX-*.md stubs")
    parser.add_argument("--workspace-root", type=Path, default=Path.cwd(), help="Workspace root for relative paths")
    parser.add_argument("--allow-partial", action="store_true", help="Write report even if validation errors occur")
    parser.add_argument("--overwrite-issues", action="store_true", help="Overwrite existing issue files")
    args = parser.parse_args()

    if not args.android and not args.ios:
        print("ERROR: Provide at least one of --android or --ios.", file=sys.stderr)
        return 2

    has_android = args.android is not None
    has_ios = args.ios is not None

    workspace_root = args.workspace_root.resolve()
    plan_resolved = args.plan.resolve()
    doc = parse_spec_document(plan_resolved, strict_ids=True)
    specs = doc.specs
    expected_ids = [s.tc_id for s in specs]

    android_meta: dict = {}
    android_map: Dict[str, PlatformResult] = {}
    android_errors: List[str] = []
    if args.android:
        android_meta, android_map, android_errors = load_platform_results(
            args.android.resolve(), expected_ids, workspace_root
        )

    ios_meta: dict = {}
    ios_map: Dict[str, PlatformResult] = {}
    ios_errors: List[str] = []
    if args.ios:
        ios_meta, ios_map, ios_errors = load_platform_results(
            args.ios.resolve(), expected_ids, workspace_root
        )

    all_errors = android_errors + ios_errors

    if all_errors:
        print("Validation issues found:", file=sys.stderr)
        for err in all_errors:
            print(f"  - {err}", file=sys.stderr)
        if not args.allow_partial:
            return 1

    feature = android_meta.get("feature") or ios_meta.get("feature") or plan_resolved.parent.name
    token_dir = args.token_usage_dir.resolve() if args.token_usage_dir else None
    token_data = load_token_usage(
        token_dir=token_dir,
        android_token_path=args.android_token_usage,
        ios_token_path=args.ios_token_usage,
        workspace_root=workspace_root,
        feature=feature,
        android_meta=android_meta,
        ios_meta=ios_meta,
    )

    out_path = args.out.resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    md, issue_candidates = render_parity_matrix(
        specs=specs,
        android_meta=android_meta,
        ios_meta=ios_meta,
        android_map=android_map,
        ios_map=ios_map,
        plan_path=plan_resolved,
        out_path=out_path,
        workspace_root=workspace_root,
        token_data=token_data,
        has_android=has_android,
        has_ios=has_ios,
        android_results_path=args.android.resolve() if args.android else None,
        ios_results_path=args.ios.resolve() if args.ios else None,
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
            has_android=has_android,
            has_ios=has_ios,
        )
        living_docs_path.write_text(living_md, encoding="utf-8")
        print(f"Wrote Living Documentation: {living_docs_path}")

    if token_dir and token_data:
        run_id_label = format_run_id_display(android_meta, ios_meta, has_android, has_ios, out_path.parent.name).replace("`", "")
        summary_path = write_token_usage_summary(token_dir, feature, run_id_label, token_data)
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
            plan_path=plan_resolved,
            workspace_root=workspace_root,
            overwrite=args.overwrite_issues,
            has_android=has_android,
            has_ios=has_ios,
        )
        print(f"Generated {len(created)} issue stub(s) in {args.issues_dir.resolve()}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
