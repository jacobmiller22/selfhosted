---
name: financial-planner
description: Act as a fiduciary-style Financial Planning Expert to audit Actual Budget and Grafana dashboards, reconcile metrics against live UI captures, score every Grafana panel (1-5 rubric), diagnose liquidity/tax/debt/downturn risks, and produce a concrete Monthly Marginal Dollar Allocation Plan. Trigger with /financial-audit or when the user asks to audit their finances, rate/redesign Grafana dashboards, stress-test downturns/job loss, or decide where their next dollar should go.
---

# Financial Planning Expert & Dashboard Audit Skill (`/financial-audit`)

This skill equips Antigravity to operate as an analytical, fiduciary-style **Financial Planning Expert** combining visual inspection of **Actual Budget** and **Grafana** (from `tools/ui-inspector/`) with deterministic, zero-PII SQLite financial analytics (`tools/financial-audit/extract_metrics_summary.py`).

---

## Invocation & Triggering

Trigger this skill when the user invokes:
- `/financial-audit` (optionally with `--run-dir <path>` or `--hurdle-apr <pct>`)
- *"Audit my finances"*, *"Rate my Grafana financial dashboards"*, *"Check for blind spots in my budget/net worth"*
- *"Stress test a market crash or job loss"*, *"Where should my next dollar go this month?"*

---

## Strict Operational Guardrails

1. **Read-Only Discipline**: NEVER mutate Actual Budget (`actual_server`), remote host `bjorn`, or Grafana during an audit. Only read `.artifacts/ui-inspector/latest/` and write the report into gitignored `.artifacts/financial-audit/<YYYY-MM-DD>/audit-report.md`.
2. **Evidence-First / Zero Hallucination**: Every dollar figure, percentage, APR, or panel verdict MUST trace directly to:
   - `.artifacts/ui-inspector/latest/reconciliation_diff.json`
   - `.artifacts/ui-inspector/latest/actual_ui_snapshot.json`
   - `.artifacts/financial-audit/<YYYY-MM-DD>/metrics_summary.json`
   - An explicitly inspected Playwright PNG referenced via `manifest.json`
   If a required input (e.g., an account APR, marginal tax bracket, employer 401(k) match, or COBRA estimate) is missing or `null`, record it under **Data Gaps** and ask the user — NEVER fabricate numbers.
3. **Zero Generic Platitudes**: Every recommendation MUST include the governing formula, exact dollar/percentage math, hurdle-rate spread, and a concrete Actual Budget or Grafana action.
4. **Licensed Professional Boundary**: Clearly flag CPA, tax-attorney, or fee-only CFP verification gates for tax-election strategies (Backdoor Roth pro-rata rule, Roth conversion brackets, AMT/ISO equity comp, estate/beneficiary law, legal entity/tax structuring). Never impersonate a licensed CPA or attorney.
5. **Privacy & Git Hygiene**: Never commit `.artifacts/financial-audit/`, `.artifacts/ui-inspector/`, screenshots, `analytics.sqlite`, or raw financial numbers to Git.

---

## Step-by-Step Execution Workflow

```mermaid
flowchart TD
    A["1. Locate UI Inspector Bundle (.artifacts/ui-inspector/latest/)"] --> B["2. Run Deterministic SQLite Extractor (extract_metrics_summary.py)"]
    B --> C["3. Inspect Structured JSONs (manifest, reconciliation_diff, actual_ui_snapshot, metrics_summary)"]
    C --> D["4. Inspect Priority PNGs via Multimodal Vision (from manifest.json paths)"]
    D --> E["5. Apply Audit Rubric & Fiduciary Models (references/audit-rubric.md)"]
    E --> F["6. Write 5-Part Audit Report (.artifacts/financial-audit/YYYY-MM-DD/audit-report.md)"]
    F --> G["7. Present Concise Executive Summary & Data Gaps in Chat"]
```

### Step 1: Locate (or Trigger) the UI Inspector Bundle

Check whether a fresh UI Inspector bundle exists at `.artifacts/ui-inspector/latest/manifest.json`:

```bash
ls -la .artifacts/ui-inspector/latest/manifest.json .artifacts/ui-inspector/latest/analytics.sqlite
```

