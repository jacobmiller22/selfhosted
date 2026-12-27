"""Page 05: Downturn Stress Lab, Job-Loss Runway & FIRE Goals (fin-05-stress-fire)."""

from __future__ import annotations

from typing import Any

from ..common import (
    ANCHOR_CTE,
    EFFECTIVE_INCOME_OWNER_EXPR,
    NON_TRANSFER_GUARD,
    SPLIT_TX_GUARD,
    bargauge_panel,
    gauge_panel,
    make_dashboard,
    stat_panel,
    table_panel,
    text_guide_panel,
    unit_override,
    var_custom,
    var_tax_haircut,
)


def _sector_shock_expr(sector_col: str = "s.sector") -> str:
    """Return SQL expression for fractional drawdown (-0.30 = -30%) driven by stress dials."""
    eq_dd = "(CAST('$equity_drawdown_pct' AS REAL) / 100.0)"
    re_dd = "(CAST('$realestate_drawdown_pct' AS REAL) / 100.0)"
    return f"""(
  CASE
    WHEN '$sector_shock' = 'tech_crash' AND LOWER({sector_col}) IN ('tech', 'employer_stock', 'crypto') THEN -0.50
    WHEN '$sector_shock' = 'tech_crash' AND LOWER({sector_col}) IN ('broad_us_equity', 'broad_intl_equity') THEN MIN(-0.20, {eq_dd})
    WHEN '$sector_shock' = 're_fin_crash' AND LOWER({sector_col}) IN ('real_estate', 'financials') THEN -0.40
    WHEN '$sector_shock' = 're_fin_crash' AND LOWER({sector_col}) IN ('broad_us_equity', 'broad_intl_equity', 'tech', 'employer_stock') THEN MIN(-0.20, {eq_dd})
    WHEN '$sector_shock' = 'stagflation' AND LOWER({sector_col}) IN ('broad_us_equity', 'broad_intl_equity', 'tech', 'healthcare', 'financials', 'energy_industrials', 'employer_stock', 'crypto') THEN MIN(-0.25, {eq_dd})
    WHEN '$sector_shock' = 'stagflation' AND LOWER({sector_col}) = 'bonds_corp' THEN -0.10
    WHEN '$sector_shock' = 'stagflation' AND LOWER({sector_col}) = 'real_estate' THEN MIN(-0.10, {re_dd})
    WHEN LOWER({sector_col}) IN ('broad_us_equity', 'broad_intl_equity', 'tech', 'healthcare', 'financials', 'energy_industrials', 'employer_stock', 'crypto') THEN {eq_dd}
    WHEN LOWER({sector_col}) = 'real_estate' THEN {re_dd}
    WHEN LOWER({sector_col}) = 'bonds_corp' THEN {eq_dd} * 0.20
    ELSE 0.0
  END
)"""


def _burn_multiplier_expr() -> str:
    return "(CASE WHEN '$sector_shock' = 'stagflation' THEN 1.10 ELSE 1.00 END)"


def _active_burn_sql_cte() -> str:
    mult = _burn_multiplier_expr()
    return f"""burn_stats AS (
  SELECT
    COALESCE(-SUM(CASE WHEN mc.include_in_core_burn = 1 THEN t.amount ELSE 0 END) / 100.0 / 3.0, 0.0) AS normal_burn,
    COALESCE(-SUM(CASE WHEN mc.include_in_core_burn = 1 THEN t.amount * (mc.austerity_keep_pct / 100.0) ELSE 0 END) / 100.0 / 3.0, 0.0) AS austerity_burn
  FROM transactions t
  JOIN accounts a ON t.acct = a.id
  JOIN meta_categories mc ON t.category = mc.category_id
  LEFT JOIN payees p ON t.description = p.id
  CROSS JOIN anchor_dt ad
  WHERE {SPLIT_TX_GUARD}
    AND COALESCE(a.tombstone, 0) = 0
    AND COALESCE(a.offbudget, 0) = 0
    AND {NON_TRANSFER_GUARD}
    AND mc.is_income = 0
    AND t.date >= CAST(strftime('%Y%m%d', date(ad.max_iso, '-89 day')) AS INTEGER)
    AND t.date <= ad.max_d
),
selected_burn AS (
  SELECT
    bs.normal_burn * {mult} AS normal_burn,
    bs.austerity_burn * {mult} AS austerity_burn,
    (bs.austerity_burn + hp.monthly_cobra_usd) * {mult} AS austerity_cobra_burn,
    (CASE
      WHEN '$burn_mode' = 'normal' THEN bs.normal_burn
      WHEN '$burn_mode' = 'austerity' THEN bs.austerity_burn
      ELSE bs.austerity_burn + hp.monthly_cobra_usd
    END) * {mult} AS active_burn
  FROM burn_stats bs
  CROSS JOIN meta_household_profile hp
),
incomes AS (
  SELECT
    COALESCE(SUM(CASE WHEN {EFFECTIVE_INCOME_OWNER_EXPR} = 'j' THEN t.amount ELSE 0 END) / 100.0 / 3.0, 0.0) AS inc_j,
    COALESCE(SUM(CASE WHEN {EFFECTIVE_INCOME_OWNER_EXPR} = 'p' THEN t.amount ELSE 0 END) / 100.0 / 3.0, 0.0) AS inc_p,
    COALESCE(SUM(CASE WHEN {EFFECTIVE_INCOME_OWNER_EXPR} NOT IN ('j', 'p') THEN t.amount ELSE 0 END) / 100.0 / 3.0, 0.0) AS inc_joint
  FROM transactions t
  JOIN accounts a ON t.acct = a.id
  LEFT JOIN meta_accounts ma ON ma.account_id = t.acct
  JOIN meta_categories mc ON t.category = mc.category_id
  LEFT JOIN payees p ON t.description = p.id
  CROSS JOIN anchor_dt ad
  WHERE {SPLIT_TX_GUARD}
    AND COALESCE(a.tombstone, 0) = 0
    AND COALESCE(a.offbudget, 0) = 0
    AND {NON_TRANSFER_GUARD}
    AND mc.is_income = 1
    AND t.date >= CAST(strftime('%Y%m%d', date(ad.max_iso, '-89 day')) AS INTEGER)
    AND t.date <= ad.max_d
)"""


