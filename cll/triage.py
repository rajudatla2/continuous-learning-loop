from __future__ import annotations

from pathlib import Path

from cll.models import CLLConfig, FAILURE_CAUSES
from cll.store import (
    load_reflect_state,
    read_jsonl,
    reflect_key,
    save_reflect_state,
    write_jsonl,
)


def triage_verdict(
    config: CLLConfig,
    *,
    run_id: str,
    story: str,
    ac: str,
    failure_cause: str,
) -> dict[str, object]:
    if failure_cause not in FAILURE_CAUSES or failure_cause == "unknown":
        raise ValueError(f"failure_cause must be one of {sorted(FAILURE_CAUSES - {'unknown'})}")

    verdicts_dir = Path(config.data_root, "verdicts")
    updated = False
    matched_row: dict[str, object] | None = None

    for path in sorted(verdicts_dir.glob("*.jsonl")):
        rows = read_jsonl(path)
        changed = False
        for row in rows:
            if not _matches_verdict(row, run_id, story, ac):
                continue
            row["failure_cause"] = failure_cause
            matched_row = row
            changed = True
            updated = True
        if changed:
            write_jsonl(path, rows)

    if not updated:
        return {"updated": False, "run_id": run_id, "story": story, "ac": ac}

    reflect_state = load_reflect_state(config.reflect_state_file)
    if matched_row is not None:
        key = reflect_key(matched_row)
        reflect_state.get("reflected_keys", {}).pop(key, None)
        save_reflect_state(config.reflect_state_file, reflect_state)

    return {
        "updated": True,
        "run_id": run_id,
        "story": story,
        "ac": ac,
        "failure_cause": failure_cause,
    }


def _matches_verdict(row: dict[str, object], run_id: str, story: str, ac: str) -> bool:
    if row.get("run_id") != run_id or row.get("story") != story:
        return False
    row_ac = str(row.get("ac", ""))
    return row_ac == ac or row_ac.startswith(f"{ac}:")