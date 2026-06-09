# Example Lessons (seed source)

## Never replace a component without a field inventory

Before replacing any UI or API component, enumerate every field and action the
original renders. Verify the replacement covers 100% before claiming done.

**Rule to remember:** Read existing code line-by-line before replacing it.

## Trace the full request path before fixing

When output is empty or wrong, trace frontend → API → service → storage before
writing code. Fixing one layer per cycle wastes review and UAT iterations.

## Literal acceptance-criteria verification

For each AC, verify exact values, names, and types in code — not approximate
behavior. "Close enough" fails UAT when the AC is specific.