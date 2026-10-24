from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from cll.models import CLLConfig


def repo_root() -> Path:
    return Path(__file__).resolve().parent.parent


def load_config(path: str | Path | None = None) -> CLLConfig:
    base = Path.cwd()
    if path is not None and not Path(path).expanduser().is_file():
        raise ValueError("explicit CLL configuration does not exist")
    candidates: list[Path | None] = [
        Path(path).expanduser() if path else None,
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
    raise ValueError("CLL configuration is required; run cll init or pass --config")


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
        if not isinstance(loaded, dict) or not loaded:
            raise ValueError("CLL configuration must be a non-empty object")
        return loaded
    loaded = json.loads(text)
    if not isinstance(loaded, dict) or not loaded:
        raise ValueError("CLL configuration must be a non-empty object")
    return loaded


def write_example_config(dest: Path) -> None:
    example = Path(__file__).parent / "templates" / "cll.example.yaml"
    if example.exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(example.read_text(encoding="utf-8"), encoding="utf-8")
