"""Page 01: Executive Financial Overview & Capital Allocation (fin-01-overview)."""

from __future__ import annotations

from typing import Any

from ..common import (
    ANCHOR_CTE,
    EFFECTIVE_INCOME_OWNER_EXPR,
    NON_TRANSFER_GUARD,
    SPLIT_TX_GUARD,
    gauge_panel,
    make_dashboard,
    owner_filter,
    pie_panel,
    stat_panel,
    table_panel,
    unit_override,
    var_owner,
    var_tax_haircut,
)


def build_overview_dashboard() -> dict[str, Any]:
    own_v = owner_filter("v.owner")
    own_mc = owner_filter("mc.owner")
    own_inc = owner_filter(EFFECTIVE_INCOME_OWNER_EXPR)
    own_e = owner_filter("e.owner_key")
    haircut = "CAST('$tax_haircut_pct' AS REAL)"

    panels = [
        # 1. Data Freshness & Metadata Health Strip
        table_panel(
            panel_id=101,
            title="Data Freshness & Metadata Health",
            description="Verifies analytics.sqlite freshness, open-account finance-meta coverage, split parity, and household profile configuration (anchor date clamped <= today).",
            grid_pos={"h": 4, "w": 24, "x": 0, "y": 0},
            sql="""
SELECT
  es.exported_at_utc AS "Exported (UTC)",
  ROUND(MAX(0.0, (CAST(strftime('%s', 'now') AS REAL) - es.exported_at_epoch) / 3600.0), 1) AS "Age (hrs)",
  es.source_tx_count AS "Transactions",
  es.classified_open_account_count || ' / ' || es.open_account_count AS "Classified Accts",
  es.classification_coverage_pct AS "Coverage (%)",
  es.validation_error_count AS "Errors",
  es.validation_warning_count AS "Warnings",
  CASE WHEN hp.is_configured = 1 THEN 'Configured' ELSE 'Defaults' END AS "Household Profile",
  CASE
    WHEN (CAST(strftime('%s', 'now') AS REAL) - es.exported_at_epoch) > 86400 THEN '🔴 STALE (>24h)'
    WHEN es.validation_error_count > 0 THEN '🔴 META ERRORS'
    WHEN es.classification_coverage_pct < 100.0 OR hp.is_configured = 0 THEN '🟡 CHECK META'
    ELSE '🟢 HEALTHY'
  END AS "Pipeline Status"
FROM meta_export_status es
CROSS JOIN meta_household_profile hp
WHERE es.id = 1
""",
            overrides=[
                unit_override("Coverage (%)", "percent"),
                {"matcher": {"id": "byName", "options": "Pipeline Status"}, "properties": [{"id": "custom.align", "value": "center"}]},
            ],
        ),
        # 2. Total Net Worth (Full Balance Sheet) - ID 106 matches ui-inspector registry
        stat_panel(
            panel_id=106,
            title="Total Net Worth (Full Balance Sheet)",
            description="Gross balance-sheet net worth across all open asset and liability accounts (split-safe ledger sum).",
            grid_pos={"h": 4, "w": 6, "x": 0, "y": 4},
            sql=f"""
SELECT
  ROUND(COALESCE(SUM(v.balance_usd), 0.0), 2) AS "Total Net Worth"
FROM v_account_classification v
WHERE v.is_closed = 0
  AND {own_v}
""",
            thresholds=[
                {"color": "red", "value": None},
                {"color": "yellow", "value": 100000},
                {"color": "green", "value": 250000},
            ],
        ),
        # 3. After-Tax Financial Net Worth (Excl. Vehicles)
        stat_panel(
            panel_id=107,
            title="After-Tax Financial Net Worth (Excl. Vehicles)",
            description="Spendable financial net worth excluding depreciating vehicles and applying the selected Pre-Tax Haircut % to pre-tax deferred retirement accounts.",
            grid_pos={"h": 4, "w": 6, "x": 6, "y": 4},
            sql=f"""
SELECT
  ROUND(
    COALESCE(SUM(
      CASE
        WHEN v.tax_treatment = 'pre_tax_deferred'
          THEN v.balance_usd * (1.0 - ({haircut} / 100.0))
        ELSE v.balance_usd
      END
    ), 0.0),
    2
  ) AS "After-Tax Financial Net Worth"
FROM v_account_classification v
WHERE v.is_closed = 0
  AND v.asset_class != 'vehicle'
  AND {own_v}
""",
            thresholds=[
                {"color": "red", "value": None},
                {"color": "yellow", "value": 100000},
                {"color": "green", "value": 250000},
            ],
        ),
        # 4. Deployable Liquid Cash (Runway Reserves) - ID 102 matches ui-inspector registry
        stat_panel(
            panel_id=102,
            title="Deployable Liquid Cash (Runway Reserves)",
            description="Instantly deployable T0/T1 cash reserves net of credit card float (open accounts where include_in_runway = 1).",
            grid_pos={"h": 4, "w": 6, "x": 12, "y": 4},
            sql=f"""
SELECT
  ROUND(COALESCE(SUM(v.balance_usd), 0.0), 2) AS "Deployable Liquid Cash"
FROM v_account_classification v
WHERE v.is_closed = 0
  AND v.include_in_runway = 1
  AND {own_v}
""",
            thresholds=[
                {"color": "red", "value": None},
                {"color": "yellow", "value": 15000},
                {"color": "green", "value": 30000},
            ],
        ),
        # 5. Baseline Liquidity Runway (Core Living Burn)
        gauge_panel(
            panel_id=103,
            title="Baseline Liquidity Runway (Core Burn)",
            description="Months of core living burn (exact 90-day net-of-refunds average) covered by deployable liquid cash if all income stops.",
            grid_pos={"h": 4, "w": 6, "x": 18, "y": 4},
            unit="suffix: mo",
            min_val=0,
            max_val=18,
            sql=f"""
WITH {ANCHOR_CTE},
liquid AS (
  SELECT COALESCE(SUM(v.balance_usd), 0.0) AS bal
  FROM v_account_classification v
  WHERE v.is_closed = 0 AND v.include_in_runway = 1 AND {own_v}
),
core_burn AS (
  SELECT MAX(1.0, COALESCE(-SUM(t.amount) / 100.0, 0.0) / 3.0) AS monthly_burn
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
    AND mc.include_in_core_burn = 1
    AND t.date >= CAST(strftime('%Y%m%d', date(ad.max_iso, '-89 day')) AS INTEGER)
    AND t.date <= ad.max_d
)
SELECT
  ROUND(MAX(0.0, liquid.bal) / core_burn.monthly_burn, 1) AS "Runway (mo)"
FROM liquid, core_burn
""",
        ),
        # 6. True Savings Rate (T-90D, Incl. Pre-Tax)
        stat_panel(
            panel_id=104,
            title="True Savings Rate (T-90D, Incl. Pre-Tax)",
            description="Rolling 90-day retention rate including pre-tax 401(k), employer match, and HSA deferrals; joint Income paychecks attribute by receiving account owner.",
            grid_pos={"h": 4, "w": 6, "x": 0, "y": 8},
            unit="percent",
            thresholds=[
                {"color": "red", "value": None},
                {"color": "yellow", "value": 15},
                {"color": "green", "value": 25},
            ],
            sql=f"""
WITH {ANCHOR_CTE},
flow AS (
  SELECT
    COALESCE(SUM(CASE WHEN mc.is_income = 1 AND {own_inc} THEN t.amount ELSE 0 END) / 100.0 / 3.0, 0.0) AS net_income,
    COALESCE(-SUM(CASE WHEN mc.is_income = 0 AND mc.include_in_core_burn = 1 AND {own_mc} THEN t.amount ELSE 0 END) / 100.0 / 3.0, 0.0) AS core_burn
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
    AND t.date >= CAST(strftime('%Y%m%d', date(ad.max_iso, '-89 day')) AS INTEGER)
    AND t.date <= ad.max_d
),
pretax AS (
  SELECT
    COALESCE(SUM(
      COALESCE(e.monthly_pretax_401k_usd, 0.0)
      + COALESCE(e.monthly_employer_match_usd, 0.0)
      + COALESCE(e.monthly_hsa_contrib_usd, 0.0)
    ), 0.0) AS pretax_mo
  FROM meta_household_earners e
  WHERE {own_e}
)
SELECT
  ROUND(
    CASE
      WHEN (flow.net_income + pretax.pretax_mo) <= 0 THEN 0.0
      ELSE (((flow.net_income - flow.core_burn) + pretax.pretax_mo) / (flow.net_income + pretax.pretax_mo)) * 100.0
    END,
    1
  ) AS "True Savings Rate (%)"
FROM flow, pretax
""",
        ),
        # 7. Monthly Free Cash Flow (After Amortized CapEx)
        stat_panel(
            panel_id=105,
            title="Monthly Free Cash Flow (After CapEx)",
            description="Investable monthly cash surplus after core living burn (T-90D) and amortized CapEx accruals (TTM / amortize_months).",
            grid_pos={"h": 4, "w": 6, "x": 6, "y": 8},
            unit="currencyUSD",
            thresholds=[
                {"color": "red", "value": None},
                {"color": "yellow", "value": 500},
                {"color": "green", "value": 2000},
            ],
            sql=f"""
WITH {ANCHOR_CTE},
flow AS (
  SELECT
    COALESCE(SUM(CASE WHEN mc.is_income = 1 AND {own_inc} THEN t.amount ELSE 0 END) / 100.0 / 3.0, 0.0) AS net_income,
    COALESCE(-SUM(CASE WHEN mc.is_income = 0 AND mc.include_in_core_burn = 1 AND {own_mc} THEN t.amount ELSE 0 END) / 100.0 / 3.0, 0.0) AS core_burn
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
    AND t.date >= CAST(strftime('%Y%m%d', date(ad.max_iso, '-89 day')) AS INTEGER)
    AND t.date <= ad.max_d
),
capex AS (
  SELECT
    COALESCE(SUM(MAX(0.0, (-t.amount / 100.0)) / MAX(1.0, CAST(COALESCE(mc.amortize_months, 60) AS REAL))), 0.0) AS capex_mo
  FROM transactions t
  JOIN accounts a ON t.acct = a.id
  JOIN meta_categories mc ON t.category = mc.category_id
  LEFT JOIN payees p ON t.description = p.id
  CROSS JOIN anchor_dt ad
  WHERE {SPLIT_TX_GUARD}
    AND COALESCE(a.tombstone, 0) = 0
    AND COALESCE(a.offbudget, 0) = 0
    AND {NON_TRANSFER_GUARD}
    AND mc.spend_tier = 'capex_amortized'
    AND {own_mc}
    AND t.date >= CAST(strftime('%Y%m%d', date(ad.max_iso, '-364 day')) AS INTEGER)
    AND t.date <= ad.max_d
)
SELECT
  ROUND(flow.net_income - flow.core_burn - capex.capex_mo, 2) AS "Monthly Free Cash Flow"
FROM flow, capex
""",
        ),
        # 8. Wealth by Liquidity Tier (Open Assets)
        pie_panel(
            panel_id=108,
            title="Assets by Liquidity Tier (After-Tax)",
            description="Distribution of open assets across T0 (Instant Cash) through T5 (Illiquid Physical) after applying Pre-Tax Haircut %.",
            grid_pos={"h": 8, "w": 6, "x": 12, "y": 8},
            sql=f"""
SELECT
  v.liquidity_tier AS "Liquidity Tier",
  ROUND(
    SUM(
      CASE
        WHEN v.tax_treatment = 'pre_tax_deferred'
          THEN v.balance_usd * (1.0 - ({haircut} / 100.0))
        ELSE v.balance_usd
      END
    ),
    2
  ) AS "After-Tax Value ($)"
FROM v_account_classification v
WHERE v.is_closed = 0
  AND v.side = 'asset'
  AND {own_v}
GROUP BY v.liquidity_tier, v.liquidity_rank
HAVING SUM(v.balance_usd) > 0
ORDER BY v.liquidity_rank ASC
""",
        ),
        # 9. Tax Location Breakdown (Open Assets)
        pie_panel(
            panel_id=110,
            title="Tax Location Breakdown (After-Tax)",
            description="Open asset allocation across Roth Tax-Free, Pre-Tax Deferred (after haircut), Taxable Capital Gains, HSA, and Exempt assets.",
            grid_pos={"h": 8, "w": 6, "x": 18, "y": 8},
            sql=f"""
SELECT
  v.tax_treatment AS "Tax Bucket",
  ROUND(
    SUM(
      CASE
        WHEN v.tax_treatment = 'pre_tax_deferred'
          THEN v.balance_usd * (1.0 - ({haircut} / 100.0))
        ELSE v.balance_usd
      END
    ),
    2
  ) AS "After-Tax Value ($)"
FROM v_account_classification v
WHERE v.is_closed = 0
  AND v.side = 'asset'
  AND {own_v}
GROUP BY v.tax_treatment
HAVING SUM(v.balance_usd) > 0
ORDER BY 2 DESC
""",
        ),
        # 10. 100% Live Executive Health Scorecard (ZERO hardcoded strings)
        table_panel(
            panel_id=109,
            title="Executive Financial Health Scorecard (100% Live SQL)",
            description="Live benchmark health checks across freshness, runway, savings rate, high-APR debt, operational core-burn envelope deficits, and classification coverage.",
            grid_pos={"h": 7, "w": 12, "x": 0, "y": 12},
            sql=f"""
WITH {ANCHOR_CTE},
liquid AS (
  SELECT COALESCE(SUM(v.balance_usd), 0.0) AS bal
  FROM v_account_classification v
  WHERE v.is_closed = 0 AND v.include_in_runway = 1 AND {own_v}
),
flow AS (
  SELECT
    COALESCE(SUM(CASE WHEN mc.is_income = 1 THEN t.amount ELSE 0 END) / 100.0 / 3.0, 0.0) AS net_income,
    MAX(1.0, COALESCE(-SUM(CASE WHEN mc.is_income = 0 AND mc.include_in_core_burn = 1 THEN t.amount ELSE 0 END) / 100.0 / 3.0, 0.0)) AS core_burn
  FROM transactions t
  JOIN accounts a ON t.acct = a.id
  JOIN meta_categories mc ON t.category = mc.category_id
  LEFT JOIN payees p ON t.description = p.id
  CROSS JOIN anchor_dt ad
  WHERE {SPLIT_TX_GUARD}
    AND COALESCE(a.tombstone, 0) = 0
    AND COALESCE(a.offbudget, 0) = 0
    AND {NON_TRANSFER_GUARD}
    AND t.date >= CAST(strftime('%Y%m%d', date(ad.max_iso, '-89 day')) AS INTEGER)
    AND t.date <= ad.max_d
),
pretax AS (
  SELECT COALESCE(SUM(COALESCE(monthly_pretax_401k_usd,0)+COALESCE(monthly_employer_match_usd,0)+COALESCE(monthly_hsa_contrib_usd,0)), 0.0) AS mo
  FROM meta_household_earners
),
debt AS (
  SELECT COALESCE(SUM(CASE WHEN vs_hurdle_action = 'PAY_OFF_PRIORITY' THEN principal_usd ELSE 0.0 END), 0.0) AS high_apr_usd
  FROM v_debt_inventory
),
env AS (
  SELECT
    COUNT(CASE WHEN eb.available_usd < -0.01 THEN 1 END) AS deficit_cnt,
    ROUND(ABS(COALESCE(SUM(CASE WHEN eb.available_usd < -0.01 THEN eb.available_usd ELSE 0.0 END), 0.0)), 2) AS deficit_usd
  FROM v_envelope_balances eb
  JOIN meta_categories mc ON mc.category_id = eb.category_id
  CROSS JOIN anchor_dt ad
  WHERE eb.month = ad.max_month
    AND mc.include_in_core_burn = 1
    AND mc.is_hidden = 0
)
SELECT
  '1. Liquidity Runway' AS "Dimension",
  printf('%.1f mo', MAX(0.0, liquid.bal) / flow.core_burn) AS "Current",
  printf('>= %.1f mo', hp.emergency_fund_target_months) AS "Target",
  CASE
    WHEN (MAX(0.0, liquid.bal) / flow.core_burn) >= hp.emergency_fund_target_months THEN '🟢 OPTIMAL'
    WHEN (MAX(0.0, liquid.bal) / flow.core_burn) >= 3.0 THEN '🟡 CAUTION'
    ELSE '🔴 CRITICAL'
  END AS "Status"
FROM liquid, flow, meta_household_profile hp
UNION ALL
SELECT
  '2. True Savings Rate (T-90D)',
  printf('%.1f%%', CASE WHEN (flow.net_income + pretax.mo) <= 0 THEN 0.0 ELSE (((flow.net_income - flow.core_burn) + pretax.mo) / (flow.net_income + pretax.mo)) * 100.0 END),
  '>= 25.0%',
  CASE
    WHEN (flow.net_income + pretax.mo) > 0 AND (((flow.net_income - flow.core_burn) + pretax.mo) / (flow.net_income + pretax.mo)) * 100.0 >= 25.0 THEN '🟢 STRONG'
    WHEN (flow.net_income + pretax.mo) > 0 AND (((flow.net_income - flow.core_burn) + pretax.mo) / (flow.net_income + pretax.mo)) * 100.0 >= 15.0 THEN '🟡 MODERATE'
    ELSE '🔴 TIGHT'
  END
FROM flow, pretax
UNION ALL
SELECT
  '3. High-APR Priority Debt',
  printf('$%.2f', debt.high_apr_usd),
  printf('$0.00 (>= %.1f%%)', hp.high_apr_debt_hurdle_pct),
  CASE WHEN debt.high_apr_usd <= 0.01 THEN '🟢 CLEAR' ELSE '🔴 PAY OFF ASAP' END
FROM debt, meta_household_profile hp
UNION ALL
SELECT
  '4. Anchor-Month Envelope Deficits',
  printf('%d cats ($%.2f)', env.deficit_cnt, env.deficit_usd),
  '0 deficits',
  CASE WHEN env.deficit_cnt = 0 THEN '🟢 BALANCED' WHEN env.deficit_usd < 250 THEN '🟡 MINOR' ELSE '🔴 COVER DEFICIT' END
FROM env
UNION ALL
SELECT
  '5. Metadata Classification Coverage',
  printf('%.1f%% (%d err)', es.classification_coverage_pct, es.validation_error_count),
  '100.0% (0 err)',
  CASE WHEN es.classification_coverage_pct >= 100.0 AND es.validation_error_count = 0 THEN '🟢 COMPLETE' ELSE '🟡 ACTION NEEDED' END
FROM meta_export_status es WHERE es.id = 1
""",
            overrides=[
                {"matcher": {"id": "byName", "options": "Status"}, "properties": [{"id": "custom.align", "value": "center"}]},
            ],
        ),
        # 11. Next-Dollar Allocation Preview (7-Rung FOO)
        table_panel(
            panel_id=111,
            title="Next-Dollar Capital Allocation Preview (Financial Order of Operations)",
            description="Live status across all 7 FOO rungs: T0 Buffer, Employer Match, High-APR Debt, Calibrated EF, Tax-Advantaged Caps, Moderate Debt, and Taxable FIRE Bridge.",
            grid_pos={"h": 9, "w": 24, "x": 0, "y": 19},
            sql=f"""
WITH {ANCHOR_CTE},
cash AS (
  SELECT
    COALESCE(SUM(CASE WHEN liquidity_tier = 'T0_instant' THEN balance_usd ELSE 0.0 END), 0.0)
      + COALESCE(SUM(CASE WHEN liquidity_tier = 'L0_revolving_float' THEN balance_usd ELSE 0.0 END), 0.0) AS t0_net,
    COALESCE(SUM(CASE WHEN include_in_runway = 1 THEN balance_usd ELSE 0.0 END), 0.0) AS runway_cash
  FROM v_account_classification
  WHERE is_closed = 0
),
burn AS (
  SELECT
    COALESCE(-SUM(CASE WHEN mc.include_in_core_burn = 1 THEN t.amount ELSE 0 END) / 100.0 / 3.0, 0.0) AS core_mo,
    COALESCE(-SUM(CASE WHEN mc.include_in_core_burn = 1 THEN t.amount * (mc.austerity_keep_pct / 100.0) ELSE 0 END) / 100.0 / 3.0, 0.0) AS austerity_mo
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
debt AS (
  SELECT
    COALESCE(SUM(CASE WHEN vs_hurdle_action = 'PAY_OFF_PRIORITY' THEN principal_usd ELSE 0.0 END), 0.0) AS high_apr,
    COALESCE(SUM(CASE WHEN vs_hurdle_action = 'MIN_PAY_INVEST_SURPLUS' AND effective_apr_pct >= 4.0 THEN principal_usd ELSE 0.0 END), 0.0) AS mod_apr
  FROM v_debt_inventory
),
earners AS (
  SELECT
    COUNT(*) AS n_earners,
    SUM(CASE WHEN hsa_eligible = 1 THEN 1 ELSE 0 END) AS hsa_elig_cnt,
    COALESCE(SUM(COALESCE(monthly_employer_match_usd, 0.0)), 0.0) AS match_mo,
    SUM(CASE WHEN monthly_employer_match_usd IS NULL THEN 1 ELSE 0 END) AS match_nulls,
    COALESCE(SUM(COALESCE(monthly_hsa_contrib_usd, 0.0) * 12.0), 0.0) AS hsa_yr,
    COALESCE(SUM(MAX(0.0, annual_401k_limit_usd - COALESCE(monthly_pretax_401k_usd, 0.0) * 12.0)), 0.0) AS k401_yr_gap
  FROM meta_household_earners
)
SELECT
  1 AS "Rung",
  'T0 Checking Buffer (Net of CC Float)' AS "FOO Priority",
  ROUND(cash.t0_net, 2) AS "Current ($)",
  ROUND(burn.core_mo, 2) AS "Target / Cap ($)",
  ROUND(MAX(0.0, burn.core_mo - cash.t0_net), 2) AS "Remaining Gap ($)",
  CASE WHEN cash.t0_net >= burn.core_mo THEN '🟢 FUNDED' ELSE '🔴 TOP UP FIRST' END AS "Action"
FROM cash, burn
UNION ALL
SELECT
  2,
  'Full Employer 401(k) Match (Payroll)',
  ROUND(earners.match_mo * 12.0, 2),
  ROUND(earners.match_mo * 12.0, 2),
  0.0,
  CASE WHEN earners.match_nulls > 0 THEN '🟡 VERIFY IN PROFILE' ELSE '🟢 VERIFY 100% CAPTURE' END
FROM earners
UNION ALL
SELECT
  3,
  printf('High-APR Debt Avalanche (>= %.1f%%)', hp.high_apr_debt_hurdle_pct),
  0.0,
  ROUND(debt.high_apr, 2),
  ROUND(debt.high_apr, 2),
  CASE WHEN debt.high_apr <= 0.01 THEN '🟢 CLEAR' ELSE '🔴 ROUTE 100% FCF HERE' END
FROM debt, meta_household_profile hp
UNION ALL
SELECT
  4,
  printf('Calibrated Emergency Fund (%.0f mo Austerity+COBRA)', hp.emergency_fund_target_months),
  ROUND(cash.runway_cash, 2),
  ROUND(MAX(hp.emergency_fund_floor_usd, hp.emergency_fund_target_months * (burn.austerity_mo + hp.monthly_cobra_usd)), 2),
  ROUND(MAX(0.0, MAX(hp.emergency_fund_floor_usd, hp.emergency_fund_target_months * (burn.austerity_mo + hp.monthly_cobra_usd)) - cash.runway_cash), 2),
  CASE WHEN cash.runway_cash >= MAX(hp.emergency_fund_floor_usd, hp.emergency_fund_target_months * (burn.austerity_mo + hp.monthly_cobra_usd)) THEN '🟢 FUNDED' ELSE '🟡 BUILD HYSA/T-BILLS' END
FROM cash, burn, meta_household_profile hp
UNION ALL
SELECT
  5,
  'Tax-Advantaged Annual Space (HSA + IRAs + 401k)',
  ROUND(earners.hsa_yr, 2),
  ROUND((CASE WHEN earners.hsa_elig_cnt > 0 THEN hp.hsa_family_limit_usd ELSE 0.0 END) + (hp.ira_annual_limit_usd * MAX(1, earners.n_earners)) + earners.k401_yr_gap, 2),
  ROUND(MAX(0.0, (CASE WHEN earners.hsa_elig_cnt > 0 THEN hp.hsa_family_limit_usd - earners.hsa_yr ELSE 0.0 END)) + (hp.ira_annual_limit_usd * MAX(1, earners.n_earners)) + earners.k401_yr_gap, 2),
  '🔵 MAX HSA -> ROTH IRA -> 401K'
FROM earners, meta_household_profile hp
UNION ALL
SELECT
  6,
  printf('Moderate-APR Debt (4.0%% - %.1f%%) vs Invest', hp.high_apr_debt_hurdle_pct),
  0.0,
  ROUND(debt.mod_apr, 2),
  ROUND(debt.mod_apr, 2),
  CASE WHEN debt.mod_apr <= 0.01 THEN '🟢 NONE' ELSE '🟡 COMPARE HURDLE SPREAD' END
FROM debt, meta_household_profile hp
UNION ALL
SELECT
  7,
  'Taxable Brokerage FIRE Bridge & Sinking Funds',
  ROUND((SELECT COALESCE(SUM(balance_usd), 0.0) FROM v_account_classification WHERE is_closed = 0 AND liquidity_tier = 'T2_taxable_liquid'), 2),
  0.0,
  0.0,
  '🚀 ROUTE REMAINING SURPLUS'
""",
            overrides=[
                unit_override("Current ($)", "currencyUSD"),
                unit_override("Target / Cap ($)", "currencyUSD"),
                unit_override("Remaining Gap ($)", "currencyUSD"),
                {"matcher": {"id": "byName", "options": "Action"}, "properties": [{"id": "custom.align", "value": "center"}]},
            ],
        ),
    ]

    return make_dashboard(
        uid="fin-01-overview",
        title="01 · Financial Overview & Capital Allocation",
        description="Executive cockpit: snapshot freshness, dual Net Worth (Total vs After-Tax Financial), deployable liquidity, savings velocity, live scorecard, and 7-rung FOO capital allocation.",
        panels=panels,
        variables=[var_owner(), var_tax_haircut("20")],
        extra_tags=["overview", "executive"],
    )
