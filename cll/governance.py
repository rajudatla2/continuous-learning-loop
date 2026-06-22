from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from cll.models import (
    ALLOWED_PERMITTED_USES,
    ALLOWED_SENSITIVITIES,
    CLLConfig,
    can_use_for,
    validate_envelope,
)


TRUST_TIERS = frozenset({"strict", "moderate", "convenience"})
SOURCE_GRANT_ACTIONS = frozenset({"read", "write"})
FUNCTION_CONTRACT_FIELDS = frozenset(
    {"flagship_workflow", "verdict_source", "eval_suite", "promotion_owner"}
)


class GovernanceError(ValueError):
    pass


@dataclass
class GovernancePolicy:
    tenant_id: str
    company_name: str
    trust_tier: str
    default_sensitivity: str
    hosted_teacher_training_allowed: bool
    local_model_training_allowed: bool
    permitted_uses_by_sensitivity: dict[str, list[str]]
    gbrain_target_source_by_function: dict[str, str]
    function_contracts: dict[str, dict[str, str]] = field(default_factory=dict)
    publisher_identity: str = "cip-publisher"
    publisher_identities_by_source: dict[str, str] = field(default_factory=dict)
    source_grants: dict[str, dict[str, list[str]]] = field(default_factory=dict)

    def to_summary(self) -> dict[str, Any]:
        return {
            "tenant_id": self.tenant_id,
            "company_name": self.company_name,
            "trust_tier": self.trust_tier,
            "default_sensitivity": self.default_sensitivity,
            "hosted_teacher_training_allowed": self.hosted_teacher_training_allowed,
            "local_model_training_allowed": self.local_model_training_allowed,
            "functions": self.gbrain_target_source_by_function,
            "function_contracts": self.function_contracts,
            "publisher_identity": self.publisher_identity,
            "publisher_identities_by_source": self.publisher_identities_by_source,
        }


def load_governance_policy(config: CLLConfig) -> GovernancePolicy:
    path = Path(config.governance_file) if config.governance_file else None
    if path and path.exists():
        raw = _read_policy_file(path)
    else:
        raw = _default_policy(config)
    return _policy_from_raw(raw, config)


def validate_governance_policy(policy: GovernancePolicy, config: CLLConfig) -> list[str]:
    issues: list[str] = []
    if policy.tenant_id != config.tenant_id:
        issues.append(f"governance tenant_id {policy.tenant_id!r} does not match config {config.tenant_id!r}")
    if policy.trust_tier not in TRUST_TIERS:
        issues.append(f"trust_tier must be one of {sorted(TRUST_TIERS)}")
    if policy.default_sensitivity not in ALLOWED_SENSITIVITIES:
        issues.append(f"default_sensitivity must be one of {sorted(ALLOWED_SENSITIVITIES)}")
    if policy.trust_tier == "strict" and policy.hosted_teacher_training_allowed:
        issues.append("strict trust tier must block hosted teacher training")

    for sensitivity in ALLOWED_SENSITIVITIES:
        uses = policy.permitted_uses_by_sensitivity.get(sensitivity)
        if not uses:
            issues.append(f"permitted_uses_by_sensitivity.{sensitivity} is required")
            continue
        invalid = sorted(set(uses) - ALLOWED_PERMITTED_USES)
        if invalid:
            issues.append(f"permitted_uses_by_sensitivity.{sensitivity} has invalid uses: {invalid}")

    if config.default_function not in policy.gbrain_target_source_by_function:
        issues.append(f"gbrain_target_source_by_function missing default function {config.default_function!r}")
    for function, source in policy.gbrain_target_source_by_function.items():
        contract = policy.function_contracts.get(function, {})
        missing_contract_fields = sorted(FUNCTION_CONTRACT_FIELDS - set(contract))
        if missing_contract_fields:
            issues.append(f"function_contracts.{function} missing fields: {missing_contract_fields}")
        for field_name in FUNCTION_CONTRACT_FIELDS:
            if not str(contract.get(field_name) or "").strip():
                issues.append(f"function_contracts.{function}.{field_name} is required")

        publisher_identity = publisher_identity_for_source(policy, source)
        publisher_grants = policy.source_grants.get(publisher_identity, {})
        write_grants = set(publisher_grants.get("write", []))
        if source not in write_grants:
            issues.append(
                f"publisher {publisher_identity!r} lacks write grant for function {function!r} target {source!r}"
            )
    target_sources = set(policy.gbrain_target_source_by_function.values())
    for source, publisher_identity in policy.publisher_identities_by_source.items():
        if source not in target_sources:
            issues.append(f"publisher_identities_by_source has unknown target source {source!r}")
        if publisher_identity not in policy.source_grants:
            issues.append(f"publisher_identities_by_source.{source} principal {publisher_identity!r} has no grants")
    for principal, grants in policy.source_grants.items():
        for action, sources in grants.items():
            if action not in SOURCE_GRANT_ACTIONS:
                issues.append(f"source_grants.{principal}.{action} must be one of {sorted(SOURCE_GRANT_ACTIONS)}")
            if not isinstance(sources, list) or not all(isinstance(item, str) for item in sources):
                issues.append(f"source_grants.{principal}.{action} must be a list of source ids")
    return issues


