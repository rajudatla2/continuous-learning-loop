# Company Intelligence Governance Model

Governance keeps Company Intelligence useful without turning shared memory into
an unbounded dump of private data.

The active policy lives in:

```text
config/governance.yaml
```

You can start from `config/governance.example.yaml` or generate a company
instance with `cip init`.

## Tenant

Each company instance has a tenant id:

```yaml
tenant_id: acme
company_name: Acme Co
trust_tier: strict
default_sensitivity: internal
```

Do not reuse one tenant config across unrelated companies.

## Sensitivity

Sensitivity controls permitted uses:

```yaml
permitted_uses_by_sensitivity:
  public: [retrieval, eval]
  internal: [retrieval, eval]
  customer: [retrieval]
  legal: [retrieval]
  hr: [retrieval]
  private: [retrieval]
```

Use `internal` for ordinary operational lessons. Use restricted classes for
customer, legal, HR, private, or otherwise sensitive material. Evaluation and
scorecard replay should not use customer/private records unless your policy
explicitly permits that.

## Functions And Sources

Every function maps to one curated GBrain source:

```yaml
gbrain_target_source_by_function:
  eng: acme-eng
  ops: acme-ops
  support: acme-support
  product: acme-product
```

Each function also declares a contract:

```yaml
function_contracts:
  ops:
    flagship_workflow: ops-incident-resolution
    verdict_source: incident-closeout
    eval_suite: ops-smoke
    promotion_owner: ops-lead
```

Add functions one at a time. Do not add a new function until it has a verdict
source and a measurement suite.

## Publisher Boundary

Publisher identities are source-specific:

```yaml
publisher_identities_by_source:
  acme-eng: acme-cip-publisher
  acme-ops: acme-ops-cip-publisher
```

The matching grants should allow each publisher to write only its own source:

```yaml
source_grants:
  acme-ops-cip-publisher:
    read: [acme-ops]
    write: [acme-ops]
```

Normal agents should be read-only consumers:

```yaml
source_grants:
  machine-runtime:
    read: [acme-eng, acme-ops, acme-support, acme-product]
    write: []
```

## Doctor Checks

Run:

```bash
cll doctor
```

Expected governance properties:

- every function maps to a source
- every function has a contract
- every target source has a publisher
- publisher write grants match the target source
- customer/private material is denied for eval unless explicitly permitted
- hosted teacher training is disabled by default
- ungranted source reads are denied

## Promotion Rules

Use CLL as a governed promotion pipeline:

1. Capture a trace or verdict.
2. Triage failures.
3. Reflect lessons.
4. Freeze the evidence files and complete learning payload.
5. Bind exact approvals from three distinct runtime systems and sessions to both digests.
6. Run `promote-consensus` and require the publication/readback receipt.

Imports and repeated occurrences never approve a lesson. See
[the executable lifecycle](SOFTWARE_FACTORY.md) for review fields and conflict handling.

Raw logs, secrets, customer data, and private transcripts should not be
promoted to curated company intelligence.
