#!/usr/bin/env bash
# Neutral secret-scan gate.
#   - exits non-zero on any likely secret
#   - FAIL-CLOSED: exits non-zero if grep is unavailable
#   - exits zero on a clean tree
# Usage: secret-scan.sh [paths...]   (default: .)
set -uo pipefail

TARGETS=("$@")
if [ ${#TARGETS[@]} -eq 0 ]; then
  git rev-parse --is-inside-work-tree >/dev/null 2>&1 || exit 2
  mapfile -d '' -t TARGETS < <(git ls-files -z --cached --others --exclude-standard)
fi

if ! command -v grep >/dev/null 2>&1; then
  echo "secret-scan: grep unavailable — failing closed" >&2
  exit 1
fi

PATTERNS=(
  'AKIA[0-9A-Z]{16}'
  '-----BEGIN [A-Z ]*PRIVATE KEY-----'
  'GOCSPX-[0-9A-Za-z_-]{20,}'
  'AIza[0-9A-Za-z_-]{35}'
  'eyJ[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5,}'
  '(secret|token|password|api[_-]?key)[[:space:]]*[:=][[:space:]]*[A-Za-z0-9/+_-]{24,}'
)

GREP_ARGS=(-rEIn
  --exclude-dir=.git --exclude-dir=.venv --exclude-dir=__pycache__ --exclude-dir=node_modules --exclude-dir=data --exclude-dir=build --exclude-dir=dist
  --exclude=secret-scan.sh --exclude=check-neutrality.sh --exclude=neutrality-denylist.txt)
for p in "${PATTERNS[@]}"; do GREP_ARGS+=(-e "$p"); done

HIT=0
for t in "${TARGETS[@]}"; do
  if grep "${GREP_ARGS[@]}" -- "$t"; then HIT=1; else rc=$?; [ "$rc" -eq 1 ] || exit "$rc"; fi
done

if [ "$HIT" -ne 0 ]; then
  echo "secret-scan: potential secret(s) found (see matches above)" >&2
  exit 1
fi
echo "secret-scan: clean"
exit 0
