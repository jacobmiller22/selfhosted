# Actual Budget Read-Only Analytics Exporter (`actual-analytics-exporter`)

Strictly read-only sidecar service that syncs the Actual Budget CRDT snapshot on a 15-minute schedule, materializes `finance-meta` structured Markdown/YAML notes into typed SQLite tables and views (`PRAGMA journal_mode = DELETE`), and atomically swaps `/app/export/db.sqlite` for Grafana.

## Key Properties
- **Zero Transaction Mutations**: Daemon mode (`src/index.ts`, `src/actual-readonly.ts`) only calls `api.init()`, `api.downloadBudget()`, and `api.shutdown()`.
- **HTTP Endpoints (`127.0.0.1:3085`)**:
  - `GET /health` — Export status, freshness age, and `meta_export_status` summary
  - `GET /api/export` — Snapshot file stats + `meta_export_status`
  - `POST /api/export` — Trigger immediate read-only export
  - `GET /metrics` — Prometheus exposition for VictoriaMetrics
- **CLI (`npm run meta -- <subcommand>`)**:
  - `draft` — Inspect Actual accounts/categories/notes and draft `.artifacts/meta-draft.yml`
  - `validate` — Validate a draft YAML file or live notes against the strict schema
  - `apply` — Staging-first (`http://bjorn:5006`) lossless fenced-note upsert; prod requires `--target prod --apply --confirm-prod`
  - `restore` — Rollback notes from a backup JSON snapshot
