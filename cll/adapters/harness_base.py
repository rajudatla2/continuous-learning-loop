from __future__ import annotations

from enum import Enum
from typing import Protocol

from cll.models import Lesson, VerdictRecord


class InjectMode(str, Enum):
    SYSTEM_PREAMBLE = "system_preamble"
    TASK_PREFIX = "task_prefix"
    RETRIEVED_CONTEXT = "retrieved_context"


class HarnessAdapter(Protocol):
    def capture_start(self, task: dict) -> str: ...

    def capture_stop(self, run: dict) -> None: ...

    def get_changed_files(self) -> list[str]: ...

    def get_diff(self) -> str: ...

    def get_checks(self) -> dict[str, str]: ...

    def retrieve_lessons(self, task: dict, paths: list[str]) -> list[Lesson]: ...

    def inject_lessons(self, lessons: list[Lesson], mode: InjectMode) -> None: ...

    def record_verdict(self, verdict: VerdictRecord) -> None: ...