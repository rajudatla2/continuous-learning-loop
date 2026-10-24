# Central GBrain setup

Use one central GBrain service for the company's shared context. Register
sources for runtime working memory, indexed code, factory projections and
curated functional lessons. Choose names, hosting, access scopes and retention
in installation-owned configuration. Do not copy identities from another company.

## Agent access

Install the companion platform's `gbrain-agent-proxy` on each workload host.
Follow its `docs/runbooks/agent-authentication.md` for the profile, credential
adapter, service unit and verification procedure.

The flow is workload proof → short-lived GBrain credential → server `whoami`
verification → actor-pinned loopback MCP. The adapter uses the host's workload
identity and the central server's exchange endpoint. No employee email, browser
login, personal account, static bearer or token file is needed by the agent.
Only the operator-owned proxy knows the central endpoint and authentication
adapter. Every model on the same machine uses the identical loopback URL, profile and credential cache. Separate machines have their own workload setup.

The central server must verify workload proof and derive allowed actors, write
source and read grants from its registry. A client-provided actor name is not
proof of identity. Configure shared reads explicitly; broader reads do not grant
cross-source writes. Separate untrusted workloads by operating-system/container
boundaries; loopback ports alone do not isolate local users.

## Ordinary memory versus curated publication

Ordinary recall and working-memory capture use the shared machine's source-pinned
GBrain identity. CLL does not proxy these operations.

A dedicated curator identity publishes approved current lessons to the source
mapped by `config/governance.yaml`. It has no authority to approve candidates.
Keep its proxy endpoint and filesystem store inaccessible to ordinary executors.
For token-free curated publication, configure a dedicated proxy:

```bash
export GBRAIN_MCP_URL="http://127.0.0.1:8878/mcp"
cll --config instance/config/cll.yaml promote-consensus --manifest packet/learning.json
```

CLL sends no Authorization header to a numeric loopback `/mcp` endpoint. The
proxy verifies the full workload identity; CLL additionally verifies the
configured publisher actor (legacy client name where no actor is reported), target source and write scope. A source/slug/record-hash
readback is required for the promotion receipt. Retry a pending operation with
the same frozen manifest; admitted candidates are reused rather than duplicated.

Existing HTTPS publisher-token integrations remain supported for dedicated
curators during migration. They are not a fallback for ordinary agent access.
Do not configure their credentials in runtime clients or reusable examples.

## Commission and maintain

Pin the GBrain server artifact and client/proxy package versions. Register
workload principals and machine actors in operator-owned server configuration,
install a provider adapter, and run proxy `/doctor` and `whoami`. With an
authorized disposable source, verify permitted reads and own-source writes,
denied cross-source writes, expiry/refresh, unavailable exchange, revocation,
and restart. Do not create test data in a live company source without authority.

For add/edit/remove operations, update the server registry and local profile,
validate, restart the affected proxy and verify identity again. Revocation must
remove server grants and invalidate existing sessions according to the server's
revocation policy. Retain the prior nonsecret configuration for rollback; never
retain credential values as rollback material. `/doctor` reports sanitized
identity, scopes and configuration checksums only.

The CLL repository does not deploy a GBrain service or implement cloud workload
verification. Those are installation dependencies. The platform's reference
in-process brain is a development fixture, not the central GBrain server.

For several curated sources, the trusted publisher runner can set nonsecret
`GBRAIN_MCP_URL_<publisher_identity>` variables (replace punctuation in the
identity with underscores). Each points to the corresponding protected curator
endpoint. An explicit `--mcp-url` overrides that selection. This is separation of
curated-source authority, not separate authentication for individual models;
all ordinary models still use the one machine endpoint.
