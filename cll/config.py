from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from cll.models import CLLConfig


def repo_root() -> Path:
    return Path(__file__).resolve().parent.parent


def load_config(path: str | Path | None = None) -> CLLConfig:
    base = repo_root()
    candidates: list[Path | None] = [
        Path(path) if path else None,
        base / "config" / "cll.yaml",
        base / "config" / "cll.json",
    ]
    if os.environ.get("CLL_USE_EXAMPLE", "").strip() in {"1", "true", "yes"}:
        candidates.append(base / "config" / "cll.example.yaml")

    for candidate in candidates:
        if candidate is None or not candidate.exists():
            continue
        raw = _read_config_file(candidate)
        return CLLConfig.from_dict(raw, str(_config_base_dir(candidate, base)))
    return CLLConfig.from_dict({}, str(base))


def _config_base_dir(path: Path, fallback: Path) -> Path:
    resolved = path.expanduser().resolve()
    if resolved.parent.name == "config":
        return resolved.parent.parent
    if resolved.parent != fallback:
        return resolved.parent
    return fallback


def _read_config_file(path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    if path.suffix in {".yaml", ".yml"}:
        try:
            import yaml  # type: ignore
        except ImportError as exc:
            raise RuntimeError(
                "YAML config requires optional dependency: pip install 'continuous-learning-loop[yaml]'"
            ) from exc
        loaded = yaml.safe_load(text)
        return loaded if isinstance(loaded, dict) else {}
    return json.loads(text)


def write_example_config(dest: Path) -> None:
    example = repo_root() / "config" / "cll.example.yaml"
    if example.exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(example.read_text(encoding="utf-8"), encoding="utf-8")
