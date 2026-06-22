from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from cll.models import CLLConfig


EVAL_SUITE_SCHEMA_VERSION = 2
SCORECARD_SCHEMA_VERSION = 1
TERMINAL_VERDICTS = frozenset({"pass", "fail"})
UNKNOWN_VALUES = frozenset({"", "unknown", "not_applicable", "end_user_owned"})
TOKEN_STOPWORDS = frozenset(
    {
        "and",
        "are",
        "but",
        "for",
        "from",
        "has",
        "have",
        "into",
        "not",
        "the",
        "this",
        "that",
        "with",
    }
)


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
    from cll.governance import GovernanceError, assert_record_use_allowed
    from cll.retrieve import retrieve_lessons
    from cll.store import load_all_jsonl

    cases = []
    for row in load_all_jsonl(Path(config.data_root, "verdicts")):
        if row.get("story") in story_keys:
            try:
                assert_record_use_allowed(config, row, "eval")
            except GovernanceError as exc:
                identity = "{story}/{ac}/{run_id}".format(
                    story=row.get("story") or "unknown-story",
                    ac=row.get("ac") or "unknown-ac",
                    run_id=row.get("run_id") or "unknown-run",
                )
                raise ValueError(f"verdict {identity} denied eval promotion: {exc}") from exc
            paths = list(row.get("paths") or [])
            tags = _case_tags(row)
            retrieved = retrieve_lessons(config, paths=paths, tags=tags)
            expected_lesson_ids = [lesson.lesson_id for lesson in retrieved]
            cases.append(
                {
                    "case_id": _case_id(row),
                    "story": row.get("story"),
                    "ac": row.get("ac"),
                    "run_id": row.get("run_id"),
                    "expected_verdict": row.get("uat_verdict"),
                    "failure_cause": row.get("failure_cause", "unknown"),
                    "paths": row.get("paths", []),
                    "service": row.get("service", ""),
                    "source_file": row.get("source_file", ""),
                    "timestamp": row.get("timestamp", ""),
                    "outcome_link": row.get("outcome_link"),
                    "retrieval_query": {"paths": paths, "tags": tags},
                    "expected_lesson_ids": expected_lesson_ids,
                    "frozen_retrieved_lessons": [_lesson_snapshot(lesson) for lesson in retrieved],
                    "gate_requirements": _gate_requirements(row, expected_lesson_ids=expected_lesson_ids),
                }
            )
    payload = {
        "schema_version": EVAL_SUITE_SCHEMA_VERSION,
        "suite": suite_name,
        "mode": "retrieval_gate_snapshot",
        "cases": cases,
        "frozen_at": _utc_now(),
        "note": "Frozen packet snapshots for deterministic retrieval/gate replay. This is mechanism proof, not launch efficacy.",
    }
    save_eval_suite(config.data_root, suite_name, payload)
    return {
        "suite": suite_name,
        "cases": len(cases),
        "path": str(Path(config.data_root, "evals", f"{suite_name}.json")),
        "mode": payload["mode"],
    }


def replay_suite(config: CLLConfig, suite_name: str) -> dict[str, Any]:
    from cll.retrieve import retrieve_lessons

    suite = load_eval_suite(config.data_root, suite_name)
    case_results = []
    for raw_case in suite.get("cases", []):
        case = _normalize_case(raw_case)
        retrieved = retrieve_lessons(
            config,
            paths=list(case["retrieval_query"].get("paths") or []),
            tags=list(case["retrieval_query"].get("tags") or []),
        )
        retrieved_ids = [lesson.lesson_id for lesson in retrieved]
        expected_ids = list(case.get("expected_lesson_ids") or [])
        gate_results = _evaluate_gates(case, retrieved_ids)
        case_results.append(
            {
                "case_id": case["case_id"],
                "story": case.get("story"),
                "ac": case.get("ac"),
                "service": case.get("service", ""),
                "expected_verdict": case.get("expected_verdict"),
                "failure_cause": case.get("failure_cause", "unknown"),
                "outcome_link": case.get("outcome_link"),
                "expected_lesson_ids": expected_ids,
                "retrieved_lesson_ids": retrieved_ids,
                "retrieval_hit": bool(expected_ids and set(expected_ids) & set(retrieved_ids)),
                "retrieval_available": bool(retrieved_ids),
                "gate_results": gate_results,
                "gate_complete": all(item["passed"] for item in gate_results),
            }
        )
    scorecard = _scorecard(suite_name, case_results)
    scorecard_path = save_eval_scorecard(config.data_root, suite_name, scorecard)
    phase5_live = _is_phase5_live_suite(suite_name)
    repeat_prevention_met = bool(scorecard["metrics"]["repeat_prevention_count"] > 0)
    result = {
        "suite": suite_name,
        "mode": "retrieval_gate_replay",
        "cases": len(case_results),
        **scorecard["metrics"],
        "scorecard_path": str(scorecard_path),
        "takes_claims": scorecard["takes_claims"],
        "case_results": case_results,
        "launch_efficacy": phase5_live and repeat_prevention_met,
        "note": _scorecard_note(suite_name, scorecard["metrics"]),
    }
    report_path = Path(config.data_root, "evals", f"{suite_name}-replay.json")
    result["report_path"] = str(report_path)
    save_eval_report(config.data_root, suite_name, result)
    return result


