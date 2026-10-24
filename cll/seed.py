from __future__ import annotations

import re
from pathlib import Path
from cll.locking import locked_store

from cll.confidence import compute_confidence
from cll.models import CLLConfig, Lesson, SCHEMA_VERSION, default_provenance, utc_now
from cll.store import load_lessons, next_lesson_id, save_lesson


@locked_store
def seed_from_paths(config: CLLConfig, paths: list[str | Path]) -> dict[str, int]:
    counts = {"files": 0, "lessons": 0, "skipped": 0}
    existing_text = {lesson.lesson.strip().lower() for lesson in load_lessons(config.data_root)}

    for raw_path in paths:
        path = Path(raw_path)
        if path.is_dir():
            for child in sorted(path.glob("**/*.md")):
                counts["lessons"] += _seed_file(config, child, existing_text, counts)
        elif path.exists() and path.suffix.lower() in {".md", ".txt"}:
            counts["lessons"] += _seed_file(config, path, existing_text, counts)
        else:
            counts["skipped"] += 1
    return counts


def _seed_file(
    config: CLLConfig,
    path: Path,
    existing_text: set[str],
    counts: dict[str, int],
) -> int:
    text = path.read_text(encoding="utf-8", errors="replace")
    entries = _extract_lesson_entries(text)
    added = 0
    for entry in entries:
        normalized = entry["lesson"].strip().lower()
        if not normalized or normalized in existing_text:
            counts["skipped"] += 1
            continue
        lesson = Lesson(
            schema_version=SCHEMA_VERSION,
            lesson_id=next_lesson_id(config.data_root),
            lesson=entry["lesson"],
            lesson_class=entry.get("lesson_class", _infer_class(path, entry["lesson"])),
            polarity=entry.get(
                "polarity",
                _infer_polarity(f"{entry.get('title', '')} {entry['lesson']}"),
            ),
            evidence=[f"seed:{path.name}"],
            scope={
                "repo": config.repo_id,
                "paths": entry.get("paths", _infer_paths(entry["lesson"], config)),
            },
            triggers_on=entry.get("triggers_on", _infer_triggers(entry["lesson"])),
            status="proposed",
            confidence=compute_confidence(1, utc_now()),
            last_seen=utc_now(),
            expires_at=None,
            suppressed=False,
            supersedes=[],
            tenant_id=config.tenant_id,
            function=config.default_function,
            sensitivity=config.default_sensitivity,
            permitted_uses=["retrieval"],
            outcome_link=None,
            provenance=default_provenance("cll-seed", "seeded"),
        )
        save_lesson(config.data_root, lesson)
        existing_text.add(normalized)
        added += 1
    if added:
        counts["files"] += 1
    return added


def _extract_lesson_entries(text: str) -> list[dict[str, str | list[str]]]:
    entries: list[dict[str, str | list[str]]] = []

    for block in re.split(r"\n(?=##\s+)", text):
        block = block.strip()
        if not block:
            continue
        if block.startswith("#"):
            lines = block.splitlines()
            title = lines[0].lstrip("#").strip()
            body = "\n".join(lines[1:]).strip()
            lesson_text = _pick_lesson_sentence(title, body)
            if lesson_text:
                entries.append({"lesson": lesson_text, "lesson_class": _slug(title), "title": title})

    for match in re.finditer(r"(?m)^(?:-|\d+\.)\s+\*\*(.+?)\*\*[:\s-]+(.+)$", text):
        entries.append({"lesson": f"{match.group(1).strip()}: {match.group(2).strip()}"})

    for match in re.finditer(r"(?m)^###\s+(.+)$", text):
        title = match.group(1).strip()
        if any(key in title.lower() for key in ("never", "always", "rule", "lesson", "before")):
            entries.append({"lesson": title, "lesson_class": _slug(title)})

    if not entries:
        for line in text.splitlines():
            line = line.strip(" -*")
            if line.lower().startswith("rule to remember"):
                entries.append({"lesson": line, "lesson_class": "process"})
    return entries


def _flatten_body(body: str) -> str:
    return " ".join(line.strip() for line in body.splitlines() if line.strip())


def _pick_lesson_sentence(title: str, body: str) -> str:
    # Match on whole flattened paragraphs, never single hard-wrapped lines,
    # so lessons are not truncated mid-sentence.
    paragraphs = [_flatten_body(p) for p in re.split(r"\n\s*\n", body) if p.strip()]
    for para in paragraphs:
        cleaned = para.strip(" -*")
        if cleaned.lower().startswith("rule to remember"):
            return cleaned
        if cleaned.lower().startswith(("never ", "always ", "before ", "do not ", "don't ")):
            return cleaned
    flat_body = _flatten_body(body)
    if "what failed" in flat_body.lower() or "rule" in title.lower():
        return f"{title}: {flat_body}"
    return ""


def _infer_polarity(lesson: str) -> str:
    low = lesson.strip().lower()
    if low.startswith(("never ", "don't ", "do not ")) or "anti-pattern" in low:
        return "anti-pattern"
    return "pattern"


def _infer_class(path: Path, lesson: str) -> str:
    hay = f"{path.name} {lesson}".lower()
    if "anti" in hay or "never" in hay or "fail" in hay:
        return "anti-pattern"
    if "deploy" in hay:
        return "deployment"
    if "test" in hay or "uat" in hay:
        return "testing"
    return "general"


def _infer_paths(lesson: str, config: CLLConfig) -> list[str]:
    inferred: list[str] = []
    for service, globs in config.service_paths.items():
        if service.replace("-", " ") in lesson.lower() or service in lesson.lower():
            inferred.extend(globs)
    return inferred or ["**/*"]


def _infer_triggers(lesson: str) -> list[str]:
    tokens = re.findall(r"[a-z][a-z0-9_-]{2,}", lesson.lower())
    stop = {"the", "and", "for", "with", "that", "this", "from", "into", "when", "before", "after"}
    return [t for t in tokens if t not in stop][:8]


def _slug(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug[:64] or "general"
