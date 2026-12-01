# Upstream hevy-mcp (chrisdoc/hevy-mcp), pinned by digest. It speaks Streamable HTTP
# natively, so no stdio bridge is needed. The wrapper only reads secrets from Docker
# secret files and forces telemetry off.
FROM ghcr.io/chrisdoc/hevy-mcp:6.2.6@sha256:24b3bcaeda0d3e420076b645c1214a8c3e55f7c9b8feb1653f60a92162efb1f7

COPY --chmod=0555 entrypoint.sh /usr/local/bin/hevy-entrypoint

ENTRYPOINT ["/usr/local/bin/hevy-entrypoint"]
CMD ["--transport", "http", "--host", "0.0.0.0", "--port", "3000"]