def save_eval_scorecard(data_root: str, suite_name: str, payload: dict[str, Any]) -> Path:
    directory = Path(data_root, "evals")
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{suite_name}-scorecard.json"
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")
    return path


def save_eval_report(data_root: str, suite_name: str, payload: dict[str, Any]) -> Path:
    directory = Path(data_root, "evals")
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{suite_name}-replay.json"
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")
    return path


def _case_id(row: dict[str, Any]) -> str:
    return "{story}:{ac}:{run_id}".format(
        story=row.get("story") or "unknown-story",
        ac=row.get("ac") or "unknown-ac",
        run_id=row.get("run_id") or "unknown-run",
    )


def _case_tags(row: dict[str, Any]) -> list[str]:
    tags = []
    for value in (
        row.get("service"),
        row.get("failure_cause"),
        row.get("story"),
        row.get("ac"),
        row.get("environment"),
    ):
        if value and str(value).lower() not in UNKNOWN_VALUES:
            tags.append(str(value).lower())
    tags.extend(_keywords(str(row.get("finding") or row.get("delivered") or "")))
    return _dedupe(tags)[:20]


def _keywords(text: str) -> list[str]:
    import re

    words = []
    for token in re.findall(r"[a-zA-Z][a-zA-Z0-9_-]{2,}", text.lower()):
        if token in TOKEN_STOPWORDS:
            continue
        words.append(token)
    return _dedupe(words)[:12]


def _dedupe(values: list[str]) -> list[str]:
    seen = set()
    result = []
    for value in values:
        item = str(value).strip()
        if not item or item in seen:
            continue
        seen.add(item)
        result.append(item)
    return result


def _lesson_snapshot(lesson: Any) -> dict[str, Any]:
    return {
        "lesson_id": lesson.lesson_id,
        "status": lesson.status,
        "confidence": lesson.confidence,
        "lesson_class": lesson.lesson_class,
        "polarity": lesson.polarity,
        "scope": lesson.scope,
        "triggers_on": lesson.triggers_on,
    }


def _gate_requirements(row: dict[str, Any], *, expected_lesson_ids: list[str]) -> list[dict[str, Any]]:
    requirements = [
        {
            "id": "terminal_verdict",
            "description": "Frozen case has a terminal pass/fail verdict.",
            "required": True,
        },
        {
            "id": "outcome_link_present",
            "description": "Frozen verdict has a deterministic outcome_link.",
            "required": True,
        },
        {
            "id": "retrieval_hit",
            "description": "Replay retrieves at least one frozen expected lesson.",
            "required": bool(expected_lesson_ids),
        },
    ]
    if str(row.get("uat_verdict") or "").lower() == "fail":
        requirements.append(
            {
                "id": "failure_triaged",
                "description": "Failed verdict has a non-unknown failure_cause before efficacy claims.",
                "required": True,
            }
        )
    return requirements


def _normalize_case(raw_case: dict[str, Any]) -> dict[str, Any]:
    case = dict(raw_case)
    case.setdefault("case_id", _case_id(case))
    case.setdefault("failure_cause", "unknown")
    retrieval_query = dict(case.get("retrieval_query") or {})
    retrieval_query.setdefault("paths", list(case.get("paths") or []))
    retrieval_query.setdefault("tags", _case_tags(case))
    case["retrieval_query"] = retrieval_query
    if "expected_lesson_ids" not in case:
        frozen = case.get("frozen_retrieved_lessons") or []
        case["expected_lesson_ids"] = [
            str(item.get("lesson_id")) for item in frozen if isinstance(item, dict) and item.get("lesson_id")
        ]
    if "gate_requirements" not in case:
        case["gate_requirements"] = _gate_requirements(case, expected_lesson_ids=case["expected_lesson_ids"])
    return case


def _evaluate_gates(case: dict[str, Any], retrieved_ids: list[str]) -> list[dict[str, Any]]:
    expected_ids = list(case.get("expected_lesson_ids") or [])
    values = {
        "terminal_verdict": str(case.get("expected_verdict") or "").lower() in TERMINAL_VERDICTS,
        "outcome_link_present": bool(case.get("outcome_link")),
        "retrieval_hit": bool(expected_ids and set(expected_ids) & set(retrieved_ids)),
        "failure_triaged": str(case.get("failure_cause") or "").lower() not in UNKNOWN_VALUES,
    }
    results = []
    for requirement in case.get("gate_requirements") or []:
        gate_id = str(requirement.get("id") or "")
        required = bool(requirement.get("required", True))
        passed = bool(values.get(gate_id, False)) if required else True
        results.append(
            {
                "id": gate_id,
                "required": required,
                "passed": passed,
                "description": requirement.get("description", ""),
            }
        )
    return results


