from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from cll.config import load_config, write_example_config
from cll.publish import DEFAULT_PUBLISHER_TOKEN_ENV
from cll.store import ensure_data_dirs


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="cll", description="Continuous Learning Loop CLI")
    parser.add_argument("--config", help="Path to config/cll.yaml")
    sub = parser.add_subparsers(dest="command", required=True)

    init_p = sub.add_parser("init", help="Create config/cll.yaml from example")
    init_p.add_argument("--force", action="store_true")

    seed_p = sub.add_parser("seed", help="Import lessons from markdown paths")
    seed_p.add_argument("paths", nargs="+", help="Files or directories to seed")

    ingest_p = sub.add_parser("ingest-packets", help="Ingest orchestration sprint packets")
    ingest_p.add_argument("--dry-run", action="store_true")
    ingest_p.add_argument("--force", action="store_true", help="Re-ingest even when packet files are unchanged")
    ingest_p.add_argument("--sprint", help="Sprint directory name (e.g. sprint-42)")

    retrieve_p = sub.add_parser("retrieve", help="Retrieve lessons and optionally write injection file")
    retrieve_p.add_argument("--paths", nargs="*", default=[], help="Touched file paths")
    retrieve_p.add_argument("--tags", nargs="*", default=[], help="Task tags")
    retrieve_p.add_argument("--output", help="Write retrieved-lessons.md to this path")
    retrieve_p.add_argument("--include-proposed", action="store_true")

    reflect_p = sub.add_parser("reflect", help="Distill lessons from verdicts")
    reflect_p.add_argument("--manual", action="store_true", help="Force manual distiller")
    reflect_p.add_argument("--provider", choices=["manual"], help="Reflection backend override")
    reflect_p.add_argument("--list-triage", action="store_true", help="List unknown failure_cause verdicts")

    eval_p = sub.add_parser("eval-freeze", help="Freeze eval replay suite from verdict history")
    eval_p.add_argument("suite")
    eval_p.add_argument("--stories", nargs="+", required=True)

    eval_run_p = sub.add_parser("eval-replay", help="Replay a frozen eval suite and score retrieval/gate metrics")
    eval_run_p.add_argument("suite")
    eval_run_p.add_argument("--publish", action="store_true", help="Publish this suite's scorecard to GBrain")
    eval_run_p.add_argument("--dry-run-publish", action="store_true", help="Plan scorecard publish without writing")
    eval_run_p.add_argument("--manifest", help="Path to publish manifest JSON")
    eval_run_p.add_argument("--mcp-url", help="GBrain MCP URL")
    eval_run_p.add_argument(
        "--token-env",
        default=DEFAULT_PUBLISHER_TOKEN_ENV,
        help="Environment variable containing the publisher bearer token",
    )

    triage_p = sub.add_parser("triage", help="Assign failure_cause to a held UAT verdict")
    triage_p.add_argument("run_id")
    triage_p.add_argument("story")
    triage_p.add_argument("ac")
    triage_p.add_argument(
        "--cause",
        required=True,
        choices=sorted(
            {
                "missed_ac",
                "ambiguous_ac",
                "changed_requirement",
                "qa_error",
                "environment",
                "regression",
            }
        ),
    )

    sub.add_parser("doctor", help="Validate config, data directories, and CIP envelopes")
    sub.add_parser("stamp-envelope", help="Backfill CIP envelope fields on existing lessons/verdicts")
    publish_p = sub.add_parser("publish", help="Publish approved CLL records to GBrain")
    publish_p.add_argument("--dry-run", action="store_true")
    publish_p.add_argument("--kind", choices=["all", "lessons", "closeouts", "scorecards"], default="all")
    publish_p.add_argument("--limit", type=int)
    publish_p.add_argument("--suite", help="Only publish one eval scorecard suite (with --kind scorecards)")
    publish_p.add_argument("--item-id", help="Only publish one item id, manifest key, or slug")
    publish_p.add_argument("--manifest", help="Path to publish manifest JSON")
    publish_p.add_argument("--retract", help="Retract a published item id or slug")
    publish_p.add_argument("--mcp-url", help="GBrain MCP URL")
    publish_p.add_argument(
        "--token-env",
        default=DEFAULT_PUBLISHER_TOKEN_ENV,
        help="Environment variable containing the publisher bearer token",
    )

    freeze_p = sub.add_parser("freeze-consensus", help="Freeze evidence and payload, clearing stale reviews")
    freeze_p.add_argument("--manifest", required=True)
    consensus_p = sub.add_parser("promote-consensus", help="Validate frozen reviews, promote and verify GBrain readback")
    consensus_p.add_argument("--manifest", required=True)
    consensus_p.add_argument("--dry-run", action="store_true")
    consensus_p.add_argument("--mcp-url")
    consensus_p.add_argument("--token-env", default=DEFAULT_PUBLISHER_TOKEN_ENV)
    args = parser.parse_args(argv)
    if args.command == "init":
        return cmd_init(force=args.force)
    try:
        config = load_config(args.config)
    except (ValueError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if args.command == "freeze-consensus":
        from cll.consensus import freeze_manifest
        print(json.dumps(freeze_manifest(args.manifest), indent=2))
        return 0
    if args.command == "promote-consensus":
        from cll.consensus import promote_consensus
        try:
            result = promote_consensus(config, manifest_path=args.manifest, dry_run=args.dry_run,
                                       mcp_url=args.mcp_url, token_env=args.token_env)
            print(json.dumps(result, indent=2))
            return 0 if result["status"] in {"DRY_RUN", "PUBLISHED", "NO_NEW_CURRENT_LESSONS"} else 1
        except (ValueError, RuntimeError, OSError) as exc:
            print(str(exc), file=sys.stderr)
            return 1
    if args.command == "seed":
        return cmd_seed(config, args.paths)
    if args.command == "ingest-packets":
        return cmd_ingest_packets(config, dry_run=args.dry_run, sprint=args.sprint, force=args.force)
    if args.command == "retrieve":
        return cmd_retrieve(
            config,
            paths=args.paths,
            tags=args.tags,
            output=args.output,
            include_proposed=args.include_proposed,
        )
    if args.command == "reflect":
        return cmd_reflect(
            config,
            manual=args.manual,
            provider=args.provider,
            list_triage=args.list_triage,
        )
    if args.command == "eval-freeze":
        return cmd_eval_freeze(config, args.suite, args.stories)
    if args.command == "eval-replay":
        return cmd_eval_replay(
            config,
            args.suite,
            publish_scorecard=args.publish,
            dry_run_publish=args.dry_run_publish,
            manifest=args.manifest,
            mcp_url=args.mcp_url,
            token_env=args.token_env,
        )
    if args.command == "triage":
        return cmd_triage(config, args.run_id, args.story, args.ac, args.cause)
    if args.command == "doctor":
        return cmd_doctor(config)
    if args.command == "stamp-envelope":
        return cmd_stamp_envelope(config)
    if args.command == "publish":
        return cmd_publish(
            config,
            dry_run=args.dry_run,
            kind=args.kind,
            limit=args.limit,
            suite=args.suite,
            item_id=args.item_id,
            manifest=args.manifest,
            retract=args.retract,
            mcp_url=args.mcp_url,
            token_env=args.token_env,
        )
    return 1


def cmd_init(*, force: bool) -> int:
    dest = Path.cwd() / "config" / "cll.yaml"
    if dest.exists() and not force:
        print(f"Config already exists: {dest} (use --force to overwrite)")
        return 0
    write_example_config(dest)
    ensure_data_dirs(str(Path.cwd() / "data"))
    print(f"Wrote {dest}")
    print("Next:")
    print("  1. Edit config/cll.yaml for your project paths")
    print("  2. cll seed <your-lesson-docs>")
    print("  3. cll ingest-packets --dry-run")
    print("  4. cll retrieve --paths <files> --tags <task> --output <story>/retrieved-lessons.md")
    print("  5. cll reflect --manual")
    return 0


def cmd_seed(config, paths: list[str]) -> int:
    from cll.seed import seed_from_paths

    ensure_data_dirs(config.data_root)
    result = seed_from_paths(config, paths)
    print(json.dumps(result, indent=2))
    return 0


def cmd_ingest_packets(config, *, dry_run: bool, sprint: str | None, force: bool) -> int:
    from cll.adapters.packet_orchestration import ingest_packets

    if not config.orchestration_root:
        print("orchestration_root is not configured in config/cll.yaml", file=sys.stderr)
        return 2
    ensure_data_dirs(config.data_root)
    result = ingest_packets(config, sprint=sprint, dry_run=dry_run, force=force)
    print(json.dumps(result, indent=2))
    return 0


def cmd_retrieve(
    config,
    *,
    paths: list[str],
    tags: list[str],
    output: str | None,
    include_proposed: bool,
) -> int:
    from cll.retrieve import format_retrieved_lessons, retrieve_lessons, write_retrieved_lessons

    if not any(p.strip() for p in paths) or not any(t.strip() for t in tags):
        print("retrieval requires non-empty --paths and --tags", file=sys.stderr)
        return 2
    lessons = retrieve_lessons(config, paths=paths, tags=tags, include_proposed=include_proposed)
    if output:
        write_retrieved_lessons(config, output, paths=paths, tags=tags, include_proposed=include_proposed)
        print(f"Wrote {len(lessons)} lessons to {output}")
    else:
        print(format_retrieved_lessons(lessons, paths=paths, tags=tags))
    return 0


def cmd_reflect(config, *, manual: bool, provider: str | None, list_triage: bool) -> int:
    from cll.reflect import list_pending_triage, reflect

    if list_triage:
        rows = list_pending_triage(config)
        print(json.dumps(rows, indent=2))
        return 0
    selected = provider or ("manual" if manual else None)
    result = reflect(config, provider=selected)
    print(json.dumps(result, indent=2))
    return 0


def cmd_eval_freeze(config, suite: str, stories: list[str]) -> int:
    from cll.evals import freeze_from_verdicts

    ensure_data_dirs(config.data_root)
    result = freeze_from_verdicts(config, suite, stories)
    print(json.dumps(result, indent=2))
    return 0


def cmd_eval_replay(
    config,
    suite: str,
    *,
    publish_scorecard: bool,
    dry_run_publish: bool,
    manifest: str | None,
    mcp_url: str | None,
    token_env: str,
) -> int:
    from cll.evals import replay_suite

    result = replay_suite(config, suite)
    if publish_scorecard or dry_run_publish:
        from cll.governance import GovernanceError
        from cll.publish import PublishError, publish

        try:
            publish_result = publish(
                config,
                dry_run=dry_run_publish,
                kind="scorecards",
                scorecard_suite=suite,
                manifest_path=manifest,
                mcp_url=mcp_url,
                token_env=token_env,
            )
        except (GovernanceError, PublishError, ValueError) as exc:
            print(json.dumps({"error": str(exc), "replay": result}, indent=2), file=sys.stderr)
            return 2
        result["publish_result"] = publish_result
    print(json.dumps(result, indent=2))
    publish_errors = result.get("publish_result", {}).get("errors", [])
    return 0 if not publish_errors else 1


def cmd_triage(config, run_id: str, story: str, ac: str, cause: str) -> int:
    from cll.triage import triage_verdict

    try:
        result = triage_verdict(config, run_id=run_id, story=story, ac=ac, failure_cause=cause)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2))
    return 0 if result.get("updated") else 1


