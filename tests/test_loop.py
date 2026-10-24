from __future__ import annotations

import json
from pathlib import Path

import pytest

from cll.cip_init import init_company
from cll.config import load_config
from cll.adapters.packet_orchestration import (
    _parse_ac_table_from_uat_md,
    ingest_packets,
    ingest_sprint_packets,
)
from cll.cost_model import estimate_brain_cost
from cll.evals import freeze_from_verdicts, replay_suite
from cll.glob_match import path_matches_glob
from cll.governance import (
    check_record_access,
    check_publish_allowed,
    check_record_use,
    check_source_access,
    governance_doctor,
    load_governance_policy,
    publisher_identity_for_source,
)
from cll.models import (
    CLLConfig,
    CIP_SCHEMA_VERSION,
    Lesson,
    SCHEMA_VERSION,
    can_use_for,
    derive_outcome_link,
    utc_now,
    validate_envelope,
)
from cll.publish import DEFAULT_PUBLISHER_TOKEN_ENV, _publisher_from_env, publish
from cll.redact import redact_text
from cll.reflect import reflect
from cll.retrieve import retrieve_lessons, scope_matches
from cll.seed import seed_from_paths
from cll.store import ensure_data_dirs, load_lessons, read_jsonl, save_lesson
from cll.triage import triage_verdict
from cll.confidence import distinct_run_count


@pytest.fixture
def tmp_config(tmp_path: Path) -> CLLConfig:
    orchestration = tmp_path / "orchestration" / "sprints"
    project = tmp_path / "project"
    data = tmp_path / "data"
    project.mkdir(parents=True)
    orchestration.mkdir(parents=True)
    ensure_data_dirs(str(data))
    return CLLConfig(
        repo_id="demo-app",
        project_root=str(project),
        orchestration_root=str(orchestration),
        data_root=str(data),
        default_service="demo-app",
        tenant_id="demo",
        default_function="eng",
        default_sensitivity="internal",
        top_k=2,
        promotion_threshold=3,
        service_paths={"api-service": ["api-service/**"]},
        ac_tracker_dir=str(tmp_path / "trackers"),
        ingest_state_file=str(data / "ingest-state.json"),
        reflect_state_file=str(data / "reflect-state.json"),
    )


def test_seed_and_retrieve(tmp_config: CLLConfig, tmp_path: Path):
    lesson_file = tmp_path / "lessons.md"
    lesson_file.write_text(
        "## Never skip AC verification\n\nRule to remember: verify each AC literally.\n",
        encoding="utf-8",
    )
    result = seed_from_paths(tmp_config, [lesson_file])
    assert result["lessons"] >= 1

    assert retrieve_lessons(tmp_config, paths=["api-service/src/Foo.java"], tags=["api"]) == []
    lessons = retrieve_lessons(tmp_config, paths=["api-service/src/Foo.java"], tags=["api"], include_proposed=True)
    assert lessons
    assert lessons[0].polarity == "anti-pattern"
    assert lessons[0].permitted_uses == ["retrieval"]
    assert lessons[0].outcome_link is None
    assert can_use_for(lessons[0].to_dict(), "retrieval")
    assert not can_use_for(lessons[0].to_dict(), "eval")


def test_scope_matching():
    lesson = Lesson(
        schema_version="1.0",
        lesson_id="lesson_0001",
        lesson="Use internal service discovery",
        lesson_class="architecture",
        polarity="pattern",
        evidence=[],
        scope={"repo": "demo-app", "paths": ["api-service/**"]},
        triggers_on=["api-service"],
        status="approved",
        confidence=0.8,
        last_seen="2026-06-09T00:00:00Z",
        expires_at=None,
        suppressed=False,
        supersedes=[],
    )
    assert scope_matches(lesson, "demo-app", ["api-service/src/Main.java"], ["api-service"])
    assert not scope_matches(lesson, "other-app", ["api-service/src/Main.java"], ["api-service"])


def test_specific_scope_outranks_generic(tmp_config: CLLConfig):
    def make(lid: str, paths: list[str], tags: list[str]) -> Lesson:
        return Lesson(
            schema_version=SCHEMA_VERSION,
            lesson_id=lid,
            lesson=f"lesson body {lid}",
            lesson_class="general",
            polarity="anti-pattern",
            evidence=["seed"],
            scope={"repo": "demo-app", "paths": paths},
            triggers_on=tags,
            status="approved",
            confidence=0.6,
            last_seen=utc_now(),
            expires_at=None,
            suppressed=False,
            supersedes=[],
        )

    # six generic lessons would fill top_k=5 on their own
    for i in range(6):
        save_lesson(tmp_config.data_root, make(f"lesson_g{i}", ["**/*"], []))
    save_lesson(tmp_config.data_root, make("lesson_specific", ["**/*Repository*"], ["dynamodb"]))

    results = retrieve_lessons(
        tmp_config,
        paths=["api-service/src/BookRepository.java"],
        tags=["dynamodb"],
    )
    assert results[0].lesson_id == "lesson_specific"


def test_normalize_verdict_terminal_states():
    from cll.adapters.packet_orchestration import _normalize_verdict

    for value in ("complete", "Done", "uat_approved", "closed_archived", "PASS_WITH_NOTES"):
        assert _normalize_verdict(value) == "pass"
    for value in ("blocked", "FAIL", "rejected"):
        assert _normalize_verdict(value) == "fail"
    assert _normalize_verdict("in_progress") == "unknown"


def test_glob_semantics():
    assert path_matches_glob("src/ui/CredentialsPanel.tsx", "src/**/*Panel*")
    assert not path_matches_glob("src/api/Main.java", "src/**/*Panel*")
    assert not path_matches_glob("guide.md", "ui/**")
    # trailing ** must match everything below the prefix (example-config form)
    assert path_matches_glob("api-service/src/Main.java", "api-service/**")
    assert path_matches_glob("api-service/Main.java", "api-service/**")
    assert path_matches_glob("web-app/components/Button.tsx", "web-app/**")
    assert not path_matches_glob("other-service/src/Main.java", "api-service/**")


