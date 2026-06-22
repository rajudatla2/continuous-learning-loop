from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from cll.models import (
    CLLConfig,
    FAILURE_CAUSES,
    SCHEMA_VERSION,
    TraceRecord,
    VerdictRecord,
    default_provenance,
    derive_outcome_link,
    utc_now,
)
from cll.redact import redact_text
from cll.store import (
    already_ingested,
    load_ingest_state,
    mark_ingested,
    project_root_hash,
    save_ingest_state,
    write_jsonl,
)

PHASE5_CLAUDE_REVIEW_STATUS = "phase5-claude-review-status.json"


def ingest_packets(
    config: CLLConfig,
    *,
    sprint: str | None = None,
    dry_run: bool = False,
    force: bool = False,
) -> dict[str, Any]:
    root = Path(config.orchestration_root)
    if not root.exists():
        raise FileNotFoundError(f"orchestration_root not found: {root}")

    ingest_state = load_ingest_state(config.ingest_state_file)
    totals = {"traces": 0, "verdicts": 0, "sprints": 0, "files": 0, "skipped_sprints": 0}

    sprint_dirs = sorted(p for p in root.iterdir() if p.is_dir() and _matches_sprint_dir(p.name, config))
    if sprint:
        target = sprint if sprint.startswith("sprint-") else f"sprint-{sprint}"
        sprint_dirs = [p for p in sprint_dirs if p.name == target]

    for sprint_dir in sprint_dirs:
        watched = _watched_files(config, sprint_dir)
        if not force and watched and all(already_ingested(ingest_state, path) for path in watched):
            totals["skipped_sprints"] += 1
            continue

        counts = ingest_sprint_packets(
            config,
            sprint_dir,
            dry_run=dry_run,
            ingest_state=None if dry_run else ingest_state,
        )
        totals["traces"] += counts["traces"]
        totals["verdicts"] += counts["verdicts"]
        totals["files"] += counts["files"]
        totals["sprints"] += 1

    if not dry_run:
        save_ingest_state(config.ingest_state_file, ingest_state)
    return totals


