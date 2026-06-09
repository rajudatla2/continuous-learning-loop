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
| `cll eval-freeze` / `cll eval-replay` | 4 | Optional suite freeze (replay validates shape only) |
| `cll doctor` | — | Validate config and data dirs |

## Adoption model

- **Core (`cll/`)** — portable; no company-specific content
- **`config/cll.yaml`** — per-project paths, artifact names, service scopes
- **`data/`** — gitignored by default; lessons are the durable artifact
- **`adapters/`** — harness and packet integrations

Copy this repo into any project (or keep it as a sibling), run `cll init`, and
point `orchestration_root` at your sprint packet directory. At story start,
write `retrieved-lessons.md` into the story folder so every agent reads the
same advisory context.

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