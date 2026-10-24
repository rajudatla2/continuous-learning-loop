from __future__ import annotations

import hashlib
import json
import re
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol
from urllib import request
from urllib.error import HTTPError, URLError

from cll.governance import (
    GovernanceError,
    check_publish_allowed,
    load_governance_policy,
    publisher_identity_for_source,
    validate_governance_policy,
)
from cll.models import CIP_SCHEMA_VERSION, SCHEMA_VERSION, CLLConfig, utc_now, validate_envelope
from cll.store import lesson_lifecycle, load_all_jsonl, load_json_state, load_lessons, save_json_state


MANIFEST_SCHEMA_VERSION = 1
DEFAULT_PUBLISHER_TOKEN_ENV = "GBRAIN_REMOTE_TOKEN_CIP_PUBLISHER"
DEFAULT_MCP_URL_ENV = "GBRAIN_MCP_URL"
PUBLISH_KINDS = frozenset({"all", "lessons", "closeouts", "scorecards"})


class PublishError(RuntimeError):
    pass


class Publisher(Protocol):
    def verify_identity(self, expected_client_name: str) -> dict[str, Any]:
        ...

    def put_page(self, slug: str, content: str) -> None:
        ...

    def get_page(self, slug: str) -> dict[str, Any]:
        ...

    def delete_page(self, slug: str) -> None:
        ...


@dataclass(frozen=True)
class PublishPage:
    key: str
    item_id: str
    kind: str
    slug: str
    target_source: str
    content: str
    content_hash: str
    record: dict[str, Any]


class McpHttpPublisher:
    def __init__(self, *, url: str, token: str) -> None:
        self.url = url
        self.token = token
        self._request_id = 0
        self.identity = {}

    def verify_identity(self, expected_client_name: str) -> dict[str, Any]:
        identity = self._call_tool("whoami", {})
        client_name = identity.get("actor_id") or identity.get("client_name")
        if client_name != expected_client_name:
            raise PublishError(
                f"MCP client must be {expected_client_name!r}, got {client_name!r}"
            )
        scopes = set(identity.get("scopes") or [])
        if "write" not in scopes:
            raise PublishError(f"MCP client {client_name!r} does not have write scope")
        self.identity = identity
        return identity

    def put_page(self, slug: str, content: str) -> None:
        self._call_tool("put_page", {"slug": slug, "content": content})

    def get_page(self, slug: str) -> dict[str, Any]:
        return self._call_tool("get_page", {"slug": slug})

    def delete_page(self, slug: str) -> None:
        self._call_tool("delete_page", {"slug": slug})

    def _call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        result = self._rpc(
            "tools/call",
            {
                "name": name,
                "arguments": arguments,
            },
        )
        if result.get("isError"):
            raise PublishError("MCP tool rejected the operation")
        content = result.get("content") or []
        if content and isinstance(content, list):
            first = content[0]
            if isinstance(first, dict) and first.get("type") == "text":
                text = str(first.get("text") or "")
                try:
                    parsed = json.loads(text)
                    return parsed if isinstance(parsed, dict) else {"value": parsed}
                except json.JSONDecodeError:
                    return {"text": text}
        return result if isinstance(result, dict) else {"value": result}

    def _rpc(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        self._request_id += 1
        payload = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": self._request_id,
                "method": method,
                "params": params,
            }
        ).encode("utf-8")
        req = request.Request(
            self.url,
            data=payload,
            method="POST",
            headers={
                **({"Authorization": f"Bearer {self.token}"} if self.token else {}),
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
            },
        )
        try:
            with request.build_opener(request.ProxyHandler({}), _NoRedirect()).open(req, timeout=30) as response:
                raw = response.read().decode("utf-8")
        except HTTPError as exc:
            raise PublishError(f"MCP HTTP {exc.code} calling {method}") from exc
        except URLError as exc:
            raise PublishError(f"MCP connection failed calling {method}: {exc}") from exc
        message = _parse_mcp_response(raw)
        if "error" in message:
            raise PublishError(f"MCP {method} failed: {message['error']}")
        result = message.get("result", {})
        return result if isinstance(result, dict) else {"value": result}


