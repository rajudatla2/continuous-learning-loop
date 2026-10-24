from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from cll.adapters.harness_base import InjectMode
from cll.config import repo_root
from cll.models import CLLConfig, Lesson, VerdictRecord
from cll.retrieve import format_retrieved_lessons
from cll.store import append_jsonl, project_root_hash

from cll.models import CIP_SCHEMA_VERSION, SCHEMA_VERSION, utc_now


class GenericHarnessAdapter:
    """Optional enrichment adapter for runtime hook/wrapper integrations."""

    def __init__(self, config: CLLConfig) -> None:
        self.config = config

    def capture_start(self, task: dict[str, Any]) -> str:
        return task.get("run_id", f"run_{utc_now().replace(':', '').replace('-', '')}")

    def capture_stop(self, run: dict[str, Any]) -> None:
        trace = {
            "schema_version": SCHEMA_VERSION,
            "run_id": run.get("run_id", ""),
            "attempt_id": run.get("attempt_id", ""),
            "repo_id": self.config.repo_id,
            "project_root_hash": project_root_hash(self.config.project_root),
            "timestamp": utc_now(),
            "task": run.get("task", ""),
            "task_type": run.get("task_type", "feature"),
            "story": run.get("story", ""),
            "coding_model": run.get("coding_model", "unknown"),
            "review_model": run.get("review_model", "unknown"),
            "files_changed": run.get("files_changed", []),
            "retrieved_lessons": run.get("retrieved_lessons", []),
            "checks": run.get("checks", {}),
            "review_feedback": run.get("review_feedback", ""),
            "commit": run.get("commit", ""),
            "accepted_runtime": bool(run.get("accepted_runtime", False)),
            "environment": run.get("environment", ""),
            "cip_schema_version": CIP_SCHEMA_VERSION,
            "tenant_id": self.config.tenant_id,
            "function": self.config.default_function,
            "type": "trace",
            "sensitivity": self.config.default_sensitivity,
            "permitted_uses": ["retrieval"],
            "outcome_link": None,
            "provenance": {"source": "cll", "author": "agent-runtime-hook", "method": "captured"},
        }
        append_jsonl(Path(self.config.data_root, "traces", "hook.jsonl"), trace)

    def get_changed_files(self) -> list[str]:
        result = subprocess.run(
            ["git", "-C", self.config.project_root, "diff", "--name-only", "HEAD"],
            capture_output=True,
            text=True,
            check=False,
        )
        return [line.strip() for line in result.stdout.splitlines() if line.strip()]

    def get_diff(self) -> str:
        result = subprocess.run(
            ["git", "-C", self.config.project_root, "diff", "HEAD"],
            capture_output=True,
            text=True,
            check=False,
        )
        return result.stdout

    def get_checks(self) -> dict[str, str]:
        return {}

    def retrieve_lessons(self, task: dict[str, Any], paths: list[str]) -> list[Lesson]:
        from cll.retrieve import retrieve_lessons

        return retrieve_lessons(
            self.config,
            paths=paths,
            tags=task.get("tags", []),
        )

    def inject_lessons(self, lessons: list[Lesson], mode: InjectMode = InjectMode.RETRIEVED_CONTEXT) -> None:
        payload = format_retrieved_lessons(lessons)
        if mode == InjectMode.TASK_PREFIX:
            print(payload)
        else:
            print(payload)

    def record_verdict(self, verdict: VerdictRecord) -> None:
        from cll.capture import record_verdict

        record_verdict(self.config, verdict)


def hook_capture_from_env() -> int:
    """Entry used by hooks/generic/stop_capture.sh."""
    config = _load_config_from_env()
    adapter = GenericHarnessAdapter(config)
    adapter.capture_stop(
        {
            "run_id": os.environ.get("CLL_RUN_ID", f"run_{utc_now()}"),
            "attempt_id": os.environ.get("CLL_ATTEMPT_ID", ""),
            "task": os.environ.get("CLL_TASK", ""),
            "story": os.environ.get("CLL_STORY", ""),
            "files_changed": adapter.get_changed_files(),
            "commit": os.environ.get("CLL_COMMIT", ""),
            "checks": json.loads(os.environ.get("CLL_CHECKS", "{}")),
            "accepted_runtime": os.environ.get("CLL_ACCEPTED", "false").lower() == "true",
        }
    )
    return 0


def _load_config_from_env() -> CLLConfig:
    from cll.config import load_config

    config_path = os.environ.get("CLL_CONFIG", "")
    return load_config(config_path or None)
