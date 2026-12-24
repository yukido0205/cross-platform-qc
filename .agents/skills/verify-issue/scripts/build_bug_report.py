#!/usr/bin/env python3
"""Validate bug/issue verification results and build ISSUE-VERIFICATION-REPORT.md.

Enforces anti-Red-Flag QC gates for `verify-issue`:
1. Explicit Baseline disclosure (VERIFIED_FAIL requires existing before_evidence + before_observed;
   soft baselines require explanation and cap verdict at VERIFIED_FIXED_SOFT_BASELINE).
2. Direct Fix (`BV-01`) requires observed text + screenshot; FAIL requires 2x repro;
   crash/flaky PASS requires 2x clean stability passes.
3. Bug Variants required (unless Fast Track with explicit variants_na_reason); variant FAIL requires 2x repro.
4. Targeted Regression required (unless explicit regression_na_reason) — prevents skipping blast radius.

Zero external dependencies (Python 3.9+ stdlib only).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

VALID_STATUSES = {"PASS", "FAIL", "BLOCKED"}
VALID_BASELINES = {
    "VERIFIED_FAIL",
    "TICKET_EVIDENCE_ONLY",
    "UNVERIFIED_NO_PREFIX_BUILD",
}
VALID_TRACKS = {"fast", "full"}


def _opt_int(val: object) -> Optional[int]:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, int):
        return val
    if isinstance(val, str) and val.strip().isdigit():
        return int(val.strip())
    return None


def _escape_md(text: str) -> str:
    return str(text or "").replace("|", "\\|").replace("\n", " ").strip()


def _rel_link(from_file: Path, target_str: str, workspace_root: Path) -> str:
    if not target_str:
        return "N/A"
    target = Path(target_str)
    resolved = target if target.is_absolute() else workspace_root / target
    return Path(os.path.relpath(resolved, from_file.parent)).as_posix()


def _file_exists(path_str: str, workspace_root: Path) -> bool:
    if not path_str:
        return False
    p = Path(path_str)
    resolved = p if p.is_absolute() else workspace_root / p
    return resolved.exists()


def _fmt_num(val: object) -> str:
    if isinstance(val, (int, float)):
        return f"{int(val):,}" if float(val).is_integer() else f"{val:,.2f}"
    return "N/A"


def validate_platform_payload(
    json_path: Path, workspace_root: Path
) -> Tuple[dict, List[str]]:
    raw = json.loads(json_path.read_text(encoding="utf-8"))
    errors: List[str] = []
    platform = str(raw.get("platform") or json_path.parent.name).lower()
    track = str(raw.get("track") or "full").lower()
    flaky_or_crash = bool(raw.get("flaky_or_crash", False))

    if track not in VALID_TRACKS:
        errors.append(f"[{platform}] Invalid track '{track}' (expected 'fast' or 'full').")

    # 1. Baseline gate
    baseline = raw.get("baseline")
    if not isinstance(baseline, dict):
        errors.append(f"[{platform}] Missing 'baseline' object (Before vs After disclosure required).")
        baseline = {}
    else:
        b_status = str(baseline.get("status", "")).strip().upper()
        if b_status not in VALID_BASELINES:
            errors.append(
                f"[{platform}] Invalid baseline.status '{b_status}'; expected one of {sorted(VALID_BASELINES)}."
            )
        elif b_status == "VERIFIED_FAIL":
            ev = str(baseline.get("before_evidence", "")).strip()
            obs = str(baseline.get("before_observed", "")).strip()
            if not ev:
                errors.append(f"[{platform}] baseline.status=VERIFIED_FAIL requires 'before_evidence' path.")
            elif not _file_exists(ev, workspace_root):
                errors.append(f"[{platform}] baseline.before_evidence not found on disk: {ev}")
            if not obs:
                errors.append(f"[{platform}] baseline.status=VERIFIED_FAIL requires non-empty 'before_observed'.")
        else:
            if not str(baseline.get("notes", "")).strip():
                errors.append(
                    f"[{platform}] Soft baseline ({b_status}) requires 'baseline.notes' explaining "
                    "why no pre-fix run was possible and how BV-01 exercises the triggering condition."
                )

    # 2. Direct Fix gate
    df = raw.get("direct_fix")
    if not isinstance(df, dict):
        errors.append(f"[{platform}] Missing 'direct_fix' object (BV-01).")
        df = {}
    else:
        df_status = str(df.get("status", "")).strip().upper()
        df_obs = str(df.get("observed", "")).strip()
        df_shot = str(df.get("screenshot", "")).strip()
        if df_status not in VALID_STATUSES:
            errors.append(f"[{platform}] direct_fix has invalid status '{df_status}'.")
        if not df_obs:
            errors.append(f"[{platform}] direct_fix is missing 'observed' text.")
        if df_status in {"PASS", "FAIL"}:
            if not df_shot:
                errors.append(f"[{platform}] direct_fix is missing 'screenshot' path.")
            elif not _file_exists(df_shot, workspace_root):
                errors.append(f"[{platform}] direct_fix screenshot not found: {df_shot}")
        if df_status == "FAIL":
            rr = _opt_int(df.get("repro_runs"))
            rf = _opt_int(df.get("repro_failures"))
            if rr is None or rr < 2:
                errors.append(
                    f"[{platform}] direct_fix FAIL requires 2x reproduction verification (repro_runs >= 2, got {rr!r})."
                )
            elif rf is not None and (rf < 0 or rf > rr):
                errors.append(f"[{platform}] direct_fix invalid repro_failures={rf} for repro_runs={rr}.")
        if df_status == "PASS" and flaky_or_crash:
            sr = _opt_int(df.get("stability_runs"))
            sp = _opt_int(df.get("stability_passes"))
            if sr is None or sr < 2:
                errors.append(
                    f"[{platform}] flaky_or_crash=true requires >=2 clean stability passes on direct_fix "
                    f"(stability_runs={sr!r})."
                )
            elif sp is None or sp < sr:
                errors.append(
                    f"[{platform}] flaky_or_crash=true direct_fix stability passes ({sp}/{sr}) not clean."
                )

    # If direct_fix FAILED, stopping early before variants/regression is valid (saves tokens)
    direct_failed = str((df or {}).get("status", "")).strip().upper() == "FAIL"

    # 3. Bug Variants gate
    variants = raw.get("variants")
    variants_na = str(raw.get("variants_na_reason", "")).strip()
    if variants is None:
        variants = []
    if not isinstance(variants, list):
        errors.append(f"[{platform}] 'variants' must be a list.")
        variants = []

    if not direct_failed and not variants:
        if track == "full" or not variants_na:
            errors.append(
                f"[{platform}] Missing 'variants' (Red Flag: Bug Variants hunting is required; "
                "only Fast Track may omit with explicit 'variants_na_reason')."
            )

    for idx, var in enumerate(variants, start=1):
        if not isinstance(var, dict):
            errors.append(f"[{platform}] variants[{idx}] must be an object.")
            continue
        vid = str(var.get("id") or f"BV-{idx + 1:02d}")
        vst = str(var.get("status", "")).strip().upper()
        vobs = str(var.get("observed", "")).strip()
        vshot = str(var.get("screenshot", "")).strip()
        if vst not in VALID_STATUSES:
            errors.append(f"[{platform}] {vid} has invalid status '{vst}'.")
        if not vobs:
            errors.append(f"[{platform}] {vid} is missing 'observed' text.")
        if vst in {"PASS", "FAIL"}:
            if not vshot:
                errors.append(f"[{platform}] {vid} is missing 'screenshot' path.")
            elif not _file_exists(vshot, workspace_root):
                errors.append(f"[{platform}] {vid} screenshot not found: {vshot}")
        if vst == "FAIL":
            rr = _opt_int(var.get("repro_runs"))
            if rr is None or rr < 2:
                errors.append(
                    f"[{platform}] Variant {vid} FAIL requires 2x reproduction verification (repro_runs >= 2)."
                )

    # 4. Targeted Regression (Blast Radius) gate
    regression = raw.get("regression")
    regression_na = str(raw.get("regression_na_reason", "")).strip()
    if regression is None:
        regression = []
    if not isinstance(regression, list):
        errors.append(f"[{platform}] 'regression' must be a list.")
        regression = []

    if not direct_failed and not regression and not regression_na:
        errors.append(
            f"[{platform}] Missing 'regression' entries (Red Flag: Targeted Regression around Blast Radius "
            "is required, or provide explicit 'regression_na_reason')."
        )

    for idx, reg in enumerate(regression, start=1):
        if not isinstance(reg, dict):
            errors.append(f"[{platform}] regression[{idx}] must be an object.")
            continue
        rst = str(reg.get("status", "")).strip().upper()
        if rst not in VALID_STATUSES:
            errors.append(f"[{platform}] regression[{idx}] has invalid status '{rst}'.")

    return raw, errors


def compute_platform_verdict(raw: dict) -> Tuple[str, str]:
    df = raw.get("direct_fix") or {}
    df_st = str(df.get("status", "")).upper()
    if df_st == "FAIL":
        return "FIX_FAILED", "Direct reproduction (`BV-01`) still fails on fixed build."
    if df_st == "BLOCKED":
        return "BLOCKED", "Direct reproduction (`BV-01`) is blocked."

    variants = raw.get("variants") or []
    failed_vars = [v.get("id", "BV-??") for v in variants if str(v.get("status", "")).upper() == "FAIL"]
    if failed_vars:
        return "VARIANT_FAILED", f"Direct fix passed, but variant(s) failed: {', '.join(failed_vars)}."

    regression = raw.get("regression") or []
    failed_regs = [r.get("scope", "regression") for r in regression if str(r.get("status", "")).upper() == "FAIL"]
    if failed_regs:
        return "REGRESSION_DETECTED", f"Direct fix passed, but regression detected in: {', '.join(failed_regs)}."

    blocked_any = any(
        str(x.get("status", "")).upper() == "BLOCKED" for x in (*variants, *regression)
    )
    if blocked_any:
        return "BLOCKED", "One or more variants or regression suites are blocked."

    b_status = str((raw.get("baseline") or {}).get("status", "")).upper()
    if b_status == "VERIFIED_FAIL":
        return "VERIFIED_FIXED", "Baseline confirmed (FAIL -> PASS), variants & targeted regression clean."
    return (
        "VERIFIED_FIXED_SOFT_BASELINE",
        f"Direct fix, variants & regression passed, but baseline was `{b_status}` (no pre-fix run).",
    )


def compute_overall_verdict(platform_verdicts: Dict[str, Tuple[str, str]]) -> Tuple[str, str]:
    severity = [
        "FIX_FAILED",
        "REGRESSION_DETECTED",
        "VARIANT_FAILED",
        "BLOCKED",
        "VERIFIED_FIXED_SOFT_BASELINE",
        "VERIFIED_FIXED",
    ]
    chosen = "VERIFIED_FIXED"
    reasons: List[str] = []
    for plat, (verdict, reason) in platform_verdicts.items():
        if severity.index(verdict) < severity.index(chosen):
            chosen = verdict
        reasons.append(f"{plat.upper()}: {verdict} — {reason}")
    return chosen, " | ".join(reasons)


def load_token_usage(token_dir: Optional[Path]) -> Dict[str, dict]:
    if not token_dir:
        return {}
    loaded: Dict[str, dict] = {}
    for plat in ("android", "ios"):
        p = token_dir / f"{plat}.json"
        if p.is_file():
            loaded[plat] = json.loads(p.read_text(encoding="utf-8"))
    return loaded


def write_token_summary(
    token_dir: Path, issue_id: str, run_id: str, token_data: Dict[str, dict]
) -> Optional[Path]:
    if not token_data:
        return None
    token_dir.mkdir(parents=True, exist_ok=True)
    summary_path = token_dir / "summary.md"
    lines = [
        f"# Issue Verification Token Usage — {issue_id}",
        "",
        f"- **Run ID**: `{run_id}`",
        "",
        "| Platform | Agent | Input | Output | Cached | Total Tokens | Tool Calls | Maestro Runs | Duration (s) |",
        "| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
    ]
    for plat, rec in token_data.items():
        lines.append(
            f"| {plat} | `{rec.get('agent', f'{plat}-issue-verify')}` "
            f"| {_fmt_num(rec.get('input_tokens'))} | {_fmt_num(rec.get('output_tokens'))} "
            f"| {_fmt_num(rec.get('cached_tokens'))} | **{_fmt_num(rec.get('total_tokens'))}** "
            f"| {_fmt_num(rec.get('tool_calls'))} | {_fmt_num(rec.get('maestro_runs'))} "
            f"| {_fmt_num(rec.get('duration_seconds'))} |"
        )
    lines.append("")
    summary_path.write_text("\n".join(lines), encoding="utf-8")
    return summary_path


def render_report(
    issue_id: str,
    plan_path: Optional[Path],
    platforms: Dict[str, dict],
    out_path: Path,
    workspace_root: Path,
    token_data: Dict[str, dict],
) -> str:
    platform_verdicts = {p: compute_platform_verdict(raw) for p, raw in platforms.items()}
    overall_verdict, _ = compute_overall_verdict(platform_verdicts)

    sample = next(iter(platforms.values()))
    feature = str(sample.get("feature") or "").strip()
    track = str(sample.get("track") or "full").upper()
    run_id = str(sample.get("run_id") or out_path.parent.name)
    plan_link = (
        f"[{plan_path.name}]({_rel_link(out_path, str(plan_path), workspace_root)})"
        if plan_path
        else "N/A"
    )

    badge_map = {
        "VERIFIED_FIXED": "✅ VERIFIED_FIXED",
        "VERIFIED_FIXED_SOFT_BASELINE": "🟡 VERIFIED_FIXED_SOFT_BASELINE",
        "VARIANT_FAILED": "❌ VARIANT_FAILED",
        "REGRESSION_DETECTED": "🔴 REGRESSION_DETECTED",
        "FIX_FAILED": "❌ FIX_FAILED",
        "BLOCKED": "⚠️ BLOCKED",
    }

    lines: List[str] = [
        f"# Issue Verification Report — `{issue_id}`",
        "",
        f"- **Overall Verdict**: **{badge_map.get(overall_verdict, overall_verdict)}**",
        f"- **Track**: `{track}` | **Owning Feature**: `{feature or 'N/A'}` | **Run ID**: `{run_id}`",
        f"- **Verification Plan**: {plan_link}",
        f"- **Platforms Verified**: {', '.join(p.upper() for p in platforms)}",
        "",
    ]

    if overall_verdict == "VERIFIED_FIXED_SOFT_BASELINE":
        lines.extend(
            [
                "> [!WARNING]",
                "> **Soft Baseline Disclosure:** Direct fix, variants, and targeted regression passed, "
                "but no pre-fix build run was available to self-confirm `FAIL -> PASS`. Review the Baseline notes below before closing the ticket.",
                "",
            ]
        )

    # Platform Summary Table
    lines.extend(
        [
            "## 1 · Before vs. After Summary (Baseline → Direct Fix)",
            "",
            "| Platform | Device | Baseline Status | Before Evidence | Direct Fix (`BV-01`) | After Evidence | Platform Verdict |",
            "| :--- | :--- | :---: | :---: | :---: | :---: | :--- |",
        ]
    )
    for plat, raw in platforms.items():
        b = raw.get("baseline") or {}
        df = raw.get("direct_fix") or {}
        b_ev = (
            f"[Before]({_rel_link(out_path, b.get('before_evidence', ''), workspace_root)})"
            if b.get("before_evidence")
            else "N/A"
        )
        a_ev = (
            f"[After]({_rel_link(out_path, df.get('screenshot', ''), workspace_root)})"
            if df.get("screenshot")
            else "N/A"
        )
        p_verdict, _ = platform_verdicts[plat]
        lines.append(
            f"| **{plat.upper()}** | `{raw.get('device', 'unknown')}` | `{b.get('status', 'UNKNOWN')}` "
            f"| {b_ev} | `{df.get('status', 'UNKNOWN')}` | {a_ev} | **{p_verdict}** |"
        )

    lines.extend(["", "### Direct Fix Observed Details", ""])
    for plat, raw in platforms.items():
        b = raw.get("baseline") or {}
        df = raw.get("direct_fix") or {}
        stability_note = ""
        if df.get("stability_runs"):
            stability_note = f" *(Stability: {df.get('stability_passes')}/{df.get('stability_runs')} clean passes)*"
        repro_note = ""
        if df.get("repro_runs"):
            repro_note = f" *(2x Repro: {df.get('repro_failures')}/{df.get('repro_runs')} failed)*"
        lines.extend(
            [
                f"- **{plat.upper()} Baseline (`{b.get('status')}`)**: {b.get('before_observed') or b.get('notes') or 'N/A'}",
                f"- **{plat.upper()} Post-Fix (`{df.get('status')}`)**{stability_note}{repro_note}: {df.get('observed', 'N/A')} (`{df.get('flow', 'N/A')}`)",
            ]
        )

    # Variants Section
    lines.extend(
        [
            "",
            "## 2 · Bug Variants Matrix (Fix-Shape Probes)",
            "",
            "| Platform | ID | Probe | Variant Scenario | Status | Observed | Evidence |",
            "| :--- | :---: | :--- | :--- | :---: | :--- | :---: |",
        ]
    )
    variant_count = 0
    for plat, raw in platforms.items():
        vars_list = raw.get("variants") or []
        if not vars_list:
            reason = raw.get("variants_na_reason") or "Stopped early on Direct Fix failure"
            lines.append(f"| **{plat.upper()}** | — | — | _{_escape_md(reason)}_ | N/A | — | — |")
            continue
        for var in vars_list:
            variant_count += 1
            v_ev = (
                f"[Shot]({_rel_link(out_path, var.get('screenshot', ''), workspace_root)})"
                if var.get("screenshot")
                else "N/A"
            )
            lines.append(
                f"| **{plat.upper()}** | `{var.get('id', 'BV-??')}` | {_escape_md(var.get('probe', ''))} "
                f"| {_escape_md(var.get('title', ''))} | `{var.get('status', 'UNKNOWN')}` "
                f"| {_escape_md(var.get('observed', ''))} | {v_ev} |"
            )

    # Targeted Regression Section
    lines.extend(
        [
            "",
            "## 3 · Targeted Regression (Blast Radius)",
            "",
            "| Platform | Scope | Status | Counts | Command / Reference | Notes |",
            "| :--- | :--- | :---: | :---: | :--- | :--- |",
        ]
    )
    for plat, raw in platforms.items():
        reg_list = raw.get("regression") or []
        if not reg_list:
            reason = raw.get("regression_na_reason") or "Stopped early on Direct Fix failure"
            lines.append(f"| **{plat.upper()}** | _{_escape_md(reason)}_ | N/A | — | — | — |")
            continue
        for reg in reg_list:
            counts = (
                f"{reg.get('passed', 0)}/{reg.get('total', 0)} pass ({reg.get('failed', 0)} fail)"
                if reg.get("total") is not None
                else "—"
            )
            cmd = f"`{reg['command']}`" if reg.get("command") else "—"
            lines.append(
                f"| **{plat.upper()}** | {_escape_md(reg.get('scope', ''))} | `{reg.get('status', 'UNKNOWN')}` "
                f"| {counts} | {cmd} | {_escape_md(reg.get('notes', ''))} |"
            )

    # Cross-Platform Parity Note
    if "android" in platforms and "ios" in platforms:
        lines.extend(
            [
                "",
                "## 4 · Cross-Platform Parity Reminder",
                "",
                "> Compare Android & iOS `After` screenshots and `Observed` text side-by-side on `BV-01` and all passing variants to confirm the fix did not introduce copy, layout, or state divergence.",
            ]
        )

    # Lock-In Section
    lines.extend(["", "## 5 · Regression Lock-In (Prevent Recurrence)", ""])
    if overall_verdict in {"VERIFIED_FIXED", "VERIFIED_FIXED_SOFT_BASELINE"}:
        target_feat = feature or "<feature>"
        lines.extend(
            [
                f"- Promote `bv-01-repro-*.yaml` (and high-signal variants) into `e2e/{target_feat}/{target_feat}.feature` with `@Regression @Issue-{issue_id}` and copy to `maestro/<Platform>/{target_feat}/tc-NN-<slug>.yaml`.",
                "- Zero-token guard command for future releases:",
                "```bash",
                f"python3 maestro/common/run_suite.py --feature {target_feat} --platform android --tag @Regression",
                f"python3 maestro/common/run_suite.py --feature {target_feat} --platform ios --tag @Regression",
                "```",
            ]
        )
    else:
        lines.append(
            f"- **Hold Lock-In:** Verdict is `{overall_verdict}`. Re-open issue with the evidence above and re-run `verify-issue` after the next fix build."
        )

    # Token Usage
    if token_data:
        lines.extend(
            [
                "",
                "## 6 · Token Usage Summary",
                "",
                "| Platform | Agent | Total Tokens | Tool Calls | Maestro Runs | Duration (s) |",
                "| :--- | :--- | :---: | :---: | :---: | :---: |",
            ]
        )
        for plat, rec in token_data.items():
            lines.append(
                f"| {plat} | `{rec.get('agent', f'{plat}-issue-verify')}` "
                f"| **{_fmt_num(rec.get('total_tokens'))}** | {_fmt_num(rec.get('tool_calls'))} "
                f"| {_fmt_num(rec.get('maestro_runs'))} | {_fmt_num(rec.get('duration_seconds'))} |"
            )

    lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Validate verify-issue results (anti-Red-Flag gates) and generate ISSUE-VERIFICATION-REPORT.md."
    )
    parser.add_argument("--issue", required=True, help="Issue slug/ID, e.g. app-8092 or checkout-tc-03")
    parser.add_argument("--plan", default=None, type=Path, help="Optional path to e2e/issues/<issue-id>/ISSUE-VERIFY.md")
    parser.add_argument("--android", default=None, type=Path, help="Path to android/issue-results.json")
    parser.add_argument("--ios", default=None, type=Path, help="Path to ios/issue-results.json")
    parser.add_argument("--token-usage-dir", default=None, type=Path, help="Directory with android.json/ios.json")
    parser.add_argument("--out", required=True, type=Path, help="Output path for ISSUE-VERIFICATION-REPORT.md")
    parser.add_argument("--workspace-root", default=Path.cwd(), type=Path, help="Workspace root for relative paths")
    parser.add_argument("--allow-partial", action="store_true", help="Emit report even if validation errors occur")
    args = parser.parse_args()

    if not args.android and not args.ios:
        print("ERROR: Provide at least one of --android or --ios.", file=sys.stderr)
        return 2

    ws_root = args.workspace_root.resolve()
    platforms: Dict[str, dict] = {}
    all_errors: List[str] = []

    if args.android:
        raw, errs = validate_platform_payload(args.android.resolve(), ws_root)
        platforms["android"] = raw
        all_errors.extend(errs)
    if args.ios:
        raw, errs = validate_platform_payload(args.ios.resolve(), ws_root)
        platforms["ios"] = raw
        all_errors.extend(errs)

    if all_errors:
        print("Issue verification validation failed:", file=sys.stderr)
        for err in all_errors:
            print(f"  - {err}", file=sys.stderr)
        if not args.allow_partial:
            return 1

    token_dir = args.token_usage_dir.resolve() if args.token_usage_dir else None
    token_data = load_token_usage(token_dir)

    out_path = args.out.resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    report_md = render_report(
        issue_id=args.issue,
        plan_path=args.plan.resolve() if args.plan else None,
        platforms=platforms,
        out_path=out_path,
        workspace_root=ws_root,
        token_data=token_data,
    )
    out_path.write_text(report_md, encoding="utf-8")

    sample = next(iter(platforms.values()))
    run_id = str(sample.get("run_id") or out_path.parent.name)
    if token_dir and token_data:
        write_token_summary(token_dir, args.issue, run_id, token_data)

    overall_verdict, _ = compute_overall_verdict(
        {p: compute_platform_verdict(raw) for p, raw in platforms.items()}
    )
    print(f"Wrote Issue Verification Report: {out_path} (Verdict: {overall_verdict})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
