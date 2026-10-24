from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
import re
from typing import Any
from urllib.parse import quote


SCHEMA_VERSION = "1.0"
CIP_SCHEMA_VERSION = "cip-0.1"
ALLOWED_ENVELOPE_TYPES = frozenset(
    {
        "trace",
        "verdict",
        "lesson",
        "eval",
        "fact",
        "relationship",
        "decision",
        "workflow",
        "training_example",
    }
)
ALLOWED_SENSITIVITIES = frozenset({"public", "internal", "customer", "legal", "hr", "private"})
ALLOWED_PERMITTED_USES = frozenset({"retrieval", "eval", "training"})
OUTCOME_LINK_REQUIRED_TYPES = frozenset({"verdict", "eval", "training_example"})
OUTCOME_LINK_PROMOTABLE_TYPES = frozenset({"lesson", "eval", "training_example"})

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


def default_provenance(author: str, method: str) -> dict[str, str]:
    return {"source": "cll", "author": author, "method": method}


def default_permitted_uses(record_type: str) -> list[str]:
    if record_type == "verdict":
        return ["retrieval", "eval"]
    return ["retrieval"]


def derive_outcome_link(*, source_file: str, story: str, ac: str, run_id: str) -> str:
    source = Path(source_file).name if source_file else "manual"
    return "packet:{source}:{story}:{ac}:{run_id}".format(
        source=_outcome_component(source),
        story=_outcome_component(story),
        ac=_outcome_component(_ac_anchor(ac)),
        run_id=_outcome_component(run_id),
    )


def validate_envelope(record: dict[str, Any], *, expected_type: str | None = None) -> list[str]:
    issues: list[str] = []
    record_type = str(record.get("type") or "")
    if expected_type and record_type != expected_type:
        issues.append(f"type must be {expected_type}")
    if not record.get("cip_schema_version"):
        issues.append("cip_schema_version is required")
    elif record.get("cip_schema_version") != CIP_SCHEMA_VERSION:
        issues.append(f"cip_schema_version must be {CIP_SCHEMA_VERSION}")
    if record_type not in ALLOWED_ENVELOPE_TYPES:
        issues.append(f"type must be one of {sorted(ALLOWED_ENVELOPE_TYPES)}")
    if not record.get("tenant_id"):
        issues.append("tenant_id is required")
    if not record.get("function"):
        issues.append("function is required")
    sensitivity = str(record.get("sensitivity") or "")
    if sensitivity not in ALLOWED_SENSITIVITIES:
        issues.append(f"sensitivity must be one of {sorted(ALLOWED_SENSITIVITIES)}")
    permitted_uses = record.get("permitted_uses")
    if not isinstance(permitted_uses, list) or not permitted_uses:
        issues.append("permitted_uses must be a non-empty list")
    else:
        invalid = sorted(set(str(item) for item in permitted_uses) - ALLOWED_PERMITTED_USES)
        if invalid:
            issues.append(f"permitted_uses contains invalid values: {invalid}")
    provenance = record.get("provenance")
    if not isinstance(provenance, dict) or not provenance.get("source"):
        issues.append("provenance.source is required")

    outcome_link = record.get("outcome_link")
    if record_type in OUTCOME_LINK_REQUIRED_TYPES and not outcome_link:
        issues.append(f"outcome_link is required for {record_type}")
    if record_type in OUTCOME_LINK_PROMOTABLE_TYPES and not outcome_link:
        if permitted_uses != ["retrieval"]:
            issues.append("records without outcome_link must remain retrieval-only")
    if outcome_link and not str(outcome_link).startswith("packet:"):
        issues.append("outcome_link must use packet: scheme")
    return issues


def can_use_for(record: dict[str, Any], use: str) -> bool:
    if use not in ALLOWED_PERMITTED_USES:
        return False
    if use in {"eval", "training"} and not record.get("outcome_link"):
        return False
    return use in set(record.get("permitted_uses") or [])


def _outcome_component(value: str) -> str:
    cleaned = re.sub(r"\s+", "-", str(value or "").strip())
    cleaned = cleaned.replace(":", "-").strip("-")
    return quote(cleaned or "unknown", safe="-_.")


