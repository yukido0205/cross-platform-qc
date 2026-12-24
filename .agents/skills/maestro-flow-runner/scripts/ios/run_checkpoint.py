"""checkpoint.json counts and the epic summary table, scoped to the flows of the current run.

The stored `passed` / `failed` totals drift on `--resume`: a flow that failed last time and passes
now was counted in both, and flows outside this run's filter were counted too. Counts are therefore
always recomputed from the `completed` entries of the active flows.
"""
import os


def recompute_counts(checkpoint_data: dict, active_paths: set) -> tuple:
    """Rewrites and returns (passed, failed) from `completed` entries of the active flows only."""
    completed = checkpoint_data.get("completed") or {}
    passed = sum(1 for p in active_paths if completed.get(p, {}).get("status") == "PASSED")
    failed = sum(1 for p in active_paths if completed.get(p, {}).get("status") == "FAILED")
    checkpoint_data["passed"], checkpoint_data["failed"] = passed, failed
    return passed, failed


def write_summary(path, checkpoint_data: dict, active_paths: set, header: str) -> None:
    """Markdown table of this run's flows; a dismissed overlay rule is shown next to the evidence."""
    with open(path, "w", encoding="utf-8") as f:
        f.write(header)
        f.write("| Step | AC | Title | Result | Duration | Evidence / Issue |\n")
        f.write("|---|---|---|---|---|---|\n")
        for p, d in (checkpoint_data.get("completed") or {}).items():
            if p not in active_paths:
                continue
            status_icon = "✅ Passed" if d["status"] == "PASSED" else "❌ FAILED"
            step_col = d.get("step") or "—"
            evidence = f"[{os.path.basename(d['issue'])}]({d['issue']})" if "issue" in d else f"`{os.path.basename(p)}`"
            if d.get("overlay_dismissed"):
                evidence += f" (overlay: `{d['overlay_dismissed']}`)"
            f.write(f"| {step_col} | {d['ac']} | {d['title']} | {status_icon} | {d['duration']}s | {evidence} |\n")
