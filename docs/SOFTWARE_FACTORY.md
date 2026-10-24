# Software Factory enforcement and continuous improvement

## Authority and ownership

Keep requirements and acceptance criteria in their source system. Factory
records hold locators, hashes, lifecycle state and evidence references. CLL owns
lesson proposals and approved-current lineage. GBrain distributes shared
context and curated projections; it does not independently approve work or
lessons.

The trusted executor checks retrieval before work, evidence before handoff,
verification before closeout, and the governed learning receipt before Done.
Only that executor may change tracker state. Wire these checks in the command
wrapper or service that performs the mutation; advisory prompts and optional
commit hooks are not the security boundary. Scope checks to the work order and
its affected evidence, not unrelated projects.

## Freeze, review, promote

Copy `examples/learning-manifest.json` into a private packet beside sanitized
evidence files. Replace the draft candidates and evidence names. The freeze
command hashes those files and the complete learning payload, including covered
work-order IDs. It clears existing reviews.

A trusted orchestration runner binds actual runtime `model_system_id` and
`session_id` values. Reviewer prose must not invent these identities. Record
exact `APPROVED`, both frozen digests, direct evidence references and
`lesson_candidates_affirmed: true` for exactly three independent reviews. If no
lesson is warranted, provide `no_new_lesson.reason`, evidence references and
`no_new_lesson_affirmed: true` on every review. Never manufacture a lesson to
complete a cycle.

Candidate disposition is `new`, `duplicate`, `supersedes`, `scope_split` or
`conflicts`. Related IDs and a reason are required for non-new dispositions.
Conflicts remain suppressed proposals until resolved. Only current approved
lessons are retrieved and published. A retry reuses already admitted candidates;
changed content under the same admission key is rejected.

The promotion receipt covers the frozen work-order IDs, evidence and payload
digests, reviewer systems and verified GBrain readbacks. Local admission and
remote publication are not a distributed transaction: a network failure may
leave admitted local lessons with a pending receipt. Retry; do not mark the
factory work complete or clean its packet until publication/readback succeeds.

Manifest files, review identities, lesson storage and receipts are trusted
operator artifacts. The library validates consistency, not cryptographic
reviewer identity. Deny executor write access to them; dispatch independent
reviewers through the organization's trusted runner. Do not allow arbitrary
agent JSON to become an approval record.

## Upgrade from 0.1

Back up the existing installation store and configuration. Install the reviewed
0.2 wheel in a new environment. Run `doctor` against the explicit config and
resolve invalid lineage before switching the executor. Existing approved
records remain readable; this upgrade does not invent retroactive approvals.
Review imported historical authority before adopting it as company policy.

Seeds now remain proposed; recurrence no longer auto-approves reflection.
Retrieval CLI calls need `--paths` and `--tags`. Generic capture is under
`hooks/generic/`; capture metadata records the actual runtime rather than a
hard-coded model. The local manual distiller remains the default.

The platform now writes closeout verdicts under `data/verdicts/`, which is CLL's
ingestion contract. If an earlier platform wrote `verdicts.jsonl` at the data
root, retain it as historical evidence and explicitly migrate reviewed records
with the required verdict fields. Do not silently count the old file as proof.

Validate on a separate synthetic instance before selecting the new environment.
Rollback restores the prior environment plus its matching backed-up store and
configuration. Do not mix a prior executable with a partially upgraded store.

## Measure improvement

Use `eval-freeze` and `eval-replay` to compare retrieval on the same frozen
outcomes. Track repeated acceptance failures, stale-evidence refusals, useful
retrieval, publication failures and action closure. Record prior improvement
actions and their measured results in the next learning payload. Confidence
scores and task counts do not replace independent evidence-based admission.