def _stressed_accounts_cte() -> str:
    haircut = "CAST('$tax_haircut_pct' AS REAL)"
    shock = _sector_shock_expr("s.sector")
    return f"""acct_shock AS (
  SELECT
    s.account_id,
    SUM(s.weight * {shock}) AS weighted_shock
  FROM meta_account_sectors s
  GROUP BY s.account_id
),
stressed_accts AS (
  SELECT
    v.*,
    CASE
      WHEN v.side = 'asset' AND v.balance_usd > 0
        THEN v.balance_usd * (1.0 + COALESCE(sh.weighted_shock, 0.0))
      ELSE v.balance_usd
    END AS stressed_gross_usd,
    CASE
      WHEN v.tax_treatment = 'pre_tax_deferred'
        THEN (CASE WHEN v.side = 'asset' AND v.balance_usd > 0 THEN v.balance_usd * (1.0 + COALESCE(sh.weighted_shock, 0.0)) ELSE v.balance_usd END) * (1.0 - ({haircut} / 100.0))
      ELSE (CASE WHEN v.side = 'asset' AND v.balance_usd > 0 THEN v.balance_usd * (1.0 + COALESCE(sh.weighted_shock, 0.0)) ELSE v.balance_usd END)
    END AS stressed_after_tax_usd,
    CASE
      WHEN v.tax_treatment = 'pre_tax_deferred'
        THEN v.balance_usd * (1.0 - ({haircut} / 100.0))
      ELSE v.balance_usd
    END AS base_after_tax_usd
  FROM v_account_classification v
  LEFT JOIN acct_shock sh ON sh.account_id = v.account_id
  WHERE v.is_closed = 0
)"""


