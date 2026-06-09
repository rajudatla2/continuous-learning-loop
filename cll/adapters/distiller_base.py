from __future__ import annotations

from typing import Any, Protocol

from cll.models import CLLConfig


class LessonDistiller(Protocol):
    def distill(self, verdict: dict[str, Any], config: CLLConfig) -> str: ...


class ManualDistiller:
    """Zero-model distiller: formats a human-reviewable lesson stub."""

    def distill(self, verdict: dict[str, Any], config: CLLConfig) -> str:
        allowed = set(config.egress_allowlist)
        finding = verdict.get("finding", "") if "finding" in allowed else ""
        ac = verdict.get("ac", "") if "ac" in allowed else ""
        cause = verdict.get("failure_cause", "unknown")
        if verdict.get("uat_verdict") == "pass":
            return ""
        if not finding and not ac:
            return ""
        return f"For '{ac}' ({cause}): {finding}".strip()