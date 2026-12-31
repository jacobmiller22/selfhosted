---
name: financial-ui-inspector
description: Visually inspect live Grafana Financial Intelligence dashboards and Actual Budget web UI with Playwright, extract structured DOM and API state, and run 4-point mechanical reconciliation to catch data drift, stale exports, and visual defects. Trigger with /financial-ui-inspector or before running /financial-audit.
---

# Financial UI Inspector & 4-Point Reconciliation (`/financial-ui-inspector`)

This skill gives Antigravity (and the Financial Planning Expert agent) real visual eyes on **both**:
1. **Grafana UI** (`https://monitoring.cloud.jacobmiller22.com`, `Financial Intelligence` folder, `frser-sqlite-datasource`)
2. **Actual Budget UI** (`https://budget.cloud.jacobmiller22.com`, `actual-server:26.12.0`, strictly **read-only**)

It executes `tools/ui-inspector/` locally on macOS against the public HTTPS ingress URLs, produces a gitignored artifact bundle under `.artifacts/ui-inspector/<run-id>/` (symlinked at `.artifacts/ui-inspector/latest/`), and performs **4-point mechanical reconciliation** so agents never trust stale SQLite snapshots or misleading dashboard panels blindly.

---

## Security & Operational Guardrails

- **Strictly Read-Only**: Never click edit/delete/reconcile/add buttons in Actual Budget or save changes in Grafana.
- **Zero Plaintext Secrets or Financial PII in Git**: NEVER copy, move, or commit `.env.local`, `.artifacts/ui-inspector/`, `storageState*.json`, `analytics.sqlite`, or screenshots into tracked repository paths.
- **Remote-First**: Target `https://monitoring.cloud.jacobmiller22.com` and `https://budget.cloud.jacobmiller22.com`. Never assume `localhost`.
- **Grafana Container Safety**: Captures always run sequentially (concurrency = 1) to respect Grafana's tight container RAM limit on `bjorn`.

---

## Step-by-Step Execution Workflow

```mermaid
flowchart TD
    A[Trigger /financial-ui-inspector] --> B[1. Pre-Flight Dry Run & Auth Check]
    B --> C[2. Run audit-bundle: Grafana + Actual + 4-Point Reconcile]
    C --> D[3. Read manifest.json + reconciliation_report.md + reconciliation_diff.json FIRST]
    D --> E[4. Selective Native Vision Inspection of Priority PNGs]
    E --> F[5. Report Reconciliation & Visual Findings / Handoff to financial-planner]
```

---

### Step 1: Pre-Flight Validation

Verify dependencies, local `.env.local`, and cached Chromium resolution without mutating any files:

```bash
npm --prefix tools/ui-inspector run inspect -- audit-bundle --dry-run
```

If `grafanaAuthConfigured` or `actualAuthConfigured` is `false` and no active `.artifacts/ui-inspector/.auth/` session exists, ask the user to either:
1. Populate gitignored `tools/ui-inspector/.env.local` (copied from `tools/ui-inspector/.env.example`, `chmod 600`), OR
2. Run interactive headed login once:
   ```bash
   npm --prefix tools/ui-inspector run inspect -- login all --headed
   ```

---

### Step 2: Execute Capture & 4-Point Reconciliation Bundle

Run the standard full capture (defaults: `--accounts all-open` capturing all open accounts including `Household Profile`, `--months 2` for current + prior closed budget month, `--threshold-cents 100` for `$1.00` tolerance, and `--prune-days 14` auto-cleanup):

```bash
npm --prefix tools/ui-inspector run inspect -- audit-bundle
```

Optional targeted flags:
- Scenario sweep on Grafana stress-test variables: `--var owner=j --var equity_drawdown=30`
- Mobile layout check: `--mobile`
- Fast subset of accounts: `--accounts sample`
- Single Grafana dashboard: `npm --prefix tools/ui-inspector run inspect -- capture-grafana --uid <dashboard-uid>`