def ingest_sprint_packets(
    config: CLLConfig,
    sprint_dir: Path,
    *,
    dry_run: bool = False,
    ingest_state: dict[str, Any] | None = None,
) -> dict[str, int]:
    counts = {"traces": 0, "verdicts": 0, "files": 0}
    root_hash = project_root_hash(config.project_root)
    traces_path = Path(config.data_root, "traces", f"{sprint_dir.name}.jsonl")
    verdicts_path = Path(config.data_root, "verdicts", f"{sprint_dir.name}.jsonl")

    sprint_uat = _load_json(sprint_dir / config.artifacts.sprint_uat_status)
    sprint_review = _load_json(sprint_dir / config.artifacts.sprint_code_review_status)
    environment = _infer_environment(sprint_dir.name, sprint_uat)

    trace_rows: list[dict[str, Any]] = []
    verdict_rows: list[dict[str, Any]] = []

    for story_dir in _collect_story_dirs(sprint_dir, config):
        story_key = story_dir.name
        story_status = _load_json(story_dir / config.artifacts.story_status) or {}
        uat_status = _load_json(story_dir / config.artifacts.uat_status)
        review_status = _load_json(story_dir / config.artifacts.code_review_status) or sprint_review
        phase5_review_status = _load_json(story_dir / PHASE5_CLAUDE_REVIEW_STATUS)
        uat_md = story_dir / config.artifacts.uat_narrative
        uat_md_text = uat_md.read_text(encoding="utf-8") if uat_md.exists() else ""

        commit = (phase5_review_status or {}).get("app_commit") or _story_commit(uat_status, story_status, sprint_uat)
        iteration = _story_iteration(uat_status, story_status)
        run_id = _run_id(story_key, commit or story_key, iteration)

        tracker = _load_ac_tracker(config, story_key)
        files_changed = _files_from_ac_tracker(tracker)
        checks = _checks_from_ac_tracker(tracker)
        review_feedback = _review_feedback(review_status, story_key)

        timestamp = _artifact_timestamp(phase5_review_status, uat_status, story_status, sprint_uat, sprint_review)
        function = _packet_field(
            config.default_function,
            "function",
            "cip_function",
            "cll_function",
            phase5_review_status,
            uat_status,
            story_status,
            review_status,
            sprint_uat,
            sprint_review,
        )
        sensitivity = _packet_field(
            config.default_sensitivity,
            "sensitivity",
            "data_sensitivity",
            "cll_sensitivity",
            phase5_review_status,
            uat_status,
            story_status,
            review_status,
            sprint_uat,
            sprint_review,
        )
        trace = TraceRecord(
            schema_version=SCHEMA_VERSION,
            run_id=run_id,
            attempt_id=f"{run_id}.a{iteration}",
            repo_id=config.repo_id,
            project_root_hash=root_hash,
            timestamp=timestamp,
            task=redact_text(tracker.get("summary") or story_key),
            task_type="feature",
            story=story_key,
            coding_model="coding-agent",
            review_model="review-agent",
            files_changed=files_changed,
            retrieved_lessons=[],
            checks=checks,
            review_feedback=redact_text(review_feedback),
            commit=commit,
            accepted_runtime=_story_accepted(uat_status, story_status, config),
            environment=environment,
            tenant_id=config.tenant_id,
            function=function,
            sensitivity=sensitivity,
            provenance=default_provenance("packet-orchestration", "captured"),
        )
        trace_rows.append(trace.to_dict())
        counts["traces"] += 1

        for verdict in _build_verdict_rows(
            config=config,
            story_key=story_key,
            run_id=run_id,
            root_hash=root_hash,
            uat_status=uat_status,
            sprint_uat=sprint_uat,
            story_status=story_status,
            review_status=review_status,
            phase5_review_status=phase5_review_status,
            tracker=tracker,
            uat_md_text=uat_md_text,
            files_changed=files_changed,
            environment=environment,
            timestamp=timestamp,
            source_file=str(sprint_dir),
        ):
            verdict.function = function
            verdict.sensitivity = sensitivity
            verdict_rows.append(verdict.to_dict())
            counts["verdicts"] += 1

        if ingest_state is not None:
            for candidate in _story_source_files(config, sprint_dir, story_key):
                if candidate.exists():
                    mark_ingested(ingest_state, candidate)
                    counts["files"] += 1

    if ingest_state is not None:
        for candidate in (
            sprint_dir / config.artifacts.sprint_uat_status,
            sprint_dir / config.artifacts.sprint_code_review_status,
        ):
            if candidate.exists():
                mark_ingested(ingest_state, candidate)

    if not dry_run:
        write_jsonl(traces_path, trace_rows)
        write_jsonl(verdicts_path, verdict_rows)

    return counts


def _watched_files(config: CLLConfig, sprint_dir: Path) -> list[Path]:
    paths: list[Path] = [
        sprint_dir / config.artifacts.sprint_uat_status,
        sprint_dir / config.artifacts.sprint_code_review_status,
    ]
    for story_dir in _collect_story_dirs(sprint_dir, config):
        paths.extend(_story_source_files(config, sprint_dir, story_dir.name))
    return [path for path in paths if path.exists()]


def _story_source_files(config: CLLConfig, sprint_dir: Path, story_key: str) -> list[Path]:
    story_dir = sprint_dir / config.story_dir_name / story_key
    paths = [
        story_dir / config.artifacts.uat_status,
        story_dir / config.artifacts.story_status,
        story_dir / config.artifacts.uat_narrative,
        story_dir / config.artifacts.code_review_status,
        story_dir / PHASE5_CLAUDE_REVIEW_STATUS,
        _ac_tracker_path(config, story_key),
    ]
    return [path for path in paths if path != Path("__missing__")]


def _matches_sprint_dir(name: str, config: CLLConfig) -> bool:
    pattern = config.sprint_dir_pattern
    if pattern.endswith("*"):
        return name.startswith(pattern[:-1])
    return name == pattern


