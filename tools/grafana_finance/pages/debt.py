"""Page 04: Debt Inventory, Interest Burn & Payoff Strategy (fin-04-debt)."""

from __future__ import annotations

from typing import Any

from ..common import (
    make_dashboard,
    owner_filter,
    stat_panel,
    table_panel,
    unit_override,
    var_custom,
    var_owner,
)


def build_debt_dashboard() -> dict[str, Any]:
    own_d = owner_filter("d.owner")
    own_v = owner_filter("v.owner")
    hurdle = "CAST('$invest_hurdle_apr' AS REAL)"
    extra_pmt = "CAST('$extra_monthly_payment' AS REAL)"

    panels = [
        # 1. Total Interest-Bearing Debt (Excl. CC Float)
        stat_panel(
            panel_id=401,
            title="Total Interest-Bearing Debt (Excl. CC Float)",
            description="Total principal across open non-float liabilities (mortgages, auto/student/personal loans, revolving CC balances).",
            grid_pos={"h": 4, "w": 6, "x": 0, "y": 0},
            thresholds=[
                {"color": "green", "value": None},
                {"color": "yellow", "value": 50000},
                {"color": "orange", "value": 250000},
            ],
            sql=f"""
SELECT
  ROUND(COALESCE(SUM(d.principal_usd), 0.0), 2) AS "Total Debt ($)"
FROM v_debt_inventory d
WHERE d.pay_in_full_monthly = 0
  AND {own_d}
""",
        ),
        # 2. Weighted-Average Effective After-Tax APR
        stat_panel(
            panel_id=402,
            title="Weighted-Avg Effective APR",
            description="Principal-weighted after-tax APR across non-float debt (adjusting tax-deductible debt by household marginal tax rate).",
            grid_pos={"h": 4, "w": 6, "x": 6, "y": 0},
            unit="percent",
            thresholds=[
                {"color": "green", "value": None},
                {"color": "yellow", "value": 5.0},
                {"color": "red", "value": 7.0},
            ],
            sql=f"""
SELECT
  ROUND(
    CASE
      WHEN COALESCE(SUM(d.principal_usd), 0.0) <= 0 THEN 0.0
      ELSE SUM(d.principal_usd * d.effective_apr_pct) / SUM(d.principal_usd)
    END,
    2
  ) AS "Weighted Effective APR (%)"
FROM v_debt_inventory d
WHERE d.pay_in_full_monthly = 0
  AND {own_d}
""",
        ),
        # 3. Monthly Interest Burn ($)
        stat_panel(
            panel_id=403,
            title="Monthly Interest Burn",
            description="Estimated monthly interest cost across all non-float liabilities (Principal * APR / 12).",
            grid_pos={"h": 4, "w": 6, "x": 12, "y": 0},
            thresholds=[
                {"color": "green", "value": None},
                {"color": "yellow", "value": 500},
                {"color": "red", "value": 1500},
            ],
            sql=f"""
SELECT
  ROUND(COALESCE(SUM(d.monthly_interest_burn_usd), 0.0), 2) AS "Monthly Interest Burn ($)"
FROM v_debt_inventory d
WHERE d.pay_in_full_monthly = 0
  AND {own_d}
""",
        ),
        # 4. High-APR Priority Debt (>= Hurdle APR)
        stat_panel(
            panel_id=404,
            title="High-APR Priority Debt (>= Hurdle)",
            description="Total debt principal whose effective after-tax APR meets or exceeds the selected Invest Hurdle APR % (avalanche payoff priority).",
            grid_pos={"h": 4, "w": 6, "x": 18, "y": 0},
            thresholds=[
                {"color": "green", "value": None},
                {"color": "red", "value": 1},
            ],
            sql=f"""
SELECT
  ROUND(
    COALESCE(SUM(CASE WHEN d.effective_apr_pct >= {hurdle} THEN d.principal_usd ELSE 0.0 END), 0.0),
    2
  ) AS "High-APR Debt ($)"
FROM v_debt_inventory d
WHERE d.pay_in_full_monthly = 0
  AND {own_d}
""",
        ),
        # 5. Credit Card Float vs Instant T0 Cash Coverage
        table_panel(
            panel_id=405,
            title="Credit Card Float (L0) vs Instant Cash (T0) Coverage",
            description="Verifies that 100% of pay-in-full credit card float is backed by instant T0 checking cash with zero revolving interest risk.",
            grid_pos={"h": 7, "w": 12, "x": 0, "y": 4},
            sql=f"""
WITH t0 AS (
  SELECT COALESCE(SUM(v.balance_usd), 0.0) AS cash_usd
  FROM v_account_classification v
  WHERE v.is_closed = 0 AND v.liquidity_tier = 'T0_instant' AND {own_v}
),
cc AS (
  SELECT
    COUNT(*) AS card_cnt,
    COALESCE(SUM(ABS(v.balance_usd)), 0.0) AS float_usd
  FROM v_account_classification v
  WHERE v.is_closed = 0 AND v.liquidity_tier = 'L0_revolving_float' AND {own_v}
)
SELECT
  ROUND(t0.cash_usd, 2) AS "T0 Instant Cash ($)",
  cc.card_cnt AS "Float Cards",
  ROUND(cc.float_usd, 2) AS "Unbilled CC Float ($)",
  ROUND(t0.cash_usd - cc.float_usd, 2) AS "Net T0 Surplus ($)",
  ROUND(CASE WHEN cc.float_usd > 0 THEN (t0.cash_usd / cc.float_usd) * 100.0 ELSE 100.0 END, 1) AS "Coverage (%)",
  CASE
    WHEN t0.cash_usd >= cc.float_usd THEN '🟢 100% COVERED'
    ELSE '🔴 FLOAT CRUNCH'
  END AS "Float Health"
FROM t0, cc
""",
            overrides=[
                unit_override("T0 Instant Cash ($)", "currencyUSD"),
                unit_override("Unbilled CC Float ($)", "currencyUSD"),
                unit_override("Net T0 Surplus ($)", "currencyUSD"),
                unit_override("Coverage (%)", "percent"),
                {"matcher": {"id": "byName", "options": "Float Health"}, "properties": [{"id": "custom.align", "value": "center"}]},
            ],
        ),
        # 6. Collateralized Debt & Linked-Asset LTV Monitor
        table_panel(
            panel_id=406,
            title="Collateralized Debt & Linked-Asset Equity / LTV",
            description="Pairs mortgages and auto loans with their linked physical assets (linked_asset_account_id) to track net equity and loan-to-value ratio.",
            grid_pos={"h": 7, "w": 12, "x": 12, "y": 4},
            sql=f"""
SELECT
  d.account_name AS "Liability",
  COALESCE(a.account_name, 'Unlinked') AS "Linked Asset",
  d.principal_usd AS "Debt Principal ($)",
  ROUND(COALESCE(a.balance_usd, 0.0), 2) AS "Asset Value ($)",
  ROUND(COALESCE(a.balance_usd, 0.0) - d.principal_usd, 2) AS "Net Equity ($)",
  ROUND(CASE WHEN COALESCE(a.balance_usd, 0.0) > 0 THEN (d.principal_usd / a.balance_usd) * 100.0 ELSE NULL END, 1) AS "LTV (%)",
  d.months_to_maturity AS "Months Left"
FROM v_debt_inventory d
LEFT JOIN v_account_classification a ON a.account_id = d.linked_asset_account_id
WHERE d.pay_in_full_monthly = 0
  AND d.linked_asset_account_id IS NOT NULL
  AND {own_d}
ORDER BY d.principal_usd DESC
""",
            overrides=[
                unit_override("Debt Principal ($)", "currencyUSD"),
                unit_override("Asset Value ($)", "currencyUSD"),
                unit_override("Net Equity ($)", "currencyUSD"),
                unit_override("LTV (%)", "percent"),
            ],
        ),
        # 7. Complete Debt Inventory & Hurdle-Rate Verdict (Avalanche Order)
        table_panel(
            panel_id=407,
            title="Debt Inventory & Payoff-vs-Invest Hurdle Verdict (Avalanche Order)",
            description="Ranks all open liabilities by effective after-tax APR against the selected Invest Hurdle APR % to guide payoff vs investing decisions.",
            grid_pos={"h": 8, "w": 24, "x": 0, "y": 11},
            sql=f"""
SELECT
  d.account_name AS "Liability",
  UPPER(d.owner) AS "Owner",
  d.account_type AS "Type",
  d.rate_type AS "Rate Type",
  d.principal_usd AS "Principal ($)",
  d.apr_pct AS "APR (%)",
  d.effective_apr_pct AS "After-Tax APR (%)",
  ROUND(d.effective_apr_pct - {hurdle}, 2) AS "Spread vs Hurdle (%)",
  d.min_payment_usd AS "Min Pmt ($/mo)",
  d.monthly_interest_burn_usd AS "Interest ($/mo)",
  d.annual_interest_burn_usd AS "Interest ($/yr)",
  d.months_to_maturity AS "Months Left",
  CASE
    WHEN d.pay_in_full_monthly = 1 THEN '✅ FLOAT TRANSACTOR'
    WHEN d.effective_apr_pct >= {hurdle} THEN '🔴 PAY OFF ASAP'
    WHEN d.effective_apr_pct >= 4.0 THEN '🟡 EVALUATE (4%-HURDLE)'
    ELSE '🟢 MIN PAY & INVEST'
  END AS "Strategy Verdict"
FROM v_debt_inventory d
WHERE {own_d}
ORDER BY d.pay_in_full_monthly ASC, d.effective_apr_pct DESC, d.principal_usd DESC
""",
            overrides=[
                unit_override("Principal ($)", "currencyUSD"),
                unit_override("APR (%)", "percent"),
                unit_override("After-Tax APR (%)", "percent"),
                unit_override("Spread vs Hurdle (%)", "percent"),
                unit_override("Min Pmt ($/mo)", "currencyUSD"),
                unit_override("Interest ($/mo)", "currencyUSD"),
                unit_override("Interest ($/yr)", "currencyUSD"),
                {"matcher": {"id": "byName", "options": "Strategy Verdict"}, "properties": [{"id": "custom.align", "value": "center"}]},
            ],
        ),
        # 8. Extra Monthly Payment Payoff Accelerator (Recursive CTE Simulation)
        table_panel(
            panel_id=408,
            title="Extra Payment Payoff Accelerator (+$extra_monthly_payment/mo Simulation)",
            description="Simulates baseline scheduled payoff vs applying +$extra_monthly_payment/mo directly to each non-float liability to quantify months shaved and guaranteed interest saved.",
            grid_pos={"h": 8, "w": 24, "x": 0, "y": 19},
            sql=f"""
WITH RECURSIVE
target_debts AS (
  SELECT
    d.account_id,
    d.account_name,
    d.principal_usd AS bal0,
    d.apr_pct,
    d.effective_apr_pct,
    MAX(d.min_payment_usd, (d.principal_usd * (d.apr_pct / 100.0) / 12.0) + 25.0) AS base_pmt
  FROM v_debt_inventory d
  WHERE d.pay_in_full_monthly = 0
    AND d.principal_usd > 0
    AND {own_d}
),
base_sim(account_id, m, bal, cum_int) AS (
  SELECT account_id, 0, bal0, 0.0 FROM target_debts
  UNION ALL
  SELECT
    s.account_id,
    s.m + 1,
    MAX(0.0, s.bal + (s.bal * (t.apr_pct / 100.0) / 12.0) - t.base_pmt),
    s.cum_int + (s.bal * (t.apr_pct / 100.0) / 12.0)
  FROM base_sim s
  JOIN target_debts t ON t.account_id = s.account_id
  WHERE s.bal > 0.01 AND s.m < 360
),
accel_sim(account_id, m, bal, cum_int) AS (
  SELECT account_id, 0, bal0, 0.0 FROM target_debts
  UNION ALL
  SELECT
    s.account_id,
    s.m + 1,
    MAX(0.0, s.bal + (s.bal * (t.apr_pct / 100.0) / 12.0) - (t.base_pmt + {extra_pmt})),
    s.cum_int + (s.bal * (t.apr_pct / 100.0) / 12.0)
  FROM accel_sim s
  JOIN target_debts t ON t.account_id = s.account_id
  WHERE s.bal > 0.01 AND s.m < 360
),
base_end AS (
  SELECT account_id, MAX(m) AS base_months, MAX(cum_int) AS base_int FROM base_sim GROUP BY account_id
),
accel_end AS (
  SELECT account_id, MAX(m) AS accel_months, MAX(cum_int) AS accel_int FROM accel_sim GROUP BY account_id
)
SELECT
  t.account_name AS "Liability",
  ROUND(t.bal0, 2) AS "Principal ($)",
  t.effective_apr_pct AS "After-Tax APR (%)",
  ROUND(t.base_pmt, 2) AS "Base Pmt ($/mo)",
  ROUND(t.base_pmt + {extra_pmt}, 2) AS "Accel Pmt ($/mo)",
  b.base_months AS "Base Months",
  a.accel_months AS "Accel Months",
  b.base_months - a.accel_months AS "Months Shaved",
  ROUND(b.base_int, 2) AS "Base Interest ($)",
  ROUND(a.accel_int, 2) AS "Accel Interest ($)",
  ROUND(MAX(0.0, b.base_int - a.accel_int), 2) AS "Guaranteed Interest Saved ($)"
FROM target_debts t
JOIN base_end b ON b.account_id = t.account_id
JOIN accel_end a ON a.account_id = t.account_id
ORDER BY t.effective_apr_pct DESC, t.bal0 DESC
""",
            overrides=[
                unit_override("Principal ($)", "currencyUSD"),
                unit_override("After-Tax APR (%)", "percent"),
                unit_override("Base Pmt ($/mo)", "currencyUSD"),
                unit_override("Accel Pmt ($/mo)", "currencyUSD"),
                unit_override("Base Interest ($)", "currencyUSD"),
                unit_override("Accel Interest ($)", "currencyUSD"),
                unit_override("Guaranteed Interest Saved ($)", "currencyUSD"),
            ],
        ),
    ]

    variables = [
        var_custom(
            name="invest_hurdle_apr",
            label="Invest Hurdle APR %",
            options=[("5.0%", "5.0"), ("6.0%", "6.0"), ("7.0%", "7.0"), ("8.0%", "8.0")],
            default_value="7.0",
        ),
        var_custom(
            name="extra_monthly_payment",
            label="Extra Payment $/mo",
            options=[("$0", "0"), ("$250", "250"), ("$500", "500"), ("$1,000", "1000"), ("$2,000", "2000")],
            default_value="500",
        ),
        var_owner(),
    ]

    return make_dashboard(
        uid="fin-04-debt",
        title="04 · Debt Inventory, Interest Burn & Payoff Strategy",
        description="Complete liability visibility: APR ladder, monthly/annual interest burn, CC float coverage, collateral LTV, invest-vs-payoff hurdle verdicts, and extra-payment amortization simulator.",
        panels=panels,
        variables=variables,
        extra_tags=["debt", "liabilities"],
    )
