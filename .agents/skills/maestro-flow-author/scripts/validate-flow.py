#!/usr/bin/env python3
"""
validate-flow.py — Standalone static validator for Maestro YAML flows (Android & iOS).

Enforces:
1. Flow file naming: tc-NN-<slug>.yaml (verify-feature), bv-NN-<slug>.yaml (verify-issue), ac-NN-<slug>.yaml, or _*.yaml helpers
2. Anti-flakiness checks:
   - Prohibits hardcoded coordinate taps (point: "x, y")
   - Requires assertions (assertVisible, assertTrue, assertNotVisible) on non-helper flows
   - Warns on excessive sleep commands (prefer extendedWaitUntil)
   - Warns when a flow is not standalone (no launchApp / runFlow precondition)
   - Errors on a non-optional runFlow whose target file does not exist
   - Warns on account-specific selector literals (email / phone) that break portability
3. popups.json overlay rules: specific selectors, safe actions
   - Android: id / text / content_desc; tap / back
   - iOS: id / text; tap only (no Back key)

Zero external dependencies (Python 3.8+ stdlib only).
"""

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from flow_portability import account_portability_warnings, runflow_targets  # noqa: E402

GREEN = "\033[92m"
YELLOW = "\033[93m"
RED = "\033[91m"
BLUE = "\033[94m"
BOLD = "\033[1m"
RESET = "\033[0m"

FILE_PATTERN = re.compile(r"^((?:tc|ac|bv)-\d{2}-[a-z0-9-]+\.yaml|_.*\.yaml)$")
ASSERTION_PATTERN = re.compile(r"^\s*-\s*(assertVisible|assertTrue|assertNotVisible):", re.MULTILINE)
COORDINATE_TAP_PATTERN = re.compile(r"point:\s*[\"']?\s*\d+\s*,\s*\d+", re.IGNORECASE)
EXCESSIVE_SLEEP_PATTERN = re.compile(r"^\s*-\s*sleep:\s*(\d+)", re.MULTILINE)
PRECONDITION_PATTERN = re.compile(r"^\s*-\s*(launchApp|runFlow)\b", re.MULTILINE)

TOO_BROAD_POPUP_SELECTORS = {
    "ok", "cancel", "yes", "no", "close", "dismiss", "done", "allow", "continue",
    ".*", ".+", ".*close.*", ".*ok.*", "tl_.*",
}


def detect_platform(path: Path, explicit: str) -> str:
    if explicit != "auto":
        return explicit
    parts = {p.lower() for p in path.parts}
    if "ios" in parts:
        return "ios"
    if "android" in parts:
        return "android"
    return "ios"


def validate_file(path: Path) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []

    filename = path.name
    is_helper = filename.startswith("_")

    if not FILE_PATTERN.match(filename):
        errors.append(
            f"Invalid filename '{filename}'. Test flows must match 'tc-NN-<slug>.yaml', "
            f"'bv-NN-<slug>.yaml', or 'ac-NN-<slug>.yaml', and helpers must start with '_' (e.g. _nav-home.yaml)."
        )

    try:
        content = path.read_text(encoding="utf-8")
    except Exception as exc:
        errors.append(f"Cannot read file: {exc}")
        return errors, warnings

    if not content.strip():
        errors.append("File is empty.")
        return errors, warnings

    coord_matches = COORDINATE_TAP_PATTERN.findall(content)
    if coord_matches:
        errors.append(
            f"Prohibited coordinate tap detected ({coord_matches[0]}). "
            f"Use resource ID ('id: ...') or text ('text: ...') selectors instead."
        )

    if not is_helper:
        if not ASSERTION_PATTERN.search(content):
            errors.append(
                "Missing test assertion. Test flows must contain at least one "
                "'assertVisible', 'assertTrue', or 'assertNotVisible'."
            )
        if not PRECONDITION_PATTERN.search(content):
            warnings.append(
                "No 'launchApp' or 'runFlow' precondition. Frozen flows should start from app launch "
                "or a _nav/ subflow so runners can execute each flow standalone."
            )

    if path.parent.name != "templates":
        for ref, is_optional in runflow_targets(content):
            if "${" in ref or is_optional:
                continue
            resolved = (path.parent / ref).resolve()
            if not resolved.is_file():
                errors.append(f"Missing runFlow target '{ref}' (resolved to '{resolved}').")
        warnings.extend(account_portability_warnings(content))

    for ms_str in EXCESSIVE_SLEEP_PATTERN.findall(content):
        if int(ms_str) >= 5000:
            warnings.append(
                f"Sleep of {ms_str}ms detected. Prefer 'extendedWaitUntil: {{ visible: ..., timeout: ... }}'."
            )

    return errors, warnings


def _broad(val) -> bool:
    v = str(val or "").strip().lower().strip("^$")
    return bool(v) and v in TOO_BROAD_POPUP_SELECTORS


