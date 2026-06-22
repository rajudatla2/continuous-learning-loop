# Copy to env.sh and fill with this company's GBrain details.
# Do not commit env.sh or bearer tokens.

export CIP_TENANT_ID="acme"
export CIP_PUBLISHER_IDENTITY="acme-cip-publisher"
export CIP_TARGET_SOURCES="acme-eng,acme-ops,acme-support,acme-product"
export GBRAIN_MCP_URL="https://your-gbrain.example/mcp"
export GBRAIN_REMOTE_TOKEN_CIP_PUBLISHER="replace-with-company-publisher-token"
# For multi-source publishing, prefer identity-specific token env vars.
export GBRAIN_REMOTE_TOKEN_acme_cip_publisher="replace-with-acme-eng-publisher-token"
export GBRAIN_REMOTE_TOKEN_acme_ops_cip_publisher="replace-with-acme-ops-publisher-token"
export GBRAIN_REMOTE_TOKEN_acme_support_cip_publisher="replace-with-acme-support-publisher-token"
export GBRAIN_REMOTE_TOKEN_acme_product_cip_publisher="replace-with-acme-product-publisher-token"
