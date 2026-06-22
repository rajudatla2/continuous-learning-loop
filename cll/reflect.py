from __future__ import annotations

from pathlib import Path
from typing import Any

from cll.adapters.distiller_base import LessonDistiller, ManualDistiller
from cll.adapters.distiller_claude import ClaudeDistiller
from cll.confidence import compute_confidence, distinct_run_count
from cll.models import CLLConfig, Lesson, SCHEMA_VERSION, default_provenance, utc_now
from cll.store import (
    already_reflected,
    load_all_jsonl,
    load_lessons,
    load_reflect_state,
    mark_reflected,
    next_lesson_id,
    save_lesson,
    save_reflect_state,
)


FAIL_ROUTING = {
    "missed_ac": ("anti-pattern", True),
    "regression": ("anti-pattern", True),
    "ambiguous_ac": ("process", True),
    "changed_requirement": ("none", False),
    "qa_error": ("none", False),
    "environment": ("none", False),
}


def get_distiller(config: CLLConfig, *, provider: str | None = None) -> LessonDistiller:
    mode = provider or config.reflection_mode
    if mode == "manual":
        return ManualDistiller()
    if mode == "claude":
        return ClaudeDistiller()
    if config.local_only:
        return ManualDistiller()
    raise NotImplementedError(
        f"Reflection mode '{mode}' is not implemented. "
        "Use --manual or set reflection_mode: manual."
    )


def route_verdict(verdict: dict[str, Any]) -> tuple[str, bool]:
    cause = verdict.get("failure_cause", "unknown")
    uat = verdict.get("uat_verdict", "unknown")

    if uat == "pass":
        if cause in {"changed_requirement", "qa_error", "environment"}:
            return ("none", False)
        return ("pattern", True)

    if cause in FAIL_ROUTING:
        lesson_class, should_learn = FAIL_ROUTING[cause]
        return (lesson_class, should_learn)
    if cause == "unknown" and uat == "fail":
        return ("hold", False)
    return ("hold", False)


def reflect(config: CLLConfig, *, provider: str | None = None) -> dict[str, Any]:
    distiller = get_distiller(config, provider=provider)
    reflect_state = load_reflect_state(config.reflect_state_file)
    verdict_rows = load_all_jsonl(Path(config.data_root, "verdicts"))

    existing = load_lessons(config.data_root)
    proposals = 0
    promoted = 0
    held = 0
    skipped = 0
    already_done = 0

    for verdict in verdict_rows:
        if already_reflected(reflect_state, verdict):
            already_done += 1
            continue

        lesson_class, should_learn = route_verdict(verdict)
        if not should_learn:
            if lesson_class == "hold":
                held += 1
            else:
                skipped += 1
            continue

        polarity = "anti-pattern" if verdict.get("uat_verdict") == "fail" else "pattern"
        lesson_text = distiller.distill(verdict, config)
        if not lesson_text:
            skipped += 1
            mark_reflected(reflect_state, verdict)
            continue

        matched = _find_similar(existing, lesson_text)
        if matched:
            run_id = verdict.get("run_id", "")
            if run_id and run_id not in matched.evidence:
                matched.evidence.append(run_id)
            if not matched.outcome_link and verdict.get("outcome_link"):
                matched.outcome_link = str(verdict["outcome_link"])
                matched.tenant_id = str(verdict.get("tenant_id") or config.tenant_id)
                matched.function = str(verdict.get("function") or config.default_function)
                matched.sensitivity = str(verdict.get("sensitivity") or config.default_sensitivity)
                matched.provenance = default_provenance("cll-reflect", "derived")
            occurrences = distinct_run_count(matched.evidence)
            matched.confidence = compute_confidence(occurrences, matched.last_seen)
            matched.last_seen = utc_now()
            if matched.status == "proposed" and occurrences >= config.promotion_threshold:
                matched.status = "approved"
                promoted += 1
            save_lesson(config.data_root, matched)
            mark_reflected(reflect_state, verdict)
            continue

        run_id = verdict.get("run_id", "")
        lesson = Lesson(
            schema_version=SCHEMA_VERSION,
            lesson_id=next_lesson_id(config.data_root),
            lesson=lesson_text,
            lesson_class=lesson_class if lesson_class not in {"none", "hold"} else "general",
            polarity=polarity,
            evidence=[run_id] if run_id else [],
            scope={
                "repo": config.repo_id,
                "paths": verdict.get("paths") or ["**/*"],
            },
            triggers_on=_infer_triggers(verdict),
            status="proposed",
            confidence=compute_confidence(1, utc_now()),
            last_seen=utc_now(),
            expires_at=None,
            suppressed=False,
            supersedes=[],
            tenant_id=str(verdict.get("tenant_id") or config.tenant_id),
            function=str(verdict.get("function") or config.default_function),
            sensitivity=str(verdict.get("sensitivity") or config.default_sensitivity),
            permitted_uses=["retrieval"],
            outcome_link=verdict.get("outcome_link"),
            provenance=default_provenance("cll-reflect", "derived"),
        )
        save_lesson(config.data_root, lesson)
        existing.append(lesson)
        proposals += 1
        mark_reflected(reflect_state, verdict)

    save_reflect_state(config.reflect_state_file, reflect_state)
    return {
        "proposals": proposals,
        "promoted": promoted,
        "held_for_triage": held,
        "skipped": skipped,
        "already_reflected": already_done,
        "mode": provider or config.reflection_mode,
    }


def list_pending_triage(config: CLLConfig) -> list[dict[str, Any]]:
    rows = load_all_jsonl(Path(config.data_root, "verdicts"))
    return [
        row
        for row in rows
        if row.get("failure_cause", "unknown") == "unknown" and row.get("uat_verdict") == "fail"
    ]


def _find_similar(existing: list[Lesson], lesson_text: str) -> Lesson | None:
    target = lesson_text.strip().lower()
    for lesson in existing:
        if lesson.lesson.strip().lower() == target:
            return lesson
    return None


def _infer_triggers(verdict: dict[str, Any]) -> list[str]:
    tags = []
    for value in (verdict.get("service", ""), verdict.get("story", "")):
        if value:
            tags.append(str(value).lower())
    for path in verdict.get("paths", []):
        for part in Path(str(path)).parts:
            if part.endswith("-service") or part in {"src", "tests", "api"}:
                tags.append(part.lower())
    return list(dict.fromkeys(tags))[:8]
