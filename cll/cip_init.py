from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cll.store import ensure_data_dirs


VALID_TRUST_TIERS = frozenset({"strict", "moderate", "convenience"})
VALID_GBRAIN_MODES = frozenset({"cll-only", "gbrain-enabled", "existing"})
DEFAULT_ARTIFACTS = {
    "uat_status": "uat-status.json",
    "uat_narrative": "uat.md",
    "story_status": "story-status.json",
    "code_review_status": "code-review-status.json",
    "sprint_uat_status": "uat-status.json",
    "sprint_code_review_status": "code-review-status.json",
}


@dataclass(frozen=True)
class CipInitResult:
    root: str
    tenant_id: str
    company_name: str
    gbrain_mode: str
    functions: list[str]
    target_sources: dict[str, str]
    files_written: list[str]
    files_skipped: list[str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "root": self.root,
            "tenant_id": self.tenant_id,
            "company_name": self.company_name,
            "gbrain_mode": self.gbrain_mode,
            "functions": self.functions,
            "target_sources": self.target_sources,
            "files_written": self.files_written,
            "files_skipped": self.files_skipped,
        }


def init_company(
    *,
    root: str | Path,
    tenant_id: str,
    company_name: str,
    trust_tier: str,
    functions: list[str],
    flagship: str,
    gbrain_mode: str,
    force: bool = False,
    source_map: dict[str, str] | None = None,
) -> CipInitResult:
    root_path = Path(root).expanduser().resolve()
    tenant = _validate_slug(tenant_id, "tenant")
    tier = _validate_choice(trust_tier, VALID_TRUST_TIERS, "trust_tier")
    mode = _normalize_gbrain_mode(gbrain_mode)
    function_ids = _validate_functions(functions)
    flagship_id = _validate_slug(flagship, "flagship")
    targets = _target_sources(tenant, function_ids, source_map or {})

    files_written: list[str] = []
    files_skipped: list[str] = []

    writes = {
        root_path / "config" / "cll.yaml": render_cll_yaml(
            tenant_id=tenant,
            company_name=company_name,
            functions=function_ids,
            flagship=flagship_id,
        ),
        root_path / "config" / "governance.yaml": render_governance_yaml(
            tenant_id=tenant,
            company_name=company_name,
            trust_tier=tier,
            target_sources=targets,
        ),
        root_path / ".gitignore": render_gitignore(),
        root_path / "seeds" / "README.md": render_seed_readme(company_name),
        root_path / "adapters" / "README.md": render_adapters_readme(company_name),
    }
    if mode in {"gbrain-enabled", "existing"}:
        writes[root_path / "provisioning" / "gbrain" / "env.example.sh"] = render_gbrain_env_example(
            tenant_id=tenant,
            publisher_identity=f"{tenant}-cip-publisher",
            target_sources=targets,
        )

    for path, content in writes.items():
        if path.exists() and not force:
            files_skipped.append(str(path))
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        files_written.append(str(path))

    ensure_data_dirs(str(root_path / "data"))

    return CipInitResult(
        root=str(root_path),
        tenant_id=tenant,
        company_name=company_name,
        gbrain_mode=mode,
        functions=function_ids,
        target_sources=targets,
        files_written=files_written,
        files_skipped=files_skipped,
    )


def parse_functions(value: str) -> list[str]:
    return _validate_functions([item.strip() for item in value.split(",") if item.strip()])


def parse_source_map(values: list[str]) -> dict[str, str]:
    parsed: dict[str, str] = {}
    for value in values:
        if "=" not in value:
            raise ValueError(f"source map entries must use function=source_id: {value!r}")
        function, source = value.split("=", 1)
        parsed[_validate_slug(function.strip(), "function")] = _validate_source_id(source.strip())
    return parsed