def publish(
    config: CLLConfig,
    *,
    dry_run: bool = False,
    kind: str = "all",
    limit: int | None = None,
    item_id: str | None = None,
    retract: str | None = None,
    manifest_path: str | None = None,
    scorecard_suite: str | None = None,
    publisher: Publisher | None = None,
    mcp_url: str | None = None,
    token_env: str = DEFAULT_PUBLISHER_TOKEN_ENV,
) -> dict[str, Any]:
    if kind not in PUBLISH_KINDS:
        raise ValueError(f"kind must be one of {sorted(PUBLISH_KINDS)}")
    if scorecard_suite and kind != "scorecards":
        raise ValueError("--suite is only valid with kind='scorecards'")

    policy = load_governance_policy(config)
    policy_issues = validate_governance_policy(policy, config)
    if policy_issues:
        raise GovernanceError("; ".join(policy_issues))

    manifest_file = Path(manifest_path or _default_manifest_path(config))
    manifest = _load_manifest(manifest_file)

    if retract:
        result = _retract_one(
            manifest=manifest,
            manifest_file=manifest_file,
            item_id=retract,
            dry_run=dry_run,
            publisher=publisher,
            policy=policy,
            mcp_url=mcp_url,
            token_env=token_env,
        )
        return result

    pages, refused = build_publish_pages(config, kind=kind, scorecard_suite=scorecard_suite)
    if item_id:
        pages = [page for page in pages if _matches_item_filter(page, item_id)]
    if limit is not None:
        pages = pages[: max(0, limit)]

    active_keys = {page.key for page in pages}
    planned_writes = [
        page
        for page in pages
        if manifest["items"].get(page.key, {}).get("content_hash") != page.content_hash
        or manifest["items"].get(page.key, {}).get("status") != "published"
    ]
    unchanged = len(pages) - len(planned_writes)
    planned_retractions: list[tuple[str, dict[str, Any]]] = []
    if limit is None and item_id is None:
        planned_retractions = [
            (key, item)
            for key, item in sorted(manifest["items"].items())
            if item.get("status") == "published"
            and item.get("kind") in _selected_manifest_kinds(kind)
            and key not in active_keys
        ]

    result: dict[str, Any] = {
        "dry_run": dry_run,
        "publisher_identity": policy.publisher_identity,
        "publisher_identities_by_source": {
            source: publisher_identity_for_source(policy, source)
            for source in sorted({page.target_source for page in pages})
        },
        "target_sources": sorted({page.target_source for page in pages}),
        "manifest": str(manifest_file),
        "candidates": len(pages),
        "to_write": len(planned_writes),
        "unchanged": unchanged,
        "to_retract": len(planned_retractions),
        "written": 0,
        "retracted": 0,
        "refused": refused,
        "errors": [],
        "writes": [_summarize_page(page) for page in planned_writes],
        "retractions": [_summarize_manifest_item(key, item) for key, item in planned_retractions],
    }
    if dry_run:
        return result

    publishers: dict[str, Publisher] = {}

    for page in planned_writes:
        expected_publisher = publisher_identity_for_source(policy, page.target_source)
        active_publisher = _publisher_for_identity(
            expected_publisher,
            publisher=publisher,
            publishers=publishers,
            mcp_url=mcp_url,
            token_env=token_env,
        )
        try:
            _verify_source(active_publisher, page.target_source)
            active_publisher.put_page(page.slug, page.content)
        except Exception as exc:  # pragma: no cover - real transport failure shape varies.
            result["errors"].append(f"put {page.slug}: {exc}")
            continue
        manifest["items"][page.key] = {
            "item_id": page.item_id,
            "kind": page.kind,
            "slug": page.slug,
            "target_source": page.target_source,
            "content_hash": page.content_hash,
            "status": "published",
            "published_at": utc_now(),
        }
        result["written"] += 1

    for key, item in planned_retractions:
        slug = str(item.get("slug") or "")
        target_source = str(item.get("target_source") or "")
        expected_publisher = publisher_identity_for_source(policy, target_source)
        active_publisher = _publisher_for_identity(
            expected_publisher,
            publisher=publisher,
            publishers=publishers,
            mcp_url=mcp_url,
            token_env=token_env,
        )
        try:
            _verify_source(active_publisher, target_source)
            active_publisher.delete_page(slug)
        except Exception as exc:  # pragma: no cover - real transport failure shape varies.
            result["errors"].append(f"delete {slug}: {exc}")
            continue
        item["status"] = "retracted"
        item["retracted_at"] = utc_now()
        result["retracted"] += 1

    manifest["updated_at"] = utc_now()
    _save_manifest(manifest_file, manifest)
    return result