def test_packet_ingest_v1_and_v2(tmp_config: CLLConfig):
    sprint_dir = Path(tmp_config.orchestration_root) / "sprint-42"
    story_dir = sprint_dir / "stories" / "STORY-1"
    story_dir.mkdir(parents=True)

    (sprint_dir / "uat-status.json").write_text(
        json.dumps(
            {
                "overallVerdict": "PASS_WITH_NOTES",
                "stories": {
                    "STORY-1": {
                        "verdict": "PASS",
                        "acResults": {"AC1": "pass", "AC2": "fail"},
                        "notes": "AC2 missing edge case",
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    (story_dir / "story-status.json").write_text(
        json.dumps({"latest_commit": "abc123", "uat_iteration": 2}),
        encoding="utf-8",
    )

    counts = ingest_sprint_packets(tmp_config, sprint_dir, dry_run=False)
    assert counts["traces"] == 1
    assert counts["verdicts"] == 2

    verdicts = read_jsonl(Path(tmp_config.data_root, "verdicts", "sprint-42.jsonl"))
    assert any(v["ac"] == "AC2" and v["uat_verdict"] == "fail" for v in verdicts)
    ac2 = next(v for v in verdicts if v["ac"] == "AC2")
    assert ac2["source_file"] == str(sprint_dir)
    assert ac2["tenant_id"] == "demo"
    assert ac2["function"] == "eng"
    assert ac2["type"] == "verdict"
    assert ac2["outcome_link"].startswith("packet:sprint-42:STORY-1:AC2:run_")
    assert validate_envelope(ac2, expected_type="verdict") == []
    traces = read_jsonl(Path(tmp_config.data_root, "traces", "sprint-42.jsonl"))
    assert traces[0]["type"] == "trace"
    assert traces[0]["tenant_id"] == "demo"
    assert validate_envelope(traces[0], expected_type="trace") == []


def test_packet_ingest_honors_function_and_sensitivity_override(tmp_config: CLLConfig):
    sprint_dir = Path(tmp_config.orchestration_root) / "sprint-42"
    story_dir = sprint_dir / "stories" / "OPS-1"
    story_dir.mkdir(parents=True)

    (story_dir / "story-status.json").write_text(
        json.dumps(
            {
                "latest_commit": "ops123",
                "uat_iteration": 1,
                "function": "ops",
                "sensitivity": "restricted",
            }
        ),
        encoding="utf-8",
    )
    (story_dir / "runtime-d-uat-status.json").write_text(
        json.dumps(
            {
                "verdict": "PASS",
                "commit_sha": "ops123",
                "iteration": 1,
            }
        ),
        encoding="utf-8",
    )

    counts = ingest_sprint_packets(tmp_config, sprint_dir, dry_run=False)
    assert counts["traces"] == 1
    assert counts["verdicts"] == 1

    traces = read_jsonl(Path(tmp_config.data_root, "traces", "sprint-42.jsonl"))
    verdicts = read_jsonl(Path(tmp_config.data_root, "verdicts", "sprint-42.jsonl"))
    assert traces[0]["function"] == "ops"
    assert traces[0]["sensitivity"] == "restricted"
    assert verdicts[0]["function"] == "ops"
    assert verdicts[0]["sensitivity"] == "restricted"


def test_packet_ingest_prefers_phase5_runtime_a_review_status(tmp_config: CLLConfig):
    sprint_dir = Path(tmp_config.orchestration_root) / "sprint-42"
    story_dir = sprint_dir / "stories" / "STORY-1"
    story_dir.mkdir(parents=True)

    (story_dir / "runtime-d-uat-status.json").write_text(
        json.dumps(
            {
                "verdict": "PASS",
                "commit_sha": "old-green",
                "iteration": 1,
            }
        ),
        encoding="utf-8",
    )
    (story_dir / "story-status.json").write_text(
        json.dumps({"latest_commit": "new-sha", "uat_iteration": 2}),
        encoding="utf-8",
    )
    (story_dir / "phase5-review-status.json").write_text(
        json.dumps(
            {
                "verdict": "APPROVED_WITH_CONDITIONS",
                "uat_verdict": "fail",
                "outcome_link": "packet:sprint-42:STORY-1:phase5-item-a:runtime_a-review",
                "app_commit": "new-sha",
                "checked_at": "2026-06-22",
                "ac_matrix": {
                    "AC1_header_label": "PASS (browser-verified)",
                    "AC3_uncheck_indeterminate": "BLOCKED - needs fixture",
                    "AC4_click_opens_modal": "FAIL - not browser-executed",
                },
                "finding": "Positive path was not browser-verified.",
                "candidate_item_a_lesson": "Seed eligible staff before browser UAT.",
                "artifacts": {
                    "review_markdown": str(story_dir / "phase5-runtime_a-review-20260622.md")
                },
            }
        ),
        encoding="utf-8",
    )

    counts = ingest_sprint_packets(tmp_config, sprint_dir, dry_run=False)
    assert counts["traces"] == 1
    assert counts["verdicts"] == 3

    verdicts = read_jsonl(Path(tmp_config.data_root, "verdicts", "sprint-42.jsonl"))
    by_ac = {row["ac"]: row for row in verdicts}
    assert by_ac["AC1"]["uat_verdict"] == "pass"
    assert by_ac["AC3"]["uat_verdict"] == "fail"
    assert by_ac["AC4"]["uat_verdict"] == "fail"
    assert by_ac["AC3"]["failure_cause"] == "missed_ac"
    assert by_ac["AC4"]["failure_cause"] == "missed_ac"
    assert by_ac["AC4"]["outcome_link"] == "packet:sprint-42:STORY-1:phase5-item-a:runtime_a-review"
    assert "Seed eligible staff before browser UAT" in by_ac["AC4"]["finding"]
    assert by_ac["AC4"]["source_file"].endswith("phase5-runtime_a-review-20260622.md")
    assert by_ac["AC4"]["provenance"]["method"] == "phase5-review"

    traces = read_jsonl(Path(tmp_config.data_root, "traces", "sprint-42.jsonl"))
    assert traces[0]["commit"] == "new-sha"


def test_phase5_repeat_prevention_status_feeds_replay_scorecard(tmp_config: CLLConfig):
    sprint_dir = Path(tmp_config.orchestration_root) / "sprint-42"
    story_a = sprint_dir / "stories" / "STORY-A"
    story_b = sprint_dir / "stories" / "STORY-B"
    story_a.mkdir(parents=True)
    story_b.mkdir(parents=True)

    (story_a / "phase5-review-status.json").write_text(
        json.dumps(
            {
                "verdict": "APPROVED_WITH_CONDITIONS",
                "uat_verdict": "fail",
                "outcome_link": "packet:sprint-42:STORY-A:phase5-item-a:runtime_a-review",
                "app_commit": "item-a-sha",
                "checked_at": "2026-06-22",
                "ac_matrix": {
                    "AC1_positive_path": "FAIL - not browser-executed; component coverage only",
                    "AC2_modal_path": "FAIL - not browser-executed; component coverage only",
                },
                "finding": "Positive path was not browser-verified because the fixture had zero eligible rows.",
                "candidate_item_a_lesson": "Seed eligible staff before browser UAT.",
            }
        ),
        encoding="utf-8",
    )
    (story_b / "phase5-review-status.json").write_text(
        json.dumps(
            {
                "verdict": "APPROVED",
                "uat_verdict": "pass",
                "outcome_link": "packet:sprint-42:STORY-B:phase5-item-b:runtime_a-review",
                "app_commit": "item-b-sha",
                "checked_at": "2026-06-22",
                "ac_matrix": {
                    "AC1_positive_path": "PASS",
                },
                "repeat_prevention": {
                    "confirmed": True,
                    "same_failure_class_recurred": False,
                    "item_a_failure_class": (
                        "positive interactive path not seeded/browser-exercised; "
                        "component coverage overclaimed as pass"
                    ),
                    "reason": "Item B seeded the eligible fixture and browser-exercised the path.",
                },
            }
        ),
        encoding="utf-8",
    )

    counts = ingest_sprint_packets(tmp_config, sprint_dir, dry_run=False)
    assert counts["verdicts"] == 4

    verdicts = read_jsonl(Path(tmp_config.data_root, "verdicts", "sprint-42.jsonl"))
    item_a = next(row for row in verdicts if row["story"] == "STORY-A" and row["ac"] == "AC1")
    item_a_second_fail = next(row for row in verdicts if row["story"] == "STORY-A" and row["ac"] == "AC2")
    repeat = next(row for row in verdicts if row["story"] == "STORY-B" and row["ac"] == "phase5-repeat-prevention")
    assert item_a["uat_verdict"] == "fail"
    assert item_a["failure_cause"] == "missed_ac"
    assert item_a_second_fail["failure_cause"] == "missed_ac"
    assert repeat["uat_verdict"] == "pass"
    assert repeat["failure_cause"] == "missed_ac"
    assert repeat["outcome_link"] == "packet:sprint-42:STORY-B:phase5-item-b:runtime_a-review"

    freeze_from_verdicts(tmp_config, "phase5-live", ["STORY-A", "STORY-B"])
    replay = replay_suite(tmp_config, "phase5-live")
    assert replay["repeat_prevention_count"] == 1
    assert replay["repeat_recurrence_count"] == 0
    assert replay["repeat_prevention_rate"] == 1.0
    assert replay["gate_completion_rate"] == 1.0
    assert replay["launch_efficacy"] is True
    assert "Phase 5 live repeat-prevention scorecard" in replay["note"]
    assert any("repeat_prevention_rate=1.0" in claim["claim"] for claim in replay["takes_claims"])


def test_outcome_link_uses_ac_identifier_only():
    assert derive_outcome_link(
        source_file="/example/orchestration/sprints/sprint-1",
        story="BOOK-1",
        ac="AC1: Ban Status colors + FLAGGED pulse",
        run_id="run_x",
    ) == "packet:sprint-1:BOOK-1:AC1:run_x"


def test_governance_denies_customer_eval_and_hosted_training(tmp_config: CLLConfig):
    policy = load_governance_policy(tmp_config)
    customer_eval_record = {
        "schema_version": SCHEMA_VERSION,
        "cip_schema_version": CIP_SCHEMA_VERSION,
        "tenant_id": "demo",
        "function": "eng",
        "type": "verdict",
        "sensitivity": "customer",
        "permitted_uses": ["retrieval", "eval"],
        "outcome_link": "packet:sprint-1:STORY-1:AC1:run_eval",
        "provenance": {"source": "cll", "author": "test", "method": "fixture"},
    }
    customer_eval_issues = check_record_use(policy, customer_eval_record, "eval")
    assert any("customer" in issue and "eval" in issue for issue in customer_eval_issues)

    hosted_training_record = {
        **customer_eval_record,
        "type": "training_example",
        "sensitivity": "internal",
        "permitted_uses": ["retrieval", "training"],
    }
    training_issues = check_record_use(policy, hosted_training_record, "training", teacher="hosted")
    assert any("hosted teacher training is disabled" in issue for issue in training_issues)

    publish_issues = check_publish_allowed(policy, {**customer_eval_record, "sensitivity": "internal"})
    assert publish_issues == []

    doctor = governance_doctor(tmp_config)
    assert doctor["ok"] is True
    assert doctor["checks"]["customer_eval_denied"] is True
    assert doctor["checks"]["hosted_teacher_training_blocked"] is True


def test_governance_partial_overrides_deep_merge_defaults(tmp_config: CLLConfig, tmp_path: Path):
    policy_path = tmp_path / "governance.yaml"
    policy_path.write_text(
        "\n".join(
            [
                "tenant_id: demo",
                "company_name: Demo",
                "gbrain_target_source_by_function:",
                "  eng: engineering",
                "permitted_uses_by_sensitivity:",
                "  internal:",
                "    - retrieval",
                "source_grants:",
                "  demo-cip-publisher:",
                "    write:",
                "      - engineering",
                "",
            ]
        ),
        encoding="utf-8",
    )
    config = CLLConfig(
        tenant_id="demo",
        default_function="eng",
        default_sensitivity="internal",
        governance_file=str(policy_path),
        data_root=tmp_config.data_root,
        project_root=tmp_config.project_root,
    )

    policy = load_governance_policy(config)

    assert policy.permitted_uses_by_sensitivity["internal"] == ["retrieval"]
    assert policy.permitted_uses_by_sensitivity["customer"] == ["retrieval"]
    assert policy.gbrain_target_source_by_function["eng"] == "engineering"
    assert policy.source_grants["demo-cip-publisher"]["read"] == ["eng"]
    assert policy.source_grants["demo-cip-publisher"]["write"] == ["engineering"]
    assert governance_doctor(config)["ok"] is True


def test_cip_init_bootstraps_dummy_company_without_private_values(tmp_path: Path):
    root = tmp_path / "acme-cll"
    result = init_company(
        root=root,
        tenant_id="acme",
        company_name="Acme Co",
        trust_tier="strict",
        functions=["eng", "ops", "support", "product"],
        flagship="sdlc",
        gbrain_mode="existing",
    )

    assert result.gbrain_mode == "gbrain-enabled"
    assert result.target_sources == {
        "eng": "acme-eng",
        "ops": "acme-ops",
        "support": "acme-support",
        "product": "acme-product",
    }
    for rel in (
        "config/cll.yaml",
        "config/governance.yaml",
        ".gitignore",
        "seeds/README.md",
        "adapters/README.md",
        "provisioning/gbrain/env.example.sh",
        "data/lessons",
        "data/verdicts",
        "data/traces",
        "data/evals",
    ):
        assert (root / rel).exists()

    generated_text = "\n".join(
        path.read_text(encoding="utf-8")
        for path in root.rglob("*")
        if path.is_file()
    )
    gitignore = (root / ".gitignore").read_text(encoding="utf-8")
    assert "data/" in gitignore
    assert "env.sh" in gitignore
    assert "PrivateCo" not in generated_text
    assert "privateco" not in generated_text
    assert "/private/home" not in generated_text
    assert "engineering" not in generated_text

    config = load_config(root / "config" / "cll.yaml")
    assert config.tenant_id == "acme"
    assert config.data_root == str(root / "data")
    assert config.governance_file == str(root / "config" / "governance.yaml")
    policy = load_governance_policy(config)
    assert policy.publisher_identity == "acme-cip-publisher"
    assert policy.gbrain_target_source_by_function["eng"] == "acme-eng"
    assert governance_doctor(config)["ok"] is True


def test_cost_model_uses_local_counts_and_caller_supplied_prices(tmp_path: Path):
    root = tmp_path / "acme-cll"
    init_company(
        root=root,
        tenant_id="acme",
        company_name="Acme Co",
        trust_tier="strict",
        functions=["eng"],
        flagship="sdlc",
        gbrain_mode="cll-only",
    )
    (root / "data" / "lessons" / "lessons.jsonl").write_text(
        json.dumps({"lesson_id": "lesson_1", "lesson": "verify all acceptance criteria"}) + "\n",
        encoding="utf-8",
    )
    (root / "data" / "verdicts" / "sprint-1.jsonl").write_text(
        json.dumps({"story": "ACME-1", "ac": "AC1", "finding": "missing proof"}) + "\n",
        encoding="utf-8",
    )
    (root / "data" / "traces" / "sprint-1.jsonl").write_text(
        json.dumps({"story": "ACME-1", "paths": ["service/file.py"]}) + "\n",
        encoding="utf-8",
    )

    free = estimate_brain_cost(cll_root=root)
    priced = estimate_brain_cost(
        cll_root=root,
        embedding_usd_per_1k_tokens=0.10,
        enrichment_input_usd_per_1k_tokens=0.20,
        enrichment_output_usd_per_1k_tokens=0.30,
    )

    assert free["counts"] == {"lessons": 1, "verdicts": 1, "traces": 1, "evals": 0}
    assert free["estimated_cost_usd"]["total"] == 0.0
    assert priced["tenant_id"] == "acme"
    assert priced["estimated_cost_usd"]["total"] > 0.0


def test_publish_env_falls_back_to_identity_specific_token(monkeypatch):
    monkeypatch.setenv("GBRAIN_MCP_URL", "https://example.test/mcp")
    monkeypatch.setenv("GBRAIN_REMOTE_TOKEN_acme_cip_publisher", "secret-token")

    publisher = _publisher_from_env(
        "acme-cip-publisher",
        mcp_url=None,
        token_env=DEFAULT_PUBLISHER_TOKEN_ENV,
    )

    assert publisher.url == "https://example.test/mcp"
    assert publisher.token == "secret-token"


def test_publish_env_prefers_identity_specific_token_for_default_env(monkeypatch):
    monkeypatch.setenv("GBRAIN_MCP_URL", "https://example.test/mcp")
    monkeypatch.setenv(DEFAULT_PUBLISHER_TOKEN_ENV, "generic-token")
    monkeypatch.setenv("GBRAIN_REMOTE_TOKEN_acme_ops_cip_publisher", "ops-token")

    publisher = _publisher_from_env(
        "acme-ops-cip-publisher",
        mcp_url=None,
        token_env=DEFAULT_PUBLISHER_TOKEN_ENV,
    )

    assert publisher.token == "ops-token"


def test_function_expansion_governance_blocks_by_source_and_sensitivity(tmp_config: CLLConfig, tmp_path: Path):
    policy_path = _write_ops_governance(tmp_path)
    config = CLLConfig(
        tenant_id="demo",
        default_function="eng",
        default_sensitivity="internal",
        governance_file=str(policy_path),
        data_root=tmp_config.data_root,
        project_root=tmp_config.project_root,
    )
    policy = load_governance_policy(config)
    ops_record = {
        "schema_version": SCHEMA_VERSION,
        "cip_schema_version": CIP_SCHEMA_VERSION,
        "tenant_id": "demo",
        "function": "ops",
        "type": "lesson",
        "sensitivity": "internal",
        "permitted_uses": ["retrieval"],
        "outcome_link": None,
        "provenance": {"source": "cll", "author": "test", "method": "fixture"},
    }

    assert publisher_identity_for_source(policy, "operations") == "demo-ops-cip-publisher"
    assert check_record_access(policy, ops_record, "machine-runtime", "retrieval") == []
    assert check_source_access(policy, "engineering-only-agent", "operations", "read")

    customer_eval_record = {
        **ops_record,
        "type": "eval",
        "sensitivity": "customer",
        "permitted_uses": ["retrieval", "eval"],
        "outcome_link": "packet:eval-suite:ops-agent-smoke:scorecard",
    }
    customer_eval_issues = check_record_access(policy, customer_eval_record, "ops-agent", "eval")
    assert any("customer" in issue and "eval" in issue for issue in customer_eval_issues)
    assert governance_doctor(config)["checks"]["ungranted_source_read_denied"] is True


def test_publish_routes_pages_to_per_source_publishers(tmp_config: CLLConfig, tmp_path: Path):
    policy_path = _write_ops_governance(tmp_path)
    config = CLLConfig(
        tenant_id="demo",
        default_function="eng",
        default_sensitivity="internal",
        governance_file=str(policy_path),
        data_root=tmp_config.data_root,
        project_root=tmp_config.project_root,
    )
    eng_lesson = _approved_lesson("lesson_eng")
    ops_lesson = _approved_lesson("lesson_ops")
    ops_lesson.function = "ops"
    save_lesson(config.data_root, eng_lesson)
    save_lesson(config.data_root, ops_lesson)

    dry = publish(config, dry_run=True, kind="lessons")
    assert dry["publisher_identities_by_source"] == {
        "engineering": "demo-cip-publisher",
        "operations": "demo-ops-cip-publisher",
    }
    assert dry["to_write"] == 2

    fake = FakePublisher()
    written = publish(
        config,
        kind="lessons",
        manifest_path=str(Path(config.data_root, "phase7-publish-manifest-test.json")),
        publisher=fake,
    )

    assert written["written"] == 2
    assert set(fake.identities) == {"demo-cip-publisher", "demo-ops-cip-publisher"}
    assert any("target_source: \"operations\"" in content for _, content in fake.puts)
    assert any("target_source: \"engineering\"" in content for _, content in fake.puts)


def test_ops_scorecard_routes_to_operations_source(tmp_config: CLLConfig, tmp_path: Path):
    policy_path = _write_ops_governance(tmp_path)
    config = CLLConfig(
        tenant_id="demo",
        default_function="eng",
        default_sensitivity="internal",
        governance_file=str(policy_path),
        data_root=tmp_config.data_root,
        project_root=tmp_config.project_root,
    )
    scorecard_path = Path(config.data_root, "evals", "ops-agent-smoke-scorecard.json")
    scorecard_path.write_text(
        json.dumps(
            {
                "suite": "ops-agent-smoke",
                "function": "ops",
                "metrics": {"incident_resolution_gate_completion_rate": 1.0},
                "takes_claims": [],
                "note": "Ops agent smoke scorecard fixture.",
            }
        ),
        encoding="utf-8",
    )

    dry = publish(config, dry_run=True, kind="scorecards", scorecard_suite="ops-agent-smoke")

    assert dry["to_write"] == 1
    assert dry["writes"][0]["target_source"] == "operations"
    assert dry["publisher_identities_by_source"] == {"operations": "demo-ops-cip-publisher"}


def test_eval_freeze_enforces_governance(tmp_config: CLLConfig):
    verdicts_path = Path(tmp_config.data_root, "verdicts", "manual.jsonl")
    verdicts_path.write_text(
        json.dumps(
            {
                "schema_version": SCHEMA_VERSION,
                "cip_schema_version": CIP_SCHEMA_VERSION,
                "tenant_id": "demo",
                "function": "eng",
                "type": "verdict",
                "sensitivity": "customer",
                "permitted_uses": ["retrieval", "eval"],
                "outcome_link": "packet:sprint-1:STORY-1:AC1:run_customer",
                "provenance": {"source": "cll", "author": "test", "method": "fixture"},
                "run_id": "run_customer",
                "story": "STORY-1",
                "ac": "AC1",
                "uat_verdict": "fail",
                "paths": [],
                "service": "api-service",
            }
        )
        + "\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="denied eval promotion"):
        freeze_from_verdicts(tmp_config, "blocked-customer", ["STORY-1"])


def test_eval_replay_scores_retrieval_and_gates(tmp_config: CLLConfig):
    save_lesson(tmp_config.data_root, _approved_lesson())
    verdicts_path = Path(tmp_config.data_root, "verdicts", "manual.jsonl")
    verdicts_path.write_text(
        "\n".join(
            json.dumps(row)
            for row in [
                {
                    "schema_version": SCHEMA_VERSION,
                    "cip_schema_version": CIP_SCHEMA_VERSION,
                    "tenant_id": "demo",
                    "function": "eng",
                    "type": "verdict",
                    "sensitivity": "internal",
                    "permitted_uses": ["retrieval", "eval"],
                    "outcome_link": "packet:sprint-1:STORY-1:AC1:run_fail",
                    "provenance": {"source": "cll", "author": "test", "method": "fixture"},
                    "run_id": "run_fail",
                    "story": "STORY-1",
                    "ac": "AC1",
                    "uat_verdict": "fail",
                    "failure_cause": "missed_ac",
                    "paths": ["api-service/src/Publisher.java"],
                    "service": "api-service",
                    "finding": "publisher identity governance was missed",
                },
                {
                    "schema_version": SCHEMA_VERSION,
                    "cip_schema_version": CIP_SCHEMA_VERSION,
                    "tenant_id": "demo",
                    "function": "eng",
                    "type": "verdict",
                    "sensitivity": "internal",
                    "permitted_uses": ["retrieval", "eval"],
                    "outcome_link": "packet:sprint-1:STORY-1:AC2:run_pass",
                    "provenance": {"source": "cll", "author": "test", "method": "fixture"},
                    "run_id": "run_pass",
                    "story": "STORY-1",
                    "ac": "AC2",
                    "uat_verdict": "pass",
                    "failure_cause": "missed_ac",
                    "paths": ["api-service/src/Publisher.java"],
                    "service": "api-service",
                    "finding": "publisher identity governance verified before writing",
                },
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    frozen = freeze_from_verdicts(tmp_config, "phase4-smoke", ["STORY-1"])
    assert frozen["mode"] == "retrieval_gate_snapshot"

    replay = replay_suite(tmp_config, "phase4-smoke")

    assert replay["mode"] == "retrieval_gate_replay"
    assert replay["cases"] == 2
    assert replay["retrieval_hit_rate"] == 1.0
    assert replay["gate_completion_rate"] == 1.0
    assert replay["uat_first_pass_rate"] == 0.5
    assert replay["repeat_prevention_count"] == 1
    assert replay["repeat_prevention_rate"] == 1.0
    assert replay["launch_efficacy"] is False
    assert Path(replay["scorecard_path"]).exists()
    assert replay["takes_claims"][0]["who"] == "brain"
    failed_case = next(case for case in replay["case_results"] if case["expected_verdict"] == "fail")
    assert any(gate["id"] == "failure_triaged" and gate["passed"] for gate in failed_case["gate_results"])


class FakePublisher:
    def __init__(self):
        self.puts: list[tuple[str, str]] = []
        self.deletes: list[str] = []
        self.identities: list[str] = []

    def verify_identity(self, expected_client_name: str):
        self.identities.append(expected_client_name)
        return {"client_name": expected_client_name, "scopes": ["read", "write"]}

    def put_page(self, slug: str, content: str) -> None:
        self.puts.append((slug, content))

    def delete_page(self, slug: str) -> None:
        self.deletes.append(slug)


def _approved_lesson(lesson_id: str = "lesson_9001") -> Lesson:
    return Lesson(
        schema_version=SCHEMA_VERSION,
        lesson_id=lesson_id,
        lesson="Always verify the publisher identity before writing curated knowledge.",
        lesson_class="governance",
        polarity="pattern",
        evidence=["test"],
        scope={"repo": "demo-app", "paths": ["**/*"]},
        triggers_on=["publish", "governance"],
        status="approved",
        confidence=0.8,
        last_seen=utc_now(),
        expires_at=None,
        suppressed=False,
        supersedes=[],
        tenant_id="demo",
        function="eng",
        sensitivity="internal",
    )


def _write_ops_governance(tmp_path: Path) -> Path:
    policy_path = tmp_path / "governance.yaml"
    policy_path.write_text(
        "\n".join(
            [
                "tenant_id: demo",
                "company_name: Demo",
                "trust_tier: strict",
                "default_sensitivity: internal",
                "hosted_teacher_training_allowed: false",
                "local_model_training_allowed: true",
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
                "gbrain_target_source_by_function:",
                "  eng: engineering",
                "  ops: operations",
                "function_contracts:",
                "  eng:",
                "    flagship_workflow: sdlc",
                "    verdict_source: review-uat-closeout",
                "    eval_suite: phase5-live",
                "    promotion_owner: engineering-review-lead",
                "  ops:",
                "    flagship_workflow: ops-agent-incident-resolution",
                "    verdict_source: incident-closeout",
                "    eval_suite: ops-agent-smoke",
                "    promotion_owner: ops-review-lead",
                "publisher_identity: demo-cip-publisher",
                "publisher_identities_by_source:",
                "  engineering: demo-cip-publisher",
                "  operations: demo-ops-cip-publisher",
                "source_grants:",
                "  demo-cip-publisher:",
                "    read:",
                "      - engineering",
                "    write:",
                "      - engineering",
                "  demo-ops-cip-publisher:",
                "    read:",
                "      - operations",
                "    write:",
                "      - operations",
                "  machine-runtime:",
                "    read:",
                "      - engineering",
                "      - operations",
                "    write: []",
                "  ops-agent:",
                "    read:",
                "      - engineering",
                "      - operations",
                "    write: []",
                "  engineering-only-agent:",
                "    read:",
                "      - engineering",
                "    write: []",
                "",
            ]
        ),
        encoding="utf-8",
    )
    return policy_path


def test_publish_dry_run_write_then_idempotent_manifest(tmp_config: CLLConfig):
    save_lesson(tmp_config.data_root, _approved_lesson())
    manifest = str(Path(tmp_config.data_root, "publish-manifest-test.json"))

    dry = publish(tmp_config, dry_run=True, kind="lessons", manifest_path=manifest)
    assert dry["to_write"] == 1
    assert dry["unchanged"] == 0
    assert dry["writes"][0]["slug"].startswith("lessons/cll-lesson-9001-")

    fake = FakePublisher()
    written = publish(tmp_config, kind="lessons", manifest_path=manifest, publisher=fake)
    assert written["written"] == 1
    assert fake.puts
    assert "cip_schema_version" in fake.puts[0][1]
    assert "outcome_link: null" in fake.puts[0][1]

    noop = publish(tmp_config, dry_run=True, kind="lessons", manifest_path=manifest)
    assert noop["to_write"] == 0
    assert noop["unchanged"] == 1


def test_publish_retracts_suppressed_manifest_item(tmp_config: CLLConfig):
    lesson = _approved_lesson()
    save_lesson(tmp_config.data_root, lesson)
    manifest = str(Path(tmp_config.data_root, "publish-manifest-test.json"))
    fake = FakePublisher()
    publish(tmp_config, kind="lessons", manifest_path=manifest, publisher=fake)
    published_slug = fake.puts[0][0]

    lesson.suppressed = True
    save_lesson(tmp_config.data_root, lesson)
    retract = publish(tmp_config, kind="lessons", manifest_path=manifest, publisher=fake)

    assert retract["to_retract"] == 1
    assert retract["retracted"] == 1
    assert fake.deletes == [published_slug]


def test_publish_refuses_unmapped_function(tmp_config: CLLConfig):
    lesson = _approved_lesson("lesson_9002")
    lesson.function = "ops"
    save_lesson(tmp_config.data_root, lesson)

    result = publish(tmp_config, dry_run=True, kind="lessons")

    assert result["to_write"] == 0
    assert result["refused"]
    assert "no GBrain target source configured" in result["refused"][0]["issues"][0]


def test_publish_plans_closeout_pages(tmp_config: CLLConfig):
    verdicts_path = Path(tmp_config.data_root, "verdicts", "manual.jsonl")
    verdicts_path.write_text(
        json.dumps(
            {
                "schema_version": SCHEMA_VERSION,
                "cip_schema_version": CIP_SCHEMA_VERSION,
                "tenant_id": "demo",
                "function": "eng",
                "type": "verdict",
                "sensitivity": "internal",
                "permitted_uses": ["retrieval", "eval"],
                "outcome_link": "packet:sprint-1:STORY-1:AC1:run_closeout",
                "provenance": {"source": "cll", "author": "test", "method": "fixture"},
                "run_id": "run_closeout",
                "story": "STORY-1",
                "ac": "AC1",
                "finding": "Publisher closeout proof",
                "delivered": "Publisher closeout proof",
                "uat_verdict": "pass",
                "failure_cause": "unknown",
                "paths": ["api-service/src/Main.java"],
                "service": "api-service",
            }
        )
        + "\n",
        encoding="utf-8",
    )

    result = publish(tmp_config, dry_run=True, kind="closeouts")

    assert result["to_write"] == 1
    assert result["writes"][0]["slug"].startswith("closeouts/cll-packet-sprint-1-story-1-ac1-run-closeout")


def test_publish_aggregates_closeout_rows_by_outcome_link(tmp_config: CLLConfig):
    verdicts_path = Path(tmp_config.data_root, "verdicts", "manual.jsonl")
    shared = "packet:sprint-1:STORY-1:phase5-item-b:runtime_a-review"
    rows = []
    for ac, verdict, finding in (
        ("AC1", "pass", "First AC passed."),
        ("phase5-repeat-prevention", "pass", "Repeat-prevention confirmed."),
    ):
        rows.append(
            {
                "schema_version": SCHEMA_VERSION,
                "cip_schema_version": CIP_SCHEMA_VERSION,
                "tenant_id": "demo",
                "function": "eng",
                "type": "verdict",
                "sensitivity": "internal",
                "permitted_uses": ["retrieval", "eval"],
                "outcome_link": shared,
                "provenance": {"source": "cll", "author": "test", "method": "fixture"},
                "run_id": "run_closeout",
                "story": "STORY-1",
                "ac": ac,
                "finding": finding,
                "delivered": finding,
                "uat_verdict": verdict,
                "failure_cause": "missed_ac" if ac == "phase5-repeat-prevention" else "unknown",
                "paths": ["api-service/src/Main.java"],
                "service": "api-service",
            }
        )
    rows.append(
        {
            "schema_version": SCHEMA_VERSION,
            "cip_schema_version": CIP_SCHEMA_VERSION,
            "tenant_id": "demo",
            "function": "eng",
            "type": "verdict",
            "sensitivity": "internal",
            "permitted_uses": ["retrieval", "eval"],
            "outcome_link": "packet:sprint-1:STORY-2:AC1:run_other",
            "provenance": {"source": "cll", "author": "test", "method": "fixture"},
            "run_id": "run_other",
            "story": "STORY-2",
            "ac": "AC1",
            "finding": "Other closeout.",
            "delivered": "Other closeout.",
            "uat_verdict": "pass",
            "failure_cause": "unknown",
            "paths": ["api-service/src/Other.java"],
            "service": "api-service",
        }
    )
    verdicts_path.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")

    manifest = str(Path(tmp_config.data_root, "publish-manifest-test.json"))
    unfiltered = publish(tmp_config, dry_run=True, kind="closeouts", manifest_path=manifest)
    assert unfiltered["candidates"] == 2

    dry = publish(tmp_config, dry_run=True, kind="closeouts", item_id=shared, manifest_path=manifest)
    assert dry["candidates"] == 1
    assert dry["to_write"] == 1
    assert dry["writes"][0]["item_id"] == shared

    fake = FakePublisher()
    written = publish(tmp_config, kind="closeouts", item_id=shared, manifest_path=manifest, publisher=fake)
    assert written["written"] == 1
    slug, content = fake.puts[0]
    assert slug == "closeouts/cll-packet-sprint-1-story-1-phase5-item-b-runtime-a-review"
    assert "Aggregated closeout for 2 verdict rows" in content
    assert "| AC1 | pass | unknown | First AC passed. |" in content
    assert "| phase5-repeat-prevention | pass | missed_ac | Repeat-prevention confirmed. |" in content


def test_publish_plans_scorecard_pages(tmp_config: CLLConfig):
    scorecard_path = Path(tmp_config.data_root, "evals", "phase4-scorecard.json")
    scorecard_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "suite": "phase4",
                "created_at": "2026-06-22T00:00:00Z",
                "metrics": {
                    "retrieval_hit_rate": 1.0,
                    "gate_completion_rate": 1.0,
                    "repeat_prevention_rate": 1.0,
                },
                "takes_claims": [
                    {
                        "claim": "CLL eval suite phase4 retrieval_hit_rate=1.0",
                        "kind": "fact",
                        "who": "brain",
                        "weight": 1.0,
                    }
                ],
                "note": "Mechanism instrumentation only.",
            }
        )
        + "\n",
        encoding="utf-8",
    )

    dry = publish(tmp_config, dry_run=True, kind="scorecards", scorecard_suite="phase4")
    assert dry["to_write"] == 1
    assert dry["writes"][0]["kind"] == "scorecard"
    assert dry["writes"][0]["slug"] == "evals/cll-phase4-scorecard"

    fake = FakePublisher()
    written = publish(tmp_config, kind="scorecards", scorecard_suite="phase4", publisher=fake)
    assert written["written"] == 1
    slug, content = fake.puts[0]
    assert slug == "evals/cll-phase4-scorecard"
    assert "type: \"eval\"" in content
    assert "outcome_link: \"packet:eval-suite:phase4:scorecard\"" in content
    assert "retrieval_hit_rate" in content


def test_ingest_is_idempotent(tmp_config: CLLConfig):
    sprint_dir = Path(tmp_config.orchestration_root) / "sprint-99"
    story_dir = sprint_dir / "stories" / "STORY-9"
    story_dir.mkdir(parents=True)
    (story_dir / "uat-status.json").write_text(
        json.dumps({"verdict": "PASS", "commit_sha": "aaa111", "iteration": 1}),
        encoding="utf-8",
    )

    first = ingest_packets(tmp_config)
    second = ingest_packets(tmp_config)

    assert first["traces"] == 1
    assert second["skipped_sprints"] == 1
    assert len(read_jsonl(Path(tmp_config.data_root, "traces", "sprint-99.jsonl"))) == 1


def test_pass_verdict_produces_no_manual_lesson(tmp_config: CLLConfig):
    verdicts_path = Path(tmp_config.data_root, "verdicts", "manual.jsonl")
    verdicts_path.parent.mkdir(parents=True, exist_ok=True)
    verdicts_path.write_text(
        json.dumps(
            {
                "run_id": "run_pass",
                "story": "STORY-1",
                "ac": "AC1",
                "finding": "",
                "uat_verdict": "pass",
                "failure_cause": "unknown",
                "paths": ["api-service/src/Main.java"],
                "service": "api-service",
            }
        )
        + "\n",
        encoding="utf-8",
    )

    result = reflect(tmp_config, provider="manual")
    assert result["proposals"] == 0
    assert len(load_lessons(tmp_config.data_root)) == 0


def test_failure_triage_then_reflect(tmp_config: CLLConfig):
    verdicts_path = Path(tmp_config.data_root, "verdicts", "manual.jsonl")
    outcome_link = "packet:sprint-1:STORY-2:AC2:run_fail"
    verdicts_path.write_text(
        json.dumps(
            {
                "cip_schema_version": "cip-0.1",
                "tenant_id": "demo",
                "function": "eng",
                "type": "verdict",
                "sensitivity": "internal",
                "permitted_uses": ["retrieval", "eval"],
                "outcome_link": outcome_link,
                "provenance": {"source": "cll", "author": "test", "method": "fixture"},
                "run_id": "run_fail",
                "story": "STORY-2",
                "ac": "AC2",
                "finding": "password field missing",
                "uat_verdict": "fail",
                "failure_cause": "unknown",
                "paths": ["api-service/src/Panel.tsx"],
                "service": "api-service",
            }
        )
        + "\n",
        encoding="utf-8",
    )

    held = reflect(tmp_config, provider="manual")
    assert held["held_for_triage"] == 1
    assert len(load_lessons(tmp_config.data_root)) == 0

    triage = triage_verdict(
        tmp_config,
        run_id="run_fail",
        story="STORY-2",
        ac="AC2",
        failure_cause="missed_ac",
    )
    assert triage["updated"] is True

    learned = reflect(tmp_config, provider="manual")
    assert learned["proposals"] == 1
    lessons = load_lessons(tmp_config.data_root)
    assert lessons[0].polarity == "anti-pattern"
    assert lessons[0].outcome_link == outcome_link
    assert lessons[0].permitted_uses == ["retrieval"]
    assert validate_envelope(lessons[0].to_dict(), expected_type="lesson") == []


def test_triage_does_not_match_ac_prefix_siblings(tmp_config: CLLConfig):
    verdicts_path = Path(tmp_config.data_root, "verdicts", "manual.jsonl")
    rows = [
        {"run_id": "run_x", "story": "S", "ac": "AC1", "uat_verdict": "fail", "failure_cause": "unknown"},
        {"run_id": "run_x", "story": "S", "ac": "AC10", "uat_verdict": "fail", "failure_cause": "unknown"},
    ]
    verdicts_path.write_text(
        "".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8"
    )

    triage_verdict(tmp_config, run_id="run_x", story="S", ac="AC1", failure_cause="missed_ac")

    updated = {r["ac"]: r["failure_cause"] for r in read_jsonl(verdicts_path)}
    assert updated["AC1"] == "missed_ac"
    assert updated["AC10"] == "unknown"


def test_repetition_does_not_approve(tmp_config: CLLConfig):
    for run_id in ("run_001", "run_002", "run_003"):
        verdicts_path = Path(tmp_config.data_root, "verdicts", f"{run_id}.jsonl")
        verdicts_path.write_text(
            json.dumps(
                {
                    "run_id": run_id,
                    "story": "STORY-X",
                    "ac": "AC1",
                    "finding": "missing field",
                    "uat_verdict": "fail",
                    "failure_cause": "missed_ac",
                    "paths": [],
                    "service": "api-service",
                }
            )
            + "\n",
            encoding="utf-8",
        )
        triage_verdict(
            tmp_config,
            run_id=run_id,
            story="STORY-X",
            ac="AC1",
            failure_cause="missed_ac",
        )
        reflect(tmp_config, provider="manual")

    final = load_lessons(tmp_config.data_root)[0]
    assert distinct_run_count(final.evidence) == 3
    assert final.status == "proposed"


def test_lesson_save_upserts_without_duplicates(tmp_config: CLLConfig):
    lesson = Lesson(
        schema_version=SCHEMA_VERSION,
        lesson_id="lesson_0001",
        lesson="Always verify AC literally",
        lesson_class="testing",
        polarity="pattern",
        evidence=["run_001"],
        scope={"repo": "demo-app", "paths": ["**/*"]},
        triggers_on=["testing"],
        status="proposed",
        confidence=0.5,
        last_seen=utc_now(),
        expires_at=None,
        suppressed=False,
        supersedes=[],
    )
    save_lesson(tmp_config.data_root, lesson)
    lesson.evidence.append("run_002")
    lesson.status = "approved"
    save_lesson(tmp_config.data_root, lesson)

    lessons = load_lessons(tmp_config.data_root)
    assert len(lessons) == 1
    assert lessons[0].status == "approved"


def test_parse_four_column_uat_table():
    text = (
        "| AC | User-facing evidence | Result | Notes |\n"
        "| AC1 | modal opened | PASS | ok |\n"
        "| AC2 | button disabled | FAIL | missing state |\n"
    )
    rows = _parse_ac_table_from_uat_md(text)
    assert ("AC1", "PASS", "ok") in rows
    assert ("AC2", "FAIL", "missing state") in rows


def test_redaction():
    assert "[REDACTED_EMAIL]" in redact_text("Contact user@example.com")
    assert "api_key=[REDACTED]" in redact_text("api_key=supersecret")


def test_top_k_cap(tmp_config: CLLConfig, tmp_path: Path):
    for idx in range(4):
        save_lesson(
            tmp_config.data_root,
            Lesson(
                schema_version=SCHEMA_VERSION,
                lesson_id=f"lesson_{idx:04d}",
                lesson=f"Lesson {idx}",
                lesson_class="general",
                polarity="pattern",
                evidence=[],
                scope={"repo": "demo-app", "paths": ["api-service/**"]},
                triggers_on=["api"],
                status="approved",
                confidence=0.9 - idx * 0.1,
                last_seen=utc_now(),
                expires_at=None,
                suppressed=False,
                supersedes=[],
            ),
        )
    lessons = retrieve_lessons(tmp_config, paths=["api-service/src/Foo.java"], tags=["api"], include_proposed=True)
    assert len(lessons) == tmp_config.top_k