def publisher_identity_for_source(policy: GovernancePolicy, source: str) -> str:
    return policy.publisher_identities_by_source.get(source) or policy.publisher_identity


def check_record_use(
    policy: GovernancePolicy,
    record: dict[str, Any],
    use: str,
    *,
    teacher: str | None = None,
) -> list[str]:
    issues = validate_envelope(record)
    if use not in ALLOWED_PERMITTED_USES:
        issues.append(f"use must be one of {sorted(ALLOWED_PERMITTED_USES)}")
        return issues
    if not can_use_for(record, use):
        issues.append(f"record envelope does not permit {use}")
    sensitivity = str(record.get("sensitivity") or policy.default_sensitivity)
    allowed_by_sensitivity = set(policy.permitted_uses_by_sensitivity.get(sensitivity, []))
    if use not in allowed_by_sensitivity:
        issues.append(f"sensitivity {sensitivity!r} does not permit {use}")
    if use == "training" and teacher == "hosted" and not policy.hosted_teacher_training_allowed:
        issues.append("hosted teacher training is disabled by governance policy")
    return issues


def check_publish_allowed(policy: GovernancePolicy, record: dict[str, Any]) -> list[str]:
    issues = check_record_use(policy, record, "retrieval")
    function = str(record.get("function") or "")
    target_source = policy.gbrain_target_source_by_function.get(function)
    if not target_source:
        issues.append(f"no GBrain target source configured for function {function!r}")
        return issues
    publisher_identity = publisher_identity_for_source(policy, target_source)
    publisher_grants = policy.source_grants.get(publisher_identity, {})
    if target_source not in set(publisher_grants.get("write", [])):
        issues.append(f"publisher {publisher_identity!r} cannot write target source {target_source!r}")
    return issues


def check_source_access(policy: GovernancePolicy, principal: str, source: str, action: str) -> list[str]:
    if action not in SOURCE_GRANT_ACTIONS:
        return [f"source action must be one of {sorted(SOURCE_GRANT_ACTIONS)}"]
    grants = policy.source_grants.get(principal, {})
    if source not in set(grants.get(action, [])):
        return [f"principal {principal!r} lacks {action} grant for source {source!r}"]
    return []


def check_record_access(
    policy: GovernancePolicy,
    record: dict[str, Any],
    principal: str,
    use: str,
    *,
    action: str = "read",
    teacher: str | None = None,
) -> list[str]:
    issues = check_record_use(policy, record, use, teacher=teacher)
    function = str(record.get("function") or "")
    target_source = policy.gbrain_target_source_by_function.get(function)
    if not target_source:
        issues.append(f"no GBrain target source configured for function {function!r}")
        return issues
    issues.extend(check_source_access(policy, principal, target_source, action))
    return issues


def assert_record_use_allowed(
    config: CLLConfig,
    record: dict[str, Any],
    use: str,
    *,
    teacher: str | None = None,
) -> None:
    policy = load_governance_policy(config)
    policy_issues = validate_governance_policy(policy, config)
    use_issues = check_record_use(policy, record, use, teacher=teacher)
    issues = policy_issues + use_issues
    if issues:
        raise GovernanceError("; ".join(issues))


def governance_doctor(config: CLLConfig) -> dict[str, Any]:
    policy = load_governance_policy(config)
    issues = validate_governance_policy(policy, config)
    customer_eval_probe = _probe_record(config, sensitivity="customer", use="eval")
    customer_eval_issues = check_record_use(policy, customer_eval_probe, "eval")
    if not customer_eval_issues:
        issues.append("customer sensitivity probe was allowed for eval")
    hosted_training_probe = _probe_record(config, sensitivity="internal", use="training")
    hosted_training_issues = check_record_use(policy, hosted_training_probe, "training", teacher="hosted")
    if not hosted_training_issues:
        issues.append("hosted teacher training probe was allowed")
    default_source = policy.gbrain_target_source_by_function.get(config.default_function, "")
    ungranted_read_issues = (
        check_source_access(policy, "__cll_ungranted_probe__", default_source, "read")
        if default_source
        else ["no default source"]
    )
    if not ungranted_read_issues:
        issues.append("ungranted source-read probe was allowed")

    return {
        "ok": not issues,
        "issues": issues,
        "policy": policy,
        "checks": {
            "customer_eval_denied": bool(customer_eval_issues),
            "hosted_teacher_training_blocked": bool(hosted_training_issues),
            "ungranted_source_read_denied": bool(ungranted_read_issues),
        },
    }


