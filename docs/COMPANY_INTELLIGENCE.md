# Company Intelligence With CLL And GBrain

Company Intelligence is a portable setup pattern that combines this
Continuous Learning Loop (CLL) with a shared GBrain memory layer.

The goal is not to train a custom model. The goal is to make organizational
judgment repeatable:

1. Capture outcomes from real work.
2. Distill durable lessons from reviewed failures and successful closeouts.
3. Retrieve the right lessons before the next related task.
4. Publish approved, governed knowledge into shared memory.
5. Measure whether the same failure class stops recurring.

## Architecture

```text
work packets / incidents / closeouts
  -> cll ingest-packets
  -> cll reflect / triage
  -> cll retrieve before future work
  -> cll eval-freeze / eval-replay scorecards
  -> frozen consensus review and verified promotion to GBrain
```

CLL is the local evidence and lesson engine. GBrain is the durable shared
query layer. CLL can run without GBrain, but GBrain lets multiple agents and
functions share curated knowledge through source-level compartments.

## Source Model

A typical company setup uses one GBrain backend with separate sources:

```text
agent-working-memory:
  machine-runtime (one shared workload identity per machine)
curated-lessons:
  engineering, operations, support, product (installation-selected names)
reference-context:
  indexed-code, factory-projections
```

Normal agents should be read consumers of curated sources. Publisher identities
write curated pages after the CLL governance checks pass. Do not install
publisher tokens as normal agent runtime tokens.

## Quick Start

Generate a company instance:

```bash
cip init \
  --tenant acme \
  --company-name "Acme Co" \
  --trust-tier strict \
  --functions eng,ops,support,product \
  --flagship sdlc \
  --cll-root ./acme-cll \
  --gbrain-mode existing
```

Then edit:

- `config/cll.yaml`: local paths, packet layout, service globs
- `config/governance.yaml`: source mappings, sensitivity rules, publisher grants
- `provisioning/gbrain/env.example.sh`: copied to an untracked local file containing the curator proxy URL

Run the health check:

```bash
cd ./acme-cll
cll doctor
```

## Packet Contract

Every workflow that should feed Company Intelligence needs a durable packet or
closeout artifact. At minimum, a status JSON should include:

```json
{
  "status": "complete",
  "function": "ops",
  "sensitivity": "internal",
  "verdict": "PASS",
  "commit_sha": "<code, infra, deployment, or control-plane version>",
  "outcome_link": "packet:ops:<work-id>:<gate>",
  "checked_at": "YYYY-MM-DD"
}
```

Use `function` to route the resulting intelligence to the right curated source.
If a packet omits `function`, CLL uses `default_function`.

## Operating Loop

Before work starts:

```bash
cll retrieve \
  --paths <repo-or-packet-paths> \
  --tags <domain tags> \
  --output <packet>/retrieved-lessons.md
```

After work completes:

```bash
cll ingest-packets --sprint <N>
cll reflect --manual
```

For a repeatable measurement suite:

```bash
cll eval-freeze <suite-name> --stories <WORK-1> <WORK-2>
cll eval-replay <suite-name>
```

When a scorecard or lesson is approved for shared memory:

```bash
cll publish --kind scorecards --suite <suite-name>
```

## Function Expansion

Add functions one at a time. Each function needs:

- a source mapping, such as `ops -> acme-ops`
- a flagship workflow
- a verdict source
- an eval suite
- a promotion owner
- a publisher identity with write access only to that function source
- at least one live proof that retrieval changed a future outcome

See `docs/GOVERNANCE_MODEL.md` and `docs/MEASUREMENT.md`.

All local models share the machine endpoint and authentication profile.
See [GBrain setup](GBRAIN_SETUP.md) and [the governed learning lifecycle](SOFTWARE_FACTORY.md).