def cmd_doctor(config) -> int:
    from cll.governance import governance_doctor
    from cll.store import validate_data_envelopes

    issues = []
    if not config.project_root:
        issues.append("project_root is empty")
    if not Path(config.project_root).exists():
        issues.append(f"project_root does not exist: {config.project_root}")
    if config.orchestration_root and not Path(config.orchestration_root).exists():
        issues.append(f"orchestration_root does not exist: {config.orchestration_root}")
    from cll.store import lesson_lifecycle, load_lessons
    issues.extend(lesson_lifecycle(load_lessons(config.data_root))["issues"])
    for sub in ("traces", "verdicts", "lessons", "evals"):
        if not Path(config.data_root, sub).exists():
            issues.append(f"missing data dir: {config.data_root}/{sub}")
    envelope = validate_data_envelopes(config)
    for issue in envelope["issues"]:
        issues.append(f"envelope: {issue}")
    governance = governance_doctor(config)
    for issue in governance["issues"]:
        issues.append(f"governance: {issue}")
    if issues:
        print("CLL doctor: FAIL")
        for issue in issues:
            print(f"  - {issue}")
        return 1
    print("CLL doctor: OK")
    print(json.dumps(
        {
            "repo_id": config.repo_id,
            "project_root": config.project_root,
            "orchestration_root": config.orchestration_root,
            "data_root": config.data_root,
            "reflection_mode": config.reflection_mode,
            "top_k": config.top_k,
            "envelope": "ok",
            "envelope_counts": envelope["counts"],
            "governance": "ok",
            "governance_policy": governance["policy"].to_summary(),
            "governance_checks": governance["checks"],
        },
        indent=2,
    ))
    return 0