def build_stress_fire_dashboard() -> dict[str, Any]:
    haircut = "CAST('$tax_haircut_pct' AS REAL)"
    real_ret = "(CAST('$real_return_pct' AS REAL) / 100.0)"
    swr = "(CAST('$swr_pct' AS REAL) / 100.0)"
    shock_eff = _sector_shock_expr("eff.sector")

    panels = [
        # 0. Plain-English Quick-Reference Guide
        text_guide_panel(
            panel_id=500,
            title="Plain-English Guide: Crash Tests & Financial Independence",
            description="Quick translation of job-loss, market crash, and FIRE terms on this page. Hover any panel's (i) icon for details.",
            h=3,
            y=0,
            content="""
**Quick Glossary** — Hover any panel's **(i)** icon for details:
- **Tight Budget + Health Ins. (COBRA)**: Belt-tightening spending plus ~$1,500/mo temporary health insurance *only* if both earners lose work coverage at once.
- **FIRE & 4% Safe Withdrawal Rule (SWR)**: Having enough invested so withdrawing **4% per year** pays your living expenses indefinitely.
- **Coast-FIRE**: Having enough invested *today* that it can grow on its own to fund retirement — even if you stop saving extra money.
""",
        ),
        # 1. Simulated Job-Loss Runway Gauge
        gauge_panel(
            panel_id=501,
            title="Emergency Cash Runway ($job_loss_mode × $burn_mode)",
            description="Months of strict emergency cash (checking + savings only — no unemployment, CD, or investments) under your selected Job Loss and Spending dials. Caps at 36 months when income covers bills.",
            grid_pos={"h": 5, "w": 8, "x": 0, "y": 3},
            unit="suffix: mo",
            min_val=0,
            max_val=36,
            thresholds=[
                {"color": "red", "value": None},
                {"color": "yellow", "value": 3.0},
                {"color": "green", "value": 6.0},
            ],
            sql=f"""
WITH {ANCHOR_CTE},
{_active_burn_sql_cte()},
liquid AS (
  SELECT COALESCE(SUM(balance_usd), 0.0) AS bal
  FROM v_account_classification
  WHERE is_closed = 0 AND include_in_runway = 1
),
rem_inc AS (
  SELECT
    CASE
      WHEN '$job_loss_mode' = 'j_stops' THEN inc_p + inc_joint
      WHEN '$job_loss_mode' = 'p_stops' THEN inc_j + inc_joint
      WHEN '$job_loss_mode' = 'both_stop' THEN inc_joint
      ELSE inc_j + inc_p + inc_joint
    END AS income_mo
  FROM incomes
)
SELECT
  ROUND(
    CASE
      WHEN (sb.active_burn - ri.income_mo) <= 0.01 THEN 36.0
      ELSE MIN(36.0, MAX(0.0, liquid.bal) / (sb.active_burn - ri.income_mo))
    END,
    1
  ) AS "Simulated Runway (mo)"
FROM liquid, selected_burn sb, rem_inc ri
""",
        ),
        # 2. Stressed After-Tax Financial Net Worth
        stat_panel(
            panel_id=502,
            title="After-Tax Financial Net Worth (After Market Drop)",
            description="Your spendable financial net worth (excluding cars) after applying the selected Stock Market Drop %, Home Value Drop %, Sector Shock, and future 401(k) taxes.",
            grid_pos={"h": 5, "w": 8, "x": 8, "y": 3},
            thresholds=[
                {"color": "red", "value": None},
                {"color": "yellow", "value": 100000},
                {"color": "green", "value": 250000},
            ],
            sql=f"""
WITH {_stressed_accounts_cte()}
SELECT
  ROUND(COALESCE(SUM(CASE WHEN asset_class != 'vehicle' THEN stressed_after_tax_usd ELSE 0.0 END), 0.0), 2) AS "Stressed After-Tax Financial NW"
FROM stressed_accts
""",
        ),
        # 3. Stressed Investable Portfolio (After-Tax)
        stat_panel(
            panel_id=503,
            title="Investable Portfolio (After Market Drop)",
            description="What your retirement and brokerage investments would be worth right after the selected market crash (after estimated future 401(k) taxes).",
            grid_pos={"h": 5, "w": 8, "x": 16, "y": 3},
            thresholds=[
                {"color": "red", "value": None},
                {"color": "yellow", "value": 100000},
                {"color": "green", "value": 200000},
            ],
            sql=f"""
WITH {_stressed_accounts_cte()}
SELECT
  ROUND(COALESCE(SUM(CASE WHEN side = 'asset' AND include_in_fire_portfolio = 1 THEN stressed_after_tax_usd ELSE 0.0 END), 0.0), 2) AS "Stressed Investable ($)"
FROM stressed_accts
""",
        ),
        # 4. Single-Earner & Dual-Earner Job-Loss Matrix (Normal Core Burn vs Austerity + COBRA)
        table_panel(
            panel_id=504,
            title="Job-Loss Survival Matrix (Normal Lifestyle vs. Tight Budget + Health Ins.)",
            description="Shows all 4 job-loss scenarios under both Normal Bills and Tight Budget + Health Insurance (COBRA), using strict emergency cash only.",
            grid_pos={"h": 6, "w": 24, "x": 0, "y": 8},
            sql=f"""
WITH {ANCHOR_CTE},
{_active_burn_sql_cte()},
liquid AS (
  SELECT COALESCE(SUM(balance_usd), 0.0) AS bal
  FROM v_account_classification
  WHERE is_closed = 0 AND include_in_runway = 1
),
scenarios AS (
  SELECT 1 AS ord, 'Dual Income (Baseline)' AS sc, inc_j + inc_p + inc_joint AS rem_inc FROM incomes
  UNION ALL
  SELECT 2, 'Earner P Stops (J Working Alone)', inc_j + inc_joint FROM incomes
  UNION ALL
  SELECT 3, 'Earner J Stops (P Working Alone)', inc_p + inc_joint FROM incomes
  UNION ALL
  SELECT 4, 'Both Earners Stop (Zero Paycheck)', inc_joint FROM incomes
)
SELECT
  s.sc AS "Income Scenario",
  ROUND(s.rem_inc, 2) AS "Remaining Pay/mo",
  ROUND(sb.normal_burn, 2) AS "Normal Bills",
  CASE
    WHEN (sb.normal_burn - s.rem_inc) <= 0.01 THEN '∞ (Surplus)'
    ELSE printf('%.1f mo', MAX(0.0, l.bal) / (sb.normal_burn - s.rem_inc))
  END AS "Normal Runway",
  ROUND(sb.austerity_cobra_burn, 2) AS "Tight Budget + Health Ins.",
  CASE
    WHEN (sb.austerity_cobra_burn - s.rem_inc) <= 0.01 THEN '∞ (Surplus)'
    ELSE printf('%.1f mo', MAX(0.0, l.bal) / (sb.austerity_cobra_burn - s.rem_inc))
  END AS "Tight Budget Runway",
  CASE
    WHEN (sb.active_burn - s.rem_inc) <= 0.01 THEN '🟢 SELF-SUSTAINING'
    WHEN (MAX(0.0, l.bal) / (sb.active_burn - s.rem_inc)) >= hp.emergency_fund_target_months THEN '🟢 SAFE'
    WHEN (MAX(0.0, l.bal) / (sb.active_burn - s.rem_inc)) >= 3.0 THEN '🟡 CAUTION'
    ELSE '🔴 CRITICAL'
  END AS "Status ($burn_mode)"
FROM scenarios s
CROSS JOIN selected_burn sb
CROSS JOIN liquid l
CROSS JOIN meta_household_profile hp
ORDER BY s.ord ASC
""",
            overrides=[
                unit_override("Remaining Pay/mo", "currencyUSD"),
                unit_override("Normal Bills", "currencyUSD"),
                unit_override("Tight Budget + Health Ins.", "currencyUSD"),
                {"matcher": {"id": "byName", "options": "Status ($burn_mode)"}, "properties": [{"id": "custom.align", "value": "center"}]},
            ],
        ),
        # 5. Strict No-Extras Runway vs Cushion Comparison (Conservative Floor)
        table_panel(
            panel_id=510,
            title="Emergency Runway: Strict Cash Only vs. Extra Cushions",
            description="Worst-case floor (strict checking/savings cash only) compared with adding your Couch CD or estimated unemployment benefits.",
            grid_pos={"h": 7, "w": 12, "x": 0, "y": 14},
            sql=f"""
WITH {ANCHOR_CTE},
{_active_burn_sql_cte()},
reserves AS (
  SELECT
    COALESCE(SUM(CASE WHEN include_in_runway = 1 THEN balance_usd ELSE 0.0 END), 0.0) AS strict_cash,
    COALESCE(SUM(CASE WHEN liquidity_tier IN ('T0_instant', 'T1_near_cash', 'L0_revolving_float') THEN balance_usd ELSE 0.0 END), 0.0) AS cash_plus_cd
  FROM v_account_classification
  WHERE is_closed = 0
),
cases AS (
  SELECT 1 AS ord, 'Both Stop (Austerity+COBRA)' AS lbl, MAX(1.0, sb.austerity_cobra_burn - i.inc_joint) AS gap, 3000.0 AS ui_mo FROM selected_burn sb, incomes i
  UNION ALL
  SELECT 2, 'Both Stop (Normal Burn)', MAX(1.0, sb.normal_burn - i.inc_joint), 3000.0 FROM selected_burn sb, incomes i
  UNION ALL
  SELECT 3, 'J Stops / P Only (Austerity+COBRA)', MAX(0.0, sb.austerity_cobra_burn - (i.inc_p + i.inc_joint)), 1500.0 FROM selected_burn sb, incomes i
  UNION ALL
  SELECT 4, 'P Stops / J Only (Austerity+COBRA)', MAX(0.0, sb.austerity_cobra_burn - (i.inc_j + i.inc_joint)), 1500.0 FROM selected_burn sb, incomes i
)
SELECT
  c.lbl AS "Stress Case",
  CASE WHEN c.gap <= 0.01 THEN '∞' ELSE printf('%.1f mo', MAX(0.0, r.strict_cash) / c.gap) END AS "Strict Cash Only",
  CASE WHEN c.gap <= 0.01 THEN '∞' ELSE printf('%.1f mo', MAX(0.0, r.cash_plus_cd) / c.gap) END AS "+ Couch CD",
  CASE WHEN c.gap <= 0.01 THEN '∞' ELSE printf('%.1f mo', (MAX(0.0, r.strict_cash) + (c.ui_mo * 6.0)) / c.gap) END AS "+ Est. Unemployment"
FROM cases c
CROSS JOIN reserves r
ORDER BY c.ord ASC
""",
        ),
        # 6. Liquidity Waterfall Survival Timeline (Stressed Markets)
        table_panel(
            panel_id=505,
            title="Step-by-Step Cash Survival Order (During a Crash)",
            description="Shows how long you survive step-by-step during a market crash: Checking -> Savings/CD -> Taxable Brokerage (after capital-gains tax) -> Roth/HSA before ever touching locked 401(k)s.",
            grid_pos={"h": 7, "w": 12, "x": 12, "y": 14},
            sql=f"""
WITH {ANCHOR_CTE},
{_active_burn_sql_cte()},
{_stressed_accounts_cte()},
net_deficit AS (
  SELECT
    MAX(1.0, sb.active_burn - (
      CASE
        WHEN '$job_loss_mode' = 'j_stops' THEN i.inc_p + i.inc_joint
        WHEN '$job_loss_mode' = 'p_stops' THEN i.inc_j + i.inc_joint
        WHEN '$job_loss_mode' = 'both_stop' THEN i.inc_joint
        ELSE 0.0
      END
    )) AS burn_gap
  FROM selected_burn sb, incomes i
),
stages AS (
  SELECT
    1 AS ord,
    '1. T0 Cash (Net CC Float)' AS stage,
    MAX(0.0, COALESCE(SUM(CASE WHEN liquidity_tier IN ('T0_instant', 'L0_revolving_float') THEN balance_usd ELSE 0.0 END), 0.0)) AS avail_usd
  FROM stressed_accts
  UNION ALL
  SELECT
    2,
    '2. T1 Near-Cash (HYSA/CD)',
    MAX(0.0, COALESCE(SUM(CASE WHEN liquidity_tier = 'T1_near_cash' THEN stressed_gross_usd ELSE 0.0 END), 0.0))
  FROM stressed_accts
  UNION ALL
  SELECT
    3,
    '3. T2 Taxable (Stressed, Net LTCG)',
    MAX(0.0, COALESCE(SUM(
      CASE
        WHEN liquidity_tier = 'T2_taxable_liquid' THEN
          stressed_gross_usd - MAX(0.0, stressed_gross_usd - COALESCE(cost_basis_override_usd, balance_usd * 0.75)) * (hp.ltcg_tax_pct / 100.0)
        ELSE 0.0
      END
    ), 0.0))
  FROM stressed_accts
  CROSS JOIN meta_household_profile hp
  UNION ALL
  SELECT
    4,
    '4. T3 Penalty-Free (Roth/HSA)',
    MAX(0.0, COALESCE(SUM(CASE WHEN liquidity_tier = 'T3_penalty_accessible' AND early_withdrawal_penalty_pct = 0.0 THEN stressed_after_tax_usd ELSE 0.0 END), 0.0))
  FROM stressed_accts
)
SELECT
  s.stage AS "Liquidity Stage",
  ROUND(s.avail_usd, 2) AS "Available After Drop ($)",
  ROUND(s.avail_usd / nd.burn_gap, 1) AS "Months",
  ROUND(SUM(s.avail_usd / nd.burn_gap) OVER (ORDER BY s.ord ASC), 1) AS "Total Months Covered"
FROM stages s
CROSS JOIN net_deficit nd
ORDER BY s.ord ASC
""",
            overrides=[
                unit_override("Available After Drop ($)", "currencyUSD"),
                unit_override("Months", "suffix: mo"),
                unit_override("Total Months Covered", "suffix: mo"),
            ],
        ),
        # 7. When It Rains It Pours: Sector Drawdown Incl. ~30% Implicit S&P 500 Tech
        table_panel(
            panel_id=506,
            title="When It Rains, It Pours: Crash Impact by Sector (Incl. ~30% S&P 500 Tech)",
            description="Breaks out the ~30% Tech stocks hidden inside US index funds so you can see where a Tech crash hits both your portfolio and Tech career income.",
            grid_pos={"h": 8, "w": 12, "x": 0, "y": 21},
            sql=f"""
WITH earner_sec AS (
  SELECT LOWER(industry_sector) AS industry_sector, GROUP_CONCAT(label, ', ') AS earners
  FROM meta_household_earners
  GROUP BY LOWER(industry_sector)
),
eff_weights AS (
  SELECT s.account_id, 'tech' AS sector, s.weight * 0.30 AS weight
  FROM meta_account_sectors s WHERE LOWER(s.sector) = 'broad_us_equity'
  UNION ALL
  SELECT s.account_id, 'broad_us_equity' AS sector, s.weight * 0.70 AS weight
  FROM meta_account_sectors s WHERE LOWER(s.sector) = 'broad_us_equity'
  UNION ALL
  SELECT s.account_id, LOWER(s.sector) AS sector, s.weight
  FROM meta_account_sectors s WHERE LOWER(s.sector) != 'broad_us_equity'
)
SELECT
  CASE WHEN eff.sector = 'tech' THEN 'tech (incl. 30% S&P)' ELSE eff.sector END AS "Sector",
  ROUND(SUM(v.balance_usd * eff.weight), 2) AS "Before Drop",
  ROUND(AVG({shock_eff}) * 100.0, 1) AS "Drop %",
  ROUND(SUM(v.balance_usd * eff.weight * {shock_eff}), 2) AS "Loss ($)",
  COALESCE(es.earners, '-') AS "Earner",
  CASE
    WHEN es.earners IS NOT NULL AND AVG({shock_eff}) <= -0.20 THEN '🚨 DOUBLE JEOPARDY'
    WHEN AVG({shock_eff}) <= -0.25 THEN '🟠 HEAVY HIT'
    ELSE '🟢 RESILIENT'
  END AS "Signal"
FROM eff_weights eff
JOIN v_account_classification v ON v.account_id = eff.account_id
LEFT JOIN earner_sec es ON es.industry_sector = eff.sector
WHERE v.is_closed = 0
  AND v.side = 'asset'
GROUP BY eff.sector, es.earners
HAVING SUM(v.balance_usd * eff.weight) > 0
ORDER BY "Loss ($)" ASC
""",
            overrides=[
                unit_override("Before Drop", "currencyUSD"),
                unit_override("Drop %", "percent"),
                unit_override("Loss ($)", "currencyUSD"),
                {"matcher": {"id": "byName", "options": "Signal"}, "properties": [{"id": "custom.align", "value": "center"}]},
            ],
        ),
        # 8. Personal Financial Milestone Progress (%)
        bargauge_panel(
            panel_id=507,
            title="Safety & Financial Independence Milestones (%)",
            description="How close you are to your Emergency Fund (excluding 1-mo checking buffer), High-Interest Debt Freedom, 5-Year Invested Bridge (excluding Emergency Fund), Lean FIRE, and Core FIRE ($swr_pct% withdrawal rule).",
            grid_pos={"h": 8, "w": 12, "x": 12, "y": 21},
            unit="percent",
            min_val=0,
            max_val=100,
            thresholds=[
                {"color": "red", "value": None},
                {"color": "yellow", "value": 50},
                {"color": "green", "value": 100},
            ],
            sql=f"""
WITH {ANCHOR_CTE},
{_active_burn_sql_cte()},
port AS (
  SELECT
    COALESCE(SUM(CASE WHEN include_in_runway = 1 THEN balance_usd ELSE 0.0 END), 0.0) AS runway_cash,
    COALESCE(SUM(
      CASE
        WHEN side = 'asset' AND include_in_fire_portfolio = 1 THEN
          CASE WHEN tax_treatment = 'pre_tax_deferred' THEN balance_usd * (1.0 - ({haircut} / 100.0)) ELSE balance_usd END
        ELSE 0.0
      END
    ), 0.0) AS inv_after_tax,
    COALESCE(SUM(
      CASE
        WHEN side = 'asset' AND include_in_fire_portfolio = 1 AND liquidity_tier IN ('T2_taxable_liquid','T3_penalty_accessible') AND early_withdrawal_penalty_pct = 0.0 THEN
          CASE WHEN tax_treatment = 'pre_tax_deferred' THEN balance_usd * (1.0 - ({haircut} / 100.0)) ELSE balance_usd END
        ELSE 0.0
      END
    ), 0.0) AS bridge_usd
  FROM v_account_classification
  WHERE is_closed = 0
),
high_debt AS (
  SELECT COALESCE(SUM(CASE WHEN vs_hurdle_action = 'PAY_OFF_PRIORITY' THEN principal_usd ELSE 0.0 END), 0.0) AS high_usd
  FROM v_debt_inventory
),
targets AS (
  SELECT
    sb.normal_burn AS core_mo,
    MAX(hp.emergency_fund_floor_usd, hp.emergency_fund_target_months * sb.austerity_cobra_burn) AS ef_target,
    COALESCE(hp.fire_lean_annual_usd, MAX(12000.0, sb.austerity_burn * 12.0)) AS lean_yr,
    COALESCE(hp.fire_core_annual_usd, MAX(24000.0, sb.normal_burn * 12.0)) AS core_yr
  FROM selected_burn sb
  CROSS JOIN meta_household_profile hp
)
SELECT '1. Emergency Fund (Excl. 1-Mo Buffer)' AS "Milestone", ROUND(MIN(100.0, (MAX(0.0, p.runway_cash - t.core_mo) / MAX(1.0, t.ef_target)) * 100.0), 1) AS "Progress (%)" FROM port p, targets t
UNION ALL
SELECT '2. High-APR Debt Free', CASE WHEN hd.high_usd <= 0.01 THEN 100.0 ELSE 0.0 END FROM high_debt hd
UNION ALL
SELECT '3. 5-Yr Invested Bridge (Excl. EF)', ROUND(MIN(100.0, (MAX(0.0, p.bridge_usd) / MAX(1.0, t.core_yr * 5.0)) * 100.0), 1) FROM port p, targets t
UNION ALL
SELECT '4. Lean FIRE (After-Tax @ SWR)', ROUND(MIN(100.0, (MAX(0.0, p.inv_after_tax) / MAX(1.0, t.lean_yr / {swr})) * 100.0), 1) FROM port p, targets t
UNION ALL
SELECT '5. Core FIRE (After-Tax @ SWR)', ROUND(MIN(100.0, (MAX(0.0, p.inv_after_tax) / MAX(1.0, t.core_yr / {swr})) * 100.0), 1) FROM port p, targets t
""",
        ),
        # 9. After-Tax FIRE Crossover Matrix (Full-Width w=24 for zero clipping)
        table_panel(
            panel_id=508,
            title="Years to Financial Independence (Normal vs. After a Crash)",
            description="Estimates how many years until your investments can cover Lean, Core, or Fat retirement spending at $swr_pct%/yr — both normally and if a crash hits today.",
            grid_pos={"h": 7, "w": 24, "x": 0, "y": 29},
            sql=f"""
WITH RECURSIVE {ANCHOR_CTE},
{_active_burn_sql_cte()},
{_stressed_accounts_cte()},
annual_pace AS (
  SELECT
    MAX(0.0,
      ((i.inc_j + i.inc_p + i.inc_joint) - sb.normal_burn) * 12.0
      + COALESCE((SELECT SUM(COALESCE(monthly_pretax_401k_usd,0)+COALESCE(monthly_employer_match_usd,0)+COALESCE(monthly_hsa_contrib_usd,0)) * 12.0 FROM meta_household_earners), 0.0)
    ) AS annual_save_usd
  FROM incomes i, selected_burn sb
),
start_ports AS (
  SELECT
    COALESCE(SUM(CASE WHEN side = 'asset' AND include_in_fire_portfolio = 1 THEN base_after_tax_usd ELSE 0.0 END), 0.0) AS base_port,
    COALESCE(SUM(CASE WHEN side = 'asset' AND include_in_fire_portfolio = 1 THEN stressed_after_tax_usd ELSE 0.0 END), 0.0) AS shock_port
  FROM stressed_accts
),
tiers AS (
  SELECT 1 AS ord, 'Lean FIRE (Austerity)' AS tier, COALESCE(hp.fire_lean_annual_usd, MAX(12000.0, sb.austerity_burn * 12.0)) AS annual_need FROM selected_burn sb CROSS JOIN meta_household_profile hp
  UNION ALL
  SELECT 2, 'Core FIRE (Current Living)', COALESCE(hp.fire_core_annual_usd, MAX(24000.0, sb.normal_burn * 12.0)) FROM selected_burn sb CROSS JOIN meta_household_profile hp
  UNION ALL
  SELECT 3, 'Fat FIRE (1.35x Cushion)', COALESCE(hp.fire_fat_annual_usd, MAX(36000.0, sb.normal_burn * 12.0 * 1.35)) FROM selected_burn sb CROSS JOIN meta_household_profile hp
),
sim(yr, base_p, shock_p) AS (
  SELECT 0, sp.base_port, sp.shock_port FROM start_ports sp
  UNION ALL
  SELECT
    s.yr + 1,
    s.base_p * (1.0 + {real_ret}) + ap.annual_save_usd,
    s.shock_p * (1.0 + {real_ret}) + ap.annual_save_usd
  FROM sim s
  CROSS JOIN annual_pace ap
  WHERE s.yr < 40
)
SELECT
  t.tier AS "FIRE Lifestyle Tier",
  ROUND(t.annual_need, 2) AS "Annual Need ($/yr)",
  ROUND(t.annual_need / {swr}, 2) AS "Target Portfolio ($)",
  ROUND((SELECT annual_save_usd FROM annual_pace), 2) AS "Annual Save Pace ($/yr)",
  COALESCE(CAST((SELECT MIN(yr) FROM sim WHERE base_p >= (t.annual_need / {swr})) AS TEXT) || ' yrs', '>40 yrs') AS "Baseline Horizon",
  COALESCE(CAST((SELECT MIN(yr) FROM sim WHERE shock_p >= (t.annual_need / {swr})) AS TEXT) || ' yrs', '>40 yrs') AS "Post-Shock Horizon",
  COALESCE(
    '+' || CAST(
      COALESCE((SELECT MIN(yr) FROM sim WHERE shock_p >= (t.annual_need / {swr})), 40)
      - COALESCE((SELECT MIN(yr) FROM sim WHERE base_p >= (t.annual_need / {swr})), 40)
    AS TEXT) || ' yrs',
    '0 yrs'
  ) AS "Crash Delay"
FROM tiers t
ORDER BY t.ord ASC
""",
            overrides=[
                unit_override("Annual Need ($/yr)", "currencyUSD"),
                unit_override("Target Portfolio ($)", "currencyUSD"),
                unit_override("Annual Save Pace ($/yr)", "currencyUSD"),
            ],
        ),
        # 10. Work-Horizon & Coast-FIRE Downshift Payout Table (Full-Width w=24)
        table_panel(
            panel_id=509,
            title="What If I Keep Working 3 to 15 More Years?",
            description="Shows what your portfolio grows to in 3–15 years, what happens if you stop saving today ($0 added), and how much yearly retirement income it safely supports at $swr_pct%/yr.",
            grid_pos={"h": 8, "w": 24, "x": 0, "y": 36},
            sql=f"""
WITH RECURSIVE {ANCHOR_CTE},
{_active_burn_sql_cte()},
{_stressed_accounts_cte()},
annual_pace AS (
  SELECT
    MAX(0.0,
      ((i.inc_j + i.inc_p + i.inc_joint) - sb.normal_burn) * 12.0
      + COALESCE((SELECT SUM(COALESCE(monthly_pretax_401k_usd,0)+COALESCE(monthly_employer_match_usd,0)+COALESCE(monthly_hsa_contrib_usd,0)) * 12.0 FROM meta_household_earners), 0.0)
    ) AS annual_save_usd
  FROM incomes i, selected_burn sb
),
start_ports AS (
  SELECT
    COALESCE(SUM(CASE WHEN side = 'asset' AND include_in_fire_portfolio = 1 THEN base_after_tax_usd ELSE 0.0 END), 0.0) AS base_port,
    COALESCE(SUM(CASE WHEN side = 'asset' AND include_in_fire_portfolio = 1 THEN stressed_after_tax_usd ELSE 0.0 END), 0.0) AS shock_port
  FROM stressed_accts
),
needs AS (
  SELECT
    COALESCE(hp.fire_lean_annual_usd, MAX(12000.0, sb.austerity_burn * 12.0)) AS lean_yr,
    COALESCE(hp.fire_core_annual_usd, MAX(24000.0, sb.normal_burn * 12.0)) AS core_yr,
    COALESCE(hp.fire_fat_annual_usd, MAX(36000.0, sb.normal_burn * 12.0 * 1.35)) AS fat_yr
  FROM selected_burn sb CROSS JOIN meta_household_profile hp
),
sim(yr, base_p, shock_p, coast_p) AS (
  SELECT 0, sp.base_port, sp.shock_port, sp.shock_port FROM start_ports sp
  UNION ALL
  SELECT
    s.yr + 1,
    s.base_p * (1.0 + {real_ret}) + ap.annual_save_usd,
    s.shock_p * (1.0 + {real_ret}) + ap.annual_save_usd,
    s.coast_p * (1.0 + {real_ret})
  FROM sim s
  CROSS JOIN annual_pace ap
  WHERE s.yr < 15
)
SELECT
  '+' || s.yr || ' Yrs' AS "Horizon",
  ROUND(s.base_p, 2) AS "Baseline Portfolio ($)",
  ROUND(s.shock_p, 2) AS "Post-Shock Portfolio ($)",
  ROUND(s.coast_p, 2) AS "If You Stop Saving ($0 Added)",
  ROUND(s.shock_p * {swr}, 2) AS "Safe Yearly Income After Crash",
  CASE
    WHEN (s.shock_p * {swr}) >= n.fat_yr THEN '🚀 FAT FIRE'
    WHEN (s.shock_p * {swr}) >= n.core_yr THEN '🟢 CORE FIRE'
    WHEN (s.shock_p * {swr}) >= n.lean_yr THEN '🟢 LEAN FIRE'
    WHEN (s.shock_p * {swr}) >= (n.lean_yr * 0.5) THEN '🟡 BARISTA / COAST'
    ELSE '🔵 ACCUMULATING'
  END AS "Unlocked Tier (Post-Shock)"
FROM sim s
CROSS JOIN needs n
WHERE s.yr IN (3, 5, 7, 10, 12, 15)
ORDER BY s.yr ASC
""",
            overrides=[
                unit_override("Baseline Portfolio ($)", "currencyUSD"),
                unit_override("Post-Shock Portfolio ($)", "currencyUSD"),
                unit_override("If You Stop Saving ($0 Added)", "currencyUSD"),
                unit_override("Safe Yearly Income After Crash", "currencyUSD"),
                {"matcher": {"id": "byName", "options": "Unlocked Tier (Post-Shock)"}, "properties": [{"id": "custom.align", "value": "center"}]},
            ],
        ),
        # 11. 6 Named Market & Housing Crash Scenarios Side-by-Side
        table_panel(
            panel_id=511,
            title="6 Market & Housing Crash Scenarios Side-by-Side (No Dial Tweaking Needed)",
            description="Instant side-by-side comparison of 6 named downturns (including ~30% implicit Tech inside S&P 500 funds) showing After-Tax Financial Net Worth, Investable Portfolio after drop, Portfolio Loss, and Home % Financed (LTV).",
            grid_pos={"h": 8, "w": 24, "x": 0, "y": 44},
            sql=f"""
WITH presets(ord, name, eq_dd, tech_dd, re_dd) AS (
  SELECT 1, '1. Baseline (No Crash)', 0.0, 0.0, 0.0
  UNION ALL SELECT 2, '2. Broad Stock Bear (-30% Stocks)', -0.30, -0.30, 0.0
  UNION ALL SELECT 3, '3. Tech / AI Crash (-50% Tech, -25% Broad)', -0.25, -0.50, 0.0
  UNION ALL SELECT 4, '4. Housing Correction (-20% Home Value)', 0.0, 0.0, -0.20
  UNION ALL SELECT 5, '5. Severe Bear (-45% Stocks, -10% Home)', -0.45, -0.45, -0.10
  UNION ALL SELECT 6, '6. Correlated Recession (-35% Stocks, -45% Tech, -15% Home)', -0.35, -0.45, -0.15
),
acct_shock AS (
  SELECT
    p.ord,
    s.account_id,
    SUM(
      CASE
        WHEN LOWER(s.sector) = 'broad_us_equity' THEN s.weight * (0.30 * p.tech_dd + 0.70 * p.eq_dd)
        WHEN LOWER(s.sector) IN ('tech', 'employer_stock', 'crypto') THEN s.weight * p.tech_dd
        WHEN LOWER(s.sector) IN ('broad_intl_equity', 'healthcare', 'financials', 'energy_industrials') THEN s.weight * p.eq_dd
        WHEN LOWER(s.sector) = 'real_estate' THEN s.weight * p.re_dd
        WHEN LOWER(s.sector) = 'bonds_corp' THEN s.weight * p.eq_dd * 0.20
        ELSE 0.0
      END
    ) AS w_shock
  FROM presets p
  CROSS JOIN meta_account_sectors s
  GROUP BY p.ord, s.account_id
),
sim AS (
  SELECT
    p.ord,
    p.name,
    SUM(
      CASE
        WHEN v.asset_class != 'vehicle' THEN
          (CASE WHEN v.side = 'asset' AND v.balance_usd > 0 THEN v.balance_usd * (1.0 + COALESCE(sh.w_shock, 0.0)) ELSE v.balance_usd END)
          * (CASE WHEN v.tax_treatment = 'pre_tax_deferred' THEN (1.0 - ({haircut} / 100.0)) ELSE 1.0 END)
        ELSE 0.0
      END
    ) AS fin_nw,
    SUM(
      CASE
        WHEN v.side = 'asset' AND v.include_in_fire_portfolio = 1 THEN
          v.balance_usd * (1.0 + COALESCE(sh.w_shock, 0.0))
          * (CASE WHEN v.tax_treatment = 'pre_tax_deferred' THEN (1.0 - ({haircut} / 100.0)) ELSE 1.0 END)
        ELSE 0.0
      END
    ) AS inv_after,
    SUM(
      CASE
        WHEN v.side = 'asset' AND v.include_in_fire_portfolio = 1 THEN
          v.balance_usd * COALESCE(sh.w_shock, 0.0)
          * (CASE WHEN v.tax_treatment = 'pre_tax_deferred' THEN (1.0 - ({haircut} / 100.0)) ELSE 1.0 END)
        ELSE 0.0
      END
    ) AS inv_loss,
    SUM(CASE WHEN v.account_type = 'mortgage' THEN ABS(v.balance_usd) ELSE 0.0 END) AS mtg_bal,
    SUM(CASE WHEN v.asset_class = 'real_estate' THEN v.balance_usd * (1.0 + COALESCE(sh.w_shock, 0.0)) ELSE 0.0 END) AS re_val
  FROM presets p
  CROSS JOIN v_account_classification v
  LEFT JOIN acct_shock sh ON sh.ord = p.ord AND sh.account_id = v.account_id
  WHERE v.is_closed = 0
  GROUP BY p.ord, p.name
)
SELECT
  name AS "Crash Scenario",
  ROUND(fin_nw, 2) AS "After-Tax Fin. NW ($)",
  ROUND(inv_after, 2) AS "Investable After Drop ($)",
  ROUND(inv_loss, 2) AS "Portfolio Loss ($)",
  ROUND(CASE WHEN re_val > 0 THEN (mtg_bal / re_val) * 100.0 ELSE 0.0 END, 1) AS "Home % Financed (LTV)",
  CASE
    WHEN ord = 1 THEN '🟢 BASELINE'
    WHEN re_val > 0 AND (mtg_bal / re_val) >= 0.90 THEN '🚨 HIGH LTV + CRASH'
    WHEN inv_loss <= -60000 THEN '🟠 SEVERE DROP'
    ELSE '🟡 MANAGEABLE'
  END AS "Severity"
FROM sim
ORDER BY ord ASC
""",
            overrides=[
                unit_override("After-Tax Fin. NW ($)", "currencyUSD"),
                unit_override("Investable After Drop ($)", "currencyUSD"),
                unit_override("Portfolio Loss ($)", "currencyUSD"),
                unit_override("Home % Financed (LTV)", "percent"),
                {"matcher": {"id": "byName", "options": "Severity"}, "properties": [{"id": "custom.align", "value": "center"}]},
            ],
        ),
    ]

    variables = [
        var_custom(
            name="job_loss_mode",
            label="Job Loss Mode",
            options=[
                ("None (Dual Income)", "none"),
                ("Earner J Stops", "j_stops"),
                ("Earner P Stops", "p_stops"),
                ("Both Stop", "both_stop"),
            ],
            default_value="none",
        ),
        var_custom(
            name="burn_mode",
            label="Spending Level",
            options=[
                ("Normal Lifestyle", "normal"),
                ("Tighten-the-Belt Budget", "austerity"),
                ("Tighten-the-Belt + Health Ins. (COBRA)", "austerity_cobra"),
            ],
            default_value="austerity_cobra",
        ),
        var_custom(
            name="equity_drawdown_pct",
            label="Stock Market Drop %",
            options=[("0%", "0"), ("-15%", "-15"), ("-30%", "-30"), ("-45%", "-45"), ("-60%", "-60")],
            default_value="-30",
        ),
        var_custom(
            name="realestate_drawdown_pct",
            label="Home Value Drop %",
            options=[("0%", "0"), ("-10%", "-10"), ("-15%", "-15"), ("-20%", "-20"), ("-30%", "-30")],
            default_value="-15",
        ),
        var_custom(
            name="sector_shock",
            label="Sector Shock Preset",
            options=[
                ("Broad Market", "broad"),
                ("Tech/Growth -50%", "tech_crash"),
                ("RE/Financials -40%", "re_fin_crash"),
                ("Stagflation (+10% Burn)", "stagflation"),
            ],
            default_value="broad",
        ),
        var_tax_haircut("20"),
        var_custom(
            name="real_return_pct",
            label="Growth After Inflation %",
            options=[("5%", "5"), ("6%", "6"), ("7%", "7"), ("8%", "8")],
            default_value="7",
        ),
        var_custom(
            name="swr_pct",
            label="Safe Withdrawal Rate %",
            options=[("3.5%", "3.5"), ("4.0%", "4.0"), ("4.5%", "4.5")],
            default_value="4.0",
        ),
    ]

    return make_dashboard(
        uid="fin-05-stress-fire",
        title="05 · Downturn Stress Lab, Job-Loss Runway & FIRE Goals",
        description="Interactive risk simulator & FIRE planner: single/dual-earner job-loss matrix, strict no-extras runway floor vs cushions, implicit S&P 500 Tech double-jeopardy, liquidity waterfall, and after-tax FIRE horizons.",
        panels=panels,
        variables=variables,
        extra_tags=["stress-test", "fire", "goals"],
    )