def render_cll_yaml(*, tenant_id: str, company_name: str, functions: list[str], flagship: str) -> str:
    default_function = functions[0]
    repo_id = f"{tenant_id}-{flagship}"
    return "\n".join(
        [
            "# CIP-generated CLL instance config. Company-specific; do not ship in reusable core.",
            f"# Company: {_yaml_scalar(company_name)}",
            "",
            f"repo_id: {_yaml_scalar(repo_id)}",
            "project_root: /absolute/path/to/project",
            "orchestration_root: /absolute/path/to/orchestration/sprints",
            "data_root: ./data",
            "governance_file: ./config/governance.yaml",
            "",
            "top_k: 5",
            "reflection_mode: manual",
            "local_only: true",
            f"tenant_id: {_yaml_scalar(tenant_id)}",
            f"default_function: {_yaml_scalar(default_function)}",
            "default_sensitivity: internal",
            "promotion_threshold: 3",
            "trace_retention_days: 90",
            "",
            f"default_service: {_yaml_scalar(repo_id)}",
            "ac_tracker_dir: /absolute/path/to/session-memory",
            'ac_tracker_pattern: "{story_key}_AC_TRACKER.json"',
            "",
            "sprint_dir_pattern: sprint-*",
            "story_dir_name: stories",
            "",
            "story_status_verdict_fields:",
            "  - uat_verdict",
            "  - verdict",
            "  - status",
            "  - phase",
            "",
            "service_paths:",
            f"  {flagship}:",
            "    - \"**/*\"",
            "",
            "artifacts:",
            *[f"  {key}: {value}" for key, value in DEFAULT_ARTIFACTS.items()],
            "",
            "egress_allowlist:",
            "  - finding",
            "  - ac",
            "",
            "seed_sources: []",
            "",
        ]
    )


def render_governance_yaml(
    *,
    tenant_id: str,
    company_name: str,
    trust_tier: str,
    target_sources: dict[str, str],
) -> str:
    publisher = f"{tenant_id}-cip-publisher"
    sources = list(dict.fromkeys(target_sources.values()))
    publisher_by_source = _publisher_identities_by_source(tenant_id, target_sources)
    lines = [
        "# CIP-generated governance policy. Company-specific; do not ship in reusable core.",
        "",
        f"tenant_id: {_yaml_scalar(tenant_id)}",
        f"company_name: {_yaml_scalar(company_name)}",
        f"trust_tier: {_yaml_scalar(trust_tier)}",
        "default_sensitivity: internal",
        "",
        "hosted_teacher_training_allowed: false",
        "local_model_training_allowed: true",
        "",
        "permitted_uses_by_sensitivity:",
        "  public:",
        "    - retrieval",
        "    - eval",
        "  internal:",
        "    - retrieval",
        "    - eval",
        "  customer:",
        "    - retrieval",
        "  legal:",
        "    - retrieval",
        "  hr:",
        "    - retrieval",
        "  private:",
        "    - retrieval",
        "",
        "gbrain_target_source_by_function:",
    ]
    lines.extend(f"  {function}: {_yaml_scalar(source)}" for function, source in target_sources.items())
    lines.extend(
        [
            "",
            "function_contracts:",
        ]
    )
    for function in target_sources:
        lines.extend(
            [
                f"  {function}:",
                f"    flagship_workflow: {_yaml_scalar(f'{function}-flagship-workflow')}",
                f"    verdict_source: {_yaml_scalar(f'{function}-verdict-source')}",
                f"    eval_suite: {_yaml_scalar(f'{function}-smoke')}",
                f"    promotion_owner: {_yaml_scalar(f'{function}-promotion-owner')}",
            ]
        )
    lines.extend(
        [
            "",
            f"publisher_identity: {_yaml_scalar(publisher)}",
            "publisher_identities_by_source:",
        ]
    )
    lines.extend(f"  {_yaml_scalar(source)}: {_yaml_scalar(identity)}" for source, identity in publisher_by_source.items())
    lines.extend(
        [
            "source_grants:",
        ]
    )
    for source, identity in publisher_by_source.items():
        lines.extend(
            [
                f"  {identity}:",
                "    read:",
                f"      - {_yaml_scalar(source)}",
                "    write:",
                f"      - {_yaml_scalar(source)}",
            ]
        )
    lines.extend(
        [
            "  codex:",
            "    read:",
        ]
    )
    lines.extend(f"      - {_yaml_scalar(source)}" for source in sources)
    lines.extend(
        [
            "    write: []",
            "  claude-code:",
            "    read:",
        ]
    )
    lines.extend(f"      - {_yaml_scalar(source)}" for source in sources)
    lines.extend(
        [
            "    write: []",
            "  grok:",
            "    read:",
        ]
    )
    lines.extend(f"      - {_yaml_scalar(source)}" for source in sources)
    lines.extend(
        [
            "    write: []",
            "  hermes:",
            "    read:",
        ]
    )
    lines.extend(f"      - {_yaml_scalar(source)}" for source in sources)
    lines.extend(
        [
            "    write: []",
            "  ops-agent:",
            "    read:",
        ]
    )
    lines.extend(f"      - {_yaml_scalar(source)}" for source in sources)
    lines.extend(["    write: []", ""])
    return "\n".join(lines)


