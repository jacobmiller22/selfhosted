"""Page 07: Emergency Fund & Cash Safety Vault (fin-07-emergency-fund)."""

from __future__ import annotations

from typing import Any

from ..common import (
    ANCHOR_CTE,
    NON_TRANSFER_GUARD,
    SPLIT_TX_GUARD,
    bargauge_panel,
    gauge_panel,
    make_dashboard,
    pie_panel,
    stat_panel,
    table_panel,
    text_guide_panel,
    timeseries_panel,
    unit_override,
    var_custom,
)


def _ef_base_cte() -> str:
    """Shared live SQLite CTE isolating checking working buffer, locked EF, and truly free surplus."""
    return f"""{ANCHOR_CTE},
burn AS (
  SELECT
    MAX(1.0, COALESCE(-SUM(CASE WHEN mc.include_in_core_burn = 1 THEN t.amount ELSE 0 END) / 100.0 / 3.0, 0.0)) AS core_burn_mo,
    MAX(1.0, COALESCE(-SUM(CASE WHEN mc.include_in_core_burn = 1 THEN t.amount * (mc.austerity_keep_pct / 100.0) ELSE 0 END) / 100.0 / 3.0, 0.0)) AS austerity_burn_mo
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
cash_bal AS (
  SELECT
    COALESCE(SUM(CASE WHEN side = 'asset' AND liquidity_tier IN ('T0_instant', 'T1_near_cash') THEN balance_usd ELSE 0.0 END), 0.0) AS gross_t0_t1,
    COALESCE(SUM(CASE WHEN liquidity_tier = 'L0_revolving_float' THEN ABS(balance_usd) ELSE 0.0 END), 0.0) AS cc_float,
    COALESCE(SUM(CASE WHEN include_in_runway = 1 THEN balance_usd ELSE 0.0 END), 0.0) AS runway_cash,
    COALESCE(SUM(CASE WHEN side = 'asset' AND liquidity_tier IN ('T0_instant', 'T1_near_cash') AND include_in_runway = 0 THEN balance_usd ELSE 0.0 END), 0.0) AS earmarked_cash
  FROM v_account_classification
  WHERE is_closed = 0
),
ef AS (
  SELECT
    b.core_burn_mo,
    b.austerity_burn_mo,
    b.austerity_burn_mo + hp.monthly_cobra_usd AS austerity_cobra_mo,
    CASE
      WHEN '$ef_burn_basis' = 'normal' THEN b.core_burn_mo
      WHEN '$ef_burn_basis' = 'austerity' THEN b.austerity_burn_mo
      ELSE b.austerity_burn_mo + hp.monthly_cobra_usd
    END AS active_burn_mo,
    cb.gross_t0_t1,
    cb.cc_float,
    cb.runway_cash,
    cb.earmarked_cash,
    MIN(MAX(0.0, cb.runway_cash), b.core_burn_mo) AS working_buffer,
    MAX(0.0, cb.runway_cash - b.core_burn_mo) AS dedicated_ef_cash,
    MAX(
      hp.emergency_fund_floor_usd,
      CAST('$ef_target_months' AS REAL) * (
        CASE
          WHEN '$ef_burn_basis' = 'normal' THEN b.core_burn_mo
          WHEN '$ef_burn_basis' = 'austerity' THEN b.austerity_burn_mo
          ELSE b.austerity_burn_mo + hp.monthly_cobra_usd
        END
      )
    ) AS ef_target
  FROM burn b, cash_bal cb, meta_household_profile hp
)"""


