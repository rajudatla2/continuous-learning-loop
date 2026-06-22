from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from cll.models import (
    CIP_SCHEMA_VERSION,
    Lesson,
    SCHEMA_VERSION,
    default_permitted_uses,
    default_provenance,
    derive_outcome_link,
    utc_now,
    validate_envelope,
)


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
        cip_schema_version=row.get("cip_schema_version", CIP_SCHEMA_VERSION),
        tenant_id=row.get("tenant_id", ""),
        function=row.get("function", ""),
        type=row.get("type", "lesson"),
        sensitivity=row.get("sensitivity", "internal"),
        permitted_uses=list(row.get("permitted_uses", ["retrieval"])),
        outcome_link=row.get("outcome_link"),
        provenance=dict(row.get("provenance") or default_provenance("cll", "derived")),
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


def stamp_data_envelopes(config: Any) -> dict[str, int]:
    result = {"lessons": 0, "verdicts": 0, "traces": 0, "files_changed": 0}
    lesson_path = Path(config.data_root, "lessons", "lessons.jsonl")
    if lesson_path.exists():
        changed = _stamp_file(
            lesson_path,
            lambda row: _stamp_lesson_row(row, config),
        )
        if changed:
            result["files_changed"] += 1
        result["lessons"] = len(read_jsonl(lesson_path))

    verdicts_dir = Path(config.data_root, "verdicts")
    if verdicts_dir.exists():
        for path in sorted(verdicts_dir.glob("*.jsonl")):
            changed = _stamp_file(
                path,
                lambda row: _stamp_verdict_row(row, config),
            )
            if changed:
                result["files_changed"] += 1
            result["verdicts"] += len(read_jsonl(path))
    traces_dir = Path(config.data_root, "traces")
    if traces_dir.exists():
        for path in sorted(traces_dir.glob("*.jsonl")):
            changed = _stamp_file(
                path,
                lambda row: _stamp_trace_row(row, config),
            )
            if changed:
                result["files_changed"] += 1
            result["traces"] += len(read_jsonl(path))
    return result


def validate_data_envelopes(config: Any) -> dict[str, Any]:
    issues: list[str] = []
    counts = {"lessons": 0, "verdicts": 0, "traces": 0}
    lesson_path = Path(config.data_root, "lessons", "lessons.jsonl")
    for idx, row in enumerate(read_jsonl(lesson_path), start=1):
        counts["lessons"] += 1
        for issue in validate_envelope(row, expected_type="lesson"):
            issues.append(f"{lesson_path}:{idx}: {issue}")

    verdicts_dir = Path(config.data_root, "verdicts")
    if verdicts_dir.exists():
        for path in sorted(verdicts_dir.glob("*.jsonl")):
            for idx, row in enumerate(read_jsonl(path), start=1):
                counts["verdicts"] += 1
                for issue in validate_envelope(row, expected_type="verdict"):
                    issues.append(f"{path}:{idx}: {issue}")
    traces_dir = Path(config.data_root, "traces")
    if traces_dir.exists():
        for path in sorted(traces_dir.glob("*.jsonl")):
            for idx, row in enumerate(read_jsonl(path), start=1):
                counts["traces"] += 1
                for issue in validate_envelope(row, expected_type="trace"):
                    issues.append(f"{path}:{idx}: {issue}")
    return {"ok": not issues, "issues": issues, "counts": counts}


def _stamp_file(path: Path, stamp_row) -> bool:
    rows = read_jsonl(path)
    stamped = [stamp_row(dict(row)) for row in rows]
    if stamped != rows:
        write_jsonl(path, stamped)
        return True
    return False


def _stamp_lesson_row(row: dict[str, Any], config: Any) -> dict[str, Any]:
    row.setdefault("cip_schema_version", CIP_SCHEMA_VERSION)
    row.setdefault("tenant_id", config.tenant_id)
    row.setdefault("function", config.default_function)
    row.setdefault("type", "lesson")
    row.setdefault("sensitivity", config.default_sensitivity)
    row.setdefault("outcome_link", None)
    row.setdefault("permitted_uses", default_permitted_uses("lesson"))
    row.setdefault("provenance", _lesson_provenance(row))
    return row


def _stamp_verdict_row(row: dict[str, Any], config: Any) -> dict[str, Any]:
    row.setdefault("cip_schema_version", CIP_SCHEMA_VERSION)
    row.setdefault("tenant_id", config.tenant_id)
    row.setdefault("function", config.default_function)
    row.setdefault("type", "verdict")
    row.setdefault("sensitivity", config.default_sensitivity)
    row.setdefault("source_file", "")
    row.setdefault("permitted_uses", default_permitted_uses("verdict"))
    row["outcome_link"] = derive_outcome_link(
        source_file=str(row.get("source_file") or "manual"),
        story=str(row.get("story") or ""),
        ac=str(row.get("ac") or ""),
        run_id=str(row.get("run_id") or ""),
    )
    row.setdefault("provenance", default_provenance("packet-orchestration", "ingested"))
    return row


def _stamp_trace_row(row: dict[str, Any], config: Any) -> dict[str, Any]:
    row.setdefault("cip_schema_version", CIP_SCHEMA_VERSION)
    row.setdefault("tenant_id", config.tenant_id)
    row.setdefault("function", config.default_function)
    row.setdefault("type", "trace")
    row.setdefault("sensitivity", config.default_sensitivity)
    row.setdefault("outcome_link", None)
    row.setdefault("permitted_uses", default_permitted_uses("trace"))
    row.setdefault("provenance", default_provenance("packet-orchestration", "captured"))
    return row


def _lesson_provenance(row: dict[str, Any]) -> dict[str, str]:
    evidence = row.get("evidence") or []
    if any(str(item).startswith("seed:") for item in evidence):
        return default_provenance("cll-seed", "seeded")
    return default_provenance("cll-reflect", "derived")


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