def render_gitignore() -> str:
    return "\n".join(
        [
            "data/",
            ".env",
            "*.env",
            "env.sh",
            "*.env.sh",
            "config/*.local.yaml",
            "__pycache__/",
            "*.pyc",
            "",
        ]
    )


def render_seed_readme(company_name: str) -> str:
    return "\n".join(
        [
            f"# {company_name} CLL Seeds",
            "",
            "Place company-approved seed lesson markdown here.",
            "Do not store secrets, customer records, or raw private transcripts in this folder.",
            "",
        ]
    )


def render_adapters_readme(company_name: str) -> str:
    return "\n".join(
        [
            f"# {company_name} CLL Adapters",
            "",
            "Place company-specific packet or harness adapters here.",
            "Portable CLL/CIP code should remain in the reusable package.",
            "",
        ]
    )


def render_gbrain_env_example(
    *,
    tenant_id: str,
    publisher_identity: str,
    target_sources: dict[str, str],
) -> str:
    sources = ",".join(dict.fromkeys(target_sources.values()))
    return "\n".join(
        [
            "# Copy to env.sh and fill with this company's GBrain details.",
            "# Do not commit env.sh or bearer tokens.",
            "",
            f"export CIP_TENANT_ID={json.dumps(tenant_id)}",
            f"export CIP_PUBLISHER_IDENTITY={json.dumps(publisher_identity)}",
            f"export CIP_TARGET_SOURCES={json.dumps(sources)}",
            "export GBRAIN_MCP_URL=\"https://your-gbrain.example/mcp\"",
            "export GBRAIN_REMOTE_TOKEN_CIP_PUBLISHER=\"replace-with-company-publisher-token\"",
            "# For multi-source publishing, prefer identity-specific token env vars.",
            *_publisher_env_example_lines(tenant_id, target_sources),
            "",
        ]
    )


def _target_sources(tenant_id: str, functions: list[str], source_map: dict[str, str]) -> dict[str, str]:
    unknown = sorted(set(source_map) - set(functions))
    if unknown:
        raise ValueError(f"source map includes unknown functions: {unknown}")
    return {function: source_map.get(function, f"{tenant_id}-{function}") for function in functions}


def _publisher_identities_by_source(tenant_id: str, target_sources: dict[str, str]) -> dict[str, str]:
    default_publisher = f"{tenant_id}-cip-publisher"
    result: dict[str, str] = {}
    for index, (function, source) in enumerate(target_sources.items()):
        result[source] = default_publisher if index == 0 else f"{tenant_id}-{function}-cip-publisher"
    return result


def _publisher_env_example_lines(tenant_id: str, target_sources: dict[str, str]) -> list[str]:
    return [
        f"export {_publisher_token_env(identity)}=\"replace-with-{source}-publisher-token\""
        for source, identity in _publisher_identities_by_source(tenant_id, target_sources).items()
    ]


def _publisher_token_env(publisher_identity: str) -> str:
    suffix = re.sub(r"[^A-Za-z0-9_]", "_", publisher_identity).strip("_")
    return f"GBRAIN_REMOTE_TOKEN_{suffix}" if suffix else "GBRAIN_REMOTE_TOKEN_CIP_PUBLISHER"


def _validate_functions(functions: list[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for function in functions:
        item = _validate_slug(function, "function")
        if item in seen:
            continue
        seen.add(item)
        result.append(item)
    if not result:
        raise ValueError("at least one function is required")
    return result


def _normalize_gbrain_mode(value: str) -> str:
    mode = value.strip().lower()
    _validate_choice(mode, VALID_GBRAIN_MODES, "gbrain_mode")
    if mode == "existing":
        return "gbrain-enabled"
    return mode


def _validate_choice(value: str, choices: frozenset[str], label: str) -> str:
    item = value.strip().lower()
    if item not in choices:
        raise ValueError(f"{label} must be one of {sorted(choices)}")
    return item


def _validate_slug(value: str, label: str) -> str:
    item = value.strip().lower()
    if not re.fullmatch(r"[a-z][a-z0-9-]{0,62}", item):
        raise ValueError(f"{label} must match [a-z][a-z0-9-]{{0,62}}: {value!r}")
    return item


def _validate_source_id(value: str) -> str:
    item = value.strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", item):
        raise ValueError(f"source_id is invalid: {value!r}")
    return item


def _yaml_scalar(value: str) -> str:
    return json.dumps(value, ensure_ascii=True)