def validate_popups_json(path: Path, platform: str) -> list[str]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        return [f"Invalid JSON: {exc}"]
    rules = data.get("rules") if isinstance(data, dict) else None
    if not isinstance(rules, list):
        return ["Must contain a 'rules' list."]

    selector_keys = ("id", "text") if platform == "ios" else ("id", "text", "content_desc")
    errors: list[str] = []
    for idx, rule in enumerate(rules, start=1):
        if not isinstance(rule, dict):
            errors.append(f"Rule #{idx} must be an object.")
            continue
        if rule.get("enabled") is False:
            continue
        name = rule.get("name") or f"rule-{idx}"
        when = rule.get("when_visible")
        if not isinstance(when, dict) or not any(when.get(k) for k in selector_keys):
            errors.append(f"Rule '{name}': 'when_visible' needs one of {selector_keys}.")
        else:
            unknown = sorted(set(when) - set(selector_keys))
            if unknown:
                errors.append(f"Rule '{name}': unsupported when_visible keys for {platform}: {unknown}.")
            for key in selector_keys:
                if _broad(when.get(key)):
                    errors.append(
                        f"Rule '{name}': 'when_visible.{key}' ('{when[key]}') is too broad; "
                        f"use the overlay's own container id or title."
                    )
        actions = rule.get("actions")
        if not isinstance(actions, list) or not actions:
            errors.append(f"Rule '{name}': needs a non-empty 'actions' list.")
            continue
        for action in actions:
            if not isinstance(action, dict):
                errors.append(f"Rule '{name}': each action must be an object.")
                continue
            atype = action.get("type")
            if platform == "android" and atype == "back":
                continue
            if atype != "tap" or not any(action.get(k) for k in selector_keys):
                hint = "{\"type\": \"tap\", \"id\"|\"text\": ...}" if platform == "ios" else "tap or back"
                errors.append(f"Rule '{name}': invalid action for {platform}; expected {hint}.")
            elif _broad(action.get("id")):
                errors.append(f"Rule '{name}': action id '{action.get('id')}' is too broad.")
    return errors


def find_popups_json(target_path: Path) -> list[Path]:
    found: list[Path] = []
    for cand in (target_path / "popups.json", target_path / "_shared" / "popups.json"):
        if cand.is_file():
            found.append(cand)
    for parent in (target_path, *target_path.parents):
        if parent.name in {"Android", "iOS", ".maestro"}:
            p = parent / "_shared" / "popups.json"
            if p.is_file() and p not in found:
                found.append(p)
            break
    return found


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate Maestro YAML flows for cross-platform-qc.")
    parser.add_argument("target", help="Path to a YAML file or directory of flows")
    parser.add_argument("--platform", choices=["auto", "android", "ios"], default="auto",
                        help="Platform rules for popups.json (default: auto-detect from path)")
    args = parser.parse_args()

    target_path = Path(args.target).resolve()
    if not target_path.exists():
        print(f"{RED}Target not found: {target_path}{RESET}")
        return 1

    if target_path.is_file():
        files = [target_path]
    else:
        files = sorted(
            p for p in target_path.rglob("*.yaml")
            if "e2e-runs" not in p.relative_to(target_path).parts
        )

    if not files:
        print(f"{RED}No .yaml files found in {target_path}{RESET}")
        return 1

    print(f"\n{BOLD}{BLUE}==================================================")
    print("  MAESTRO FLOW VALIDATOR (cross-platform-qc)")
    print(f"  Target: {target_path}")
    print(f"  Files : {len(files)}")
    print(f"=================================================={RESET}\n")

    total_errors = 0
    total_warnings = 0

    base_dir = target_path if target_path.is_dir() else target_path.parent
    for pf in find_popups_json(base_dir):
        platform = detect_platform(pf, args.platform)
        p_errors = validate_popups_json(pf, platform)
        total_errors += len(p_errors)
        print(f"{RED}FAIL{RESET}  {BOLD}{pf}{RESET} ({platform})" if p_errors else f"{GREEN}PASS{RESET}  {pf} ({platform})")
        for err in p_errors:
            print(f"      {RED}✖ Error:{RESET} {err}")

    for flow in files:
        try:
            rel_path = flow.relative_to(Path.cwd())
        except ValueError:
            rel_path = flow.name

        errors, warnings = validate_file(flow)
        total_errors += len(errors)
        total_warnings += len(warnings)

        if errors:
            print(f"{RED}FAIL{RESET}  {BOLD}{rel_path}{RESET}")
            for err in errors:
                print(f"      {RED}✖ Error:{RESET} {err}")
            for wrn in warnings:
                print(f"      {YELLOW}⚠ Warning:{RESET} {wrn}")
        elif warnings:
            print(f"{YELLOW}WARN{RESET}  {BOLD}{rel_path}{RESET}")
            for wrn in warnings:
                print(f"      {YELLOW}⚠ Warning:{RESET} {wrn}")
        else:
            print(f"{GREEN}PASS{RESET}  {rel_path}")

    print(f"\n{BOLD}Summary:{RESET} {len(files)} files scanned | {RED}{total_errors} errors{RESET} | {YELLOW}{total_warnings} warnings{RESET}")
    if total_errors > 0:
        print(f"{RED}{BOLD}Validation failed.{RESET} Please fix errors before running test suites.\n")
        return 1
    print(f"{GREEN}{BOLD}All flows passed validation!{RESET}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