def build_publish_pages(
    config: CLLConfig,
    *,
    kind: str = "all",
    scorecard_suite: str | None = None,
) -> tuple[list[PublishPage], list[dict[str, Any]]]:
    return _build_publish_pages(config, kind=kind, scorecard_suite=scorecard_suite)


def _build_publish_pages(
    config: CLLConfig,
    *,
    kind: str = "all",
    scorecard_suite: str | None = None,
) -> tuple[list[PublishPage], list[dict[str, Any]]]:
    policy = load_governance_policy(config)
    pages: list[PublishPage] = []
    refused: list[dict[str, Any]] = []
    if kind in {"all", "lessons"}:
        lessons = load_lessons(config.data_root)
        lifecycle = lesson_lifecycle(lessons)
        if not lifecycle['ok']:
            raise PublishError('invalid lesson lifecycle: ' + '; '.join(lifecycle['issues']))
        for lesson in lessons:
            if lesson.lesson_id not in lifecycle['current_lesson_ids']:
                continue
            record = lesson.to_dict()
            if not _active_lesson(record):
                continue
            issues = validate_envelope(record, expected_type="lesson") + check_publish_allowed(policy, record)
            if issues:
                refused.append({"item_id": lesson.lesson_id, "kind": "lesson", "issues": issues})
                continue
            pages.append(_lesson_page(policy, record))
    if kind in {"all", "closeouts"}:
        closeout_records: list[dict[str, Any]] = []
        for record in load_all_jsonl(Path(config.data_root, "verdicts")):
            if not _publishable_closeout(record):
                continue
            issues = validate_envelope(record, expected_type="verdict") + check_publish_allowed(policy, record)
            if issues:
                refused.append({"item_id": _closeout_item_id(record), "kind": "closeout", "issues": issues})
                continue
            closeout_records.append(record)
        for record in _aggregate_closeout_records(closeout_records):
            pages.append(_closeout_page(policy, record))
    if kind in {"all", "scorecards"}:
        for record in _load_scorecard_records(config, suite=scorecard_suite):
            issues = validate_envelope(record, expected_type="eval") + check_publish_allowed(policy, record)
            if issues:
                refused.append({"item_id": str(record.get("scorecard_id") or ""), "kind": "scorecard", "issues": issues})
                continue
            pages.append(_scorecard_page(policy, record))
    pages.sort(key=lambda page: (page.kind, page.item_id))
    return pages, refused


def _lesson_page(policy: Any, record: dict[str, Any]) -> PublishPage:
    item_id = str(record["lesson_id"])
    target_source = policy.gbrain_target_source_by_function[str(record["function"])]
    slug = "lessons/cll-{id}-{summary}".format(
        id=_slugify(item_id),
        summary=_slugify(str(record.get("lesson") or ""))[:64],
    ).rstrip("-")
    content = _render_lesson_page(record, target_source=target_source)
    return PublishPage(
        key=f"lesson:{item_id}",
        item_id=item_id,
        kind="lesson",
        slug=slug,
        target_source=target_source,
        content=content,
        content_hash=_content_hash(content),
        record=record,
    )


