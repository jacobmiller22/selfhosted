"""Page 02: Cash Flow, Budgeting & Spend Intelligence (fin-02-cashflow)."""

from __future__ import annotations

from typing import Any

from ..common import (
    ANCHOR_CTE,
    EFFECTIVE_INCOME_OWNER_EXPR,
    NON_TRANSFER_GUARD,
    SPLIT_TX_GUARD,
    bargauge_panel,
    make_dashboard,
    owner_filter,
    pie_panel,
    stat_panel,
    table_panel,
    text_guide_panel,
    timeseries_panel,
    unit_override,
    var_custom,
    var_owner,
    var_query_single,
)


def build_cashflow_dashboard() -> dict[str, Any]:
    own_mc = owner_filter("mc.owner")
    own_inc = owner_filter(EFFECTIVE_INCOME_OWNER_EXPR)
    tier_filter = "(LOWER('$spend_tier') = 'all' OR mc.spend_tier = '$spend_tier')"
    grp_filter = "('$category_group' = '__ALL__' OR mc.group_name = '$category_group')"
    lookback = "CAST('$lookback_days' AS INTEGER)"
    lookback_real = "CAST('$lookback_days' AS REAL)"

    panels = [
        # 0. Plain-English Quick-Reference Guide
        text_guide_panel(
            panel_id=200,
            title="Plain-English Guide: Cash Flow & Spending",
            description="Quick translation of spending and budget terms on this page. Hover any panel's (i) icon for details.",
            h=3,
            y=0,
            content="""
**Quick Glossary** — Hover any panel's **(i)** icon for details:
- **Everyday Bills (Core Spend)** vs. **Big Irregular Repairs (CapEx)**: Everyday bills are recurring life costs (groceries, mortgage, utilities). Big one-off repairs (like a car repair) are spread out over years so they don't make normal months look artificially expensive.
- **Monthly Budget Envelopes**: Shows your real Actual Budget rollover balances for everyday categories only.
- **Unusualness Score (`Z-Score`)**: Flags single transactions that are 2× or more larger than your normal spending in that category.
- **Swinginess Score (`CV`)**: Shows which categories jump up and down the most month-to-month (good candidates for rollover funds).
""",
        ),
        # 1. Monthly Income (T-90D Avg) - matches ui-inspector metric-registry
        stat_panel(
            panel_id=201,
            title="Monthly Income (90-Day Avg)",
            description="Average monthly take-home paycheck income over the last 90 days (excludes internal transfers between your own accounts).",
            grid_pos={"h": 4, "w": 6, "x": 0, "y": 3},
            thresholds=[
                {"color": "red", "value": None},
                {"color": "yellow", "value": 4000},
                {"color": "green", "value": 8000},
            ],
            sql=f"""
WITH {ANCHOR_CTE}
SELECT
  ROUND(COALESCE(SUM(t.amount) / 100.0 / 3.0, 0.0), 2) AS "Monthly Income"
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
  AND {own_inc}
  AND t.date >= CAST(strftime('%Y%m%d', date(ad.max_iso, '-89 day')) AS INTEGER)
  AND t.date <= ad.max_d
""",
        ),
        # 2. Monthly Operating Spend (Core Living) - matches ui-inspector metric-registry
        stat_panel(
            panel_id=202,
            title="Monthly Operating Spend (Everyday Bills)",
            description="Average monthly everyday spending (after refunds) over the selected Lookback Days — excludes transfers, savings, and big one-off repairs.",
            grid_pos={"h": 4, "w": 6, "x": 6, "y": 3},
            thresholds=[
                {"color": "green", "value": None},
                {"color": "yellow", "value": 6000},
                {"color": "red", "value": 8500},
            ],
            sql=f"""
WITH {ANCHOR_CTE}
SELECT
  ROUND(
    COALESCE(-SUM(t.amount) / 100.0, 0.0) * (30.4375 / MAX(1.0, {lookback_real})),
    2
  ) AS "Monthly Operating Spend"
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
  AND {own_mc}
  AND {tier_filter}
  AND {grp_filter}
  AND t.date >= CAST(strftime('%Y%m%d', date(ad.max_iso, '-' || ({lookback} - 1) || ' day')) AS INTEGER)
  AND t.date <= ad.max_d
""",
        ),
        # 3. Monthly Spend: Amortized Total (Incl. CapEx) - upgraded PR #160
        stat_panel(
            panel_id=203,
            title="Monthly All-In Cost (Bills + Spread-Out Repairs)",
            description="Everyday monthly bills plus a smoothed monthly reserve for big irregular repairs (like vehicle repairs or home projects).",
            grid_pos={"h": 4, "w": 6, "x": 12, "y": 3},
            thresholds=[
                {"color": "green", "value": None},
                {"color": "yellow", "value": 6500},
                {"color": "red", "value": 9000},
            ],
            sql=f"""
WITH {ANCHOR_CTE},
core AS (
  SELECT
    COALESCE(-SUM(t.amount) / 100.0, 0.0) * (30.4375 / MAX(1.0, {lookback_real})) AS core_mo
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
    AND {own_mc}
    AND {tier_filter}
    AND {grp_filter}
    AND t.date >= CAST(strftime('%Y%m%d', date(ad.max_iso, '-' || ({lookback} - 1) || ' day')) AS INTEGER)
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
    AND {grp_filter}
    AND t.date >= CAST(strftime('%Y%m%d', date(ad.max_iso, '-364 day')) AS INTEGER)
    AND t.date <= ad.max_d
)
SELECT ROUND(core.core_mo + capex.capex_mo, 2) AS "All-In Monthly Cost"
FROM core, capex
""",
        ),
        # 4. Yearly Core Spend (TTM Net of Refunds)
        stat_panel(
            panel_id=204,
            title="Yearly Everyday Spending (Last 12 Months)",
            description="Total everyday living spending over the past 365 days, after subtracting refunds and reimbursements.",
            grid_pos={"h": 4, "w": 6, "x": 18, "y": 3},
            thresholds=[
                {"color": "green", "value": None},
                {"color": "yellow", "value": 72000},
                {"color": "red", "value": 96000},
            ],
            sql=f"""
WITH {ANCHOR_CTE}
SELECT
  ROUND(COALESCE(-SUM(t.amount) / 100.0, 0.0), 2) AS "12-Month Core Spend"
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
  AND {own_mc}
  AND {tier_filter}
  AND {grp_filter}
  AND t.date >= CAST(strftime('%Y%m%d', date(ad.max_iso, '-364 day')) AS INTEGER)
  AND t.date <= ad.max_d
""",
        ),
        # 5. 12-Month Income vs Core Spend vs Net Savings Trend
        timeseries_panel(
            panel_id=205,
            title="12-Month Cash Flow Trend (Income vs. Bills vs. Leftover)",
            description="Monthly take-home income, everyday bills, and leftover cash over the past 12 months.",
            grid_pos={"h": 8, "w": 12, "x": 0, "y": 7},
            sql=f"""
WITH {ANCHOR_CTE},
monthly AS (
  SELECT
    substr(CAST(t.date AS TEXT), 1, 4) || '-' || substr(CAST(t.date AS TEXT), 5, 2) || '-01' AS m_iso,
    SUM(CASE WHEN mc.is_income = 1 AND {own_inc} THEN t.amount ELSE 0 END) / 100.0 AS income_usd,
    -SUM(CASE WHEN mc.is_income = 0 AND mc.include_in_core_burn = 1 AND {own_mc} AND {tier_filter} AND {grp_filter} THEN t.amount ELSE 0 END) / 100.0 AS core_usd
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
    AND t.date >= CAST(strftime('%Y%m01', date(ad.max_iso, '-11 month')) AS INTEGER)
    AND t.date <= ad.max_d
  GROUP BY 1
)
SELECT
  CAST(strftime('%s', m_iso) AS INTEGER) AS time,
  ROUND(income_usd, 2) AS "Net Income ($)",
  ROUND(core_usd, 2) AS "Core Living Spend ($)",
  ROUND(income_usd - core_usd, 2) AS "Monthly Surplus ($)"
FROM monthly
ORDER BY time ASC
""",
            overrides=[
                {"matcher": {"id": "byName", "options": "Net Income ($)"}, "properties": [{"id": "color", "value": {"fixedColor": "green", "mode": "fixed"}}]},
                {"matcher": {"id": "byName", "options": "Core Living Spend ($)"}, "properties": [{"id": "color", "value": {"fixedColor": "orange", "mode": "fixed"}}]},
                {"matcher": {"id": "byName", "options": "Monthly Surplus ($)"}, "properties": [{"id": "color", "value": {"fixedColor": "blue", "mode": "fixed"}}]},
            ],
        ),
        # 6. Cumulative Anchor-Month Spend Velocity vs 3M Pace & Budget
        timeseries_panel(
            panel_id=206,
            title="This Month's Spending Pace vs. 3-Month Avg & Budget",
            description="Day-by-day cumulative spending this month compared against your 3-month average pace and monthly budget target.",
            grid_pos={"h": 8, "w": 12, "x": 12, "y": 7},
            sql=f"""
WITH RECURSIVE {ANCHOR_CTE},
month_info AS (
  SELECT
    date(ad.max_iso, 'start of month') AS month_start,
    CAST(strftime('%d', date(ad.max_iso, 'start of month', '+1 month', '-1 day')) AS INTEGER) AS total_days,
    CAST(strftime('%d', ad.max_iso) AS INTEGER) AS anchor_day
  FROM anchor_dt ad
),
days(d) AS (
  SELECT 1 UNION ALL SELECT d + 1 FROM days WHERE d < (SELECT total_days FROM month_info)
),
curr_m AS (
  SELECT
    CAST(substr(CAST(t.date AS TEXT), 7, 2) AS INTEGER) AS day_num,
    -SUM(t.amount) / 100.0 AS daily_spend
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
    AND {own_mc}
    AND {tier_filter}
    AND {grp_filter}
    AND CAST(substr(CAST(t.date AS TEXT), 1, 6) AS INTEGER) = ad.max_month
  GROUP BY day_num
),
prior_3m AS (
  SELECT
    CAST(substr(CAST(t.date AS TEXT), 7, 2) AS INTEGER) AS day_num,
    (-SUM(t.amount) / 100.0) / 3.0 AS avg_daily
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
    AND {own_mc}
    AND {tier_filter}
    AND {grp_filter}
    AND t.date >= CAST(strftime('%Y%m01', date(ad.max_iso, 'start of month', '-3 month')) AS INTEGER)
    AND t.date < CAST(strftime('%Y%m01', date(ad.max_iso, 'start of month')) AS INTEGER)
  GROUP BY day_num
),
budget_cap AS (
  SELECT COALESCE(SUM(zb.amount) / 100.0, 0.0) AS monthly_limit
  FROM zero_budgets zb
  JOIN meta_categories mc ON zb.category = mc.category_id
  CROSS JOIN anchor_dt ad
  WHERE zb.month = ad.max_month
    AND mc.include_in_core_burn = 1
    AND {own_mc}
    AND {tier_filter}
    AND {grp_filter}
)
SELECT
  CAST(strftime('%s', date(mi.month_start, '+' || (d - 1) || ' days')) AS INTEGER) AS time,
  CASE WHEN d <= mi.anchor_day THEN ROUND(COALESCE((SELECT SUM(daily_spend) FROM curr_m WHERE day_num <= d), 0.0), 2) ELSE NULL END AS "Current Month Spend ($)",
  ROUND(COALESCE((SELECT SUM(avg_daily) FROM prior_3m WHERE day_num <= d), 0.0), 2) AS "3-Month Avg Pace ($)",
  ROUND((SELECT monthly_limit FROM budget_cap) * (d * 1.0 / mi.total_days), 2) AS "Linear Budget Envelope ($)"
FROM days
CROSS JOIN month_info mi
ORDER BY d ASC
""",
            overrides=[
                {"matcher": {"id": "byName", "options": "Current Month Spend ($)"}, "properties": [{"id": "color", "value": {"fixedColor": "blue", "mode": "fixed"}}, {"id": "custom.lineWidth", "value": 3}]},
                {"matcher": {"id": "byName", "options": "3-Month Avg Pace ($)"}, "properties": [{"id": "color", "value": {"fixedColor": "yellow", "mode": "fixed"}}]},
                {"matcher": {"id": "byName", "options": "Linear Budget Envelope ($)"}, "properties": [{"id": "color", "value": {"fixedColor": "red", "mode": "fixed"}}, {"id": "custom.lineStyle", "value": {"dash": [8, 8]}}]},
            ],
        ),
        # 7. Actual Budget Envelope Health (True Carryover Rollovers, Core-Burn Filtered)
        table_panel(
            panel_id=207,
            title="Monthly Budget Envelopes (Everyday Categories)",
            description="Your real Actual Budget rollover balances for everyday categories (excludes historical one-time big purchases so deficits stay accurate).",
            grid_pos={"h": 8, "w": 14, "x": 0, "y": 15},
            sql=f"""
WITH {ANCHOR_CTE}
SELECT
  eb.group_name AS "Group",
  eb.category_name AS "Category",
  eb.carry_in_usd AS "Carry-In",
  eb.budgeted_usd AS "Budgeted",
  eb.activity_usd AS "Activity",
  eb.available_usd AS "Available",
  CASE
    WHEN eb.available_usd < -0.01 THEN '🔴 Deficit'
    WHEN eb.available_usd < 50.0 AND eb.budgeted_usd > 0 THEN '🟡 Tight'
    ELSE '🟢 Funded'
  END AS "Status"
FROM v_envelope_balances eb
JOIN meta_categories mc ON mc.category_id = eb.category_id
CROSS JOIN anchor_dt ad
WHERE eb.month = ad.max_month
  AND mc.include_in_core_burn = 1
  AND mc.is_hidden = 0
  AND {own_mc}
  AND {tier_filter}
  AND {grp_filter}
  AND (ABS(eb.carry_in_usd) > 0.01 OR ABS(eb.budgeted_usd) > 0.01 OR ABS(eb.activity_usd) > 0.01)
ORDER BY eb.available_usd ASC
""",
            overrides=[
                unit_override("Carry-In", "currencyUSD"),
                unit_override("Budgeted", "currencyUSD"),
                unit_override("Activity", "currencyUSD"),
                {
                    "matcher": {"id": "byName", "options": "Available"},
                    "properties": [
                        {"id": "unit", "value": "currencyUSD"},
                        {"id": "color", "value": {"mode": "thresholds"}},
                        {"id": "thresholds", "value": {"mode": "absolute", "steps": [{"color": "red", "value": None}, {"color": "yellow", "value": 0}, {"color": "green", "value": 50}]}},
                    ],
                },
                {"matcher": {"id": "byName", "options": "Status"}, "properties": [{"id": "custom.align", "value": "center"}]},
            ],
        ),
        # 8. Spend Split by Tier (meta_categories.spend_tier)
        pie_panel(
            panel_id=208,
            title="Spending Breakdown by Type (Selected Period)",
            description="How your spending breaks down across fixed needs, discretionary wants, and big irregular repairs.",
            grid_pos={"h": 8, "w": 10, "x": 14, "y": 15},
            sql=f"""
WITH {ANCHOR_CTE}
SELECT
  mc.spend_tier AS "Spend Tier",
  ROUND(-SUM(t.amount) / 100.0, 2) AS "Net Spend ($)"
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
  AND mc.spend_tier NOT IN ('savings_transfer', 'ignore')
  AND {own_mc}
  AND {tier_filter}
  AND {grp_filter}
  AND t.date >= CAST(strftime('%Y%m%d', date(ad.max_iso, '-' || ({lookback} - 1) || ' day')) AS INTEGER)
  AND t.date <= ad.max_d
GROUP BY mc.spend_tier
HAVING -SUM(t.amount) > 0
ORDER BY 2 DESC
""",
        ),
        # 9. Transaction Z-Score Outlier Radar
        table_panel(
            panel_id=209,
            title="Unusually Large Transactions (2x+ Above Normal)",
            description="Flags single charges that are much bigger than your 6-month average in that category, helping catch double-charges or surprise hikes.",
            grid_pos={"h": 8, "w": 14, "x": 0, "y": 23},
            sql=f"""
WITH {ANCHOR_CTE},
stats AS (
  SELECT
    t.category,
    AVG(-t.amount / 100.0) AS avg_amt,
    SQRT(MAX(1.0, AVG((-t.amount / 100.0) * (-t.amount / 100.0)) - (AVG(-t.amount / 100.0) * AVG(-t.amount / 100.0)))) AS std_amt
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
    AND mc.spend_tier NOT IN ('savings_transfer', 'ignore')
    AND t.amount < 0
    AND t.date >= CAST(strftime('%Y%m%d', date(ad.max_iso, '-179 day')) AS INTEGER)
    AND t.date <= ad.max_d
  GROUP BY t.category
  HAVING COUNT(*) >= 4
)
SELECT
  substr(CAST(t.date AS TEXT), 1, 4) || '-' || substr(CAST(t.date AS TEXT), 5, 2) || '-' || substr(CAST(t.date AS TEXT), 7, 2) AS "Date",
  COALESCE(NULLIF(p.name, ''), NULLIF(t.imported_description, ''), 'Unknown Payee') AS "Payee",
  mc.category_name AS "Category",
  ROUND(-t.amount / 100.0, 2) AS "Amount ($)",
  ROUND(s.avg_amt, 2) AS "Category Mean ($)",
  ROUND(((-t.amount / 100.0) - s.avg_amt) / s.std_amt, 2) AS "Unusualness (Z)",
  CASE
    WHEN ((-t.amount / 100.0) - s.avg_amt) / s.std_amt >= 3.5 THEN '🔴 Extreme'
    WHEN ((-t.amount / 100.0) - s.avg_amt) / s.std_amt >= 2.5 THEN '🟠 High'
    ELSE '🟡 Spike'
  END AS "Severity"
FROM transactions t
JOIN accounts a ON t.acct = a.id
JOIN meta_categories mc ON t.category = mc.category_id
JOIN stats s ON t.category = s.category
LEFT JOIN payees p ON t.description = p.id
CROSS JOIN anchor_dt ad
WHERE {SPLIT_TX_GUARD}
  AND COALESCE(a.tombstone, 0) = 0
  AND COALESCE(a.offbudget, 0) = 0
  AND {NON_TRANSFER_GUARD}
  AND mc.is_income = 0
  AND t.amount < 0
  AND {own_mc}
  AND {tier_filter}
  AND {grp_filter}
  AND t.date >= CAST(strftime('%Y%m%d', date(ad.max_iso, '-' || ({lookback} - 1) || ' day')) AS INTEGER)
  AND t.date <= ad.max_d
  AND ((-t.amount / 100.0) - s.avg_amt) / s.std_amt >= 2.0
ORDER BY "Unusualness (Z)" DESC
LIMIT 20
""",
            overrides=[
                unit_override("Amount ($)", "currencyUSD"),
                unit_override("Category Mean ($)", "currencyUSD"),
                {"matcher": {"id": "byName", "options": "Severity"}, "properties": [{"id": "custom.align", "value": "center"}]},
            ],
        ),
        # 10. Category Spend Volatility Index (CV)
        bargauge_panel(
            panel_id=210,
            title="Most Unpredictable Spending Categories (Higher = Swingier)",
            description="Measures how much each category jumps up and down month-to-month. Categories above 1.0 benefit from rollover sinking funds.",
            grid_pos={"h": 8, "w": 10, "x": 14, "y": 23},
            unit="none",
            min_val=0,
            max_val=3.5,
            thresholds=[
                {"color": "green", "value": None},
                {"color": "yellow", "value": 0.8},
                {"color": "red", "value": 1.5},
            ],
            sql=f"""
WITH {ANCHOR_CTE}
SELECT
  mc.category_name AS "Category",
  ROUND(
    SQRT(MAX(0.01, AVG((-t.amount/100.0)*(-t.amount/100.0)) - (AVG(-t.amount/100.0)*AVG(-t.amount/100.0))))
    / MAX(1.0, AVG(-t.amount/100.0)),
    2
  ) AS "Swinginess Score"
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
  AND t.amount < 0
  AND {own_mc}
  AND {tier_filter}
  AND {grp_filter}
  AND t.date >= CAST(strftime('%Y%m%d', date(ad.max_iso, '-' || ({lookback} - 1) || ' day')) AS INTEGER)
  AND t.date <= ad.max_d
GROUP BY mc.category_id, mc.category_name
HAVING COUNT(*) >= 3
ORDER BY "Swinginess Score" DESC
LIMIT 12
""",
        ),
        # 11. Cash Flow Across Time Windows (30d / 60d / 90d / 180d / 365d)
        table_panel(
            panel_id=211,
            title="Cash Flow Across Time Windows (30d / 60d / 90d / 180d / 365d Monthly Avg)",
            description="Compares your average monthly income, everyday bills, spread-out big repairs, leftover cash, and cash savings rate across 5 lookback windows side-by-side (no need to flip Lookback Days).",
            grid_pos={"h": 7, "w": 24, "x": 0, "y": 31},
            sql=f"""
WITH {ANCHOR_CTE},
windows(ord, label, days) AS (
  SELECT 1, 'Last 30 Days', 30
  UNION ALL SELECT 2, 'Last 60 Days', 60
  UNION ALL SELECT 3, 'Last 90 Days (Default)', 90
  UNION ALL SELECT 4, 'Last 180 Days (6 Mo)', 180
  UNION ALL SELECT 5, 'Last 365 Days (1 Yr)', 365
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
    AND {grp_filter}
    AND t.date >= CAST(strftime('%Y%m%d', date(ad.max_iso, '-364 day')) AS INTEGER)
    AND t.date <= ad.max_d
),
win_flow AS (
  SELECT
    w.ord,
    w.label,
    COALESCE(SUM(CASE WHEN mc.is_income = 1 AND {own_inc} THEN t.amount ELSE 0 END) / 100.0, 0.0) * (30.4375 / w.days) AS inc_mo,
    COALESCE(-SUM(CASE WHEN mc.is_income = 0 AND mc.include_in_core_burn = 1 AND {own_mc} AND {tier_filter} AND {grp_filter} THEN t.amount ELSE 0 END) / 100.0, 0.0) * (30.4375 / w.days) AS burn_mo
  FROM windows w
  CROSS JOIN anchor_dt ad
  LEFT JOIN transactions t
    ON t.date >= CAST(strftime('%Y%m%d', date(ad.max_iso, '-' || (w.days - 1) || ' day')) AS INTEGER)
    AND t.date <= ad.max_d
    AND {SPLIT_TX_GUARD}
  LEFT JOIN accounts a ON t.acct = a.id AND COALESCE(a.tombstone, 0) = 0 AND COALESCE(a.offbudget, 0) = 0
  LEFT JOIN meta_accounts ma ON ma.account_id = t.acct
  LEFT JOIN meta_categories mc ON t.category = mc.category_id
  LEFT JOIN payees p ON t.description = p.id
  WHERE (t.id IS NULL OR (a.id IS NOT NULL AND {NON_TRANSFER_GUARD}))
  GROUP BY w.ord, w.label, w.days
)
SELECT
  wf.label AS "Time Window",
  ROUND(wf.inc_mo, 2) AS "Avg Income ($/mo)",
  ROUND(wf.burn_mo, 2) AS "Everyday Bills ($/mo)",
  ROUND(cx.capex_mo, 2) AS "Big Repairs Reserve ($/mo)",
  ROUND(wf.inc_mo - wf.burn_mo - cx.capex_mo, 2) AS "Leftover Cash ($/mo)",
  ROUND(CASE WHEN wf.inc_mo > 0 THEN ((wf.inc_mo - wf.burn_mo) / wf.inc_mo) * 100.0 ELSE 0.0 END, 1) AS "Cash Savings Rate (%)"
FROM win_flow wf
CROSS JOIN capex cx
ORDER BY wf.ord ASC
""",
            overrides=[
                unit_override("Avg Income ($/mo)", "currencyUSD"),
                unit_override("Everyday Bills ($/mo)", "currencyUSD"),
                unit_override("Big Repairs Reserve ($/mo)", "currencyUSD"),
                unit_override("Leftover Cash ($/mo)", "currencyUSD"),
                unit_override("Cash Savings Rate (%)", "percent"),
            ],
        ),
    ]

    variables = [
        var_custom(
            name="lookback_days",
            label="Lookback Days",
            options=[("30d", "30"), ("60d", "60"), ("90d", "90"), ("180d", "180"), ("365d", "365")],
            default_value="90",
        ),
        var_owner(),
        var_custom(
            name="spend_tier",
            label="Spend Tier",
            options=[
                ("All", "all"),
                ("Need Fixed", "need_fixed"),
                ("Need Variable", "need_variable"),
                ("Discretionary Want", "want_discretionary"),
                ("Big Irregular Repairs (CapEx)", "capex_amortized"),
                ("Debt Service", "debt_service"),
            ],
            default_value="all",
        ),
        var_query_single(
            name="category_group",
            label="Category Group",
            sql="SELECT name FROM category_groups WHERE COALESCE(tombstone, 0) = 0 AND COALESCE(is_income, 0) = 0 ORDER BY name ASC",
        ),
    ]

    return make_dashboard(
        uid="fin-02-cashflow",
        title="02 · Cash Flow, Budgeting & Spend Intelligence",
        description="Operational cash flow control: monthly/yearly net spend, CapEx amortization, 12-month trend, MTD spend velocity, true Actual rollover envelopes, Z-score anomalies, and volatility.",
        panels=panels,
        variables=variables,
        extra_tags=["cashflow", "budget"],
    )
