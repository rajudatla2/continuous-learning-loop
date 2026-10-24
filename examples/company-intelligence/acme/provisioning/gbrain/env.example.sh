# Copy to env.sh and fill with this company's GBrain details.
# Do not commit env.sh or bearer tokens.

export CIP_TENANT_ID="acme"
export CIP_PUBLISHER_IDENTITY="acme-cip-publisher"
export CIP_TARGET_SOURCES="acme-eng"
export GBRAIN_MCP_URL="http://127.0.0.1:8878/mcp"
# Dedicated curator proxy; ordinary agents use their own source-pinned proxies.
# Configure server identity and grants before publishing. No bearer belongs here.
