# Continuous Learning Loop

Continuous improvement for a Software Factory. Capture verified outcomes, propose
lessons, review the frozen evidence independently, and feed current approved
lessons into the next task. No company identity or model assignment is built in.

CLL owns the lesson lifecycle. The companion Company Intelligence Platform owns
factory execution gates and the agent authentication proxy. Central GBrain holds
shared working context and governed projections of approved lessons. A memory
written by an agent never becomes shared policy merely because it is in GBrain.

## Install and initialize

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -e ".[yaml,dev]"
cip init --tenant acme --company-name "Acme" --trust-tier strict \
  --functions eng,ops --flagship sdlc --cll-root ./instance --gbrain-mode existing
```

Edit `instance/config/cll.yaml` and `instance/config/governance.yaml` for the
installation. Keep its data, identities, private configuration and evidence out
of this reusable repository. `cll init` also supports a single-project instance
in the current directory. Installed wheels carry the configuration template.
An explicit missing configuration fails; it never falls back to another store.

## Enforced learning cycle

```bash
cll --config instance/config/cll.yaml doctor
cll --config instance/config/cll.yaml retrieve --paths src/api --tags implementation \
  --output packet/retrieved-lessons.md
cll --config instance/config/cll.yaml ingest-packets --dry-run
cll --config instance/config/cll.yaml ingest-packets
cll --config instance/config/cll.yaml reflect --manual
cll --config instance/config/cll.yaml freeze-consensus --manifest packet/learning.json
# A trusted runner now records three independent reviews of these exact digests.
cll --config instance/config/cll.yaml promote-consensus --manifest packet/learning.json --dry-run
cll --config instance/config/cll.yaml promote-consensus --manifest packet/learning.json
```

The final command writes to the configured curated GBrain source. It requires
publisher identity verification and matching server readback. Ordinary recall
and memory capture go directly to GBrain through the machine's shared proxy.

- Seeds and reflection remain proposed. Repeated occurrences increase confidence,
  not authority.
- Three distinct model-system IDs and session IDs must return exact `APPROVED`
  against the same evidence and learning-payload digests. No vendor has a slot.
- Evidence changes invalidate reviews. Re-freezing clears all reviews.
- Dispositions cover new guidance, duplicates, supersession, scope splits and
  unresolved conflicts. Retrieval excludes expired, suppressed and superseded guidance.
- A pending or failed publication/readback cannot satisfy factory completion.
- CLI retrieval requires both paths and task tags; approved relevant guidance is
  a pre-task checklist, with proposed guidance explicitly separated.

## Setup and operations

- [Software Factory integration and upgrade](docs/SOFTWARE_FACTORY.md)
- [GBrain access and publisher separation](docs/GBRAIN_SETUP.md)
- [Governed review manifest](examples/learning-manifest.json)
- [Company initialization](docs/COMPANY_INTELLIGENCE.md)
- [Governance model](docs/GOVERNANCE_MODEL.md)
- [Evaluation and measurement](docs/MEASUREMENT.md)

Run `pytest -q`, `bash scripts/check-neutrality.sh`, and
`bash scripts/secret-scan.sh`. CI runs all three. Install optional commit checks
with `bash scripts/install-git-hooks.sh`. Runtime enforcement must be called by
the trusted executor before a mutation; a prompt or optional hook alone cannot
enforce a workflow.

MIT. See [LICENSE](LICENSE).
