#!/usr/bin/env bash
# Trusted runners call this before work; retrieval failure must stop execution.
set -euo pipefail
: "${CLL_CONFIG:?Set the installation-owned CLL configuration path}"
exec cll --config "$CLL_CONFIG" retrieve "$@"
