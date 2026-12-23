# Grafana Dashboards

This directory contains declarative JSON dashboard definitions provisioned automatically by Grafana upon container startup.

## Provisioned Dashboards Overview

Dashboards placed in this directory are monitored and hot-reloaded by the Grafana file provider configured in `monitoring/grafana/provisioning/dashboards/dashboards.yml`.

### Standard Homelab Dashboards:
1. **Host Overview & Capacity (bjorn)** (`host-metrics.json`):
   - UID: `host-overview`
   - Focus: Live root `/host` filesystem utilization (Total, Used, Free in GB, % Used), RAM & Swap breakdown (MemTotal, MemAvailable, SwapUsed), CPU % with load averages (1m/5m/15m), host network throughput.
2. **Container Telemetry & Attribution** (`container-metrics.json`):
   - UID: `container-telemetry`
   - Focus: Top 10 CPU-consuming containers, Top 10 Memory-consuming containers (working set bytes), container network throughput (RX / TX), and disk I/O throughput (Read / Write). Includes container multi-select variable filter.
3. **Disaster Recovery & Backup Health** (`dr-and-backups.json`):
   - UID: `dr-and-backups`
   - Focus: Service Backup Freshness Gauge (<24h green, 24-26h yellow, >26h red), Recovery Time Objective (RTO) and Recovery Point Objective (RPO) historical trends, backup archive size tracking over time, and automated failover DR drill status with plain-English ELI5 tooltips.
4. **VictoriaMetrics TSDB Vitals**:
   - Focus: Ingestion rate (samples/sec), active time-series count, storage size on disk, query latency percentiles.
5. **BTC 15m Up/Down Trading & Telemetry Hub** (`btcupdown/btcupdown.json`):
   - UID: `btcupdown-main`
   - Focus: Strategy leaderboard ranked by bankroll and net profit, bankroll time series, live open positions and watching state, trade tape with venue fee breakdown, 15m BTC cycle registry with Vixxy locks & Kalshi settlements, and BYOC live/dry-run action sink execution audit log. Allowed to Viewer role under folder RBAC.

### Financial Intelligence Suite (`financial-intelligence/`, Editor/Admin RBAC Only):
Generated deterministically via `python3 tools/grafana_finance/generate.py` (drift-checked in CI via `--check`), linked via the shared `fin-intel` top navigation bar, and powered by `actual-analytics-exporter`'s canonical `meta_*` tables and `v_*` SQLite views:
1. **`01-executive-overview.json`** (`uid: fin-01-overview`) — Snapshot freshness & metadata health strip, Total Net Worth vs After-Tax Financial Net Worth (excl. vehicles), deployable runway cash, baseline runway gauge, true savings rate (incl. pre-tax), monthly FCF, liquidity & tax donuts, 100%-live Executive Health Scorecard, and 7-rung FOO capital allocation preview.
2. **`02-cashflow-budgeting.json`** (`uid: fin-02-cashflow`) — Monthly/yearly net-of-refunds operating spend, amortized CapEx cost, 12-month cash flow trend, anchor-month cumulative spend velocity, true Actual Budget rollover envelope health (`v_envelope_balances`), spend-tier breakdown, Z-score outlier radar, and category volatility index.
3. **`03-assets-liquidity-tax.json`** (`uid: fin-03-assets`) — Liquidity ladder (`T0_instant` through `T5_illiquid_physical`), tax-location efficiency matrix with interactive Pre-Tax Haircut %, monthly Net Worth & investable portfolio trajectory, normalized sector exposure (`meta_account_sectors`) with earner correlation flags, and global account directory with cost basis/gain tracking.
4. **`04-debt-liabilities.json`** (`uid: fin-04-debt`) — Interest-bearing debt KPIs, weighted-average effective after-tax APR, monthly/annual interest burn, Credit Card Float (`L0`) vs T0 cash coverage, collateralized debt LTV, avalanche-ordered hurdle-rate verdict table (`$invest_hurdle_apr`), and interactive extra-payment amortization simulator (`$extra_monthly_payment`).
5. **`05-stress-test-fire.json`** (`uid: fin-05-stress-fire`) — Interactive downturn stress lab (`$job_loss_mode`, `$burn_mode`, `$equity_drawdown_pct`, `$realestate_drawdown_pct`, `$sector_shock`, `$tax_haircut_pct`, `$real_return_pct`, `$swr_pct`), dual-earner job-loss runway matrix, stressed liquidity waterfall survival timeline, sector double-jeopardy impact, financial milestones, and after-tax FIRE crossover & coast-downshift payout horizons.
6. **`06-life-strategy-lenses.json`** (`uid: fin-06-lenses`) — Age-aware Dollar-Utility Multi-Lens Planner (`$current_age`, `$target_retirement_age`, `$retirement_annual_spend`, `$annual_experience_budget`, `$real_return_pct`, `$swr_pct`), Coast-FIRE Readiness & Surplus/Gap, Annual Experience Bucket utilization gauge, Mortgage Side-Fund Payoff ETA, 4-Lens monthly capital allocation comparison (Dollar-Utility Primary, AI-Resilience Fortress, Coast-FIRE Optionality, Tax-Efficiency Max), Retirement-Age Sensitivity Matrix (45–65), Age 25→75 Over-Saving & Wealth Trajectory, and zero-sacrifice Normal-Cost Tax Hygiene Checklist.

## Adding Custom Dashboards
1. Build or customize a dashboard in the Grafana UI (`https://monitoring.cloud.jacobmiller22.com`).
2. Export the dashboard JSON (**Dashboard Settings** -> **JSON Model** -> **Save to file**).
3. Save the JSON file in this directory (`monitoring/grafana/dashboards/<dashboard-name>.json`).
4. Commit the JSON file to Git to ensure configuration parity across redeployments.
