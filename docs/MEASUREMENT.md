# Measuring Company Intelligence

Company Intelligence should be measured by workflow outcomes, not by the number
of pages in memory.

The core question is:

```text
Did the right lesson reach the acting agent before work, get applied with
evidence, and prevent the same failure from recurring?
```

## Health Metrics

Run:

```bash
cll doctor
```

Track:

- config and data roots are valid
- governance is valid
- function-to-source mappings are present
- publisher identities are present
- restricted sensitivity checks pass

## Flow Metrics

For every story, incident, deployment, or support item:

- retrieval happened before work
- `retrieved-lessons.md` was written to the packet
- the packet had the right `function`
- the packet had a terminal verdict
- the packet had an `outcome_link`
- the result was ingested
- a failed verdict had a failure cause
- any applied lesson had evidence

These are the minimum proof points that the loop ran.

## Scorecard Metrics

Create an eval suite:

```bash
cll eval-freeze <suite-name> --stories <WORK-1> <WORK-2>
cll eval-replay <suite-name>
```

Track:

- `retrieval_hit_rate`
- `lesson_application_rate`
- `gate_completion_rate`
- `terminal_case_rate`
- first-pass review or UAT rate, if available
- `repeat_prevention_count`
- `repeat_recurrence_count`
- `repeat_prevention_rate`

Publish approved scorecards:

```bash
cll eval-replay <suite-name> --publish
```

or:

```bash
cll publish --kind scorecards --suite <suite-name>
```

## Cross-Function Metrics

If you have multiple functions, measure whether knowledge crosses boundaries:

- ops work retrieved engineering lessons
- engineering work retrieved ops lessons
- support work retrieved product or engineering lessons
- repeated customer issues became product or engineering follow-up
- agents found relevant context without a human pasting it into the prompt

This is where GBrain adds value over local-only CLL.

## Quality Metrics

Track problems in the knowledge base:

- lessons retrieved often but marked not applicable
- lessons applied but the same failure recurred
- lessons with vague scope or weak triggers
- stale lessons
- duplicate or contradictory lessons
- missing source attribution
- accidental sensitive-data capture

CLL should propose refinements; humans or trusted reviewers approve durable
changes to the lesson store.

## Launch Proof

For a new company or new function, require a live proof:

1. Item A fails or exposes a repeatable risk.
2. CLL captures the verdict and lesson.
3. Item B retrieves that lesson before work.
4. Item B applies it with evidence.
5. The same failure class does not recur.
6. `eval-replay` reports the prevention.
7. The scorecard is published and read back from the expected source.

Until that proof exists, the setup is installed but not yet proven effective.