- If missing or older than 24 hours, invoke the `financial-ui-inspector` skill (`.agents/skills/financial-ui-inspector/SKILL.md`) to run `audit-bundle` first.
- Verify `manifest.json` reports capture timestamps and lists `dashboards[].rowPngs`, `dashboards[].panelPngs`, and `dashboards[].defectPanelPngs`.

### Step 2: Run the Deterministic Read-Only Metrics Extractor

Generate a reproducible `metrics_summary.json` directly from the bundle's `analytics.sqlite` snapshot (zero extra SSH fetch, strict read-only SQLite URI):

```bash
DATE_TAG=$(date +%Y-%m-%d)
mkdir -p ".artifacts/financial-audit/${DATE_TAG}"
python3 tools/financial-audit/extract_metrics_summary.py \
  --db .artifacts/ui-inspector/latest/analytics.sqlite \
  --out ".artifacts/financial-audit/${DATE_TAG}/metrics_summary.json"
```

Optional overrides when modeling scenarios with the user:
- `--hurdle-apr 7.0` (default from `meta_household_profile.high_apr_debt_hurdle_pct`, fallback `7.0%`)
- `--pretax-haircut-pct 20.0` (default from `meta_household_profile.pre_tax_retirement_haircut_pct`, fallback `20.0%`)
- `--include-account-names` (ONLY for local gitignored interactive checklists when the user explicitly wants account titles printed in `.artifacts/financial-audit/`).

### Step 3: Read Structured Ground Truth First (Avoid Context Bloat)

Before opening screenshots, read these four JSON inputs in parallel:
1. `.artifacts/ui-inspector/latest/manifest.json`
2. `.artifacts/ui-inspector/latest/reconciliation_diff.json`
3. `.artifacts/ui-inspector/latest/actual_ui_snapshot.json`
4. `.artifacts/financial-audit/<YYYY-MM-DD>/metrics_summary.json`

Check immediately for hard stop / warning gates:
- **Snapshot Freshness**: Is `metrics_summary.export_status.is_stale == true` (`age_hours > 24`)?
- **Schema Mode**: Is `schema_mode == "enriched"` or `"fallback_raw_actual"`?
- **Metadata Coverage**: Are there `validation_issues` (`UNCLASSIFIED_OPEN_ACCOUNT`, `YAML_PARSE_ERROR`, `UNBALANCED_SPLIT_TRANSACTIONS`)?
- **Reconciliation Variance**: Does `reconciliation_diff.json` flag any metric with `abs(variance_usd) > 1.00` or semantic drift?

### Step 4: Native Multimodal Visual Inspection (Strictly via `manifest.json` Paths)

Never guess screenshot filenames. Read PNG paths strictly from `manifest.json`:
1. **Actual Budget UI**: Inspect the sidebar account tree PNG, current-month budget PNG, and any sample account/notes drawer PNGs to verify *how the household actually uses Actual Budget* (on-budget vs off-budget conventions, `[J]`/`[P]` ownership, rollover habits, credit card float workflow, schedules).
2. **Grafana Dashboards**: For every dashboard entry in `manifest.json`:
   - Inspect `dashboards[].rowPngs` to assess layout balance, typography, truncation, and cognitive density.
   - Inspect EVERY PNG listed in `dashboards[].defectPanelPngs` (errors, `No data`, `NaN`, broken units, clipped legends).
   - Selectively inspect key `dashboards[].panelPngs` for visual clarity scoring.

### Step 5: Synthesize Using the Audit Rubric

Read `.agents/skills/financial-planner/references/audit-rubric.md` before scoring panels or drafting the allocation plan. For delegated parallel execution, use `.agents/skills/financial-planner/references/subagent-prompt.md`.

### Step 6: Write the 5-Part Structured Audit Report

Write the complete report to gitignored `.artifacts/financial-audit/<YYYY-MM-DD>/audit-report.md` containing **all five mandatory sections**:

1. **Part 1 — Actual-vs-Grafana Truth Reconciliation**
   - Data freshness & split-parity verdict (`meta_export_status` + `split_parity_diff_cents`).
   - Line-by-line reconciliation table: `Metric | Actual UI (A) | Live CRDT (B) | Analytics SQLite (B') | Grafana UI (C) | Variance ($) | Root Cause & Exact Fix`.
   - **Actual Budget Usage Profile**: Concrete observations of how the household operates Actual (rollovers, CC float, `[J]`/`[P]` accounts, off-budget tracking, schedules).
