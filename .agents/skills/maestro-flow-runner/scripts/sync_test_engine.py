#!/usr/bin/env python3
"""Synchronize and verify inherited Maestro Test Engine scripts from twin Dev kits.

cross-platform-qc inherits its low-level Maestro MCP proxy, device/simulator lease
managers, Figma layout checkers, flow portability scanner, and suite runners from:
  - android-agentic-sdlc (Android Dev Twin)
  - ios-agentic-sdlc     (iOS Dev Twin)

while preserving strict cross-platform-qc workspace containment (`result/.run/`,
`maestro/<Platform>/_shared/popups.json`) and `TC-NN` / `BV-NN` flow ID conventions.

Usage:
  # Check for upstream drift (or verify standalone integrity in CI when twin repos are absent)
  python3 .agents/skills/maestro-flow-runner/scripts/sync_test_engine.py --check

  # Pull & apply latest upstream engine upgrades from sibling android-agentic-sdlc & ios-agentic-sdlc
  python3 .agents/skills/maestro-flow-runner/scripts/sync_test_engine.py --apply
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import py_compile
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

# .../.agents/skills/maestro-flow-runner/scripts/sync_test_engine.py -> parents[4] is workspace root
WORKSPACE_ROOT = Path(__file__).resolve().parents[4]
RUNNER_SCRIPTS = WORKSPACE_ROOT / ".agents" / "skills" / "maestro-flow-runner" / "scripts"
AUTHOR_SCRIPTS = WORKSPACE_ROOT / ".agents" / "skills" / "maestro-flow-author" / "scripts"

TransformFn = Callable[[str], str]


def _replace_exact(text: str, old: str, new: str, *, label: str, count: int = 1) -> str:
    found = text.count(old)
    if found < count:
        raise RuntimeError(
            f"[{label}] Upstream anchor mismatch (expected >= {count} occurrence(s), found {found}):\n{old[:180]}"
        )
    return text.replace(old, new, count) if count > 0 else text.replace(old, new)


def _transform_top_token_usage(src: str) -> str:
    """Keep token-start mark strictly inside <WORKSPACE_ROOT>/result/.run/token-start.json."""
    old_mark = 'MARK = ".maestro/.run/token-start.json"  # outside app/build, so `./gradlew clean` cannot delete it mid-run'
    new_mark = (
        '_QC_ROOT = os.path.abspath(os.path.join(_SCRIPT_DIR, "..", "..", "..", ".."))\n'
        'MARK = os.environ.get("QC_TOKEN_MARK") or os.path.join(_QC_ROOT, "result", ".run", "token-start.json")'
    )
    return _replace_exact(src, old_mark, new_mark, label="scripts/token-usage.py")


def _transform_platform_token_usage(src: str) -> str:
    """Bind platform token-usage.py to its platform `workdir.token_mark()` inside result/.run/."""
    old_mark = 'MARK = ".maestro/.run/token-start.json"  # outside app/build, so `./gradlew clean` cannot delete it mid-run'
    new_mark = (
        "from workdir import token_mark\n\n"
        'MARK = os.environ.get("QC_TOKEN_MARK") or str(token_mark())  # strictly inside <WORKSPACE_ROOT>/result/.run/'
    )
    return _replace_exact(src, old_mark, new_mark, label="platform/token-usage.py")


def _transform_ios_sim_lease(src: str) -> str:
    """Preserve backward-compatible IOS_APP_DERIVED_DATA env var alongside IOS_DERIVED_DATA_PATH."""
    old = '    env_dd = os.environ.get("IOS_DERIVED_DATA_PATH", "").strip()'
    new = (
        '    env_dd = (\n'
        '        os.environ.get("IOS_DERIVED_DATA_PATH", "").strip()\n'
        '        or os.environ.get("IOS_APP_DERIVED_DATA", "").strip()\n'
        "    )"
    )
    return _replace_exact(src, old, new, label="ios/sim_lease.py")


def _transform_ios_flow_metadata(src: str) -> str:
    """Widen iOS flow metadata extraction to recognize cross-platform-qc `TC-NN` and `BV-NN` IDs."""
    out = _replace_exact(
        src,
        'AC_PREFIX_RE = re.compile(r"^((?:AC|R)[-_]?\\d+)\\s*(?:[:—\\-]+\\s*|\\s+)(.+)$", re.IGNORECASE)',
        'AC_PREFIX_RE = re.compile(r"^((?:AC|TC|BV|R)[-_]?\\d+)\\s*(?:[:—\\-]+\\s*|\\s+)(.+)$", re.IGNORECASE)',
        label="ios/flow_metadata.py:AC_PREFIX_RE",
    )
    out = _replace_exact(
        out,
        'm_file = re.match(r"^((?:ac|r|smoke|test)[-_]?\\d+)[-_]?(.*)\\.(?:yaml|yml)$", base, re.IGNORECASE)',
        'm_file = re.match(r"^((?:ac|tc|bv|r|smoke|test)[-_]?\\d+)[-_]?(.*)\\.(?:yaml|yml)$", base, re.IGNORECASE)',
        label="ios/flow_metadata.py:m_file",
    )
    out = _replace_exact(
        out,
        'ac_match = re.search(r"((?:AC|R)-\\d+)\\s*(?:\\([^)]*\\))?\\s*[:—\\-]\\s*(.+)", comment, re.IGNORECASE)',
        'ac_match = re.search(r"((?:AC|TC|BV|R)-\\d+)\\s*(?:\\([^)]*\\))?\\s*[:—\\-]\\s*(.+)", comment, re.IGNORECASE)',
        label="ios/flow_metadata.py:ac_match",
    )
    return out


def _transform_ios_suite_runner(src: str) -> str:
    """Require explicit bundle ID in standalone black-box QC mode if not declared in flow headers."""
    out = _replace_exact(
        src,
        'DEFAULT_BUNDLE_ID = os.environ.get("IOS_BUNDLE_ID", "com.example.app")',
        'DEFAULT_BUNDLE_ID = os.environ.get("IOS_BUNDLE_ID", "")',
        label="ios/suite-runner.py:DEFAULT_BUNDLE_ID",
    )
    out = _replace_exact(
        out,
        "    if not args.app_pkg:\n        args.app_pkg = DEFAULT_BUNDLE_ID\n    app_process = resolve_app_process(device_id, args.app_pkg)",
        (
            "    if not args.app_pkg:\n"
            "        args.app_pkg = DEFAULT_BUNDLE_ID\n"
            "    if not args.app_pkg:\n"
            '        sys.exit("BLOCKED: No bundle id detected. Set literal `appId:` in flows, pass --bundle-id, or set IOS_BUNDLE_ID.")\n'
            "    app_process = resolve_app_process(device_id, args.app_pkg)"
        ),
        label="ios/suite-runner.py:bundle_id_guard",
    )
    return out


def _transform_android_suite_runner(src: str) -> str:
    """Adapt upstream Android suite-runner.py for cross-platform-qc containment, popups, and TC/BV IDs."""
    # 1. Import QC Android workdir helpers (`maestro_dir`, `token_mark`)
    out = _replace_exact(
        src,
        "try:\n    import session_transcript\nexcept ImportError:\n    session_transcript = None  # type: ignore[assignment]",
        (
            "try:\n"
            "    import session_transcript\n"
            "except ImportError:\n"
            "    session_transcript = None  # type: ignore[assignment]\n\n"
            "from workdir import maestro_dir, token_mark"
        ),
        label="android/suite-runner.py:workdir_import",
    )
    # 2. Update preflight CLI usage hint to QC path
    out = _replace_exact(
        out,
        "python3 skills/test-runner/scripts/suite-runner.py <target> -m step --install",
        "python3 .agents/skills/maestro-flow-runner/scripts/android/suite-runner.py <target> -m step --install",
        label="android/suite-runner.py:preflight_hint",
    )
    # 3. Widen flow metadata extraction to recognize `tc-NN-*` and `bv-NN-*`
    out = _replace_exact(
        out,
        'm_file = re.match(r"^((?:ac|r|smoke|test)[-_]?\\d+)[-_]?(.*)\\.(?:yaml|yml)$", base, re.IGNORECASE)',
        'm_file = re.match(r"^((?:ac|tc|bv|r|smoke|test)[-_]?\\d+)[-_]?(.*)\\.(?:yaml|yml)$", base, re.IGNORECASE)',
        label="android/suite-runner.py:m_file",
    )
    out = _replace_exact(
        out,
        'ac_match = re.search(r"((?:AC|R)-\\d+)\\s*[:—\\-]\\s*(.+)", comment, re.IGNORECASE)',
        'ac_match = re.search(r"((?:AC|TC|BV|R)-\\d+)\\s*[:—\\-]\\s*(.+)", comment, re.IGNORECASE)',
        label="android/suite-runner.py:ac_match",
    )
    out = _replace_exact(
        out,
        'm_yn = re.match(r"^((?:AC|R)[-_]?\\d+)\\s*(?:[:—\\-]+\\s*|\\s+)(.+)$", yaml_name, re.IGNORECASE)',
        'm_yn = re.match(r"^((?:AC|TC|BV|R)[-_]?\\d+)\\s*(?:[:—\\-]+\\s*|\\s+)(.+)$", yaml_name, re.IGNORECASE)',
        label="android/suite-runner.py:m_yn",
    )
    # 4. Load popups from `maestro/Android/_shared/popups.json` as well as `.maestro/_shared/popups.json`
    old_popups = (
        '    candidates = [Path.cwd() / ".maestro" / "_shared" / "popups.json"]\n'
        "    p = Path(target_str).resolve()\n"
        "    for parent in [p, *p.parents]:\n"
        '        if parent.name == ".maestro":\n'
        '            candidates.insert(0, parent / "_shared" / "popups.json")\n'
        "            break"
    )
    new_popups = (
        '    candidates = [maestro_dir() / "_shared" / "popups.json", Path.cwd() / ".maestro" / "_shared" / "popups.json"]\n'
        "    p = Path(target_str).resolve()\n"
        "    for parent in [p, *p.parents]:\n"
        '        if parent.name in (".maestro", "Android"):\n'
        '            cand_p = parent / "_shared" / "popups.json"\n'
        "            if cand_p not in candidates:\n"
        "                candidates.insert(0, cand_p)\n"
        "            break"
    )
    out = _replace_exact(out, old_popups, new_popups, label="android/suite-runner.py:load_popup_rules")
    # 5. Route token-start mark to `<WORKSPACE_ROOT>/result/.run/token-start-android.json`
    out = _replace_exact(
        out,
        'mark = Path(".maestro/.run/token-start.json")',
        "mark = token_mark()",
        label="android/suite-runner.py:token_mark",
        count=2,
    )
    return out


@dataclass(frozen=True)
class SyncMapping:
    source_kit: str  # "android" | "ios"
    source_rel: str
    target_rel: str
    transform: Optional[TransformFn] = None


SYNC_MANIFEST: tuple[SyncMapping, ...] = (
    # Shared MCP proxy & transcript / token utilities
    SyncMapping(
        "android",
        "scripts/maestro-mcp-wrapper.py",
        ".agents/skills/maestro-flow-runner/scripts/maestro-mcp-wrapper.py",
    ),
    SyncMapping(
        "android",
        "skills/test-runner/scripts/session_transcript.py",
        ".agents/skills/maestro-flow-runner/scripts/session_transcript.py",
    ),
    SyncMapping(
        "android",
        "skills/test-runner/scripts/token-usage.py",
        ".agents/skills/maestro-flow-runner/scripts/token-usage.py",
        transform=_transform_top_token_usage,
    ),
    # Android platform runner & helpers
    SyncMapping(
        "android",
        "skills/test-runner/scripts/session_transcript.py",
        ".agents/skills/maestro-flow-runner/scripts/android/session_transcript.py",
    ),
    SyncMapping(
        "android",
        "skills/test-runner/scripts/device.py",
        ".agents/skills/maestro-flow-runner/scripts/android/device.py",
    ),
    SyncMapping(
        "android",
        "skills/test-runner/scripts/suite-runner.py",
        ".agents/skills/maestro-flow-runner/scripts/android/suite-runner.py",
        transform=_transform_android_suite_runner,
    ),
    SyncMapping(
        "android",
        "skills/test-runner/scripts/token-usage.py",
        ".agents/skills/maestro-flow-runner/scripts/android/token-usage.py",
        transform=_transform_platform_token_usage,
    ),
    # iOS platform runner & helpers (ios/workdir.py is owned directly by cross-platform-qc)
    SyncMapping(
        "ios",
        "skills/ios-test-runner/scripts/session_transcript.py",
        ".agents/skills/maestro-flow-runner/scripts/ios/session_transcript.py",
    ),
    SyncMapping(
        "ios",
        "skills/ios-test-runner/scripts/device.py",
        ".agents/skills/maestro-flow-runner/scripts/ios/device.py",
    ),
    SyncMapping(
        "ios",
        "skills/ios-test-runner/scripts/failure_digest.py",
        ".agents/skills/maestro-flow-runner/scripts/ios/failure_digest.py",
    ),
    SyncMapping(
        "ios",
        "skills/ios-test-runner/scripts/failure_triage.py",
        ".agents/skills/maestro-flow-runner/scripts/ios/failure_triage.py",
    ),
    SyncMapping(
        "ios",
        "skills/ios-test-runner/scripts/flow_metadata.py",
        ".agents/skills/maestro-flow-runner/scripts/ios/flow_metadata.py",
        transform=_transform_ios_flow_metadata,
    ),
    SyncMapping(
        "ios",
        "skills/ios-test-runner/scripts/maestro_commands.py",
        ".agents/skills/maestro-flow-runner/scripts/ios/maestro_commands.py",
    ),
    SyncMapping(
        "ios",
        "skills/ios-test-runner/scripts/run_checkpoint.py",
        ".agents/skills/maestro-flow-runner/scripts/ios/run_checkpoint.py",
    ),
    SyncMapping(
        "ios",
        "skills/ios-test-runner/scripts/sim_lease.py",
        ".agents/skills/maestro-flow-runner/scripts/ios/sim_lease.py",
        transform=_transform_ios_sim_lease,
    ),
    SyncMapping(
        "ios",
        "skills/ios-test-runner/scripts/suite-runner.py",
        ".agents/skills/maestro-flow-runner/scripts/ios/suite-runner.py",
        transform=_transform_ios_suite_runner,
    ),
    SyncMapping(
        "ios",
        "skills/ios-test-runner/scripts/terminal_launch.py",
        ".agents/skills/maestro-flow-runner/scripts/ios/terminal_launch.py",
    ),
    SyncMapping(
        "ios",
        "skills/ios-test-runner/scripts/token-usage.py",
        ".agents/skills/maestro-flow-runner/scripts/ios/token-usage.py",
    ),
    # Flow authoring portability analyzer (validate-flow.py & extract-acceptance.sh are QC supersets)
    SyncMapping(
        "ios",
        "skills/ios-test-author/scripts/flow_portability.py",
        ".agents/skills/maestro-flow-author/scripts/flow_portability.py",
    ),
)

STANDALONE_REQUIRED_MARKERS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        ".agents/skills/maestro-flow-runner/scripts/maestro-mcp-wrapper.py",
        ("MAESTRO_WRAPPER_MAX_INSPECTS", "CIRCUIT BREAKER: inspect_screen limit"),
    ),
    (
        ".agents/skills/maestro-flow-runner/scripts/android/suite-runner.py",
        ("def _device_gate(", "def try_acquire_device_lock(", "def mark_device_lock_handoff(", "from workdir import maestro_dir, token_mark"),
    ),
    (
        ".agents/skills/maestro-flow-runner/scripts/android/device.py",
        ("def resolve_driver_host_port(", "def preferred_driver_port_for_serial("),
    ),
    (
        ".agents/skills/maestro-flow-runner/scripts/ios/sim_lease.py",
        ("def _device_gate(", "def try_acquire(", "def mark_handoff("),
    ),
    (
        ".agents/skills/maestro-flow-runner/scripts/ios/device.py",
        ("def resolve_driver_host_port(", "IOS_DRIVER_BASE_PORT = 22087"),
    ),
    (
        ".agents/skills/maestro-flow-runner/scripts/ios/suite-runner.py",
        ("def resolve_app_process(", "sim_lease.mark_handoff("),
    ),
    (
        ".agents/skills/maestro-flow-author/scripts/flow_portability.py",
        ("UUID_LITERAL", "RECORD_ID_LITERAL", "LONG_NUMERIC_ID"),
    ),
)


def _sha12(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def resolve_twin_repos(
    android_arg: Optional[str] = None,
    ios_arg: Optional[str] = None,
) -> tuple[Optional[Path], Optional[Path]]:
    parent = WORKSPACE_ROOT.parent
    cand_android = Path(android_arg).expanduser().resolve() if android_arg else (parent / "android-agentic-sdlc")
    cand_ios = Path(ios_arg).expanduser().resolve() if ios_arg else (parent / "ios-agentic-sdlc")
    return (
        cand_android if cand_android.is_dir() else None,
        cand_ios if cand_ios.is_dir() else None,
    )


def verify_standalone_integrity() -> list[str]:
    """Verify required files, syntax, and upgraded capability markers even without twin repos."""
    errors: list[str] = []
    for item in SYNC_MANIFEST:
        target = WORKSPACE_ROOT / item.target_rel
        if not target.is_file():
            errors.append(f"Missing inherited file: {item.target_rel}")
            continue
        if target.suffix == ".py":
            try:
                py_compile.compile(str(target), doraise=True)
            except py_compile.PyCompileError as exc:
                errors.append(f"Syntax error in {item.target_rel}: {exc}")

    for rel_path, markers in STANDALONE_REQUIRED_MARKERS:
        target = WORKSPACE_ROOT / rel_path
        if not target.is_file():
            continue
        content = target.read_text(encoding="utf-8")
        for marker in markers:
            if marker not in content:
                errors.append(f"{rel_path}: missing required capability marker '{marker}'")

    for workdir_rel in (
        ".agents/skills/maestro-flow-runner/scripts/android/workdir.py",
        ".agents/skills/maestro-flow-runner/scripts/ios/workdir.py",
    ):
        if not (WORKSPACE_ROOT / workdir_rel).is_file():
            errors.append(f"Missing QC containment module: {workdir_rel}")

    return errors


def run_sync(
    *,
    apply_changes: bool,
    android_repo: Optional[Path],
    ios_repo: Optional[Path],
    require_upstreams: bool = False,
) -> tuple[bool, dict]:
    roots = {"android": android_repo, "ios": ios_repo}
    have_both = android_repo is not None and ios_repo is not None

    if (apply_changes or require_upstreams) and not have_both:
        missing = [k for k, v in roots.items() if v is None]
        return False, {
            "mode": "apply" if apply_changes else "check",
            "upstream_available": False,
            "error": f"Twin upstream repo(s) not found: {', '.join(missing)}. Pass --android-repo / --ios-repo.",
        }

    records: list[dict] = []
    drifted: list[str] = []
    updated: list[str] = []
    errors: list[str] = []

    if have_both:
        for item in SYNC_MANIFEST:
            src_root = roots[item.source_kit]
            assert src_root is not None
            src_path = src_root / item.source_rel
            dst_path = WORKSPACE_ROOT / item.target_rel
            if not src_path.is_file():
                errors.append(f"Upstream source missing: {src_path}")
                continue
            raw_src = src_path.read_text(encoding="utf-8")
            try:
                expected = item.transform(raw_src) if item.transform else raw_src
            except Exception as exc:
                errors.append(f"Transform failed for {item.target_rel}: {exc}")
                continue

            current = dst_path.read_text(encoding="utf-8") if dst_path.is_file() else None
            in_sync = current == expected

            if not in_sync:
                if apply_changes:
                    dst_path.parent.mkdir(parents=True, exist_ok=True)
                    dst_path.write_text(expected, encoding="utf-8")
                    if os.access(src_path, os.X_OK):
                        dst_path.chmod(dst_path.stat().st_mode | 0o111)
                    updated.append(item.target_rel)
                    in_sync = True
                else:
                    drifted.append(item.target_rel)

            records.append(
                {
                    "target": item.target_rel,
                    "source": f"{item.source_kit}:{item.source_rel}",
                    "adapted": item.transform is not None,
                    "expected_sha": _sha12(expected),
                    "current_sha": _sha12(expected if (apply_changes and in_sync) else (current or "")),
                    "in_sync": in_sync,
                }
            )

    errors.extend(verify_standalone_integrity())
    ok = not errors and not drifted
    return ok, {
        "mode": "apply" if apply_changes else "check",
        "upstream_available": have_both,
        "checked_files": len(SYNC_MANIFEST),
        "updated_count": len(updated),
        "updated": updated,
        "drifted_count": len(drifted),
        "drifted": drifted,
        "errors": errors,
        "files": records,
    }


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Sync or check cross-platform-qc's inherited Maestro test engine against twin Dev repos."
    )
    grp = parser.add_mutually_exclusive_group(required=True)
    grp.add_argument("--check", action="store_true", help="Verify zero drift (and standalone integrity)")
    grp.add_argument("--apply", action="store_true", help="Sync & adapt latest files from twin Dev repos")
    parser.add_argument("--android-repo", default=None, help="Path to android-agentic-sdlc repository")
    parser.add_argument("--ios-repo", default=None, help="Path to ios-agentic-sdlc repository")
    parser.add_argument(
        "--require-upstreams",
        action="store_true",
        help="Fail --check if sibling android-agentic-sdlc or ios-agentic-sdlc is absent",
    )
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    args = parser.parse_args(argv)

    android_repo, ios_repo = resolve_twin_repos(args.android_repo, args.ios_repo)
    ok, report = run_sync(
        apply_changes=args.apply,
        android_repo=android_repo,
        ios_repo=ios_repo,
        require_upstreams=args.require_upstreams,
    )

    if args.json:
        print(json.dumps(report, indent=2))
        return 0 if ok else 1

    if report.get("error"):
        print(f"ERROR: {report['error']}", file=sys.stderr)
        return 1

    if args.apply:
        print(
            f"✅ Synced {report['checked_files']} inherited test-engine files "
            f"({report['updated_count']} updated, {len(report['errors'])} errors)."
        )
        for rel in report["updated"]:
            print(f"   • updated: {rel}")
    else:
        src_label = "upstream twin repos + standalone integrity" if report["upstream_available"] else "standalone integrity (twin repos not mounted)"
        if ok:
            print(f"✅ Test engine check PASSED ({report['checked_files']} files verified via {src_label}).")
        else:
            print(f"❌ Test engine check FAILED ({report['drifted_count']} drifted, {len(report['errors'])} error(s)):", file=sys.stderr)
            for rel in report["drifted"]:
                print(f"   • drifted: {rel}", file=sys.stderr)

    for err in report.get("errors") or []:
        print(f"   ✖ {err}", file=sys.stderr)

    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
