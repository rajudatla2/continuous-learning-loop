#!/usr/bin/env bash
# Wire the pre-commit gates (secret-scan + neutrality). Run once per clone.
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
git config core.hooksPath .githooks
echo "core.hooksPath -> .githooks  (secret-scan + neutrality pre-commit gates active)"
