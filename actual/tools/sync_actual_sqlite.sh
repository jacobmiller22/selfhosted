#!/usr/bin/env bash
set -euo pipefail

# sync_actual_sqlite.sh: Safely triggers a read-only Actual Budget SQLite snapshot export
# from actual-analytics-exporter into the shared actual-analytics-data volume for Grafana.

EXPORTER_URL="${EXPORTER_URL:-http://127.0.0.1:3085}"
CONTAINER_NAME="${CONTAINER_NAME:-actual-analytics-exporter}"
EXPORT_DIR="${EXPORT_DIR:-/var/lib/docker/volumes/actual-analytics-data/_data}"
DEST_PATH="${EXPORT_DIR}/db.sqlite"

echo "=== Actual Budget Read-Only SQLite Snapshot Pipeline ==="

# 1. Trigger export via loopback HTTP endpoint if reachable, else docker exec
if command -v curl >/dev/null 2>&1 && curl -fsS -X POST "${EXPORTER_URL}/api/export" >/dev/null 2>&1; then
    echo "✓ Triggered export via ${EXPORTER_URL}/api/export"
elif docker ps --filter "name=^/${CONTAINER_NAME}$" --format "{{.Names}}" | grep -q "${CONTAINER_NAME}"; then
    echo "Triggering snapshot export inside ${CONTAINER_NAME}..."
    docker exec "${CONTAINER_NAME}" node -e '
      fetch("http://127.0.0.1:3085/api/export", { method: "POST" })
        .then(async (r) => {
          const body = await r.text();
          if (!r.ok) { console.error(body); process.exit(1); }
          console.log(body);
        })
        .catch((err) => { console.error(err); process.exit(1); });
    '
    echo "✓ Container snapshot export successful."
else
    echo "❌ Neither ${EXPORTER_URL} nor container ${CONTAINER_NAME} is reachable." >&2
    exit 1
fi

# 2. Verify destination file exists on shared volume
if [ -f "$DEST_PATH" ]; then
    chmod 644 "$DEST_PATH" || true
    FILE_SIZE=$(wc -c < "$DEST_PATH" | tr -d ' ')
    echo "✓ Replicated database available at: $DEST_PATH ($FILE_SIZE bytes, chmod 644)"
else
    echo "⚠️ Warning: $DEST_PATH not found on host volume path. Check actual-analytics-data mount." >&2
fi

echo "=== Sync complete ==="
