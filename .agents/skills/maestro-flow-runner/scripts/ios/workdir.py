"""Standalone workspace directory resolver for cross-platform-qc iOS runner.

Defaults to the cross-platform-qc root so the kit never writes outside the workspace.
Set IOS_SDLC_WORK to override explicitly.
"""
import os
from pathlib import Path

# .../.agents/skills/maestro-flow-runner/scripts/ios/workdir.py -> parents[5] is workspace root
WORKSPACE_ROOT = Path(__file__).resolve().parents[5]


def work_dir() -> Path:
    if os.environ.get("IOS_SDLC_WORK"):
        return Path(os.environ["IOS_SDLC_WORK"]).expanduser()
    return WORKSPACE_ROOT


def maestro_dir() -> Path:
    return work_dir() / "maestro" / "iOS"


def token_mark() -> Path:
    return work_dir() / "result" / ".run" / "token-start-ios.json"
