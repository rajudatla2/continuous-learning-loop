from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from cll.cip_init import init_company, parse_functions, parse_source_map
from cll.cost_model import estimate_brain_cost


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="cip", description="Company Intelligence Platform CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    init_p = sub.add_parser("init", help="Bootstrap a company CLL/CIP instance")
    init_p.add_argument("--tenant", required=True)
    init_p.add_argument("--company-name", required=True)
    init_p.add_argument("--trust-tier", default="strict", choices=["strict", "moderate", "convenience"])
    init_p.add_argument("--functions", required=True, help="Comma-separated functions, e.g. eng,ops,support")
    init_p.add_argument("--flagship", default="sdlc")
    init_p.add_argument("--cll-root", required=True)
    init_p.add_argument(
        "--gbrain-mode",
        default="cll-only",
        choices=["cll-only", "gbrain-enabled", "existing"],
        help="'existing' is accepted as an alias for gbrain-enabled",
    )
    init_p.add_argument("--source-map", action="append", default=[], help="Map function to source id, e.g. eng=acme-eng")
    init_p.add_argument("--force", action="store_true")

    cost_p = sub.add_parser("cost-model", help="Estimate per-brain embedding/enrichment cost")
    cost_p.add_argument("--cll-root", default=".")
    cost_p.add_argument("--config")
    cost_p.add_argument("--embedding-usd-per-1k-tokens", type=float, default=0.0)
    cost_p.add_argument("--enrichment-input-usd-per-1k-tokens", type=float, default=0.0)
    cost_p.add_argument("--enrichment-output-usd-per-1k-tokens", type=float, default=0.0)
    cost_p.add_argument("--enrichment-output-token-ratio", type=float, default=0.2)
    cost_p.add_argument("--json", action="store_true")

    args = parser.parse_args(argv)
    try:
        if args.command == "init":
            result = init_company(
                root=Path(args.cll_root),
                tenant_id=args.tenant,
                company_name=args.company_name,
                trust_tier=args.trust_tier,
                functions=parse_functions(args.functions),
                flagship=args.flagship,
                gbrain_mode=args.gbrain_mode,
                force=args.force,
                source_map=parse_source_map(args.source_map),
            )
            print(json.dumps(result.to_dict(), indent=2))
            return 0
        if args.command == "cost-model":
            result = estimate_brain_cost(
                cll_root=Path(args.cll_root),
                config_path=args.config,
                embedding_usd_per_1k_tokens=args.embedding_usd_per_1k_tokens,
                enrichment_input_usd_per_1k_tokens=args.enrichment_input_usd_per_1k_tokens,
                enrichment_output_usd_per_1k_tokens=args.enrichment_output_usd_per_1k_tokens,
                enrichment_output_token_ratio=args.enrichment_output_token_ratio,
            )
            if args.json:
                print(json.dumps(result, indent=2))
            else:
                _print_cost_summary(result)
            return 0
    except ValueError as exc:
        print(json.dumps({"error": str(exc)}, indent=2), file=sys.stderr)
        return 2
    return 1


def _print_cost_summary(result: dict[str, object]) -> None:
    costs = result["estimated_cost_usd"]  # type: ignore[index]
    tokens = result["tokens"]  # type: ignore[index]
    counts = result["counts"]  # type: ignore[index]
    print(f"Tenant: {result['tenant_id']}")
    print(f"Data root: {result['data_root']}")
    print(f"Counts: {json.dumps(counts, sort_keys=True)}")
    print(f"Tokens: {json.dumps(tokens, sort_keys=True)}")
    print(f"Estimated USD: {json.dumps(costs, sort_keys=True)}")


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
