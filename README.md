# Continuous Learning Loop

Portable, zero-server learning loop for coding-agent setups. The loop does not
train model weights; it captures outcomes, distills lessons, and feeds them back
into future work.

## What it does

1. **Capture** — append traces and UAT/QA verdicts (file-based JSONL)
2. **Reflect** — batch-distill lessons from accepted work and verified failures
3. **Feed-forward** — inject scoped lessons into the next task prompt

Executable checks are a fast pre-filter. Human UAT/QA against acceptance
criteria is the authoritative reward signal.

## Quick start

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[yaml,dev]"

cll init
# Edit config/cll.yaml with your project paths and artifact names.

cll seed ./docs/example-lessons.md
cll ingest-packets --dry-run
cll ingest-packets --force   # re-ingest unchanged packets
cll retrieve --paths src/api --output ./retrieved-lessons.md
cll reflect --manual
cll triage <run_id> <story> <ac> --cause missed_ac

cip init \
  --tenant acme \
  --company-name "Acme Co" \
  --trust-tier strict \
  --functions eng,ops,support,product \
  --flagship sdlc \
  --cll-root /tmp/acme-cll \
  --gbrain-mode cll-only
```

## Commands

| Command | Phase | Purpose |
|---------|-------|---------|
| `cll init` | setup | Create `config/cll.yaml` from example |
| `cll seed <paths...>` | 1–2 | Import existing markdown lessons |
| `cll ingest-packets` | 1 | Ingest orchestration sprint packets |
| `cll retrieve` | 2 | Rank lessons and format injection block |
| `cll reflect` | 3 | Distill lessons from verdicts (manual mode: failures only) |
| `cll triage` | 3 | Classify held UAT failures before reflect |
| `cll publish` | 3-4 | Publish approved lessons, closeouts, and eval scorecards to a governed GBrain source |
| `cll eval-freeze` / `cll eval-replay` | 4 | Freeze packet snapshots and replay retrieval/gate scorecards; use `eval-replay --publish` to mirror the suite scorecard |
| `cll doctor` | — | Validate config and data dirs |
| `cip init` | setup | Bootstrap a tenant-specific CLL/CIP instance without embedding company-specific values in reusable core |
| `cip cost-model` | planning | Estimate local stored-record token counts and caller-priced embed/enrichment costs without hosted calls |

`cll publish` and `cll eval-replay --publish` use generic publisher settings:
set `GBRAIN_MCP_URL` and `GBRAIN_REMOTE_TOKEN_CIP_PUBLISHER`, or pass
`--mcp-url` / `--token-env`.

## Adoption model

- **Core (`cll/`)** — portable; no company-specific content
- **`config/cll.yaml`** — per-project paths, artifact names, service scopes
- **`config/governance.yaml`** — per-tenant sensitivity, source grants, and GBrain target mapping
- **`data/`** — gitignored by default; lessons are the durable artifact
- **`adapters/`** — harness and packet integrations

For single-project CLL, copy this repo into any project (or keep it as a
sibling), run `cll init`, and point `orchestration_root` at your sprint packet
directory.

For a company-level CLL + GBrain setup, run `cip init` into a new instance root.
It creates `config/`, `seeds/`, `adapters/`, `provisioning/` when GBrain is
enabled, and a gitignored `data/` runtime store. Then point `project_root` and
`orchestration_root` at the company's real repositories and packet directory.
At story or incident start, write `retrieved-lessons.md` into the packet folder
so every participating agent reads the same advisory context.

See:

- `docs/COMPANY_INTELLIGENCE.md`
- `docs/GBRAIN_SETUP.md`
- `docs/GOVERNANCE_MODEL.md`
- `docs/MEASUREMENT.md`
- `examples/company-intelligence/`

## Orchestration packet integration

When your team coordinates through sprint packets, configure artifact filenames
in `config/cll.yaml` and run:

```bash
cll ingest-packets
```

The ingester supports:

- Sprint-level UAT JSON with per-story `acResults`
- Per-story UAT JSON with story-level `verdict`
- Optional AC tracker sidecar files (`{story_key}_AC_TRACKER.json`)
- UAT narrative markdown with per-AC tables

## Safety defaults

- Redaction runs before persisting traces/verdicts
- `local_only: true` forbids hosted distiller calls
- Lesson injection uses quarantine framing (see `cll/retrieve.py`)
- Approved vs proposed lessons are never blended silently

## Layout

```text
continuous-learning-loop/
├── cll/                  # Python package
├── config/cll.example.yaml
├── hooks/claude_code/    # optional hook enrichment
├── data/                 # gitignored runtime store
└── docs/                 # design reference
```

See `docs/CONTINUOUS_LEARNING_LOOP_PLAN.md` for the full design.

## License

MIT — see [LICENSE](LICENSE).