def _collect_story_dirs(sprint_dir: Path, config: CLLConfig) -> list[Path]:
    stories = sprint_dir / config.story_dir_name
    if not stories.exists():
        return []
    return sorted(p for p in stories.iterdir() if p.is_dir())


def _load_json(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None


def _ac_tracker_path(config: CLLConfig, story_key: str) -> Path:
    if not config.ac_tracker_dir:
        return Path("__missing__")
    return Path(config.ac_tracker_dir) / config.ac_tracker_pattern.format(story_key=story_key)


def _load_ac_tracker(config: CLLConfig, story_key: str) -> dict[str, Any]:
    path = _ac_tracker_path(config, story_key)
    return _load_json(path) or {}


def _run_id(story: str, commit: str, iteration: int | str) -> str:
    digest = hashlib.sha1(f"{story}:{commit}:{iteration}".encode()).hexdigest()[:10]
    return f"run_{digest}"


def _story_commit(
    uat_status: dict[str, Any] | None,
    story_status: dict[str, Any],
    sprint_uat: dict[str, Any] | None,
) -> str:
    return (
        (uat_status or {}).get("commit_sha")
        or story_status.get("latest_commit")
        or story_status.get("commit_sha")
        or (sprint_uat or {}).get("head", "")
        or ""
    )


def _story_iteration(uat_status: dict[str, Any] | None, story_status: dict[str, Any]) -> int:
    return int((uat_status or {}).get("iteration") or story_status.get("uat_iteration") or 1)


def _verdict_from_story_status(story_status: dict[str, Any], config: CLLConfig) -> str:
    for field in config.story_status_verdict_fields:
        value = story_status.get(field)
        if value:
            return str(value)
    return ""


def _story_accepted(
    uat_status: dict[str, Any] | None,
    story_status: dict[str, Any],
    config: CLLConfig,
) -> bool:
    verdict = (
        (uat_status or {}).get("verdict")
        or (uat_status or {}).get("overallVerdict")
        or _verdict_from_story_status(story_status, config)
        or ""
    )
    return _normalize_verdict(str(verdict)) == "pass"


def _packet_field(
    default: str,
    *field_names_and_sources: Any,
) -> str:
    field_names: tuple[str, ...] = tuple(
        str(value) for value in field_names_and_sources if isinstance(value, str)
    )
    sources = [value for value in field_names_and_sources if not isinstance(value, str)]
    for source in sources:
        if not isinstance(source, dict):
            continue
        for field_name in field_names:
            value = source.get(field_name)
            if value:
                return str(value)
    return default


def _infer_environment(sprint_name: str, sprint_uat: dict[str, Any] | None) -> str:
    hay = f"{sprint_name} {(sprint_uat or {}).get('method', '')}".lower()
    if "prod" in hay:
        return "prod"
    if "staging" in hay:
        return "staging"
    if "local" in hay:
        return "local"
    return ""


def _normalize_verdict(value: str) -> str:
    v = (value or "").strip().lower()
    if v in {
        "pass",
        "pass_with_notes",
        "approved",
        "approved_with_conditions",
        "approved_with_corrections",
        # terminal story-status states imply acceptance
        "complete",
        "completed",
        "done",
        "uat_approved",
        "closed",
        "closed_archived",
    }:
        return "pass"
    if v in {"fail", "blocked", "rejected", "still_needs_proof"}:
        return "fail"
    return "unknown"


def _infer_service(paths: list[str], config: CLLConfig) -> str:
    for service, globs in config.service_paths.items():
        for path in paths:
            for glob in globs:
                stem = glob.replace("**", "").replace("*", "")
                if stem and stem.rstrip("/") in path:
                    return service
    for path in paths:
        for part in Path(path).parts:
            if part.endswith("-service"):
                return part
    return config.default_service or config.repo_id


def _files_from_ac_tracker(tracker: dict[str, Any]) -> list[str]:
    files: list[str] = []
    for ac in tracker.get("acceptanceCriteria", []):
        impl = ac.get("implementation", {})
        files.extend(impl.get("files", []))
    return sorted(set(files))


def _checks_from_ac_tracker(tracker: dict[str, Any]) -> dict[str, str]:
    checks: dict[str, str] = {}
    for ac in tracker.get("acceptanceCriteria", []):
        testing = ac.get("testing", {})
        for key, payload in testing.items():
            if isinstance(payload, dict) and "result" in payload:
                checks[f"{ac.get('id', key)}:{key}"] = str(payload["result"])
    return checks


def _review_feedback(review_status: dict[str, Any] | None, story_key: str) -> str:
    if not review_status:
        return ""
    story_review = (review_status.get("stories") or {}).get(story_key, {})
    findings = story_review.get("findings", [])
    return "; ".join(str(f) for f in findings)


def _build_verdict_rows(
    *,
    config: CLLConfig,
    story_key: str,
    run_id: str,
    root_hash: str,
    uat_status: dict[str, Any] | None,
    sprint_uat: dict[str, Any] | None,
    story_status: dict[str, Any],
    review_status: dict[str, Any] | None,
    phase5_review_status: dict[str, Any] | None,
    tracker: dict[str, Any],
    uat_md_text: str,
    files_changed: list[str],
    environment: str,
    timestamp: str,
    source_file: str,
) -> list[VerdictRecord]:
    service = _infer_service(files_changed, config)
    rows: list[VerdictRecord] = []

    if phase5_review_status:
        rows.extend(
            _verdicts_from_phase5_review(
                phase5_review_status,
                config,
                run_id,
                root_hash,
                story_key,
                files_changed,
                service,
                environment,
                timestamp,
                source_file,
            )
        )
    elif uat_status and "stories" in uat_status:
        rows.extend(
            _verdicts_from_sprint_block(
                uat_status,
                story_key,
                config,
                run_id,
                root_hash,
                files_changed,
                service,
                environment,
                timestamp,
                source_file,
            )
        )
    elif sprint_uat and sprint_uat.get("stories"):
        rows.extend(
            _verdicts_from_sprint_block(
                sprint_uat,
                story_key,
                config,
                run_id,
                root_hash,
                files_changed,
                service,
                environment,
                timestamp,
                source_file,
            )
        )
    elif uat_status and (uat_status.get("verdict") or uat_status.get("overallVerdict")):
        overall = _normalize_verdict(str(uat_status.get("verdict") or uat_status.get("overallVerdict", "")))
        blockers = uat_status.get("blockers", [])
        blocker_text = "; ".join(str(b) for b in blockers) if isinstance(blockers, list) else str(blockers)
        finding = redact_text(
            blocker_text
            or uat_status.get("required_next_action", "")
            or uat_md_text[:500]
        )
        for ac_id, ac_text, result, note in _ac_rows_from_sources(tracker, uat_md_text, overall):
            rows.append(
                _make_verdict(
                    config,
                    run_id,
                    root_hash,
                    story_key,
                    ac_id,
                    ac_text,
                    result,
                    note or finding,
                    files_changed,
                    service,
                    environment,
                    timestamp=timestamp,
                    source_file=source_file,
                )
            )
    elif review_status:
        story_review = (review_status.get("stories") or {}).get(story_key, {})
        if story_review:
            rows.append(
                _make_verdict(
                    config,
                    run_id,
                    root_hash,
                    story_key,
                    "code-review",
                    "",
                    _normalize_verdict(story_review.get("verdict", "")),
                    redact_text("; ".join(story_review.get("findings", []))),
                    files_changed,
                    service,
                    environment,
                    timestamp=timestamp,
                    source_file=source_file,
                )
            )

    if not rows:
        verdict = _verdict_from_story_status(story_status, config) or "unknown"
        rows.append(
            _make_verdict(
                config,
                run_id,
                root_hash,
                story_key,
                "story",
                "",
                _normalize_verdict(str(verdict)),
                "",
                files_changed,
                service,
                environment,
                timestamp=timestamp,
                source_file=source_file,
            )
        )
    return rows


def _verdicts_from_phase5_review(
    payload: dict[str, Any],
    config: CLLConfig,
    run_id: str,
    root_hash: str,
    story_key: str,
    files_changed: list[str],
    service: str,
    environment: str,
    timestamp: str,
    source_file: str,
) -> list[VerdictRecord]:
    ac_matrix = payload.get("ac_matrix") or {}
    finding = redact_text(
        str(payload.get("finding") or payload.get("candidate_item_a_lesson") or "")
    )
    candidate_lesson = str(payload.get("candidate_item_a_lesson") or "").strip()
    outcome_link = str(payload.get("outcome_link") or "")
    status_source = (payload.get("artifacts") or {}).get("review_markdown") or source_file

    rows: list[VerdictRecord] = []
    if ac_matrix:
        for raw_ac, raw_result in ac_matrix.items():
            ac_id = _phase5_ac_id(str(raw_ac))
            result_text = str(raw_result)
            result = _phase5_ac_result_to_verdict(result_text)
            row_finding = result_text
            if result == "fail" and candidate_lesson:
                row_finding = f"{result_text}; lesson candidate: {candidate_lesson}"
            rows.append(
                VerdictRecord(
                    schema_version=SCHEMA_VERSION,
                    run_id=run_id,
                    repo_id=config.repo_id,
                    project_root_hash=root_hash,
                    timestamp=timestamp,
                    story=story_key,
                    ac=ac_id,
                    delivered=redact_text(result_text),
                    uat_verdict=result,
                    failure_cause=_phase5_failure_cause(payload, result_text, result),
                    finding=redact_text(row_finding or finding),
                    service=service,
                    paths=files_changed,
                    environment=environment,
                    source_file=str(status_source),
                    tenant_id=config.tenant_id,
                    function=config.default_function,
                    sensitivity=config.default_sensitivity,
                    outcome_link=outcome_link or derive_outcome_link(
                        source_file=source_file,
                        story=story_key,
                        ac=ac_id,
                        run_id=run_id,
                    ),
                    provenance=default_provenance("packet-orchestration", "phase5-review"),
                )
            )
        repeat_row = _phase5_repeat_prevention_verdict(
            payload,
            config,
            run_id,
            root_hash,
            story_key,
            files_changed,
            service,
            environment,
            timestamp,
            str(status_source),
            outcome_link,
        )
        if repeat_row:
            rows.append(repeat_row)
        return rows

    rows.append(
        VerdictRecord(
            schema_version=SCHEMA_VERSION,
            run_id=run_id,
            repo_id=config.repo_id,
            project_root_hash=root_hash,
            timestamp=timestamp,
            story=story_key,
            ac="phase5-item-a",
            delivered=finding,
            uat_verdict=_normalize_verdict(str(payload.get("uat_verdict") or payload.get("verdict") or "")),
            failure_cause="unknown",
            finding=finding,
            service=service,
            paths=files_changed,
            environment=environment,
            source_file=str(status_source),
            tenant_id=config.tenant_id,
            function=config.default_function,
            sensitivity=config.default_sensitivity,
            outcome_link=outcome_link or derive_outcome_link(
                source_file=source_file,
                story=story_key,
                ac="phase5-item-a",
                run_id=run_id,
            ),
            provenance=default_provenance("packet-orchestration", "phase5-review"),
        )
    )
    return rows


def _phase5_failure_cause(payload: dict[str, Any], result_text: str, result: str) -> str:
    explicit = _normalize_failure_cause(payload.get("failure_cause"))
    if explicit != "unknown":
        return explicit
    if result != "fail":
        return "unknown"

    context = " ".join(
        str(value or "")
        for value in (
            result_text,
            payload.get("finding"),
            payload.get("candidate_item_a_lesson"),
        )
    ).lower()
    if any(
        marker in context
        for marker in (
            "not verified",
            "not browser",
            "missed ac",
            "component coverage",
            "needs fixture",
            "zero eligible",
            "positive path",
        )
    ):
        return "missed_ac"
    return "unknown"


def _phase5_repeat_prevention_verdict(
    payload: dict[str, Any],
    config: CLLConfig,
    run_id: str,
    root_hash: str,
    story_key: str,
    files_changed: list[str],
    service: str,
    environment: str,
    timestamp: str,
    source_file: str,
    outcome_link: str,
) -> VerdictRecord | None:
    repeat = payload.get("repeat_prevention") or {}
    if not isinstance(repeat, dict) or not repeat.get("confirmed"):
        return None

    recurred = bool(repeat.get("same_failure_class_recurred"))
    verdict = "fail" if recurred else "pass"
    failure_cause = _phase5_repeat_failure_cause(repeat)
    failure_class = str(repeat.get("item_a_failure_class") or "").strip()
    reason = str(repeat.get("reason") or "").strip()
    finding = reason or failure_class
    if failure_class and failure_class not in finding:
        finding = f"{failure_class}; {finding}"
    delivered = "Repeat-prevention {status}: {detail}".format(
        status="failed" if recurred else "confirmed",
        detail=failure_class or finding or "same failure class did not recur",
    )

    return VerdictRecord(
        schema_version=SCHEMA_VERSION,
        run_id=run_id,
        repo_id=config.repo_id,
        project_root_hash=root_hash,
        timestamp=timestamp,
        story=story_key,
        ac="phase5-repeat-prevention",
        delivered=redact_text(delivered),
        uat_verdict=verdict,
        failure_cause=failure_cause,
        finding=redact_text(finding),
        service=service,
        paths=files_changed,
        environment=environment,
        source_file=source_file,
        tenant_id=config.tenant_id,
        function=config.default_function,
        sensitivity=config.default_sensitivity,
        outcome_link=outcome_link or derive_outcome_link(
            source_file=source_file,
            story=story_key,
            ac="phase5-repeat-prevention",
            run_id=run_id,
        ),
        provenance=default_provenance("packet-orchestration", "phase5-review"),
    )


def _phase5_repeat_failure_cause(repeat: dict[str, Any]) -> str:
    explicit = _normalize_failure_cause(repeat.get("failure_cause"))
    if explicit != "unknown":
        return explicit
    context = " ".join(
        str(value or "")
        for value in (
            repeat.get("item_a_failure_class"),
            repeat.get("reason"),
        )
    ).lower()
    if any(
        marker in context
        for marker in (
            "not seeded",
            "not browser",
            "not exercised",
            "component coverage",
            "overclaim",
            "positive interactive path",
            "positive path",
            "fixture",
        )
    ):
        return "missed_ac"
    return "unknown"


def _normalize_failure_cause(value: Any) -> str:
    normalized = str(value or "").strip().lower().replace("-", "_")
    return normalized if normalized in FAILURE_CAUSES else "unknown"


def _phase5_ac_id(value: str) -> str:
    match = re.match(r"(AC\d+)", value, re.IGNORECASE)
    return match.group(1).upper() if match else value


def _phase5_ac_result_to_verdict(value: str) -> str:
    normalized = value.strip().lower()
    if normalized.startswith("pass"):
        return "pass"
    if any(token in normalized for token in ("fail", "blocked", "not verified")):
        return "fail"
    return _normalize_verdict(value)


def _verdicts_from_sprint_block(
    payload: dict[str, Any],
    story_key: str,
    config: CLLConfig,
    run_id: str,
    root_hash: str,
    files_changed: list[str],
    service: str,
    environment: str,
    timestamp: str,
    source_file: str,
) -> list[VerdictRecord]:
    story_block = (payload.get("stories") or {}).get(story_key, {})
    if not story_block:
        return []
    notes = story_block.get("notes", "")
    rows: list[VerdictRecord] = []
    ac_results = story_block.get("acResults", {})
    if ac_results:
        for ac_id, result in ac_results.items():
            rows.append(
                _make_verdict(
                    config,
                    run_id,
                    root_hash,
                    story_key,
                    ac_id,
                    "",
                    _normalize_verdict(str(result)),
                    redact_text(notes),
                    files_changed,
                    service,
                    environment,
                    timestamp=timestamp,
                    source_file=source_file,
                )
            )
        return rows
    if story_block.get("verdict"):
        rows.append(
            _make_verdict(
                config,
                run_id,
                root_hash,
                story_key,
                "story",
                "",
                _normalize_verdict(str(story_block.get("verdict", ""))),
                redact_text(notes),
                files_changed,
                service,
                environment,
                timestamp=timestamp,
                source_file=source_file,
            )
        )
    return rows


def _make_verdict(
    config: CLLConfig,
    run_id: str,
    root_hash: str,
    story_key: str,
    ac_id: str,
    ac_text: str,
    result: str,
    finding: str,
    files_changed: list[str],
    service: str,
    environment: str,
    timestamp: str | None = None,
    source_file: str = "",
) -> VerdictRecord:
    ac_value = f"{ac_id}: {ac_text}" if ac_text else ac_id
    return VerdictRecord(
        schema_version=SCHEMA_VERSION,
        run_id=run_id,
        repo_id=config.repo_id,
        project_root_hash=root_hash,
        timestamp=timestamp or utc_now(),
        story=story_key,
        ac=ac_value,
        delivered=redact_text(finding),
        uat_verdict=result,
        failure_cause="unknown",
        finding=redact_text(finding),
        service=service,
        paths=files_changed,
        environment=environment,
        source_file=source_file,
        tenant_id=config.tenant_id,
        function=config.default_function,
        sensitivity=config.default_sensitivity,
        outcome_link=derive_outcome_link(
            source_file=source_file,
            story=story_key,
            ac=ac_value,
            run_id=run_id,
        ),
        provenance=default_provenance("packet-orchestration", "ingested"),
    )


def _parse_ac_table_from_uat_md(text: str) -> list[tuple[str, str, str]]:
    rows: list[tuple[str, str, str]] = []
    result_col = 1
    lines = [line for line in text.splitlines() if line.startswith("|")]

    if lines:
        header_parts = [p.strip().lower() for p in lines[0].strip("|").split("|")]
        for idx, header in enumerate(header_parts):
            if header in {"result", "verdict", "status"}:
                result_col = idx
                break

    for line in lines[1:]:
        parts = [p.strip() for p in line.strip("|").split("|")]
        if len(parts) < 2:
            continue
        if not re.match(r"AC\d*", parts[0], re.IGNORECASE):
            continue
        if parts[0].lower() in {"ac", "acceptance criteria"}:
            continue
        result = parts[result_col] if result_col < len(parts) else parts[1]
        note = parts[-1] if len(parts) > result_col + 1 else ""
        rows.append((parts[0], result, note))
    return rows


def _ac_rows_from_sources(
    tracker: dict[str, Any],
    uat_md_text: str,
    overall: str,
) -> list[tuple[str, str, str, str]]:
    rows: list[tuple[str, str, str, str]] = []
    table = _parse_ac_table_from_uat_md(uat_md_text)
    if table:
        for ac_id, result, note in table:
            rows.append((ac_id, "", _normalize_verdict(result), note))
        return rows

    for ac in tracker.get("acceptanceCriteria", []):
        ac_id = ac.get("id", "AC")
        ac_text = ac.get("text", "")
        status = ac.get("status", "")
        result = "pass" if status in {"implemented", "verified", "pass"} else overall
        rows.append((ac_id, ac_text, _normalize_verdict(result), ac_text))

    if not rows:
        rows.append(("story", "", overall, ""))
    return rows


def _artifact_timestamp(*sources: dict[str, Any] | None) -> str:
    for source in sources:
        if not source:
            continue
        for key in ("testedAt", "reviewedAt", "updated_at", "generated_at", "timestamp"):
            value = source.get(key)
            if value:
                return str(value)
    return utc_now()
