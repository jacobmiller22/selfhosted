"""Page 04: Debt Inventory, Interest Burn & Payoff Strategy (fin-04-debt)."""

from __future__ import annotations

from typing import Any

from ..common import (
    bargauge_panel,
    make_dashboard,
    owner_filter,
    stat_panel,
    table_panel,
    text_guide_panel,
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
        # 0. Plain-English Quick-Reference Guide
        text_guide_panel(
            panel_id=400,
            title="Plain-English Guide: Loans, Interest Rates & Pay-Off Rules",
            description="Quick translation of loan terms on this page. Hover any panel's (i) icon for details.",
            h=3,
            y=0,
            content="""
**Quick Glossary** — Hover any panel's **(i)** icon for details:
- **Rate % (APR)** vs. **After-Tax %**: The sticker interest rate vs. what it costs after any mortgage tax deduction.
- **Pay-Off vs. Invest Rate (`7%`)**: If a loan charges *less* than ~7% (e.g., a 2.13% car loan), investing extra cash usually beats paying the loan off early.
- **% Financed (LTV)**: Loan balance divided by the home or car's value (e.g., 77.7% financed = 22.3% equity).
- **Credit Card Float**: Cards you pay in full every month ($0 interest). Watch `0%` store promos (like Synchrony) so they hit $0 before expiry!
""",
        ),
        # 1. Total Interest-Bearing Debt (Excl. CC Float)
        stat_panel(
            panel_id=401,
            title="Total Loans & Debt (Excl. Paid-Monthly Cards)",
            description="Total balance across real loans (mortgage, auto loan, promo financing) — excludes credit cards you pay off in full every month.",
            grid_pos={"h": 4, "w": 6, "x": 0, "y": 3},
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
            title="Average After-Tax Interest Rate",
            description="Average interest rate across your loans, weighted by loan size and adjusted for any mortgage tax deduction.",
            grid_pos={"h": 4, "w": 6, "x": 6, "y": 3},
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
            title="Monthly Interest Cost",
            description="Estimated interest charged each month across your loans (mostly mortgage interest).",
            grid_pos={"h": 4, "w": 6, "x": 12, "y": 3},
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
            title="High-Interest Debt (Above Pay-Off Rate)",
            description="Total loan balance charging more than your selected Pay-Off vs. Invest Rate % — pay this off before investing extra cash.",
            grid_pos={"h": 4, "w": 6, "x": 18, "y": 3},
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
            title="Monthly Credit Card Balance vs. Checking Cash",
            description="Confirms your checking cash easily covers 100% of your pay-in-full credit card balances with $0 interest.",
            grid_pos={"h": 7, "w": 12, "x": 0, "y": 7},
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
  ROUND(t0.cash_usd, 2) AS "Checking Cash",
  cc.card_cnt AS "Cards",
  ROUND(cc.float_usd, 2) AS "Card Balances",
  ROUND(t0.cash_usd - cc.float_usd, 2) AS "Cash Left Over",
  ROUND(CASE WHEN cc.float_usd > 0 THEN (t0.cash_usd / cc.float_usd) * 100.0 ELSE 100.0 END, 1) AS "Cash Coverage %",
  CASE
    WHEN t0.cash_usd >= cc.float_usd THEN '🟢 COVERED'
    ELSE '🔴 CRUNCH'
  END AS "Status"
FROM t0, cc
""",
            overrides=[
                unit_override("Checking Cash", "currencyUSD"),
                unit_override("Card Balances", "currencyUSD"),
                unit_override("Cash Left Over", "currencyUSD"),
                unit_override("Cash Coverage %", "percent"),
                {"matcher": {"id": "byName", "options": "Status"}, "properties": [{"id": "custom.align", "value": "center"}]},
            ],
        ),
        # 6. Collateralized Debt & Linked-Asset LTV Monitor
        table_panel(
            panel_id=406,
            title="Home & Auto Loans vs. Asset Value (Equity & % Financed)",
            description="Pairs your mortgage and auto loan with the home or vehicle backing them so you can see net equity and % financed (LTV).",
            grid_pos={"h": 7, "w": 12, "x": 12, "y": 7},
            sql=f"""
SELECT
  d.account_name AS "Liability",
  COALESCE(a.account_name, 'Unlinked') AS "Linked Asset",
  d.principal_usd AS "Debt Principal ($)",
  ROUND(COALESCE(a.balance_usd, 0.0), 2) AS "Asset Value ($)",
  ROUND(COALESCE(a.balance_usd, 0.0) - d.principal_usd, 2) AS "Net Equity ($)",
  ROUND(CASE WHEN COALESCE(a.balance_usd, 0.0) > 0 THEN (d.principal_usd / a.balance_usd) * 100.0 ELSE NULL END, 1) AS "% Financed (LTV)",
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
                unit_override("% Financed (LTV)", "percent"),
            ],
        ),
        # 7. Complete Debt Inventory & Hurdle-Rate Verdict (Avalanche Order)
        table_panel(
            panel_id=407,
            title="All Loans Ranked by Interest Rate (Pay Off vs. Invest)",
            description="Lists every loan and credit card sorted by after-tax interest rate, comparing each against your Pay-Off vs. Invest target rate.",
            grid_pos={"h": 8, "w": 24, "x": 0, "y": 14},
            sql=f"""
SELECT
  d.account_name AS "Liability",
  UPPER(d.owner) AS "Owner",
  d.account_type AS "Type",
  d.rate_type AS "Rate Type",
  d.principal_usd AS "Principal",
  d.apr_pct AS "Rate %",
  d.effective_apr_pct AS "After-Tax %",
  ROUND(d.effective_apr_pct - {hurdle}, 2) AS "vs. Target",
  d.min_payment_usd AS "Min Pay/mo",
  d.monthly_interest_burn_usd AS "Interest/mo",
  d.months_to_maturity AS "Months Left",
  CASE
    WHEN d.pay_in_full_monthly = 1 THEN '✅ FLOAT'
    WHEN d.effective_apr_pct >= {hurdle} THEN '🔴 PAY OFF'
    WHEN d.effective_apr_pct >= 4.0 THEN '🟡 EVALUATE'
    ELSE '🟢 INVEST'
  END AS "Verdict"
FROM v_debt_inventory d
WHERE {own_d}
ORDER BY d.pay_in_full_monthly ASC, d.effective_apr_pct DESC, d.principal_usd DESC
""",
            overrides=[
                unit_override("Principal", "currencyUSD"),
                unit_override("Rate %", "percent"),
                unit_override("After-Tax %", "percent"),
                unit_override("vs. Target", "percent"),
                unit_override("Min Pay/mo", "currencyUSD"),
                unit_override("Interest/mo", "currencyUSD"),
                {"matcher": {"id": "byName", "options": "Verdict"}, "properties": [{"id": "custom.align", "value": "center"}]},
            ],
        ),
        # 8. Extra Monthly Payment Payoff Accelerator (Recursive CTE Simulation)
        table_panel(
            panel_id=408,
            title="What If I Pay +$extra_monthly_payment/mo Extra?",
            description="Shows how many months and how much guaranteed interest you save on each loan by paying +$extra_monthly_payment/mo extra.",
            grid_pos={"h": 8, "w": 24, "x": 0, "y": 22},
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
  ROUND(t.bal0, 2) AS "Principal",
  t.effective_apr_pct AS "After-Tax %",
  ROUND(t.base_pmt, 2) AS "Current/mo",
  ROUND(t.base_pmt + {extra_pmt}, 2) AS "With Extra/mo",
  b.base_months AS "Current Mos",
  a.accel_months AS "New Mos",
  b.base_months - a.accel_months AS "Months Saved",
  ROUND(b.base_int, 2) AS "Current Interest",
  ROUND(a.accel_int, 2) AS "New Interest",
  ROUND(MAX(0.0, b.base_int - a.accel_int), 2) AS "Interest Saved"
FROM target_debts t
JOIN base_end b ON b.account_id = t.account_id
JOIN accel_end a ON a.account_id = t.account_id
ORDER BY t.effective_apr_pct DESC, t.bal0 DESC
""",
            overrides=[
                unit_override("Principal", "currencyUSD"),
                unit_override("After-Tax %", "percent"),
                unit_override("Current/mo", "currencyUSD"),
                unit_override("With Extra/mo", "currencyUSD"),
                unit_override("Current Interest", "currencyUSD"),
                unit_override("New Interest", "currencyUSD"),
                unit_override("Interest Saved", "currencyUSD"),
            ],
        ),
        # 9. Mortgage Interest Saved by Extra Monthly Payment (Visual Bar Gauge)
        bargauge_panel(
            panel_id=409,
            title="Mortgage Interest Saved by Extra Monthly Payment",
            description="Visual comparison of total lifetime mortgage interest saved by paying +$250, +$500, +$1,000, or +$2,000 extra each month.",
            grid_pos={"h": 7, "w": 12, "x": 0, "y": 30},
            unit="currencyUSD",
            min_val=0,
            max_val=100000,
            thresholds=[
                {"color": "blue", "value": None},
                {"color": "green", "value": 25000},
            ],
            sql=f"""
WITH RECURSIVE
mtg AS (
  SELECT
    d.principal_usd AS bal0,
    d.apr_pct,
    MAX(d.min_payment_usd, (d.principal_usd * (d.apr_pct / 100.0) / 12.0) + 25.0) AS base_pmt
  FROM v_debt_inventory d
  WHERE d.pay_in_full_monthly = 0
    AND d.account_type = 'mortgage'
    AND d.principal_usd > 0
    AND {own_d}
  LIMIT 1
),
presets(ord, label, extra) AS (
  SELECT 0, '+$0/mo (Baseline)', 0.0
  UNION ALL SELECT 1, '+$250/mo Extra', 250.0
  UNION ALL SELECT 2, '+$500/mo Extra', 500.0
  UNION ALL SELECT 3, '+$1,000/mo Extra', 1000.0
  UNION ALL SELECT 4, '+$2,000/mo Extra', 2000.0
),
sim(ord, label, extra, m, bal, cum_int) AS (
  SELECT p.ord, p.label, p.extra, 0, mtg.bal0, 0.0
  FROM presets p CROSS JOIN mtg
  UNION ALL
  SELECT
    s.ord,
    s.label,
    s.extra,
    s.m + 1,
    MAX(0.0, s.bal + (s.bal * (mtg.apr_pct / 100.0) / 12.0) - (mtg.base_pmt + s.extra)),
    s.cum_int + (s.bal * (mtg.apr_pct / 100.0) / 12.0)
  FROM sim s CROSS JOIN mtg
  WHERE s.bal > 0.01 AND s.m < 360
),
agg AS (
  SELECT ord, label, MAX(cum_int) AS total_int
  FROM sim
  GROUP BY ord, label
),
base AS (
  SELECT total_int AS base_int FROM agg WHERE ord = 0
)
SELECT
  a.label AS "Extra Payment",
  ROUND(MAX(0.0, b.base_int - a.total_int), 2) AS "Interest Saved ($)"
FROM agg a, base b
WHERE a.ord > 0
ORDER BY a.ord ASC
""",
        ),
        # 10. Mortgage Extra-Payment Scenarios Side-by-Side
        table_panel(
            panel_id=410,
            title="Mortgage Extra-Payment Scenarios Side-by-Side (+$0 to +$2,000/mo)",
            description="Compares all 5 mortgage extra-payment levels at once: monthly payment, years to payoff, months saved, total remaining interest, and interest saved.",
            grid_pos={"h": 7, "w": 12, "x": 12, "y": 30},
            sql=f"""
WITH RECURSIVE
mtg AS (
  SELECT
    d.principal_usd AS bal0,
    d.apr_pct,
    MAX(d.min_payment_usd, (d.principal_usd * (d.apr_pct / 100.0) / 12.0) + 25.0) AS base_pmt
  FROM v_debt_inventory d
  WHERE d.pay_in_full_monthly = 0
    AND d.account_type = 'mortgage'
    AND d.principal_usd > 0
    AND {own_d}
  LIMIT 1
),
presets(ord, label, extra) AS (
  SELECT 0, '+$0/mo (Baseline)', 0.0
  UNION ALL SELECT 1, '+$250/mo', 250.0
  UNION ALL SELECT 2, '+$500/mo', 500.0
  UNION ALL SELECT 3, '+$1,000/mo', 1000.0
  UNION ALL SELECT 4, '+$2,000/mo', 2000.0
),
sim(ord, label, extra, m, bal, cum_int) AS (
  SELECT p.ord, p.label, p.extra, 0, mtg.bal0, 0.0
  FROM presets p CROSS JOIN mtg
  UNION ALL
  SELECT
    s.ord,
    s.label,
    s.extra,
    s.m + 1,
    MAX(0.0, s.bal + (s.bal * (mtg.apr_pct / 100.0) / 12.0) - (mtg.base_pmt + s.extra)),
    s.cum_int + (s.bal * (mtg.apr_pct / 100.0) / 12.0)
  FROM sim s CROSS JOIN mtg
  WHERE s.bal > 0.01 AND s.m < 360
),
agg AS (
  SELECT ord, label, extra, MAX(m) AS mos, MAX(cum_int) AS total_int
  FROM sim
  GROUP BY ord, label, extra
),
base AS (
  SELECT mos AS base_mos, total_int AS base_int FROM agg WHERE ord = 0
)
SELECT
  a.label AS "Extra Payment",
  ROUND(mtg.base_pmt + a.extra, 2) AS "Total Pay/mo",
  ROUND(a.mos / 12.0, 1) AS "Years Left",
  b.base_mos - a.mos AS "Months Saved",
  ROUND(a.total_int, 2) AS "Total Interest ($)",
  ROUND(MAX(0.0, b.base_int - a.total_int), 2) AS "Interest Saved ($)"
FROM agg a, base b, mtg
ORDER BY a.ord ASC
""",
            overrides=[
                unit_override("Total Pay/mo", "currencyUSD"),
                unit_override("Total Interest ($)", "currencyUSD"),
                unit_override("Interest Saved ($)", "currencyUSD"),
            ],
        ),
    ]

    variables = [
        var_custom(
            name="invest_hurdle_apr",
            label="Pay-Off vs. Invest Rate %",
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