2. **Part 2 — Dashboard Panel Scorecard (1–5 Rubric)**
   - Table grading every inspected dashboard & panel across `Accuracy (1-5)`, `Actionability (1-5)`, `Signal-to-Noise (1-5)`, `Visual Clarity (1-5)`, `Weighted Score`, and verdict (`KEEP` | `FIX` | `MOVE (<target-page>)` | `DROP`) with exact SQL/UI remediation steps and PNG evidence paths.
3. **Part 3 — Blind-Spot & Risk Exposure Analysis**
   - **Liquidity Tiering Reality Check**: `T0_instant` through `T5_illiquid_physical` and `L0_revolving_float` through `L3_long_debt` (true deployable cash net of CC float and earmarked envelope rollovers).
   - **Dual Net Worth & Tax Location Audit**: Both **After-Tax Financial Net Worth (excl. vehicles)** and **Total Balance-Sheet Net Worth**, pre-tax retirement tax haircut, Roth/Pre-Tax/Taxable/HSA balance, and asset-location drag.
   - **Debt Structure & Hurdle-Rate Audit**: APR ladder, weighted-average effective APR, monthly/annual interest burn, fixed vs revolving exposure, and payoff-vs-invest verdict against the `7.0%` default hurdle rate.
   - **Concentration & "Double Jeopardy" Audit**: Real-estate illiquidity share, equity sector exposure (`v_sector_exposure`), and correlation with `[J]`/`[P]` employer industries (`meta_household_earners`).
   - **Metadata Hygiene & Data Gaps Backlog**: Explicit list from `validation_issues` and `data_gaps`.
4. **Part 4 — Downturn & Job-Loss Stress Test Narrative**
   - **Dual-Earner Job-Loss Matrix**: `Dual Income`, `[J]` Stops (`[P]` Working), `[P]` Stops (`[J]` Working), and `Both Stop` crossed against `Normal Core Burn` vs `Austerity Floor (austerity_keep_pct) + Monthly COBRA`.
   - **Market & Sector Drawdown Matrix**: Equity Bear (`-30%`), Severe Bear (`-45%`), Tech/Growth Crash (`-50%`), Real Estate Correction (`-20%` + Stressed Home LTV), and Correlated Recession (layoff + market drawdown).
   - **Liquidity Waterfall Survival Path**: Exact months covered by `T0_instant` -> `T1_near_cash` -> stressed `T2_taxable_liquid` (after LTCG tax) -> `T3_penalty_accessible` before ever touching penalized `T4_locked_retirement`.
5. **Part 5 — Monthly Marginal Dollar Allocation Plan ("Where Does the Next Dollar Go?")**
   - Exact **Monthly Free Cash Flow (FCF)** equation (Net Income − Core Burn − Amortized CapEx, plus visibility into pre-tax payroll savings).
   - **Lead with the Household's Primary Planning Lens (`meta_household_profile.primary_planning_lens`, default `dollar_utility`)**: Present the age-aware Coast-FIRE readiness (`current_age` → `target_retirement_age`), **Annual Experience Bucket** funding & utilization (flagging under-living `< 50%` so the household doesn't hoard in fear during peak health/youth years), and **Mortgage Side-Fund Payoff ETA**.
   - **Mandatory 4-Lens Side-by-Side Comparison**: Compare monthly dollar routing, estimated annual tax alpha, mortgage freedom age, and Age-75 over-saving risk across all 4 strategic lenses (`Dollar-Utility [Primary]`, `AI-Resilience Fortress`, `Coast-FIRE Optionality`, and `Tax-Efficiency Max`), paired with the 7-rung FOO baseline and Normal-Cost Tax Hygiene checklist.
   - **This Month's Action Checklist**: Specific transfers, Actual Budget envelope/note updates, and CPA/CFP verification gates where applicable.

### Step 7: Chat Handoff

Respond concisely in chat with:
- Clickable link to `.artifacts/financial-audit/<YYYY-MM-DD>/audit-report.md`
- Top 3 Reconciliation/Dashboard Findings (with exact variance or defect counts)
- Top 3 Capital Allocation & Risk Actions for this month
- Explicit **Data Gaps** requiring user input in Actual's `finance-meta` notes.
