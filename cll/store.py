from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from cll.models import Lesson, SCHEMA_VERSION, utc_now


def ensure_data_dirs(data_root: str) -> None:
    for sub in ("traces", "verdicts", "lessons", "evals"):
        Path(data_root, sub).mkdir(parents=True, exist_ok=True)


def append_jsonl(path: Path, record: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=True) + "\n")


def write_jsonl(path: Path, records: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_fd, tmp_name = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(tmp_fd, "w", encoding="utf-8") as fh:
            for record in records:
                fh.write(json.dumps(record, ensure_ascii=True) + "\n")
        os.replace(tmp_name, path)
    except Exception:
        os.unlink(tmp_name)
        raise


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def load_all_jsonl(directory: Path) -> list[dict[str, Any]]:
    if not directory.exists():
        return []
    rows: list[dict[str, Any]] = []
    for path in sorted(directory.glob("*.jsonl")):
        rows.extend(read_jsonl(path))
    return rows


def load_lessons(data_root: str) -> list[Lesson]:
    lessons_dir = Path(data_root, "lessons")
    by_id: dict[str, Lesson] = {}
    for row in load_all_jsonl(lessons_dir):
        lesson = _lesson_from_row(row)
        by_id[lesson.lesson_id] = lesson
    return list(by_id.values())


def _lesson_from_row(row: dict[str, Any]) -> Lesson:
    return Lesson(
        schema_version=row.get("schema_version", SCHEMA_VERSION),
        lesson_id=row["lesson_id"],
        lesson=row["lesson"],
        lesson_class=row.get("lesson_class", "general"),
        polarity=row.get("polarity", "pattern"),
        evidence=list(row.get("evidence", [])),
        scope=dict(row.get("scope", {})),
        triggers_on=list(row.get("triggers_on", [])),
        status=row.get("status", "proposed"),
        confidence=float(row.get("confidence", 0.5)),
        last_seen=row.get("last_seen", utc_now()),
        expires_at=row.get("expires_at"),
        suppressed=bool(row.get("suppressed", False)),
        supersedes=list(row.get("supersedes", [])),
    )


def save_lesson(data_root: str, lesson: Lesson) -> None:
    path = Path(data_root, "lessons", "lessons.jsonl")
    by_id = {item.lesson_id: item for item in load_lessons(data_root)}
    by_id[lesson.lesson_id] = lesson
    write_jsonl(path, [item.to_dict() for item in sorted(by_id.values(), key=lambda x: x.lesson_id)])


def find_lesson_by_id(data_root: str, lesson_id: str) -> Lesson | None:
    for lesson in load_lessons(data_root):
        if lesson.lesson_id == lesson_id:
            return lesson
    return None


def next_lesson_id(data_root: str) -> str:
    lessons = load_lessons(data_root)
    if not lessons:
        return "lesson_0001"
    max_num = 0
    for lesson in lessons:
        suffix = lesson.lesson_id.rsplit("_", 1)[-1]
        if suffix.isdigit():
            max_num = max(max_num, int(suffix))
    return f"lesson_{max_num + 1:04d}"


def load_json_state(path: str) -> dict[str, Any]:
    p = Path(path)
    if not p.exists():
        return {}
    return json.loads(p.read_text(encoding="utf-8"))


def save_json_state(path: str, state: dict[str, Any]) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(state, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")


def load_ingest_state(path: str) -> dict[str, Any]:
    state = load_json_state(path)
    state.setdefault("ingested_files", {})
    return state


def save_ingest_state(path: str, state: dict[str, Any]) -> None:
    save_json_state(path, state)


def load_reflect_state(path: str) -> dict[str, Any]:
    state = load_json_state(path)
    state.setdefault("reflected_keys", {})
    return state


def save_reflect_state(path: str, state: dict[str, Any]) -> None:
    save_json_state(path, state)


def file_signature(path: Path) -> str:
    stat = path.stat()
    return f"{stat.st_mtime_ns}:{stat.st_size}"


def already_ingested(state: dict[str, Any], path: Path) -> bool:
    if not path.exists():
        return True
    return state.get("ingested_files", {}).get(str(path)) == file_signature(path)


def mark_ingested(state: dict[str, Any], path: Path) -> None:
    if path.exists():
        state.setdefault("ingested_files", {})[str(path)] = file_signature(path)


def reflect_key(verdict: dict[str, Any]) -> str:
    return f"{verdict.get('run_id', '')}:{verdict.get('story', '')}:{verdict.get('ac', '')}"


def already_reflected(state: dict[str, Any], verdict: dict[str, Any]) -> bool:
    return reflect_key(verdict) in state.get("reflected_keys", {})


def mark_reflected(state: dict[str, Any], verdict: dict[str, Any]) -> None:
    state.setdefault("reflected_keys", {})[reflect_key(verdict)] = utc_now()


def project_root_hash(project_root: str) -> str:
    return f"{os.path.basename(os.path.abspath(project_root))}:{os.path.abspath(project_root)}"


def _parse_record_timestamp(timestamp: str) -> datetime | None:
    try:
        normalized = timestamp.replace("Z", "+00:00")
        parsed = datetime.fromisoformat(normalized)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed
    except ValueError:
        return None


def purge_expired_records(data_root: str, retention_days: int) -> dict[str, int]:
    if retention_days <= 0:
        return {"traces_removed": 0, "verdicts_removed": 0}
    cutoff = datetime.now(timezone.utc).timestamp() - (retention_days * 86400)
    removed = {"traces_removed": 0, "verdicts_removed": 0}
    for sub, key in (("traces", "traces_removed"), ("verdicts", "verdicts_removed")):
        directory = Path(data_root, sub)
        if not directory.exists():
            continue
        for path in directory.glob("*.jsonl"):
            kept: list[dict[str, Any]] = []
            for row in read_jsonl(path):
                ts = _parse_record_timestamp(str(row.get("timestamp", "")))
                if ts is None or ts.timestamp() >= cutoff:
                    kept.append(row)
                else:
                    removed[key] += 1
            write_jsonl(path, kept)
    return removed