#!/usr/bin/env bash
set -euo pipefail

# Optional Claude Code Stop-hook enrichment.
# Chain alongside existing hooks; do not replace them.
#
# Usage (human applies settings change):
#   CLL_CONFIG=/path/to/continuous-learning-loop/config/cll.yaml \
#   CLL_STORY=STORY-123 \
#   CLL_TASK="Implement feature" \
#   ./hooks/claude_code/stop_capture.sh

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
export CLL_CONFIG="${CLL_CONFIG:-$ROOT_DIR/config/cll.yaml}"
export PYTHONPATH="$ROOT_DIR:${PYTHONPATH:-}"

python3 - <<'PY'
from cll.adapters.harness_claude_code import hook_capture_from_env
raise SystemExit(hook_capture_from_env())
PY