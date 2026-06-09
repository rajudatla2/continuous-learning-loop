from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any


SCHEMA_VERSION = "1.0"

FAILURE_CAUSES = frozenset(
    {
        "missed_ac",
        "ambiguous_ac",
        "changed_requirement",
        "qa_error",
        "environment",
        "regression",
        "unknown",
    }
)


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


@dataclass
class TraceRecord:
    schema_version: str
    run_id: str
    attempt_id: str
    repo_id: str
    project_root_hash: str
    timestamp: str
    task: str
    task_type: str
    story: str
    coding_model: str
    review_model: str
    files_changed: list[str]
    retrieved_lessons: list[str]
    checks: dict[str, str]
    review_feedback: str
    commit: str
    accepted_runtime: bool
    environment: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class VerdictRecord:
    schema_version: str
    run_id: str
    repo_id: str
    project_root_hash: str
    timestamp: str
    story: str
    ac: str
    delivered: str
    uat_verdict: str
    failure_cause: str
    finding: str
    service: str
    paths: list[str]
    environment: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Lesson:
    schema_version: str
    lesson_id: str
    lesson: str
    lesson_class: str
    polarity: str
    evidence: list[str]
    scope: dict[str, Any]
    triggers_on: list[str]
    status: str
    confidence: float
    last_seen: str
    expires_at: str | None
    suppressed: bool
    supersedes: list[str]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @property
    def confidence_band(self) -> str:
        if self.confidence >= 0.7:
            return "high"
        if self.confidence >= 0.45:
            return "medium"
        return "low"


@dataclass
class ArtifactNames:
    uat_status: str = "uat-status.json"
    uat_narrative: str = "uat.md"
    story_status: str = "story-status.json"
    code_review_status: str = "code-review-status.json"
    sprint_uat_status: str = "uat-status.json"
    sprint_code_review_status: str = "code-review-status.json"


@dataclass
class CLLConfig:
    repo_id: str = "my-project"
    project_root: str = "."
    orchestration_root: str = ""
    data_root: str = "./data"
    top_k: int = 5
    reflection_mode: str = "manual"
    local_only: bool = True
    promotion_threshold: int = 3
    default_service: str = ""
    ac_tracker_dir: str = ""
    ac_tracker_pattern: str = "{story_key}_AC_TRACKER.json"
    seed_sources: list[str] = field(default_factory=list)
    service_paths: dict[str, list[str]] = field(default_factory=dict)
    artifacts: ArtifactNames = field(default_factory=ArtifactNames)
    egress_allowlist: list[str] = field(default_factory=lambda: ["finding", "ac"])
    trace_retention_days: int = 90
    ingest_state_file: str = ""
    reflect_state_file: str = ""
    sprint_dir_pattern: str = "sprint-*"
    story_dir_name: str = "stories"
    story_status_verdict_fields: list[str] = field(
        default_factory=lambda: ["uat_verdict", "verdict", "status"]
    )

    @classmethod
    def from_dict(cls, raw: dict[str, Any], base_dir: str) -> "CLLConfig":
        data_root = raw.get("data_root") or f"{base_dir}/data"
        artifacts_raw = raw.get("artifacts", {})
        artifacts = ArtifactNames(
            uat_status=artifacts_raw.get("uat_status", "uat-status.json"),
            uat_narrative=artifacts_raw.get("uat_narrative", "uat.md"),
            story_status=artifacts_raw.get("story_status", "story-status.json"),
            code_review_status=artifacts_raw.get("code_review_status", "code-review-status.json"),
            sprint_uat_status=artifacts_raw.get("sprint_uat_status", artifacts_raw.get("uat_status", "uat-status.json")),
            sprint_code_review_status=artifacts_raw.get(
                "sprint_code_review_status",
                artifacts_raw.get("code_review_status", "code-review-status.json"),
            ),
        )
        return cls(
            repo_id=raw.get("repo_id", "my-project"),
            project_root=raw.get("project_root", "."),
            orchestration_root=raw.get("orchestration_root", ""),
            data_root=data_root,
            top_k=int(raw.get("top_k", 5)),
            reflection_mode=raw.get("reflection_mode", "manual"),
            local_only=bool(raw.get("local_only", True)),
            promotion_threshold=int(raw.get("promotion_threshold", 3)),
            default_service=raw.get("default_service", raw.get("repo_id", "my-project")),
            ac_tracker_dir=raw.get("ac_tracker_dir", ""),
            ac_tracker_pattern=raw.get("ac_tracker_pattern", "{story_key}_AC_TRACKER.json"),
            seed_sources=list(raw.get("seed_sources", [])),
            service_paths={k: list(v) for k, v in dict(raw.get("service_paths", {})).items()},
            artifacts=artifacts,
            egress_allowlist=list(raw.get("egress_allowlist", ["finding", "ac"])),
            trace_retention_days=int(raw.get("trace_retention_days", 90)),
            ingest_state_file=raw.get("ingest_state_file", f"{data_root}/ingest-state.json"),
            reflect_state_file=raw.get("reflect_state_file", f"{data_root}/reflect-state.json"),
            sprint_dir_pattern=raw.get("sprint_dir_pattern", "sprint-*"),
            story_dir_name=raw.get("story_dir_name", "stories"),
            story_status_verdict_fields=list(
                raw.get("story_status_verdict_fields", ["uat_verdict", "verdict", "status"])
            ),
        )