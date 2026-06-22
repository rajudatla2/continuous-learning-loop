# GBrain Setup For Company Intelligence

GBrain is optional for local CLL usage, but it is the recommended shared memory
layer when multiple agents or functions need to learn from each other.

## Roles

Use separate identities for reading, working memory, and curated publishing.

```text
agent clients:
  read curated sources
  optionally write only their own working-memory source

publisher clients:
  write exactly one curated function source
  are used by operators or trusted automation only
```

Do not give a publisher token to a normal agent client.

## Sources

Create one source per curated function:

```text
acme-eng
acme-ops
acme-support
acme-product
```

Agent working-memory sources can be separate:

```text
codex
claude-code
grok
hermes
```

The exact source commands depend on your GBrain deployment. The invariant is
that every source has a clear owner and every publisher writes only to its
assigned source.

## Tokens

Generated `cip init --gbrain-mode existing` instances include:

```text
provisioning/gbrain/env.example.sh
```

Copy that file to an untracked secret file and fill in:

```bash
export GBRAIN_MCP_URL="https://your-gbrain.example/mcp"
export GBRAIN_REMOTE_TOKEN_CIP_PUBLISHER="replace-with-token"
```

For multi-source publishing, prefer identity-specific variables:

```bash
export GBRAIN_REMOTE_TOKEN_acme_cip_publisher="..."
export GBRAIN_REMOTE_TOKEN_acme_ops_cip_publisher="..."
```

Never commit bearer tokens, OAuth client secrets, customer records, or private
transcripts.

## Publishing

CLL publishing is governed by `config/governance.yaml`.

Dry run first:

```bash
cll publish --kind lessons --dry-run
cll publish --kind closeouts --dry-run
cll publish --kind scorecards --suite <suite-name> --dry-run
```

Then publish with a trusted publisher identity:

```bash
cll publish --kind scorecards --suite <suite-name>
```

`cll publish` verifies:

- the record has a valid CIP envelope
- the record's function maps to a target source
- the publisher identity can write that target source
- sensitivity permits the requested use

## Readback

After publishing, verify from a normal agent client:

- the curated page can be found
- the source is the expected function source
- the agent has no write permission to curated sources
- sensitive material was not published

Treat readback as part of the setup proof, not as optional cleanup.