def cmd_stamp_envelope(config) -> int:
    from cll.store import stamp_data_envelopes, validate_data_envelopes

    ensure_data_dirs(config.data_root)
    result = stamp_data_envelopes(config)
    envelope = validate_data_envelopes(config)
    payload = {
        **result,
        "envelope": "ok" if envelope["ok"] else "fail",
        "issues": envelope["issues"][:20],
    }
    print(json.dumps(payload, indent=2))
    return 0 if envelope["ok"] else 1


def cmd_publish(
    config,
    *,
    dry_run: bool,
    kind: str,
    limit: int | None,
    suite: str | None,
    item_id: str | None,
    manifest: str | None,
    retract: str | None,
    mcp_url: str | None,
    token_env: str,
) -> int:
    from cll.governance import GovernanceError
    from cll.publish import PublishError, publish

    try:
        result = publish(
            config,
            dry_run=dry_run,
            kind=kind,
            limit=limit,
            item_id=item_id,
            scorecard_suite=suite,
            manifest_path=manifest,
            retract=retract,
            mcp_url=mcp_url,
            token_env=token_env,
        )
    except (GovernanceError, PublishError, ValueError) as exc:
        print(json.dumps({"error": str(exc)}, indent=2), file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2))
    return 0 if not result.get("errors") else 1
