from __future__ import annotations

from pathlib import Path
from typing import Any

from cll.models import CLLConfig, TraceRecord, VerdictRecord
from cll.models import default_provenance, derive_outcome_link
from cll.redact import redact_text
from cll.store import append_jsonl, ensure_data_dirs, project_root_hash, purge_expired_records


def record_trace(config: CLLConfig, trace: TraceRecord, *, sprint_label: str = "manual") -> None:
    ensure_data_dirs(config.data_root)
    trace.task = redact_text(trace.task)
    trace.review_feedback = redact_text(trace.review_feedback)
    if not trace.tenant_id:
        trace.tenant_id = config.tenant_id
    if not trace.function:
        trace.function = config.default_function
    if not trace.sensitivity:
        trace.sensitivity = config.default_sensitivity
    if not trace.provenance:
        trace.provenance = default_provenance("manual-capture", "captured")
    append_jsonl(Path(config.data_root, "traces", f"{sprint_label}.jsonl"), trace.to_dict())


def record_verdict(config: CLLConfig, verdict: VerdictRecord, *, sprint_label: str = "manual") -> None:
    ensure_data_dirs(config.data_root)
    verdict.delivered = redact_text(verdict.delivered)
    verdict.finding = redact_text(verdict.finding)
    verdict.ac = redact_text(verdict.ac)
    if not verdict.tenant_id:
        verdict.tenant_id = config.tenant_id
    if not verdict.function:
        verdict.function = config.default_function
    if not verdict.sensitivity:
        verdict.sensitivity = config.default_sensitivity
    if not verdict.source_file:
        verdict.source_file = sprint_label
    if not verdict.outcome_link:
        verdict.outcome_link = derive_outcome_link(
            source_file=verdict.source_file,
            story=verdict.story,
            ac=verdict.ac,
            run_id=verdict.run_id,
        )
    if not verdict.provenance:
        verdict.provenance = default_provenance("manual-capture", "captured")
    append_jsonl(Path(config.data_root, "verdicts", f"{sprint_label}.jsonl"), verdict.to_dict())


def capture_from_dicts(
    config: CLLConfig,
    trace: dict[str, Any],
    verdicts: list[dict[str, Any]],
    *,
    sprint_label: str = "manual",
) -> dict[str, int]:
    root_hash = project_root_hash(config.project_root)
    trace_obj = TraceRecord(
        schema_version=trace.get("schema_version", "1.0"),
        run_id=trace["run_id"],
        attempt_id=trace.get("attempt_id", f"{trace['run_id']}.a1"),
        repo_id=config.repo_id,
        project_root_hash=root_hash,
        timestamp=trace["timestamp"],
        task=trace.get("task", ""),
        task_type=trace.get("task_type", "feature"),
        story=trace.get("story", ""),
        coding_model=trace.get("coding_model", "unknown"),
        review_model=trace.get("review_model", "unknown"),
        files_changed=list(trace.get("files_changed", [])),
        retrieved_lessons=list(trace.get("retrieved_lessons", [])),
        checks=dict(trace.get("checks", {})),
        review_feedback=trace.get("review_feedback", ""),
        commit=trace.get("commit", ""),
        accepted_runtime=bool(trace.get("accepted_runtime", False)),
        environment=trace.get("environment", ""),
        tenant_id=trace.get("tenant_id", config.tenant_id),
        function=trace.get("function", config.default_function),
        sensitivity=trace.get("sensitivity", config.default_sensitivity),
        provenance=dict(
            trace.get("provenance")
            or default_provenance("manual-capture", "captured")
        ),
    )
    record_trace(config, trace_obj, sprint_label=sprint_label)

    count = 0
    for verdict in verdicts:
        verdict_obj = VerdictRecord(
            schema_version=verdict.get("schema_version", "1.0"),
            run_id=verdict.get("run_id", trace_obj.run_id),
            repo_id=config.repo_id,
            project_root_hash=root_hash,
            timestamp=verdict.get("timestamp", trace_obj.timestamp),
            story=verdict.get("story", trace_obj.story),
            ac=verdict.get("ac", ""),
            delivered=verdict.get("delivered", ""),
            uat_verdict=verdict.get("uat_verdict", "unknown"),
            failure_cause=verdict.get("failure_cause", "unknown"),
            finding=verdict.get("finding", ""),
            service=verdict.get("service", config.default_service),
            paths=list(verdict.get("paths", [])),
            environment=verdict.get("environment", trace_obj.environment),
            source_file=verdict.get("source_file", sprint_label),
            tenant_id=verdict.get("tenant_id", config.tenant_id),
            function=verdict.get("function", config.default_function),
            sensitivity=verdict.get("sensitivity", config.default_sensitivity),
            outcome_link=verdict.get("outcome_link"),
            provenance=dict(
                verdict.get("provenance")
                or default_provenance("manual-capture", "captured")
            ),
        )
        record_verdict(config, verdict_obj, sprint_label=sprint_label)
        count += 1

    purge_expired_records(config.data_root, config.trace_retention_days)
    return {"traces": 1, "verdicts": count}