def _closeout_page(policy: Any, record: dict[str, Any]) -> PublishPage:
    item_id = _closeout_item_id(record)
    target_source = policy.gbrain_target_source_by_function[str(record["function"])]
    slug = "closeouts/cll-{anchor}".format(anchor=_slugify(str(record.get("outcome_link") or item_id)))
    content = _render_closeout_page(record, target_source=target_source)
    return PublishPage(
        key=f"closeout:{item_id}",
        item_id=item_id,
        kind="closeout",
        slug=slug,
        target_source=target_source,
        content=content,
        content_hash=_content_hash(content),
        record=record,
    )


def _aggregate_closeout_records(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    groups: dict[str, list[dict[str, Any]]] = {}
    for record in records:
        groups.setdefault(_closeout_item_id(record), []).append(record)

    aggregated: list[dict[str, Any]] = []
    for item_id, rows in groups.items():
        unique_rows = _unique_closeout_rows(rows)
        if len(unique_rows) == 1:
            aggregated.append(unique_rows[0])
            continue

        base = dict(unique_rows[0])
        base["ac"] = "closeout"
        base["run_id"] = ", ".join(_dedupe_strings(row.get("run_id") for row in unique_rows))
        base["uat_verdict"] = _aggregate_closeout_verdict(unique_rows)
        base["failure_cause"] = ", ".join(
            cause
            for cause in _dedupe_strings(row.get("failure_cause") for row in unique_rows)
            if cause != "unknown"
        ) or "unknown"
        base["finding"] = f"Aggregated closeout for {len(unique_rows)} verdict rows sharing {item_id}."
        base["delivered"] = base["finding"]
        base["paths"] = _dedupe_paths(unique_rows)
        base["closeout_rows"] = [_closeout_row_summary(row) for row in unique_rows]
        aggregated.append(base)
    return aggregated


def _unique_closeout_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    result: list[dict[str, Any]] = []
    for row in rows:
        key = json.dumps(
            {
                "story": row.get("story"),
                "ac": row.get("ac"),
                "run_id": row.get("run_id"),
                "uat_verdict": row.get("uat_verdict"),
                "failure_cause": row.get("failure_cause"),
                "finding": row.get("finding"),
                "delivered": row.get("delivered"),
            },
            sort_keys=True,
            ensure_ascii=True,
        )
        if key in seen:
            continue
        seen.add(key)
        result.append(row)
    return result


def _aggregate_closeout_verdict(rows: list[dict[str, Any]]) -> str:
    verdicts = {str(row.get("uat_verdict") or "").lower() for row in rows}
    if "fail" in verdicts:
        return "fail"
    if "pass" in verdicts:
        return "pass"
    return "unknown"


def _closeout_row_summary(row: dict[str, Any]) -> dict[str, str]:
    return {
        "ac": str(row.get("ac") or ""),
        "verdict": str(row.get("uat_verdict") or ""),
        "failure_cause": str(row.get("failure_cause") or ""),
        "finding": str(row.get("finding") or row.get("delivered") or ""),
        "source_file": str(row.get("source_file") or ""),
    }


def _dedupe_strings(values: Any) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        item = str(value or "").strip()
        if not item or item in seen:
            continue
        seen.add(item)
        result.append(item)
    return result


def _dedupe_paths(rows: list[dict[str, Any]]) -> list[str]:
    paths: list[str] = []
    for row in rows:
        for path in row.get("paths") or []:
            paths.append(str(path))
    return _dedupe_strings(paths)


def _scorecard_page(policy: Any, record: dict[str, Any]) -> PublishPage:
    item_id = str(record["scorecard_id"])
    target_source = policy.gbrain_target_source_by_function[str(record["function"])]
    slug = "evals/cll-{suite}-scorecard".format(suite=_slugify(item_id))
    content = _render_scorecard_page(record, target_source=target_source)
    return PublishPage(
        key=f"scorecard:{item_id}",
        item_id=item_id,
        kind="scorecard",
        slug=slug,
        target_source=target_source,
        content=content,
        content_hash=_content_hash(content),
        record=record,
    )


def _render_lesson_page(record: dict[str, Any], *, target_source: str) -> str:
    title = f"CLL Lesson {record['lesson_id']}"
    frontmatter = _frontmatter(record, target_source=target_source, cll_kind="lesson")
    body = [
        f"# {title}",
        "",
        str(record.get("lesson") or "").strip(),
        "",
        "## Classification",
        "",
        f"- Lesson class: `{record.get('lesson_class', 'general')}`",
        f"- Polarity: `{record.get('polarity', 'pattern')}`",
        f"- Confidence: `{record.get('confidence', '')}`",
        f"- Status: `{record.get('status', '')}`",
        "",
        "## Scope",
        "",
        "```json",
        json.dumps(record.get("scope") or {}, indent=2, ensure_ascii=True),
        "```",
        "",
        "## Triggers",
        "",
        ", ".join(f"`{item}`" for item in record.get("triggers_on") or []) or "_None_",
        "",
        "## Evidence",
        "",
    ]
    evidence = record.get("evidence") or []
    body.extend(f"- `{item}`" for item in evidence)
    if not evidence:
        body.append("_None_")
    return frontmatter + "\n".join(body).rstrip() + "\n"


def _render_scorecard_page(record: dict[str, Any], *, target_source: str) -> str:
    scorecard = record.get("scorecard") or {}
    metrics = scorecard.get("metrics") or {}
    title = f"CLL Eval Replay Scorecard: {record.get('scorecard_id')}"
    frontmatter = _frontmatter(record, target_source=target_source, cll_kind="scorecard")
    body = [
        f"# {title}",
        "",
        "Deterministic CLL eval-replay scorecard published through `cll publish`.",
        "",
        str(scorecard.get("note") or "").strip(),
        "",
        "## Metrics",
        "",
    ]
    for key in sorted(metrics):
        body.append(f"- {key}: `{metrics[key]}`")
    if not metrics:
        body.append("_No metrics captured._")
    body.extend(
        [
            "",
            "## Takes Claims",
            "",
        ]
    )
    claims = scorecard.get("takes_claims") or []
    for claim in claims:
        body.append(
            "- `{kind}` by `{who}` weight `{weight}`: {claim}".format(
                kind=claim.get("kind", ""),
                who=claim.get("who", ""),
                weight=claim.get("weight", ""),
                claim=claim.get("claim", ""),
            )
        )
    if not claims:
        body.append("_None_")
    body.extend(
        [
            "",
            "## Source",
            "",
            f"- Suite: `{record.get('scorecard_id', '')}`",
            f"- Scorecard created: `{scorecard.get('created_at', '')}`",
            f"- Outcome anchor: `{record.get('outcome_link', '')}`",
            "",
            str(scorecard.get("note") or "").strip(),
        ]
    )
    return frontmatter + "\n".join(body).rstrip() + "\n"


def _render_closeout_page(record: dict[str, Any], *, target_source: str) -> str:
    title = "CLL Closeout {story} {ac}".format(
        story=record.get("story") or "unknown-story",
        ac=record.get("ac") or "unknown-ac",
    )
    frontmatter = _frontmatter(record, target_source=target_source, cll_kind="closeout")
    body = [
        f"# {title}",
        "",
        f"- Verdict: `{record.get('uat_verdict', '')}`",
        f"- Failure cause: `{record.get('failure_cause', '')}`",
        f"- Run: `{record.get('run_id', '')}`",
        f"- Service: `{record.get('service', '')}`",
        "",
        "## Finding",
        "",
        str(record.get("finding") or record.get("delivered") or "").strip() or "_No finding text captured._",
        "",
        "## Paths",
        "",
    ]
    paths = record.get("paths") or []
    body.extend(f"- `{item}`" for item in paths)
    if not paths:
        body.append("_None_")
    closeout_rows = record.get("closeout_rows") or []
    if closeout_rows:
        body.extend(
            [
                "",
                "## Verdict Rows",
                "",
                "| AC | Verdict | Failure Cause | Finding |",
                "|---|---|---|---|",
            ]
        )
        for row in closeout_rows:
            body.append(
                "| {ac} | {verdict} | {failure_cause} | {finding} |".format(
                    ac=_table_cell(row.get("ac")),
                    verdict=_table_cell(row.get("verdict")),
                    failure_cause=_table_cell(row.get("failure_cause")),
                    finding=_table_cell(row.get("finding")),
                )
            )
    return frontmatter + "\n".join(body).rstrip() + "\n"


def _frontmatter(record: dict[str, Any], *, target_source: str, cll_kind: str) -> str:
    envelope_keys = [
        "cip_schema_version",
        "tenant_id",
        "function",
        "type",
        "sensitivity",
        "permitted_uses",
        "outcome_link",
        "provenance",
    ]
    data: dict[str, Any] = {
        "title": _page_title(record, cll_kind),
        "cll_kind": cll_kind,
        "cll_item_id": record.get("lesson_id") or record.get("scorecard_id") or _closeout_item_id(record),
        "target_source": target_source,
        "source_record_hash": _record_hash(record),
        "published_by": "cll publish",
    }
    for key in envelope_keys:
        data[key] = record.get(key)
    lines = ["---"]
    lines.extend(f"{key}: {_yaml_scalar(value)}" for key, value in data.items())
    lines.append("---")
    return "\n".join(lines) + "\n"


def _page_title(record: dict[str, Any], cll_kind: str) -> str:
    if cll_kind == "lesson":
        return f"CLL Lesson {record.get('lesson_id')}"
    if cll_kind == "scorecard":
        return f"CLL Eval Replay Scorecard {record.get('scorecard_id')}"
    return "CLL Closeout {story} {ac}".format(
        story=record.get("story") or "unknown-story",
        ac=record.get("ac") or "unknown-ac",
    )


def _active_lesson(record: dict[str, Any]) -> bool:
    if record.get("status") != "approved":
        return False
    if record.get("suppressed"):
        return False
    if record.get("supersedes"):
        # Superseding records can publish; superseded records retract via manifest
        # when their own status/suppression changes.
        pass
    expires_at = record.get("expires_at")
    if expires_at:
        try:
            normalized = str(expires_at).replace("Z", "+00:00")
            return datetime.fromisoformat(normalized) > datetime.now(timezone.utc)
        except ValueError:
            return False
    return True


def _publishable_closeout(record: dict[str, Any]) -> bool:
    return str(record.get("uat_verdict") or "").lower() in {"pass", "fail"} and bool(record.get("outcome_link"))


def _closeout_item_id(record: dict[str, Any]) -> str:
    outcome = str(record.get("outcome_link") or "")
    if outcome:
        return outcome
    return "{story}:{ac}:{run_id}".format(
        story=record.get("story") or "unknown-story",
        ac=record.get("ac") or "unknown-ac",
        run_id=record.get("run_id") or "unknown-run",
    )


def _load_scorecard_records(config: CLLConfig, *, suite: str | None = None) -> list[dict[str, Any]]:
    evals_dir = Path(config.data_root, "evals")
    if suite:
        paths = [evals_dir / f"{suite}-scorecard.json"]
    else:
        paths = sorted(evals_dir.glob("*-scorecard.json"))
    records: list[dict[str, Any]] = []
    for path in paths:
        if not path.exists():
            continue
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            continue
        suite_name = str(payload.get("suite") or path.name.removesuffix("-scorecard.json"))
        function = str(payload.get("function") or config.default_function)
        records.append(
            {
                "schema_version": SCHEMA_VERSION,
                "cip_schema_version": CIP_SCHEMA_VERSION,
                "tenant_id": config.tenant_id,
                "function": function,
                "type": "eval",
                "sensitivity": str(payload.get("sensitivity") or config.default_sensitivity),
                "permitted_uses": ["retrieval", "eval"],
                "outcome_link": f"packet:eval-suite:{_slugify(suite_name)}:scorecard",
                "provenance": {"source": "cll", "author": "eval-replay", "method": "scorecard"},
                "scorecard_id": suite_name,
                "scorecard_path": str(path),
                "scorecard": payload,
            }
        )
    return records


def _default_manifest_path(config: CLLConfig) -> str:
    return str(Path(config.data_root, "publish-manifest.json"))


def _load_manifest(path: Path) -> dict[str, Any]:
    state = load_json_state(str(path))
    if not state:
        state = {"schema_version": MANIFEST_SCHEMA_VERSION, "items": {}}
    state.setdefault("schema_version", MANIFEST_SCHEMA_VERSION)
    state.setdefault("items", {})
    return state


def _save_manifest(path: Path, manifest: dict[str, Any]) -> None:
    save_json_state(str(path), manifest)


def _retract_one(
    *,
    manifest: dict[str, Any],
    manifest_file: Path,
    item_id: str,
    dry_run: bool,
    publisher: Publisher | None,
    policy: Any,
    mcp_url: str | None,
    token_env: str,
) -> dict[str, Any]:
    matches = [
        (key, item)
        for key, item in manifest["items"].items()
        if item.get("item_id") == item_id or key == item_id or item.get("slug") == item_id
    ]
    result = {
        "dry_run": dry_run,
        "publisher_identity": policy.publisher_identity,
        "publisher_identities_by_source": {
            str(item.get("target_source") or ""): publisher_identity_for_source(
                policy, str(item.get("target_source") or "")
            )
            for _, item in matches
        },
        "manifest": str(manifest_file),
        "requested_retract": item_id,
        "to_retract": len(matches),
        "retracted": 0,
        "errors": [],
        "retractions": [_summarize_manifest_item(key, item) for key, item in matches],
    }
    if dry_run or not matches:
        return result
    publishers: dict[str, Publisher] = {}
    for key, item in matches:
        slug = str(item.get("slug") or "")
        target_source = str(item.get("target_source") or "")
        expected_publisher = publisher_identity_for_source(policy, target_source)
        active_publisher = _publisher_for_identity(
            expected_publisher,
            publisher=publisher,
            publishers=publishers,
            mcp_url=mcp_url,
            token_env=token_env,
        )
        try:
            _verify_source(active_publisher, target_source)
            active_publisher.delete_page(slug)
        except Exception as exc:  # pragma: no cover - real transport failure shape varies.
            result["errors"].append(f"delete {slug}: {exc}")
            continue
        item["status"] = "retracted"
        item["retracted_at"] = utc_now()
        result["retracted"] += 1
    manifest["updated_at"] = utc_now()
    _save_manifest(manifest_file, manifest)
    return result


def _publisher_for_identity(
    expected_client_name: str,
    *,
    publisher: Publisher | None,
    publishers: dict[str, Publisher],
    mcp_url: str | None,
    token_env: str,
) -> Publisher:
    if expected_client_name not in publishers:
        active_publisher = publisher or _publisher_from_env(
            expected_client_name,
            mcp_url=mcp_url,
            token_env=token_env,
        )
        active_publisher.verify_identity(expected_client_name)
        publishers[expected_client_name] = active_publisher
    return publishers[expected_client_name]


def _publisher_from_env(expected_client_name: str, *, mcp_url: str | None, token_env: str) -> McpHttpPublisher:
    identity_url_env = "GBRAIN_MCP_URL_" + re.sub(r"[^A-Za-z0-9_]", "_", expected_client_name).strip("_")
    endpoint = (mcp_url or os.environ.get(identity_url_env) or os.environ.get(DEFAULT_MCP_URL_ENV, "")).strip()
    from urllib.parse import urlsplit
    parsed = urlsplit(endpoint)
    if parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "::1"} and parsed.path == "/mcp" and not parsed.username and not parsed.query and not parsed.fragment:
        return McpHttpPublisher(url=endpoint, token="")
    if parsed.scheme != "https" or parsed.username or parsed.query or parsed.fragment:
        raise PublishError("publisher requires an HTTPS endpoint or a dedicated loopback /mcp proxy")
    token = ""
    checked_envs: list[str] = []
    identity_token_env = _publisher_token_env(expected_client_name)
    if token_env == DEFAULT_PUBLISHER_TOKEN_ENV and identity_token_env != token_env:
        checked_envs.append(identity_token_env)
        token = os.environ.get(identity_token_env, "").strip()
    if not token:
        checked_envs.append(token_env)
        token = os.environ.get(token_env, "").strip()
    if not token:
        raise PublishError(
            f"none of {checked_envs} is set; cannot publish as {expected_client_name!r}"
        )
    if not endpoint:
        raise PublishError(f"--mcp-url or {DEFAULT_MCP_URL_ENV} is required")
    return McpHttpPublisher(url=endpoint, token=token)