def _scorecard(suite_name: str, case_results: list[dict[str, Any]]) -> dict[str, Any]:
    case_count = len(case_results)
    retrieval_cases = sum(1 for case in case_results if case["expected_lesson_ids"])
    retrieval_hits = sum(1 for case in case_results if case["retrieval_hit"])
    retrieved_any = sum(1 for case in case_results if case["retrieval_available"])
    gate_complete = sum(1 for case in case_results if case["gate_complete"])
    terminal_cases = sum(
        1 for case in case_results if str(case.get("expected_verdict") or "").lower() in TERMINAL_VERDICTS
    )
    pass_cases = sum(1 for case in case_results if str(case.get("expected_verdict") or "").lower() == "pass")
    repeat = _repeat_prevention(case_results)
    metrics = {
        "retrieval_cases": retrieval_cases,
        "retrieval_hits": retrieval_hits,
        "retrieval_hit_rate": _ratio(retrieval_hits, retrieval_cases),
        "lesson_application_rate": _ratio(retrieved_any, case_count),
        "gate_completion_rate": _ratio(gate_complete, case_count),
        "terminal_case_rate": _ratio(terminal_cases, case_count),
        "uat_first_pass_rate": _ratio(pass_cases, terminal_cases),
        "repeat_prevention_count": repeat["prevented"],
        "repeat_recurrence_count": repeat["recurred"],
        "repeat_prevention_rate": _ratio(repeat["prevented"], repeat["prevented"] + repeat["recurred"]),
    }
    return {
        "schema_version": SCORECARD_SCHEMA_VERSION,
        "suite": suite_name,
        "created_at": _utc_now(),
        "metrics": metrics,
        "takes_claims": _takes_claims(suite_name, metrics),
        "note": _scorecard_note(suite_name, metrics),
    }


def _repeat_prevention(case_results: list[dict[str, Any]]) -> dict[str, int]:
    seen_failures: dict[tuple[str, str], set[str]] = {}
    prevented = 0
    recurred = 0
    for case in case_results:
        failure_cause = str(case.get("failure_cause") or "").lower()
        if failure_cause in UNKNOWN_VALUES:
            continue
        service = str(case.get("service") or "")
        story = str(case.get("story") or "")
        key = (service, failure_cause)
        verdict = str(case.get("expected_verdict") or "").lower()
        prior_failure_stories = seen_failures.get(key, set())
        if prior_failure_stories and verdict == "pass":
            prevented += 1
        elif prior_failure_stories and verdict == "fail" and story not in prior_failure_stories:
            recurred += 1
        if verdict == "fail":
            seen_failures.setdefault(key, set()).add(story)
    return {"prevented": prevented, "recurred": recurred}


def _ratio(numerator: int, denominator: int) -> float:
    if denominator <= 0:
        return 0.0
    return round(numerator / denominator, 4)


def _takes_claims(suite_name: str, metrics: dict[str, Any]) -> list[dict[str, Any]]:
    created = _utc_now()[:10]
    claims = [
        {
            "claim": f"CLL eval suite {suite_name} retrieval_hit_rate={metrics['retrieval_hit_rate']}",
            "kind": "fact",
            "who": "brain",
            "weight": 1.0,
            "since": created,
            "source": f"cll eval-replay {suite_name}",
        },
        {
            "claim": f"CLL eval suite {suite_name} gate_completion_rate={metrics['gate_completion_rate']}",
            "kind": "fact",
            "who": "brain",
            "weight": 1.0,
            "since": created,
            "source": f"cll eval-replay {suite_name}",
        },
    ]
    if _is_phase5_live_suite(suite_name):
        claims.append(
            {
                "claim": (
                    f"CLL eval suite {suite_name} repeat_prevention_rate="
                    f"{metrics['repeat_prevention_rate']}"
                ),
                "kind": "fact",
                "who": "brain",
                "weight": 1.0,
                "since": created,
                "source": f"cll eval-replay {suite_name}",
            }
        )
    return claims


def _is_phase5_live_suite(suite_name: str) -> bool:
    return suite_name.strip().lower().startswith("phase5")


def _scorecard_note(suite_name: str, metrics: dict[str, Any]) -> str:
    if _is_phase5_live_suite(suite_name):
        if metrics.get("repeat_prevention_count", 0) > 0:
            return "Phase 5 live repeat-prevention scorecard over verdict-anchored SDLC items."
        return "Phase 5 live scorecard; repeat-prevention was not demonstrated by this replay."
    return "Scorecard is deterministic replay instrumentation over frozen packet snapshots; Phase 5 owns live efficacy."


def _utc_now() -> str:
    from cll.models import utc_now

    return utc_now()
