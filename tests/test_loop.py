from __future__ import annotations

import json
from pathlib import Path

import pytest

from cll.adapters.packet_orchestration import (
    _parse_ac_table_from_uat_md,
    ingest_packets,
    ingest_sprint_packets,
)
from cll.glob_match import path_matches_glob
from cll.models import CLLConfig, Lesson, SCHEMA_VERSION, utc_now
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

    lessons = retrieve_lessons(tmp_config, paths=["api-service/src/Foo.java"], tags=["api"])
    assert lessons
    assert lessons[0].polarity == "anti-pattern"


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
    verdicts_path.write_text(
        json.dumps(
            {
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


def test_promotion_on_third_occurrence(tmp_config: CLLConfig):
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
    assert final.status == "approved"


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
    lessons = retrieve_lessons(tmp_config, paths=["api-service/src/Foo.java"], tags=["api"])
    assert len(lessons) == tmp_config.top_k