def _publisher_token_env(publisher_identity: str) -> str:
    suffix = re.sub(r"[^A-Za-z0-9_]", "_", publisher_identity).strip("_")
    return f"GBRAIN_REMOTE_TOKEN_{suffix}" if suffix else DEFAULT_PUBLISHER_TOKEN_ENV


def _selected_manifest_kinds(kind: str) -> set[str]:
    if kind == "all":
        return {"lesson", "closeout", "scorecard"}
    if kind == "lessons":
        return {"lesson"}
    if kind == "closeouts":
        return {"closeout"}
    return {"scorecard"}


def _summarize_page(page: PublishPage) -> dict[str, str]:
    return {
        "item_id": page.item_id,
        "kind": page.kind,
        "slug": page.slug,
        "target_source": page.target_source,
        "content_hash": page.content_hash,
    }


def _matches_item_filter(page: PublishPage, item_filter: str) -> bool:
    value = item_filter.strip()
    return value in {page.item_id, page.key, page.slug}


def _summarize_manifest_item(key: str, item: dict[str, Any]) -> dict[str, str]:
    return {
        "key": key,
        "item_id": str(item.get("item_id") or ""),
        "kind": str(item.get("kind") or ""),
        "slug": str(item.get("slug") or ""),
        "target_source": str(item.get("target_source") or ""),
    }


