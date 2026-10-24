from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from cll.governance import load_governance_policy, publisher_identity_for_source
from cll.models import CLLConfig, Lesson, SCHEMA_VERSION, utc_now
from cll.publish import (
    DEFAULT_PUBLISHER_TOKEN_ENV,
    Publisher,
    _publisher_from_env,
    build_publish_pages,
    publish,
)
from cll.store import lesson_lifecycle, load_lessons, save_json_state, write_jsonl
from cll.locking import store_lock


CONSENSUS_POLICY = "three-distinct-model-systems-v1"
CONSENSUS_REVIEW_COUNT = 3
APPROVED_VERDICT = "APPROVED"
APPROVAL_DISPOSITIONS = frozenset(
    {"new", "duplicate", "supersedes", "scope_split", "conflicts"}
)


class ConsensusError(ValueError):
    pass


def canonical_json(value: Any) -> bytes:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("utf-8")


def sha256_value(value: Any) -> str:
    return "sha256:" + hashlib.sha256(canonical_json(value)).hexdigest()


def learning_payload(report: dict[str, Any]) -> dict[str, Any]:
    return {
        "work_order_ids": report.get("work_order_ids") or [],
        "worked": report.get("worked") or [],
        "did_not_work": report.get("did_not_work") or [],
        "none_observed": report.get("none_observed"),
        "improve": report.get("improve") or [],
        "prior_actions": report.get("prior_actions") or [],
        "lesson_candidates": report.get("lesson_candidates") or [],
        "no_new_lesson": report.get("no_new_lesson"),
    }


