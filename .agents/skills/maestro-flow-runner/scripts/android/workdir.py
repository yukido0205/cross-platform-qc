"""Standalone workspace directory resolver for cross-platform-qc Android runner.

Defaults to the cross-platform-qc root so the kit never writes outside the workspace.
Set ANDROID_SDLC_WORK to override explicitly.
"""
from __future__ import annotations

import os
from pathlib import Path

# .../.agents/skills/maestro-flow-runner/scripts/android/workdir.py -> parents[5] is workspace root
WORKSPACE_ROOT = Path(__file__).resolve().parents[5]


def work_dir() -> Path:
    if os.environ.get("ANDROID_SDLC_WORK"):
        return Path(os.environ["ANDROID_SDLC_WORK"]).expanduser().resolve()
    return WORKSPACE_ROOT


def maestro_dir() -> Path:
    return work_dir() / "maestro" / "Android"


def token_mark() -> Path:
    return work_dir() / "result" / ".run" / "token-start-android.json"