def _slugify(value: str) -> str:
    text = str(value or "").lower()
    text = re.sub(r"[^a-z0-9]+", "-", text)
    return text.strip("-") or "unknown"


def _content_hash(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def _record_hash(record: dict[str, Any]) -> str:
    payload = json.dumps(record, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _table_cell(value: Any) -> str:
    return str(value or "").replace("|", "\\|").replace("\n", " ").strip()


def _yaml_scalar(value: Any) -> str:
    return json.dumps(value, ensure_ascii=True, sort_keys=True)


def _parse_mcp_response(raw: str) -> dict[str, Any]:
    text = raw.strip()
    if not text:
        return {}
    if text.startswith("{"):
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else {"value": parsed}
    data_lines = []
    for line in text.splitlines():
        if line.startswith("data:"):
            data = line.split(":", 1)[1].strip()
            if data and data != "[DONE]":
                data_lines.append(data)
    if not data_lines:
        raise PublishError(f"Could not parse MCP response: {text[:200]}")
    parsed = json.loads(data_lines[-1])
    return parsed if isinstance(parsed, dict) else {"value": parsed}


class _NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise PublishError('MCP redirect refused')


def _verify_source(publisher, expected):
    if isinstance(publisher, McpHttpPublisher):
        source = publisher.identity.get('source_id')
        if source != expected:
            raise PublishError('publisher source does not match governed target')
