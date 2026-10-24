#!/usr/bin/env bash
# Neutrality gate.
#   - fails if any denylisted organization identifier appears in-tree
#   - patterns come from scripts/neutrality-denylist.txt (+ optional local file)
#   - FAIL-CLOSED if grep is unavailable
# Usage: check-neutrality.sh [paths...]   (default: .)
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TARGETS=("$@")
if [ ${#TARGETS[@]} -eq 0 ]; then
  git rev-parse --is-inside-work-tree >/dev/null 2>&1 || exit 2
  mapfile -d '' -t TARGETS < <(git ls-files -z --cached --others --exclude-standard)
fi

if ! command -v grep >/dev/null 2>&1; then
  echo "check-neutrality: grep unavailable — failing closed" >&2
  exit 1
fi

DENY="$HERE/neutrality-denylist.txt"
LOCAL="$HERE/neutrality-denylist.local.txt"

PATS="$(mktemp)"
trap 'rm -f "$PATS"' EXIT
grep -hEv '^[[:space:]]*(#|$)' "$DENY" 2>/dev/null >>"$PATS" || true
[ -f "$LOCAL" ] && { grep -hEv '^[[:space:]]*(#|$)' "$LOCAL" 2>/dev/null >>"$PATS" || true; }

if [ ! -s "$PATS" ]; then
  echo "check-neutrality: no patterns configured — nothing to check"
  exit 0
fi

GREP_ARGS=(-rEIni
  --exclude-dir=.git --exclude-dir=.venv --exclude-dir=__pycache__ --exclude-dir=node_modules --exclude-dir=data --exclude-dir=build --exclude-dir=dist
  --exclude=neutrality-denylist.txt --exclude=neutrality-denylist.local.txt
  )

HIT=0
for t in "${TARGETS[@]}"; do
  if grep "${GREP_ARGS[@]}" -f "$PATS" -- "$t"; then HIT=1; else rc=$?; [ "$rc" -eq 1 ] || exit "$rc"; fi
done

if [ "$HIT" -ne 0 ]; then
  echo "check-neutrality: organization-specific identifier found (see matches above)" >&2
  exit 1
fi
echo "check-neutrality: clean"
exit 0
