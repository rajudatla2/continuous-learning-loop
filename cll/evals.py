from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from cll.models import CLLConfig


def load_eval_suite(data_root: str, suite_name: str) -> dict[str, Any]:
    path = Path(data_root, "evals", f"{suite_name}.json")
    if not path.exists():
        return {"suite": suite_name, "cases": []}
    return json.loads(path.read_text(encoding="utf-8"))


def save_eval_suite(data_root: str, suite_name: str, payload: dict[str, Any]) -> Path:
    directory = Path(data_root, "evals")
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{suite_name}.json"
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")
    return path


def freeze_from_verdicts(config: CLLConfig, suite_name: str, story_keys: list[str]) -> dict[str, Any]:
    from cll.store import load_all_jsonl

    cases = []
    for row in load_all_jsonl(Path(config.data_root, "verdicts")):
        if row.get("story") in story_keys:
            cases.append(
                {
                    "story": row.get("story"),
                    "ac": row.get("ac"),
                    "expected_verdict": row.get("uat_verdict"),
                    "paths": row.get("paths", []),
                    "service": row.get("service", ""),
                }
            )
    payload = {"suite": suite_name, "cases": cases, "frozen_at": _utc_now()}
    save_eval_suite(config.data_root, suite_name, payload)
    return {"suite": suite_name, "cases": len(cases)}


def replay_suite(config: CLLConfig, suite_name: str) -> dict[str, Any]:
    suite = load_eval_suite(config.data_root, suite_name)
    passed = 0
    failed = 0
    for case in suite.get("cases", []):
        # Phase 4 stub: validates frozen case shape only (no model replay yet).
        if case.get("expected_verdict") in {"pass", "fail"}:
            passed += 1
        else:
            failed += 1
    return {
        "suite": suite_name,
        "mode": "structural_validate_only",
        "cases": len(suite.get("cases", [])),
        "structural_pass": passed,
        "structural_fail": failed,
        "note": "Eval replay does not re-run tasks yet; it only validates frozen suite shape.",
    }


def _utc_now() -> str:
    from cll.models import utc_now

    return utc_now()