def _ac_anchor(value: str) -> str:
    text = str(value or "").strip()
    lower = text.lower()
    if lower.startswith("story"):
        return "story"
    if lower.startswith("code-review"):
        return "code-review"
    match = re.match(r"([A-Za-z]+[-_]?\d+)\b", text)
    return match.group(1) if match else text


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
    cip_schema_version: str = CIP_SCHEMA_VERSION
    tenant_id: str = ""
    function: str = ""
    type: str = "trace"
    sensitivity: str = "internal"
    permitted_uses: list[str] = field(default_factory=lambda: ["retrieval"])
    outcome_link: str | None = None
    provenance: dict[str, Any] = field(
        default_factory=lambda: default_provenance("packet-orchestration", "captured")
    )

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
    source_file: str = ""
    cip_schema_version: str = CIP_SCHEMA_VERSION
    tenant_id: str = ""
    function: str = ""
    type: str = "verdict"
    sensitivity: str = "internal"
    permitted_uses: list[str] = field(default_factory=lambda: ["retrieval", "eval"])
    outcome_link: str | None = None
    provenance: dict[str, Any] = field(
        default_factory=lambda: default_provenance("packet-orchestration", "ingested")
    )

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
    approval_disposition: str = ""
    related_lessons: list[str] = field(default_factory=list)
    approval: dict[str, Any] = field(default_factory=dict)
    cip_schema_version: str = CIP_SCHEMA_VERSION
    tenant_id: str = ""
    function: str = ""
    type: str = "lesson"
    sensitivity: str = "internal"
    permitted_uses: list[str] = field(default_factory=lambda: ["retrieval"])
    outcome_link: str | None = None
    provenance: dict[str, Any] = field(default_factory=lambda: default_provenance("cll", "derived"))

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
    tenant_id: str = "default"
    default_function: str = "default"
    default_sensitivity: str = "internal"
    governance_file: str = ""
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
        base_path = Path(base_dir).expanduser().resolve()
        data_root = _resolve_config_path(raw.get("data_root"), base_path, "data")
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
            project_root=_resolve_config_path(raw.get("project_root"), base_path, "."),
            orchestration_root=_resolve_config_path(raw.get("orchestration_root"), base_path, ""),
            data_root=data_root,
            top_k=int(raw.get("top_k", 5)),
            reflection_mode=raw.get("reflection_mode", "manual"),
            local_only=bool(raw.get("local_only", True)),
            tenant_id=raw.get("tenant_id", "default"),
            default_function=raw.get("default_function", "default"),
            default_sensitivity=raw.get("default_sensitivity", "internal"),
            governance_file=_resolve_config_path(raw.get("governance_file"), base_path, "config/governance.yaml"),
            promotion_threshold=int(raw.get("promotion_threshold", 3)),
            default_service=raw.get("default_service", raw.get("repo_id", "my-project")),
            ac_tracker_dir=_resolve_config_path(raw.get("ac_tracker_dir"), base_path, ""),
            ac_tracker_pattern=raw.get("ac_tracker_pattern", "{story_key}_AC_TRACKER.json"),
            seed_sources=list(raw.get("seed_sources", [])),
            service_paths={k: list(v) for k, v in dict(raw.get("service_paths", {})).items()},
            artifacts=artifacts,
            egress_allowlist=list(raw.get("egress_allowlist", ["finding", "ac"])),
            trace_retention_days=int(raw.get("trace_retention_days", 90)),
            ingest_state_file=_resolve_config_path(raw.get("ingest_state_file"), base_path, f"{data_root}/ingest-state.json"),
            reflect_state_file=_resolve_config_path(raw.get("reflect_state_file"), base_path, f"{data_root}/reflect-state.json"),
            sprint_dir_pattern=raw.get("sprint_dir_pattern", "sprint-*"),
            story_dir_name=raw.get("story_dir_name", "stories"),
            story_status_verdict_fields=list(
                raw.get("story_status_verdict_fields", ["uat_verdict", "verdict", "status"])
            ),
        )


def _resolve_config_path(value: Any, base_dir: Path, default: str) -> str:
    raw_value = str(value if value is not None else default)
    if not raw_value:
        return ""
    path = Path(raw_value).expanduser()
    if path.is_absolute():
        return str(path)
    return str((base_dir / path).resolve())