def validate_consensus_manifest(
    manifest: dict[str, Any],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    report = manifest.get("learning_closeout")
    if not isinstance(report, dict):
        raise ConsensusError("manifest learning_closeout is missing")
    work_orders = report.get('work_order_ids', [])
    if not isinstance(work_orders, list) or any(not isinstance(x, str) or not x.strip() for x in work_orders):
        raise ConsensusError('work_order_ids must be a list of non-empty identifiers')
    if report.get("test_mode"):
        raise ConsensusError("test-mode closeout cannot promote shared lessons")
    if report.get("contradictions"):
        raise ConsensusError("closeout contradictions must be empty before promotion")

    evidence_digest = str(report.get("evidence_digest") or "").strip()
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", evidence_digest):
        raise ConsensusError("learning_closeout evidence_digest is invalid")
    payload_digest = sha256_value(learning_payload(report))
    if report.get("learning_payload_digest") != payload_digest:
        raise ConsensusError("learning payload digest is stale or mismatched")

    reviews = report.get("reviews")
    if not isinstance(reviews, list) or len(reviews) != CONSENSUS_REVIEW_COUNT:
        raise ConsensusError(
            f"exactly {CONSENSUS_REVIEW_COUNT} consensus reviews are required"
        )
    systems: list[str] = []
    sessions: list[str] = []
    review_ids: list[str] = []
    for index, review in enumerate(reviews):
        if not isinstance(review, dict):
            raise ConsensusError(f"review[{index}] must be an object")
        review_id = str(review.get("review_id") or "").strip()
        system = str(review.get("model_system_id") or "").strip()
        session = str(review.get("session_id") or "").strip()
        if not review_id or not system or not session:
            raise ConsensusError(
                f"review[{index}] requires review_id, model_system_id, and session_id"
            )
        if review.get("verdict") != APPROVED_VERDICT:
            raise ConsensusError(f"review[{index}] verdict must be exact APPROVED")
        if review.get("evidence_digest") != evidence_digest:
            raise ConsensusError(f"review[{index}] evidence digest is mismatched")
        if review.get("learning_payload_digest") != payload_digest:
            raise ConsensusError(f"review[{index}] learning payload digest is mismatched")
        if review.get("lesson_candidates_affirmed") is not True:
            raise ConsensusError(
                f"review[{index}] must explicitly affirm the frozen lesson candidates"
            )
        refs = review.get("evidence_refs")
        if not isinstance(refs, list) or not refs:
            raise ConsensusError(f"review[{index}] direct evidence_refs are required")
        review_ids.append(review_id)
        systems.append(system)
        sessions.append(session)

    if len(set(review_ids)) != CONSENSUS_REVIEW_COUNT:
        raise ConsensusError("consensus review IDs must be distinct")
    if len(set(systems)) != CONSENSUS_REVIEW_COUNT:
        raise ConsensusError(
            f"consensus requires {CONSENSUS_REVIEW_COUNT} distinct model-system IDs"
        )
    if len(set(sessions)) != CONSENSUS_REVIEW_COUNT:
        raise ConsensusError(
            f"consensus requires {CONSENSUS_REVIEW_COUNT} distinct session IDs"
        )

    candidates = report.get("lesson_candidates")
    if not isinstance(candidates, list):
        raise ConsensusError("lesson_candidates must be an array")
    no_new_lesson = report.get("no_new_lesson")
    if candidates and no_new_lesson:
        raise ConsensusError(
            "no_new_lesson must be empty when lesson_candidates are present"
        )
    if not candidates:
        if not isinstance(no_new_lesson, dict):
            raise ConsensusError(
                "an empty lesson_candidates list requires no_new_lesson"
            )
        if not str(no_new_lesson.get("reason") or "").strip():
            raise ConsensusError("no_new_lesson.reason is required")
        refs = no_new_lesson.get("evidence_refs")
        if not isinstance(refs, list) or not refs:
            raise ConsensusError("no_new_lesson.evidence_refs are required")
        for index, review in enumerate(reviews):
            if review.get("no_new_lesson_affirmed") is not True:
                raise ConsensusError(
                    f"review[{index}] must explicitly affirm no_new_lesson"
                )

    seen_candidate_ids: set[str] = set()
    normalized: list[dict[str, Any]] = []
    for index, raw in enumerate(candidates):
        if not isinstance(raw, dict):
            raise ConsensusError(f"lesson_candidates[{index}] must be an object")
        candidate_id = str(raw.get("candidate_id") or "").strip()
        lesson = str(raw.get("lesson") or "").strip()
        lesson_class = str(raw.get("lesson_class") or "").strip()
        if not candidate_id or not lesson or not lesson_class:
            raise ConsensusError(
                f"lesson_candidates[{index}] requires candidate_id, lesson, and lesson_class"
            )
        if candidate_id in seen_candidate_ids:
            raise ConsensusError(f"duplicate lesson candidate ID: {candidate_id}")
        seen_candidate_ids.add(candidate_id)
        if str(raw.get("polarity") or "pattern") != "pattern":
            raise ConsensusError(
                f"{candidate_id} must be a positive executable pattern"
            )
        evidence_refs = raw.get("evidence_refs")
        if not isinstance(evidence_refs, list) or not evidence_refs:
            raise ConsensusError(f"{candidate_id} requires direct evidence_refs")
        scope = raw.get("scope")
        if not isinstance(scope, dict) or not str(scope.get("repo") or "").strip():
            raise ConsensusError(f"{candidate_id} requires scope.repo")
        paths = scope.get("paths")
        if not isinstance(paths, list) or not paths:
            raise ConsensusError(f"{candidate_id} requires scope.paths")
        triggers = raw.get("triggers_on")
        if not isinstance(triggers, list) or not triggers:
            raise ConsensusError(f"{candidate_id} requires triggers_on")
        disposition = raw.get("disposition")
        if not isinstance(disposition, dict):
            raise ConsensusError(f"{candidate_id} requires disposition")
        kind = str(disposition.get("kind") or "").strip()
        related = sorted(
            {
                str(item).strip()
                for item in disposition.get("related_lesson_ids") or []
                if str(item).strip()
            }
        )
        note = str(disposition.get("note") or "").strip()
        if kind not in APPROVAL_DISPOSITIONS:
            raise ConsensusError(
                f"{candidate_id} disposition must be one of "
                f"{sorted(APPROVAL_DISPOSITIONS)}"
            )
        if not note:
            raise ConsensusError(f"{candidate_id} disposition.note is required")
        if kind == "new" and related:
            raise ConsensusError(
                f"{candidate_id} new disposition cannot name related lessons"
            )
        if kind != "new" and not related:
            raise ConsensusError(
                f"{candidate_id} {kind} disposition requires related lesson IDs"
            )
        normalized.append(
            {
                **raw,
                "candidate_id": candidate_id,
                "lesson": lesson,
                "lesson_class": lesson_class,
                "polarity": "pattern",
                "evidence_refs": [str(item) for item in evidence_refs],
                "scope": {
                    **scope,
                    "repo": str(scope["repo"]),
                    "paths": [str(item) for item in paths],
                },
                "triggers_on": [str(item) for item in triggers],
                "disposition": {
                    **disposition,
                    "kind": kind,
                    "related_lesson_ids": related,
                    "note": note,
                },
            }
        )
    return report, normalized


def _promote_consensus(
    config: CLLConfig,
    *,
    manifest_path: str,
    dry_run: bool = False,
    publisher: Publisher | None = None,
    mcp_url: str | None = None,
    token_env: str = DEFAULT_PUBLISHER_TOKEN_ENV,
) -> dict[str, Any]:
    manifest_file = Path(manifest_path).resolve()
    try:
        manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ConsensusError(f"consensus manifest is missing: {manifest_file}") from exc
    except json.JSONDecodeError as exc:
        raise ConsensusError(
            f"consensus manifest is malformed: {manifest_file}: {exc}"
        ) from exc
    if not isinstance(manifest, dict):
        raise ConsensusError("consensus manifest must be a JSON object")

    validate_frozen_manifest(manifest, manifest_file.parent)
    report, candidates = validate_consensus_manifest(manifest)
    sprint = str(report.get("sprint") or manifest.get("sprint") or "").strip()
    if not sprint:
        raise ConsensusError("consensus sprint is missing")
    evidence_digest = str(report["evidence_digest"])
    payload_digest = str(report["learning_payload_digest"])
    consensus_key_prefix = f"sprint-{sprint}:{evidence_digest}:"
    now = utc_now()
    policy = load_governance_policy(config)
    target_source = policy.gbrain_target_source_by_function[config.default_function]

    existing = load_lessons(config.data_root)
    by_id = {lesson.lesson_id: lesson for lesson in existing}
    by_consensus_key = {
        str(lesson.provenance.get("consensus_key")): lesson
        for lesson in existing
        if isinstance(lesson.provenance, dict)
        and lesson.provenance.get("consensus_key")
    }
    next_number = _next_lesson_number(existing)
    added: list[Lesson] = []
    reused: list[Lesson] = []

    systems = sorted(
        str(review["model_system_id"]) for review in report.get("reviews", [])
    )
    for candidate in candidates:
        candidate_id = str(candidate["candidate_id"])
        consensus_key = consensus_key_prefix + candidate_id
        candidate_hash = sha256_value(candidate)
        prior = by_consensus_key.get(consensus_key)
        if prior:
            if prior.provenance.get("candidate_hash") != candidate_hash:
                raise ConsensusError(
                    f"{candidate_id} was already promoted with different content"
                )
            reused.append(prior)
            continue

        disposition = candidate["disposition"]
        related = list(disposition["related_lesson_ids"])
        missing = sorted(set(related) - set(by_id))
        if missing:
            raise ConsensusError(
                f"{candidate_id} related lessons not found: {', '.join(missing)}"
            )
        if any(by_id[item].tenant_id != config.tenant_id or by_id[item].function != config.default_function for item in related):
            raise ConsensusError('related lessons must belong to this tenant and function')
        lesson_id = f"lesson_{next_number:04d}"
        next_number += 1
        kind = str(disposition["kind"])
        approved = kind in {"new", "scope_split", "supersedes"}
        lesson = Lesson(
            schema_version=SCHEMA_VERSION,
            lesson_id=lesson_id,
            lesson=str(candidate["lesson"]),
            lesson_class=str(candidate["lesson_class"]),
            polarity="pattern",
            evidence=list(candidate["evidence_refs"]),
            scope=dict(candidate["scope"]),
            triggers_on=list(candidate["triggers_on"]),
            status=(
                "approved"
                if approved
                else "rejected"
                if kind == "duplicate"
                else "proposed"
            ),
            confidence=float(candidate.get("confidence") or 0.75),
            last_seen=now,
            expires_at=candidate.get("expires_at"),
            suppressed=not approved,
            supersedes=related if kind == "supersedes" else [],
            approval_disposition=kind,
            related_lessons=related,
            approval={
                "approved_by": CONSENSUS_POLICY,
                "recorded_at": now,
                "note": str(disposition["note"]),
                "model_system_ids": systems,
                "evidence_digest": evidence_digest,
                "learning_payload_digest": payload_digest,
            },
            tenant_id=config.tenant_id,
            function=config.default_function,
            sensitivity=config.default_sensitivity,
            permitted_uses=["retrieval"],
            outcome_link=(
                f"packet:sprint-{sprint}:learning-closeout:{candidate_id}"
            ),
            provenance={
                "source": "cll",
                "author": "multi-model-consensus",
                "method": CONSENSUS_POLICY,
                "consensus_key": consensus_key,
                "candidate_id": candidate_id,
                "candidate_hash": candidate_hash,
                "manifest": str(manifest_file),
            },
        )
        added.append(lesson)
        by_id[lesson_id] = lesson

    projected = [*existing, *added]
    lifecycle = lesson_lifecycle(projected)
    if not lifecycle["ok"]:
        raise ConsensusError(
            "consensus promotion would violate lesson lifecycle: "
            + "; ".join(lifecycle["issues"][:5])
        )

    approved_ids = sorted(
        lesson.lesson_id
        for lesson in [*added, *reused]
        if lesson.status == "approved"
        and not lesson.suppressed
        and lesson.lesson_id in set(lifecycle["current_lesson_ids"])
    )
    receipt_path = (
        Path(config.data_root)
        / "consensus"
        / f"sprint-{_slug(sprint)}-{evidence_digest.removeprefix('sha256:')[:16]}-{payload_digest.removeprefix('sha256:')[:16]}.json"
    )
    result: dict[str, Any] = {
        "schema_version": 1,
        "consensus_policy": CONSENSUS_POLICY,
        "status": "DRY_RUN" if dry_run else "PENDING_PUBLICATION",
        "sprint": sprint,
        "work_order_ids": report.get("work_order_ids", []),
        "evidence_digest": evidence_digest,
        "learning_payload_digest": payload_digest,
        "manifest": str(manifest_file),
        "receipt": str(receipt_path),
        "review_count": CONSENSUS_REVIEW_COUNT,
        "model_system_ids": systems,
        "candidate_count": len(candidates),
        "added_lesson_ids": sorted(lesson.lesson_id for lesson in added),
        "reused_lesson_ids": sorted(lesson.lesson_id for lesson in reused),
        "approved_current_lesson_ids": approved_ids,
        "gbrain_source": target_source,
        "gbrain_readbacks": [],
        "errors": ["unresolved lesson conflicts"] if any(c["disposition"]["kind"] == "conflicts" for c in candidates) else [],
    }
    if dry_run:
        return result

    lessons_path = Path(config.data_root, "lessons", "lessons.jsonl")
    write_jsonl(
        lessons_path,
        [
            lesson.to_dict()
            for lesson in sorted(projected, key=lambda item: item.lesson_id)
        ],
    )

    if not approved_ids:
        result["status"] = "BLOCKED" if result["errors"] else "NO_NEW_CURRENT_LESSONS"
        result["recorded_at"] = utc_now()
        save_json_state(str(receipt_path), result)
        return result

    save_json_state(str(receipt_path), result)
    expected_publisher = publisher_identity_for_source(policy, target_source)
    active_publisher = publisher or _publisher_from_env(
        expected_publisher,
        mcp_url=mcp_url,
        token_env=token_env,
    )
    active_publisher.verify_identity(expected_publisher)

    pages, refused = build_publish_pages(config, kind="lessons")
    page_by_id = {page.item_id: page for page in pages}
    refused_ids = {
        str(item.get("item_id") or "")
        for item in refused
        if isinstance(item, dict)
    }
    for lesson_id in approved_ids:
        if lesson_id in refused_ids or lesson_id not in page_by_id:
            result["errors"].append(
                f"{lesson_id} was refused by governed CLL publication"
            )
            continue
        publish_result = publish(
            config,
            kind="lessons",
            item_id=lesson_id,
            publisher=active_publisher,
            mcp_url=mcp_url,
            token_env=token_env,
        )
        if publish_result.get("errors"):
            result["errors"].extend(str(item) for item in publish_result["errors"])
            continue
        page = page_by_id[lesson_id]
        try:
            remote = active_publisher.get_page(page.slug)
        except Exception as exc:
            result["errors"].append(f"readback failed for {page.slug}")
            continue
        frontmatter = (
            remote.get("frontmatter")
            if isinstance(remote.get("frontmatter"), dict)
            else {}
        )
        expected_body = page.content.split('\n---\n', 1)[-1].strip()
        body_matches = remote.get('content') == page.content or (
            isinstance(remote.get('body'), str) and remote['body'].strip() == expected_body)
        if (
            not body_matches
            or str(remote.get("source_id") or "") != page.target_source
            or str(remote.get("slug") or "") != page.slug
            or str(frontmatter.get("cll_item_id") or "") != lesson_id
            or str(frontmatter.get("source_record_hash") or "")
            != _record_hash(page.record)
        ):
            result["errors"].append(
                f"readback {page.slug} did not match the governed lesson record"
            )
            continue
        result["gbrain_readbacks"].append(
            {
                "lesson_id": lesson_id,
                "slug": page.slug,
                "source_id": page.target_source,
                "source_record_hash": _record_hash(page.record),
            }
        )

    # Retract only lineage changed by this frozen payload, not unrelated functions.
    retired = {target for lesson in [*added, *reused] for target in lesson.supersedes}
    for target in sorted(retired):
        reconciliation = publish(config, kind="lessons", retract=target,
                                 publisher=active_publisher, mcp_url=mcp_url, token_env=token_env)
        result["errors"].extend(reconciliation.get("errors", []))
    result["recorded_at"] = utc_now()
    result["status"] = "PUBLISHED" if not result["errors"] else "BLOCKED"
    save_json_state(str(receipt_path), result)
    return result


def _next_lesson_number(lessons: list[Lesson]) -> int:
    highest = 0
    for lesson in lessons:
        suffix = lesson.lesson_id.rsplit("_", 1)[-1]
        if suffix.isdigit():
            highest = max(highest, int(suffix))
    return highest + 1


def _record_hash(record: dict[str, Any]) -> str:
    return hashlib.sha256(canonical_json(record)).hexdigest()


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-") or "unknown"


def promote_consensus(config: CLLConfig, **kwargs) -> dict[str, Any]:
    """Serialize promotion/retry so concurrent runners cannot lose lessons."""
    with store_lock(config.data_root):
        return _promote_consensus(config, **kwargs)


def validate_frozen_manifest(manifest: dict[str, Any], base: Path) -> None:
    """Hash real evidence, not a digest asserted by a reviewer."""
    report = manifest.get('learning_closeout', {})
    files = manifest.get('evidence_files')
    if not isinstance(files, dict) or not files:
        raise ConsensusError('non-empty evidence_files mapping is required')
    for name, digest in files.items():
        path = (base / name).resolve()
        if not path.is_relative_to(base.resolve()) or not path.is_file():
            raise ConsensusError('evidence must be a file within the manifest directory')
        actual = 'sha256:' + hashlib.sha256(path.read_bytes()).hexdigest()
        if actual != digest:
            raise ConsensusError('frozen evidence changed; repeat all reviews')
    if sha256_value(files) != report.get('evidence_digest'):
        raise ConsensusError('evidence digest does not match frozen files')
    for review in report.get('reviews', []):
        if not set(review.get('evidence_refs', [])).issubset(files):
            raise ConsensusError('review evidence_refs must name frozen evidence files')
    no_new = report.get('no_new_lesson') or {}
    if not set(no_new.get('evidence_refs', [])).issubset(files):
        raise ConsensusError('no_new_lesson evidence_refs must name frozen evidence files')
    for candidate in report.get('lesson_candidates', []):
        if not set(candidate.get('evidence_refs', [])).issubset(files):
            raise ConsensusError('candidate evidence_refs must name frozen evidence files')


def freeze_manifest(path: str) -> dict[str, Any]:
    """Freeze an operator-prepared draft and invalidate any existing reviews."""
    target = Path(path).resolve()
    manifest = json.loads(target.read_text())
    files = manifest.get('evidence_files')
    if not isinstance(files, dict) or not files:
        raise ConsensusError('evidence_files mapping is required')
    for name in files:
        evidence = (target.parent / name).resolve()
        if not evidence.is_relative_to(target.parent) or not evidence.is_file():
            raise ConsensusError('evidence must be a file within the manifest directory')
        files[name] = 'sha256:' + hashlib.sha256(evidence.read_bytes()).hexdigest()
    report = manifest['learning_closeout']
    report['evidence_digest'] = sha256_value(files)
    report['learning_payload_digest'] = sha256_value(learning_payload(report))
    report['reviews'] = []
    save_json_state(str(target), manifest)
    return {'status': 'FROZEN_PENDING_REVIEWS', 'evidence_digest': report['evidence_digest'],
            'learning_payload_digest': report['learning_payload_digest']}
