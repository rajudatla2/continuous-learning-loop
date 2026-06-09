from __future__ import annotations

from typing import Any

from cll.adapters.distiller_base import ManualDistiller
from cll.models import CLLConfig


class ClaudeDistiller:
    """Placeholder provider adapter — falls back to manual when SDK unavailable."""

    def __init__(self) -> None:
        self._fallback = ManualDistiller()

    def distill(self, verdict: dict[str, Any], config: CLLConfig) -> str:
        if config.local_only:
            return self._fallback.distill(verdict, config)
        # Provider wiring is intentionally opt-in per deployment.
        return self._fallback.distill(verdict, config)