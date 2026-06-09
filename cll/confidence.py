from __future__ import annotations

from datetime import datetime, timezone


def compute_confidence(
    evidence_count: int,
    last_seen: str,
    contradiction_rate: float = 0.0,
) -> float:
    """Simple ranking hint — not a truth value (§19.1).

    ``contradiction_rate`` is reserved for a future release; callers pass 0 today.
    """
    evidence_score = min(evidence_count / 5.0, 1.0) * 0.55
    recency_score = _recency_score(last_seen) * 0.35
    contradiction_penalty = max(0.0, min(contradiction_rate, 1.0)) * 0.25
    return max(0.05, min(0.95, evidence_score + recency_score - contradiction_penalty))


def _recency_score(last_seen: str) -> float:
    try:
        normalized = last_seen.replace("Z", "+00:00")
        seen = datetime.fromisoformat(normalized)
        if seen.tzinfo is None:
            seen = seen.replace(tzinfo=timezone.utc)
        age_days = (datetime.now(timezone.utc) - seen).total_seconds() / 86400
    except ValueError:
        return 0.5
    if age_days <= 7:
        return 1.0
    if age_days <= 30:
        return 0.75
    if age_days <= 90:
        return 0.5
    return 0.25


def distinct_run_count(evidence: list[str]) -> int:
    return len({entry for entry in evidence if entry.startswith("run_")})