# Financial UI Inspector (`tools/ui-inspector`)

Project-native Playwright visual inspector and **4-point mechanical reconciliation engine** for the `selfhosted` Actual Budget + Grafana Financial Intelligence stack.

## Capabilities

1. **Grafana Capture (`capture-grafana`)**:
   - Discovers all dashboards inside the `Financial Intelligence` folder (case-insensitive normalized match mirroring `monitoring/grafana/enforce_folder_acls.py`).
   - Runs strictly sequentially (concurrency = 1) to protect Grafana's tight container RAM limit on `bjorn`.
   - Expands collapsed rows, step-scrolls Grafana 11.2's lazy-rendered scroll container, passively intercepts `/api/ds/query` DataFrames, supports `--var k=v` scenario sweeps, captures crisp per-row (`1920x1080`) and per-panel PNGs, and flags `query_error`, `no_data`, `nan_or_null`, `broken_unit_suspect`, `table_truncated_or_clipped`, and `stale_snapshot`.
2. **Actual Budget Capture (`capture-actual`)**:
   - Strictly **read-only** Playwright navigation using a persistent gitignored Chromium profile (`IndexedDB`/`OPFS` cache persisted across runs).
   - Waits deterministically for Actual's SQLite-WASM + CRDT sync to settle.
   - Captures Accounts sidebar (`For Budget`, `Off Budget`, `Closed`, `[J]`/`[P]`/`Joint` owner tags), multi-month Budget view bands + structured rows, Account registers & Account Notes drawers (`all-open` default, always including `Household Profile`), Schedules, and Reports.
3. **4-Point Mechanical Reconciliation (`reconcile`)**:
   - **A**: Actual Budget UI DOM (`actual_ui_snapshot.json`)
   - **B**: Live Actual Budget CRDT (`@actual-app/api` read-only sync)
   - **B'**: Exported Analytics SQLite (`analytics.sqlite` safely snapshotted from `bjorn` via `sqlite3 .backup`)
   - **C**: Grafana rendered DOM + intercepted `/api/ds/query` DataFrames (`grafana_snapshot.json`)
   - Enforces Actual SQLite camelCase columns (`isParent`, `isChild`, `transferred_id`), verifies split-transaction parity (`isChild=0` vs `isParent=0`), checks `meta_export_status` (`exported_at_utc`, `exported_at_epoch`, `source_tx_count`), surfaces `meta_validation_issues` & unclassified open accounts across 100% of open accounts (gracefully degrading before `meta_*` exists), and flags variance `> $1.00`.

## Quick Start

```bash
# 1. Install dependencies (uses cached Chromium at ~/Library/Caches/ms-playwright/chromium-*)
npm --prefix tools/ui-inspector install

# 2. Configure local credentials (gitignored, chmod 600)
cp tools/ui-inspector/.env.example tools/ui-inspector/.env.local
chmod 600 tools/ui-inspector/.env.local
# Edit tools/ui-inspector/.env.local with Grafana Admin/Editor + Actual credentials

# 3. Validate setup with zero network mutations or screenshots
npm --prefix tools/ui-inspector run inspect -- audit-bundle --dry-run

# 4. Run full capture + 4-point reconciliation (defaults: --accounts all-open --prune-days 14)
npm --prefix tools/ui-inspector run inspect -- audit-bundle
```

## CLI Subcommands

| Command | Description |
| :--- | :--- |
| `login [grafana\|actual\|all] [--headed]` | Authenticate and persist gitignored session state (`0600`/`0700`) |
| `capture-grafana [--uid <uid>] [--var k=v] [--mobile]` | Capture Grafana `Financial Intelligence` dashboards + DataFrames |
| `capture-actual [--months 2] [--accounts all-open\|sample\|<csv>]` | Read-only capture of Actual Budget UI, registers, and Notes drawers |
| `reconcile [--run-dir <dir>] [--sqlite <path>] [--threshold-cents 100]` | Execute 4-point reconciliation into `reconciliation_diff.json` + `.md` |
| `audit-bundle [--dry-run] [--accounts all-open] [--prune-days 14]` | Full end-to-end capture, reconciliation, `manifest.json`, and retention prune |
| `prune [--days 14]` | Delete local capture bundles older than `<days>` |

## Security & Secret Hygiene

- **NEVER** commit `.env.local`, `.artifacts/`, `storageState*.json`, or `*.sqlite`.
- Auth artifacts live under `.artifacts/ui-inspector/.auth/` (`chmod 700` dir, `chmod 600` files).
- Remote-First guard rejects `localhost`/`127.0.0.1` URLs unless `--allow-local` is passed explicitly for hermetic mock testing or staging.

## Testing

```bash
npm --prefix tools/ui-inspector run build
npm --prefix tools/ui-inspector test
```