def build_emergency_fund_dashboard() -> dict[str, Any]:
    panels: list[dict[str, Any]] = [
        # 0. Plain-English Quick-Reference Guide (#700)
        text_guide_panel(
            panel_id=700,
            title="Plain-English Guide: Your Emergency Fund Vault (Protected & Ring-Fenced)",
            description="Explains how your Emergency Fund and 1-month checking buffer are separated so they never inflate your investment or early-retirement progress.",
            h=3,
            y=0,
            content="""
**No Double-Counting Rule** — Your safety cash is strictly separated from your progress metrics:
- **1-Month Checking Buffer** covers normal monthly bills and credit card payments (`L0` float) — it is *not* counted in your Emergency Fund.
- **Locked Emergency Fund Vault** sits on top of that checking buffer and is **excluded** from your Investable Portfolio, Coast-FIRE, and Early-Retirement Bridge metrics.
- **Truly Free Surplus Cash** is only the cash left over *after* both your 1-month checking buffer and full Emergency Fund target are 100% funded.
""",
        ),
        # 1. Dedicated Emergency Cash (#701)
        stat_panel(
            panel_id=701,
            title="Dedicated Emergency Cash (Excl. 1-Mo Checking Buffer)",
            description="Emergency cash available after setting aside credit card balances and your 1-month checking working buffer (excludes earmarked CDs).",
            grid_pos={"h": 4, "w": 6, "x": 0, "y": 3},
            thresholds=[
                {"color": "red", "value": None},
                {"color": "yellow", "value": 20000},
                {"color": "green", "value": 35000},
            ],
            sql=f"""
WITH {_ef_base_cte()}
SELECT ROUND(dedicated_ef_cash, 2) AS "Dedicated Emergency Cash ($)" FROM ef
""",
        ),
        # 2. Emergency Fund Target (#702)
        stat_panel(
            panel_id=702,
            title="Emergency Fund Target ($ef_target_months Mo)",
            description="Target Emergency Fund size based on your selected Target Months and Monthly Cost Basis (never below your household floor).",
            grid_pos={"h": 4, "w": 6, "x": 6, "y": 3},
            thresholds=[
                {"color": "blue", "value": None},
            ],
            sql=f"""
WITH {_ef_base_cte()}
SELECT ROUND(ef_target, 2) AS "Emergency Fund Target ($)" FROM ef
""",
        ),
        # 3. Truly Free Cash Above Emergency Fund (#703)
        stat_panel(
            panel_id=703,
            title="Truly Free Cash Above Emergency Fund",
            description="Cash sitting above BOTH your 1-month checking buffer AND your full Emergency Fund target — safe to move into investments, CDs, or your Mortgage Side-Fund.",
            grid_pos={"h": 4, "w": 6, "x": 12, "y": 3},
            thresholds=[
                {"color": "red", "value": None},
                {"color": "yellow", "value": -5000},
                {"color": "green", "value": 0},
            ],
            sql=f"""
WITH {_ef_base_cte()}
SELECT ROUND(dedicated_ef_cash - ef_target, 2) AS "Truly Free Surplus ($)" FROM ef
""",
        ),
        # 4. Emergency Fund Progress Gauge (#704)
        gauge_panel(
            panel_id=704,
            title="Emergency Fund Progress (% of Target)",
            description="Dedicated Emergency Cash divided by your Emergency Fund Target (100% = fully funded even after excluding your 1-month checking buffer).",
            grid_pos={"h": 4, "w": 6, "x": 18, "y": 3},
            unit="percent",
            min_val=0,
            max_val=150,
            thresholds=[
                {"color": "red", "value": None},
                {"color": "yellow", "value": 50},
                {"color": "green", "value": 100},
            ],
            sql=f"""
WITH {_ef_base_cte()}
SELECT ROUND(MIN(200.0, (dedicated_ef_cash / MAX(1.0, ef_target)) * 100.0), 1) AS "EF Progress (%)" FROM ef
""",
        ),
        # 5. Emergency Fund Milestones: 3 / 6 / 9 / 12 Months Funded (#705)
        bargauge_panel(
            panel_id=705,
            title="Emergency Fund Milestones: 3 / 6 / 9 / 12 Months Funded (%)",
            description="Shows how many months of survival your Dedicated Emergency Cash (excluding 1-month checking buffer) covers across 3, 6, 9, and 12-month goals.",
            grid_pos={"h": 7, "w": 12, "x": 0, "y": 7},
            unit="percent",
            min_val=0,
            max_val=120,
            thresholds=[
                {"color": "red", "value": None},
                {"color": "yellow", "value": 60},
                {"color": "green", "value": 100},
            ],
            sql=f"""
WITH {_ef_base_cte()}
SELECT '1. 3 Months (Tight Budget + Health Ins.)' AS "Milestone", ROUND(MIN(120.0, (dedicated_ef_cash / MAX(1.0, 3.0 * austerity_cobra_mo)) * 100.0), 1) AS "Funded (%)" FROM ef
UNION ALL
SELECT '2. 6 Months (Tight Budget + Health Ins.)', ROUND(MIN(120.0, (dedicated_ef_cash / MAX(1.0, 6.0 * austerity_cobra_mo)) * 100.0), 1) FROM ef
UNION ALL
SELECT '3. 9 Months (Tight Budget + Health Ins.)', ROUND(MIN(120.0, (dedicated_ef_cash / MAX(1.0, 9.0 * austerity_cobra_mo)) * 100.0), 1) FROM ef
UNION ALL
SELECT '4. 12 Months (Tight Budget + Health Ins.)', ROUND(MIN(120.0, (dedicated_ef_cash / MAX(1.0, 12.0 * austerity_cobra_mo)) * 100.0), 1) FROM ef
UNION ALL
SELECT '5. 6 Months (Normal Everyday Bills)', ROUND(MIN(120.0, (dedicated_ef_cash / MAX(1.0, 6.0 * core_burn_mo)) * 100.0), 1) FROM ef
UNION ALL
SELECT '6. 12 Months (Normal Everyday Bills)', ROUND(MIN(120.0, (dedicated_ef_cash / MAX(1.0, 12.0 * core_burn_mo)) * 100.0), 1) FROM ef
""",
        ),
        # 6. Where Every Cash Dollar Is Assigned (Zero Overlap Donut) (#706)
        pie_panel(
            panel_id=706,
            title="Where Every Cash Dollar Is Assigned (Zero Overlap)",
            description="Every dollar in your checking, savings, and CDs assigned to exactly one job — so nothing is counted twice.",
            grid_pos={"h": 7, "w": 12, "x": 12, "y": 7},
            sql=f"""
WITH {_ef_base_cte()},
slices AS (
  SELECT '1. Credit Card Float Reserved' AS job, ROUND(cc_float, 2) AS usd FROM ef
  UNION ALL
  SELECT '2. 1-Mo Checking Working Buffer', ROUND(working_buffer, 2) FROM ef
  UNION ALL
  SELECT '3. Locked Emergency Fund Vault', ROUND(MIN(dedicated_ef_cash, ef_target), 2) FROM ef
  UNION ALL
  SELECT '4. Truly Free Surplus Cash', ROUND(MAX(0.0, dedicated_ef_cash - ef_target), 2) FROM ef
  UNION ALL
  SELECT '5. Earmarked Cash (e.g. Couch CD)', ROUND(earmarked_cash, 2) FROM ef
)
SELECT job AS "Cash Job", usd AS "Amount ($)"
FROM slices
WHERE usd > 0.01
""",
        ),
        # 7. Cash Accounts, Interest Rate (APY) & Emergency Fund Role (#707)
        table_panel(
            panel_id=707,
            title="Cash Accounts, Interest Rate (APY) & Emergency Fund Role",
            description="Lists every checking, savings, CD, and credit card float account showing its role in your cash stack and estimated yearly interest.",
            grid_pos={"h": 8, "w": 12, "x": 0, "y": 14},
            sql="""
SELECT
  v.account_name AS "Account",
  ROUND(v.balance_usd, 2) AS "Balance ($)",
  CASE
    WHEN v.liquidity_tier = 'L0_revolving_float' THEN '💳 CC Float Reserved'
    WHEN v.include_in_runway = 0 THEN '🔒 Earmarked (Excl. EF)'
    WHEN v.liquidity_tier = 'T1_near_cash' THEN '🛡️ Primary EF Vault'
    ELSE '💵 Checking / Instant'
  END AS "Cash Role",
  ROUND(COALESCE(v.apy_pct, 0.0), 2) AS "APY (%)",
  ROUND(CASE WHEN v.balance_usd > 0 THEN v.balance_usd * (COALESCE(v.apy_pct, 0.0) / 100.0) ELSE 0.0 END, 2) AS "Est. Interest ($/yr)",
  CASE
    WHEN v.liquidity_tier = 'L0_revolving_float' THEN '✅ Paid Monthly'
    WHEN v.liquidity_tier = 'T1_near_cash' AND COALESCE(v.apy_pct, 0.0) < 4.0 THEN '🟡 Low Yield (<4%)'
    WHEN v.liquidity_tier = 'T0_instant' AND v.balance_usd > 10000 THEN '🟡 Sweep Excess'
    ELSE '🟢 OK'
  END AS "Yield Signal"
FROM v_account_classification v
WHERE v.is_closed = 0
  AND v.liquidity_tier IN ('T0_instant', 'T1_near_cash', 'L0_revolving_float')
ORDER BY v.liquidity_rank ASC, v.balance_usd DESC
""",
            overrides=[
                unit_override("Balance ($)", "currencyUSD"),
                unit_override("APY (%)", "percent"),
                unit_override("Est. Interest ($/yr)", "currencyUSD"),
                {"matcher": {"id": "byName", "options": "Yield Signal"}, "properties": [{"id": "custom.align", "value": "center"}]},
            ],
        ),
        # 8. No-Double-Counting Audit: Safety Vault vs. Progress Metrics (#708)
        table_panel(
            panel_id=708,
            title="No-Double-Counting Audit: Safety Vault vs. Progress Metrics",
            description="Proof that your 1-month checking buffer and Emergency Fund are completely excluded from your Investable Portfolio, Early-Retirement Bridge, and Surplus Cash.",
            grid_pos={"h": 8, "w": 12, "x": 12, "y": 14},
            sql=f"""
WITH {_ef_base_cte()},
inv AS (
  SELECT
    COALESCE(SUM(CASE WHEN include_in_fire_portfolio = 1 THEN after_tax_balance_usd ELSE 0.0 END), 0.0) AS fire_port,
    COALESCE(SUM(CASE WHEN include_in_fire_portfolio = 1 AND liquidity_tier IN ('T2_taxable_liquid', 'T3_penalty_accessible') AND early_withdrawal_penalty_pct = 0.0 THEN after_tax_balance_usd ELSE 0.0 END), 0.0) AS inv_bridge
  FROM v_account_classification
  WHERE is_closed = 0 AND side = 'asset'
)
SELECT 1 AS ord, '1-Month Checking Working Buffer' AS "Bucket / Metric", ROUND(ef.working_buffer, 2) AS "Amount ($)", '🔒 RESERVED (Excluded from EF & FIRE)' AS "Double-Count Guard" FROM ef
UNION ALL
SELECT 2, 'Locked Emergency Fund Vault', ROUND(MIN(ef.dedicated_ef_cash, ef.ef_target), 2), '🔒 LOCKED (Excluded from FIRE & Bridge)' FROM ef
UNION ALL
SELECT 3, 'Earmarked Cash (e.g. Couch CD)', ROUND(ef.earmarked_cash, 2), '🔒 EARMARKED (Excluded from EF & FIRE)' FROM ef
UNION ALL
SELECT 4, 'Truly Free Surplus Cash', ROUND(MAX(0.0, ef.dedicated_ef_cash - ef.ef_target), 2), '✅ ONLY cash above Buffer + EF' FROM ef
UNION ALL
SELECT 5, 'Penalty-Free Invested Bridge', ROUND(inv.inv_bridge, 2), '✅ T2 + T3 only ($0 EF included)' FROM inv
UNION ALL
SELECT 6, 'Investable FIRE Portfolio (After-Tax)', ROUND(inv.fire_port, 2), '✅ T2 + T3 + T4 only ($0 EF included)' FROM inv
ORDER BY ord ASC
""",
            overrides=[
                {"matcher": {"id": "byName", "options": "ord"}, "properties": [{"id": "custom.hidden", "value": True}]},
                unit_override("Amount ($)", "currencyUSD"),
            ],
        ),
        # 9. 12-Month Dedicated Emergency Cash vs. Target Trend (#709)
        timeseries_panel(
            panel_id=709,
            title="12-Month Dedicated Emergency Cash vs. Target Trend",
            description="Month-by-month history of your Dedicated Emergency Cash (excluding 1-month checking buffer) compared against your Emergency Fund target.",
            grid_pos={"h": 7, "w": 24, "x": 0, "y": 22},
            sql=f"""
WITH {_ef_base_cte()},
months AS (
  SELECT DISTINCT
    substr(CAST(t.date AS TEXT), 1, 4) || '-' || substr(CAST(t.date AS TEXT), 5, 2) || '-01' AS m_iso,
    CAST(substr(CAST(t.date AS TEXT), 1, 6) AS INTEGER) AS ym
  FROM transactions t
  CROSS JOIN anchor_dt ad
  WHERE {SPLIT_TX_GUARD}
    AND t.date >= CAST(strftime('%Y%m01', date(ad.max_iso, '-11 month')) AS INTEGER)
    AND t.date <= ad.max_d
),
runway_bal AS (
  SELECT
    m.m_iso,
    COALESCE((
      SELECT SUM(t2.amount) / 100.0
      FROM transactions t2
      JOIN v_account_classification v ON v.account_id = t2.acct
      WHERE COALESCE(t2.tombstone, 0) = 0
        AND (t2.isParent IS NULL OR t2.isParent = 0)
        AND v.is_closed = 0
        AND v.include_in_runway = 1
        AND CAST(substr(CAST(t2.date AS TEXT), 1, 6) AS INTEGER) <= m.ym
    ), 0.0) AS bal
  FROM months m
)
SELECT
  CAST(strftime('%s', rb.m_iso) AS INTEGER) AS time,
  ROUND(MAX(0.0, rb.bal - ef.core_burn_mo), 2) AS "Dedicated Emergency Cash ($)",
  ROUND(ef.ef_target, 2) AS "Emergency Fund Target ($)"
FROM runway_bal rb
CROSS JOIN ef
ORDER BY time ASC
""",
            overrides=[
                {"matcher": {"id": "byName", "options": "Dedicated Emergency Cash ($)"}, "properties": [{"id": "color", "value": {"fixedColor": "green", "mode": "fixed"}}, {"id": "custom.lineWidth", "value": 3}]},
                {"matcher": {"id": "byName", "options": "Emergency Fund Target ($)"}, "properties": [{"id": "color", "value": {"fixedColor": "yellow", "mode": "fixed"}}, {"id": "custom.lineStyle", "value": {"dash": [8, 8]}}]},
            ],
        ),
    ]

    variables = [
        var_custom(
            name="ef_target_months",
            label="Emergency Fund Target Months",
            options=[("3 Months", "3"), ("6 Months (Default)", "6"), ("9 Months", "9"), ("12 Months", "12")],
            default_value="6",
        ),
        var_custom(
            name="ef_burn_basis",
            label="Monthly Cost Basis",
            options=[
                ("Tight Budget + Health Ins. (COBRA)", "austerity_cobra"),
                ("Normal Everyday Bills", "normal"),
                ("Tight Budget Only", "austerity"),
            ],
            default_value="austerity_cobra",
        ),
    ]

    return make_dashboard(
        uid="fin-07-emergency-fund",
        title="07 · Emergency Fund & Cash Safety Vault",
        description="Dedicated Emergency Fund monitor: ring-fenced emergency cash (excluding 1-month checking buffer), 3/6/9/12-month milestones, non-overlapping cash allocation, account yields, and no-double-counting audit.",
        panels=panels,
        variables=variables,
        extra_tags=["emergency-fund", "cash", "safety"],
    )
