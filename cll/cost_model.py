from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from cll.config import load_config
from cll.models import CLLConfig


def estimate_brain_cost(
    *,
    cll_root: str | Path,
    config_path: str | Path | None = None,
    embedding_usd_per_1k_tokens: float = 0.0,
    enrichment_input_usd_per_1k_tokens: float = 0.0,
    enrichment_output_usd_per_1k_tokens: float = 0.0,
    enrichment_output_token_ratio: float = 0.2,
) -> dict[str, Any]:
    root = Path(cll_root).expanduser().resolve()
    config = _load_instance_config(root, config_path)
    data_root = _resolve_data_root(root, config.data_root)

    sections = {
        "lessons": _jsonl_stats(data_root / "lessons" / "lessons.jsonl"),
        "verdicts": _jsonl_glob_stats(data_root / "verdicts", "*.jsonl"),
        "traces": _jsonl_glob_stats(data_root / "traces", "*.jsonl"),
        "evals": _json_glob_stats(data_root / "evals", "*.json"),
    }
    embedding_tokens = sum(section["tokens"] for section in sections.values())
    enrichment_input_tokens = sections["verdicts"]["tokens"] + sections["traces"]["tokens"]
    enrichment_output_tokens = math.ceil(enrichment_input_tokens * max(0.0, enrichment_output_token_ratio))
    embedding_cost = _cost(embedding_tokens, embedding_usd_per_1k_tokens)
    enrichment_input_cost = _cost(enrichment_input_tokens, enrichment_input_usd_per_1k_tokens)
    enrichment_output_cost = _cost(enrichment_output_tokens, enrichment_output_usd_per_1k_tokens)
    total = round(embedding_cost + enrichment_input_cost + enrichment_output_cost, 6)

    return {
        "schema_version": 1,
        "tenant_id": config.tenant_id,
        "repo_id": config.repo_id,
        "data_root": str(data_root),
        "counts": {name: section["records"] for name, section in sections.items()},
        "tokens": {
            "embedding": embedding_tokens,
            "enrichment_input": enrichment_input_tokens,
            "enrichment_output": enrichment_output_tokens,
        },
        "unit_prices_usd_per_1k_tokens": {
            "embedding": embedding_usd_per_1k_tokens,
            "enrichment_input": enrichment_input_usd_per_1k_tokens,
            "enrichment_output": enrichment_output_usd_per_1k_tokens,
        },
        "estimated_cost_usd": {
            "embedding": embedding_cost,
            "enrichment_input": enrichment_input_cost,
            "enrichment_output": enrichment_output_cost,
            "total": total,
        },
        "notes": [
            "Token counts are deterministic estimates based on stored JSON text length / 4.",
            "Unit prices are caller supplied; defaults are 0.0 for local/free operation.",
            "No hosted model call is made by this estimator.",
        ],
    }


def _load_instance_config(root: Path, config_path: str | Path | None) -> CLLConfig:
    if config_path:
        return load_config(config_path)
    candidate = root / "config" / "cll.yaml"
    if candidate.exists():
        return load_config(candidate)
    return CLLConfig.from_dict({"data_root": str(root / "data")}, str(root))


def _resolve_data_root(root: Path, data_root: str) -> Path:
    path = Path(data_root).expanduser()
    if not path.is_absolute():
        path = root / path
    return path.resolve()


def _jsonl_stats(path: Path) -> dict[str, int]:
    if not path.exists():
        return {"records": 0, "tokens": 0}
    records = 0
    tokens = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        records += 1
        tokens += _estimate_tokens(line)
    return {"records": records, "tokens": tokens}


def _jsonl_glob_stats(directory: Path, pattern: str) -> dict[str, int]:
    records = 0
    tokens = 0
    for path in sorted(directory.glob(pattern)):
        stats = _jsonl_stats(path)
        records += stats["records"]
        tokens += stats["tokens"]
    return {"records": records, "tokens": tokens}


def _json_glob_stats(directory: Path, pattern: str) -> dict[str, int]:
    records = 0
    tokens = 0
    for path in sorted(directory.glob(pattern)):
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8")
        try:
            payload = json.loads(text)
        except json.JSONDecodeError:
            continue
        records += _json_record_count(payload)
        tokens += _estimate_tokens(text)
    return {"records": records, "tokens": tokens}


def _json_record_count(payload: Any) -> int:
    if isinstance(payload, dict):
        if isinstance(payload.get("cases"), list):
            return len(payload["cases"])
        if isinstance(payload.get("case_results"), list):
            return len(payload["case_results"])
        return 1
    if isinstance(payload, list):
        return len(payload)
    return 1


def _estimate_tokens(text: str) -> int:
    return max(1, math.ceil(len(text.encode("utf-8")) / 4))


def _cost(tokens: int, usd_per_1k: float) -> float:
    return round((tokens / 1000.0) * max(0.0, usd_per_1k), 6)