def _read_policy_file(path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    if path.suffix in {".yaml", ".yml"}:
        try:
            import yaml  # type: ignore
        except ImportError as exc:
            raise RuntimeError(
                "YAML governance config requires optional dependency: pip install 'continuous-learning-loop[yaml]'"
            ) from exc
        loaded = yaml.safe_load(text)
        return loaded if isinstance(loaded, dict) else {}
    return json.loads(text)


def _policy_from_raw(raw: dict[str, Any], config: CLLConfig) -> GovernancePolicy:
    default_raw = _default_policy(config)
    merged = _deep_merge(default_raw, raw)
    target_sources_by_function = {
        str(k): str(v) for k, v in dict(merged.get("gbrain_target_source_by_function", {})).items()
    }
    publisher_identity = str(merged.get("publisher_identity") or _default_publisher_identity(config))
    raw_publishers_by_source = raw.get("publisher_identities_by_source")
    if isinstance(raw_publishers_by_source, dict):
        publisher_identities_by_source = {str(k): str(v) for k, v in raw_publishers_by_source.items()}
    else:
        publisher_identities_by_source = {
            source: publisher_identity for source in set(target_sources_by_function.values())
        }
    return GovernancePolicy(
        tenant_id=str(merged.get("tenant_id") or config.tenant_id),
        company_name=str(merged.get("company_name") or config.tenant_id),
        trust_tier=str(merged.get("trust_tier") or "strict"),
        default_sensitivity=str(merged.get("default_sensitivity") or config.default_sensitivity),
        hosted_teacher_training_allowed=bool(merged.get("hosted_teacher_training_allowed", False)),
        local_model_training_allowed=bool(merged.get("local_model_training_allowed", True)),
        permitted_uses_by_sensitivity={
            str(k): list(v) for k, v in dict(merged.get("permitted_uses_by_sensitivity", {})).items()
        },
        gbrain_target_source_by_function=target_sources_by_function,
        function_contracts={
            str(function): {str(k): str(v) for k, v in dict(contract).items()}
            for function, contract in dict(merged.get("function_contracts", {})).items()
        },
        publisher_identity=publisher_identity,
        publisher_identities_by_source=publisher_identities_by_source,
        source_grants={
            str(principal): {str(action): list(sources) for action, sources in dict(grants).items()}
            for principal, grants in dict(merged.get("source_grants", {})).items()
        },
    )


def _default_policy(config: CLLConfig) -> dict[str, Any]:
    target_source = config.default_function
    publisher_identity = _default_publisher_identity(config)
    return {
        "tenant_id": config.tenant_id,
        "company_name": config.tenant_id,
        "trust_tier": "strict",
        "default_sensitivity": config.default_sensitivity,
        "hosted_teacher_training_allowed": False,
        "local_model_training_allowed": True,
        "permitted_uses_by_sensitivity": {
            "public": ["retrieval", "eval"],
            "internal": ["retrieval", "eval"],
            "customer": ["retrieval"],
            "legal": ["retrieval"],
            "hr": ["retrieval"],
            "private": ["retrieval"],
        },
        "gbrain_target_source_by_function": {config.default_function: target_source},
        "function_contracts": {
            config.default_function: _default_function_contract(config.default_function)
        },
        "publisher_identity": publisher_identity,
        "publisher_identities_by_source": {target_source: publisher_identity},
        "source_grants": {
            publisher_identity: {
                "read": [target_source],
                "write": [target_source],
            }
        },
    }


def _default_publisher_identity(config: CLLConfig) -> str:
    return f"{config.tenant_id}-cip-publisher"


def _default_function_contract(function: str) -> dict[str, str]:
    return {
        "flagship_workflow": f"{function}-flagship-workflow",
        "verdict_source": f"{function}-verdict-source",
        "eval_suite": f"{function}-smoke",
        "promotion_owner": f"{function}-promotion-owner",
    }


def _deep_merge(default: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = dict(default)
    for key, value in override.items():
        existing = merged.get(key)
        if isinstance(existing, dict) and isinstance(value, dict):
            merged[key] = _deep_merge(existing, value)
        else:
            merged[key] = value
    return merged


def _probe_record(config: CLLConfig, *, sensitivity: str, use: str) -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "cip_schema_version": "cip-0.1",
        "tenant_id": config.tenant_id,
        "function": config.default_function,
        "type": "lesson",
        "sensitivity": sensitivity,
        "permitted_uses": ["retrieval", use] if use != "retrieval" else ["retrieval"],
        "outcome_link": "packet:probe:STORY:AC1:run_probe",
        "provenance": {"source": "cll", "author": "governance-doctor", "method": "probe"},
    }