Exit codes:
- `0`: All reconciled metrics within `$1.00` and zero `FAIL` defects.
- `2`: Reconciliation completed cleanly, but one or more variances `> $1.00`, stale exports, or Grafana `FAIL` defects were detected (expected when auditing broken dashboards!).
- `1`: Fatal runtime/auth/network error.

---

### Step 3: Read Structured Index & Reconciliation Outputs FIRST (Context-Budget Hygiene)

**Do NOT blindly open every PNG in the bundle.** Always read the structured machine outputs first using `read_file`:

1. `.artifacts/ui-inspector/latest/manifest.json` — Master index of dashboards, PNG paths (`dashboards[].rowPngs`, `panelPngs`, `defectPanelPngs`), Actual capture PNGs, and metadata coverage counts.
2. `.artifacts/ui-inspector/latest/reconciliation_report.md` — Concise 4-point comparison table (`A` Actual UI <-> `B` Live CRDT <-> `B'` Analytics SQLite <-> `C` Grafana).
3. `.artifacts/ui-inspector/latest/reconciliation_diff.json` — Exact integer-cent deltas, `suspectedRootCause` classifications (`stale_export`, `split_unbalanced`, `split_double_count`, `rollover_semantic_drift`, `cc_float_mismatch`, `regex_account_miss`, `unit_scaling_bug`), `unclassifiedOpenAccounts`, and `metaValidationIssues`.

Interpret the **4-Point Truth Model**:
- **`A == B != B'`**: `bjorn` analytics exporter is stale or broken (`meta_export_status.exported_at_epoch` lag or volume disconnect).
- **`A == B == B' != C`**: Grafana SQL query bug (e.g., split parent double-counting, transfer leakage, fragile `LIKE` regex, or rollover omission).
- **`A != B`**: Client-side Actual UI sync lag or Budget envelope rollover semantics (`zero_budgets.carryover` boolean flag vs raw transaction sum).
- **`C (API DataFrame) != C (Rendered DOM)`**: Grafana panel formatting/unit override bug or truncated table.

---

### Step 4: Selective Native Multimodal Vision Inspection (`read_file`)

Use `read_file` on priority PNGs listed in `manifest.json` so Antigravity's native multimodal vision inspects what the user actually sees:

1. **Always inspect**:
   - `actual/00-sidebar-accounts.png` (Verify On-Budget vs Off-Budget grouping, `[J]`/`[P]`/`Joint` account conventions, and balances)
   - `actual/01-budget-<current-month>-band-01.png` (Verify `To Budget`, rollovers, overspending, and category structure)
   - Top executive row bands from `manifest.json` (`dashboards[].rowPngs[0]`) for visual clarity, hierarchy, color semantics, and label legibility
2. **Always inspect on any defect or variance**:
   - Every PNG listed in `dashboards[].defectPanelPngs`
   - Every PNG listed in `evidenceRefs` of `FAIL`/`WARN` rows in `reconciliation_diff.json`
   - Relevant `actual/02-account-<slug>-notes.png` if diagnosing `finance-meta` classification or account notes
3. **For truncated tables**: Whenever a panel is flagged `table_truncated_or_clipped`, inspect `.artifacts/ui-inspector/latest/grafana_snapshot.json` (`panels[].frames`) for the complete unclipped rows.

---

### Step 5: Report Findings & Handoff Contract

Output a concise summary covering:
1. **Bundle Run ID & Overall Verdict** (`PASS` / `WARN` / `FAIL`)
2. **4-Point Reconciliation Highlights** (table of any variance `> $1.00`, export freshness age, split parity, and root-cause diagnosis)
3. **Visual & UX Defects Observed** (quoting exact panel IDs and PNG paths)
4. **Metadata Classification Coverage** (`classified / open` accounts + any `meta_validation_issues`)

When invoked as Step 1 of `.agents/skills/financial-planner/SKILL.md` (`/financial-audit`), pass the resolved `.artifacts/ui-inspector/latest/` directory path so the Financial Planning Expert can ingest `manifest.json`, `reconciliation_diff.json`, `actual_ui_snapshot.json`, `grafana_snapshot.json`, `analytics.sqlite`, and priority PNGs directly.
