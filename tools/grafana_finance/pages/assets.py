"""Page 03: Balance Sheet, Liquidity Ladder & Tax Location (fin-03-assets)."""

from __future__ import annotations

from typing import Any

from ..common import (
    ANCHOR_CTE,
    NON_TRANSFER_GUARD,
    SPLIT_TX_GUARD,
    make_dashboard,
    owner_filter,
    stat_panel,
    table_panel,
    text_guide_panel,
    timeseries_panel,
    unit_override,
    var_custom,
    var_owner,
    var_tax_haircut,
)


def build_assets_dashboard() -> dict[str, Any]:
    own_v = owner_filter("v.owner")
    own_m = owner_filter("m.owner")
    liq_v = "(LOWER('$liquidity_tier') = 'all' OR v.liquidity_tier = '$liquidity_tier')"
    liq_m = "(LOWER('$liquidity_tier') = 'all' OR m.liquidity_tier = '$liquidity_tier')"
    tax_v = "(LOWER('$tax_treatment') = 'all' OR v.tax_treatment = '$tax_treatment')"
    tax_m = "(LOWER('$tax_treatment') = 'all' OR m.tax_treatment = '$tax_treatment')"
    haircut = "CAST('$tax_haircut_pct' AS REAL)"

    after_tax_expr = (
        f"CASE WHEN v.tax_treatment = 'pre_tax_deferred' "
        f"THEN v.balance_usd * (1.0 - ({haircut} / 100.0)) ELSE v.balance_usd END"
    )

    panels = [
        # 0. Plain-English Quick-Reference Guide
        text_guide_panel(
            panel_id=300,
            title="Plain-English Guide: Cash-Speed Tiers (T0–T5) & Tax Buckets",
            description="Quick translation of liquidity tiers, tax buckets, and double-jeopardy checks. Hover any panel's (i) icon for details.",
            h=3,
            y=0,
            content="""
**Quick Glossary** — How fast can you turn each tier into grocery money?
- **`T0` Instant Cash** (Checking, Venmo) · **`T1` Near-Cash** (HYSA, CDs) · **`T2` Taxable Brokerage** (sell anytime, no early penalty) · **`T3` Penalty-Free Retirement** (Roth contributions, HSA, 457b) · **`T4` Locked Retirement** (401k until age 59.5) · **`T5` House & Cars** (takes months to sell).
- **Double Jeopardy**: When your paycheck industry (e.g., Tech) matches a big slice of your stock portfolio (the S&P 500 is ~30% Tech!).
""",
        ),
        # 1. Gross Open Assets
        stat_panel(
            panel_id=301,
            title="Gross Open Assets (Filtered)",
            description="Total value of open asset accounts matching your selected Owner, Cash-Speed Tier, and Tax Bucket filters (before subtracting debts or future taxes).",
            grid_pos={"h": 4, "w": 6, "x": 0, "y": 3},
            thresholds=[
                {"color": "blue", "value": None},
                {"color": "green", "value": 100000},
            ],
            sql=f"""
SELECT
  ROUND(COALESCE(SUM(v.balance_usd), 0.0), 2) AS "Gross Assets ($)"
FROM v_account_classification v
WHERE v.is_closed = 0
  AND v.side = 'asset'
  AND {own_v}
  AND {liq_v}
  AND {tax_v}
""",
        ),
        # 2. After-Tax Spendable Assets
        stat_panel(
            panel_id=302,
            title="After-Tax Spendable Assets",
            description="Open assets after subtracting the estimated future tax % on pre-tax 401(k) accounts.",
            grid_pos={"h": 4, "w": 6, "x": 6, "y": 3},
            thresholds=[
                {"color": "blue", "value": None},
                {"color": "green", "value": 100000},
            ],
            sql=f"""
SELECT
  ROUND(COALESCE(SUM({after_tax_expr}), 0.0), 2) AS "After-Tax Assets ($)"
FROM v_account_classification v
WHERE v.is_closed = 0
  AND v.side = 'asset'
  AND {own_v}
  AND {liq_v}
  AND {tax_v}
""",
        ),
        # 3. Investable FIRE Portfolio (After-Tax)
        stat_panel(
            panel_id=303,
            title="Investable Retirement & Brokerage Portfolio (After-Tax)",
            description="Total invested wealth (brokerage, Roth IRAs, 401(k)s, HSA) after subtracting estimated future taxes on pre-tax 401(k)s.",
            grid_pos={"h": 4, "w": 6, "x": 12, "y": 3},
            thresholds=[
                {"color": "yellow", "value": None},
                {"color": "green", "value": 150000},
            ],
            sql=f"""
SELECT
  ROUND(COALESCE(SUM({after_tax_expr}), 0.0), 2) AS "Investable After-Tax ($)"
FROM v_account_classification v
WHERE v.is_closed = 0
  AND v.side = 'asset'
  AND v.include_in_fire_portfolio = 1
  AND {own_v}
  AND {liq_v}
  AND {tax_v}
""",
        ),
        # 4. Penalty-Free Bridge Assets (Pre-59.5, Excl. Emergency Cash)
        stat_panel(
            panel_id=304,
            title="Penalty-Free Invested Bridge (Excl. Emergency Cash)",
            description="Investments you can access before age 59.5 with 0% early penalty (taxable brokerage, Roth IRAs, HSA, 457b) — excludes checking and your Emergency Fund so safety cash never inflates progress.",
            grid_pos={"h": 4, "w": 6, "x": 18, "y": 3},
            thresholds=[
                {"color": "yellow", "value": None},
                {"color": "green", "value": 75000},
            ],
            sql=f"""
SELECT
  ROUND(COALESCE(SUM({after_tax_expr}), 0.0), 2) AS "Penalty-Free Bridge ($)"
FROM v_account_classification v
WHERE v.is_closed = 0
  AND v.side = 'asset'
  AND v.include_in_fire_portfolio = 1
  AND v.liquidity_tier IN ('T2_taxable_liquid', 'T3_penalty_accessible')
  AND v.early_withdrawal_penalty_pct = 0.0
  AND {own_v}
  AND {liq_v}
  AND {tax_v}
""",
        ),
        # 5. Liquidity Ladder (T0..T5 + L0..L3)
        table_panel(
            panel_id=305,
            title="Cash-Speed Ladder (Instant Cash -> House & Debts)",
            description="Groups your accounts from fastest cash (T0) to house/cars (T5) and debts (L0–L3), showing how many months of normal bills each tier covers.",
            grid_pos={"h": 8, "w": 12, "x": 0, "y": 7},
            sql=f"""
WITH {ANCHOR_CTE},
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
    AND mc.include_in_core_burn = 1
    AND t.date >= CAST(strftime('%Y%m%d', date(ad.max_iso, '-89 day')) AS INTEGER)
    AND t.date <= ad.max_d
),
tiers AS (
  SELECT
    v.liquidity_tier,
    MIN(v.liquidity_rank) AS rank_num,
    COUNT(*) AS acct_cnt,
    ROUND(SUM(v.balance_usd), 2) AS gross_usd,
    ROUND(SUM({after_tax_expr}), 2) AS after_tax_usd
  FROM v_account_classification v
  WHERE v.is_closed = 0
    AND {own_v}
    AND {liq_v}
    AND {tax_v}
  GROUP BY v.liquidity_tier
)
SELECT
  t.liquidity_tier AS "Tier",
  t.acct_cnt AS "Accounts",
  t.gross_usd AS "Gross",
  t.after_tax_usd AS "After-Tax",
  ROUND(SUM(t.after_tax_usd) OVER (ORDER BY t.rank_num ASC), 2) AS "Running Total",
  ROUND(t.after_tax_usd / cb.monthly_burn, 1) AS "Months of Bills"
FROM tiers t
CROSS JOIN core_burn cb
ORDER BY t.rank_num ASC
""",
            overrides=[
                unit_override("Gross", "currencyUSD"),
                unit_override("After-Tax", "currencyUSD"),
                unit_override("Running Total", "currencyUSD"),
                unit_override("Months of Bills", "suffix: mo"),
            ],
        ),
        # 6. Tax Location Efficiency Matrix
        table_panel(
            panel_id=306,
            title="Accounts by Tax Type (After Estimated Future Taxes)",
            description="Compares your asset totals before and after estimated future taxes across Roth, 401(k), taxable brokerage, HSA, and exempt cash/property.",
            grid_pos={"h": 8, "w": 12, "x": 12, "y": 7},
            sql=f"""
WITH buckets AS (
  SELECT
    v.tax_treatment,
    COUNT(*) AS acct_cnt,
    SUM(v.balance_usd) AS gross_usd,
    SUM({after_tax_expr}) AS after_tax_usd
  FROM v_account_classification v
  WHERE v.is_closed = 0
    AND v.side = 'asset'
    AND {own_v}
    AND {liq_v}
    AND {tax_v}
  GROUP BY v.tax_treatment
),
tot AS (
  SELECT COALESCE(SUM(gross_usd), 0.0) AS total_gross FROM buckets
)
SELECT
  b.tax_treatment AS "Tax Bucket",
  b.acct_cnt AS "Accounts",
  ROUND(b.gross_usd, 2) AS "Gross",
  ROUND(b.gross_usd - b.after_tax_usd, 2) AS "Est. Tax Bite",
  ROUND(b.after_tax_usd, 2) AS "After-Tax",
  ROUND(CASE WHEN t.total_gross > 0 THEN (b.gross_usd / t.total_gross) * 100.0 ELSE 0.0 END, 1) AS "Share %"
FROM buckets b
CROSS JOIN tot t
ORDER BY b.gross_usd DESC
""",
            overrides=[
                unit_override("Gross", "currencyUSD"),
                unit_override("Est. Tax Bite", "currencyUSD"),
                unit_override("After-Tax", "currencyUSD"),
                unit_override("Share %", "percent"),
            ],
        ),
        # 7. Monthly Net Worth & Investable Portfolio History
        timeseries_panel(
            panel_id=307,
            title="Monthly Net Worth & Investable Portfolio Trajectory",
            description="Month-by-month growth of Total Net Worth, After-Tax Financial Net Worth (excluding cars), and Investable Portfolio.",
            grid_pos={"h": 8, "w": 12, "x": 0, "y": 15},
            sql=f"""
WITH monthly_deltas AS (
  SELECT
    substr(CAST(t.date AS TEXT), 1, 4) || '-' || substr(CAST(t.date AS TEXT), 5, 2) || '-01' AS m_iso,
    SUM(t.amount) / 100.0 AS total_delta,
    SUM(
      CASE
        WHEN m.asset_class = 'vehicle' THEN 0.0
        WHEN m.tax_treatment = 'pre_tax_deferred' THEN (t.amount / 100.0) * (1.0 - ({haircut} / 100.0))
        ELSE (t.amount / 100.0)
      END
    ) AS fin_after_tax_delta,
    SUM(CASE WHEN m.include_in_fire_portfolio = 1 THEN t.amount / 100.0 ELSE 0.0 END) AS inv_delta
  FROM transactions t
  JOIN meta_accounts m ON t.acct = m.account_id
  WHERE {SPLIT_TX_GUARD}
    AND m.is_closed = 0
    AND {own_m}
    AND {liq_m}
    AND {tax_m}
    AND t.date IS NOT NULL
  GROUP BY 1
)
SELECT
  CAST(strftime('%s', m_iso) AS INTEGER) AS time,
  ROUND(SUM(total_delta) OVER (ORDER BY m_iso ASC), 2) AS "Total Net Worth ($)",
  ROUND(SUM(fin_after_tax_delta) OVER (ORDER BY m_iso ASC), 2) AS "After-Tax Financial Net Worth ($)",
  ROUND(SUM(inv_delta) OVER (ORDER BY m_iso ASC), 2) AS "Investable Portfolio ($)"
FROM monthly_deltas
ORDER BY time ASC
""",
            overrides=[
                {"matcher": {"id": "byName", "options": "Total Net Worth ($)"}, "properties": [{"id": "color", "value": {"fixedColor": "green", "mode": "fixed"}}]},
                {"matcher": {"id": "byName", "options": "After-Tax Financial Net Worth ($)"}, "properties": [{"id": "color", "value": {"fixedColor": "blue", "mode": "fixed"}}]},
                {"matcher": {"id": "byName", "options": "Investable Portfolio ($)"}, "properties": [{"id": "color", "value": {"fixedColor": "purple", "mode": "fixed"}}]},
            ],
        ),
        # 8. Sector & Asset-Class Exposure Matrix (Normalized meta_account_sectors)
        table_panel(
            panel_id=308,
            title="Investment Sectors vs. Your Job Industries",
            description="Compares what your assets are invested in against your job industries to highlight where a sector downturn hits both pay and investments.",
            grid_pos={"h": 8, "w": 12, "x": 12, "y": 15},
            sql=f"""
WITH earner_sec AS (
  SELECT LOWER(industry_sector) AS industry_sector, GROUP_CONCAT(label, ', ') AS earners
  FROM meta_household_earners
  GROUP BY LOWER(industry_sector)
),
filtered_tot AS (
  SELECT COALESCE(SUM(v.balance_usd), 0.0) AS tot_usd
  FROM v_account_classification v
  WHERE v.is_closed = 0 AND v.side = 'asset' AND {own_v} AND {liq_v} AND {tax_v}
)
SELECT
  s.sector AS "Sector",
  ROUND(SUM(v.balance_usd * s.weight), 2) AS "Exposure ($)",
  ROUND(CASE WHEN ft.tot_usd > 0 THEN (SUM(v.balance_usd * s.weight) / ft.tot_usd) * 100.0 ELSE 0.0 END, 1) AS "% of Filtered Assets",
  COALESCE(es.earners, '-') AS "Correlated Earners",
  CASE
    WHEN es.earners IS NOT NULL AND ft.tot_usd > 0 AND (SUM(v.balance_usd * s.weight) / ft.tot_usd) >= 0.15 THEN '🚨 DOUBLE JEOPARDY'
    WHEN es.earners IS NOT NULL THEN '🟡 CORRELATED'
    ELSE '🟢 DIVERSIFIED'
  END AS "Risk Signal"
FROM meta_account_sectors s
JOIN v_account_classification v ON v.account_id = s.account_id
CROSS JOIN filtered_tot ft
LEFT JOIN earner_sec es ON es.industry_sector = LOWER(s.sector)
WHERE v.is_closed = 0
  AND v.side = 'asset'
  AND {own_v}
  AND {liq_v}
  AND {tax_v}
GROUP BY s.sector, es.earners, ft.tot_usd
HAVING SUM(v.balance_usd * s.weight) > 0
ORDER BY "Exposure ($)" DESC
""",
            overrides=[
                unit_override("Exposure ($)", "currencyUSD"),
                unit_override("% of Filtered Assets", "percent"),
                {"matcher": {"id": "byName", "options": "Risk Signal"}, "properties": [{"id": "custom.align", "value": "center"}]},
            ],
        ),
        # 9. Tech Career x Implicit S&P 500 Tech Exposure & US/Intl Split ("When It Rains, It Pours")
        table_panel(
            panel_id=310,
            title="When It Rains, It Pours: Tech Job + Hidden S&P 500 Tech & US vs. International",
            description="Shows the ~30% Tech exposure hidden inside S&P 500 / US index funds alongside Tech career income, plus how much is in US vs. International stocks.",
            grid_pos={"h": 7, "w": 24, "x": 0, "y": 23},
            sql=f"""
WITH inv_sec AS (
  SELECT
    LOWER(s.sector) AS sector,
    SUM(v.balance_usd * s.weight) AS usd
  FROM meta_account_sectors s
  JOIN v_account_classification v ON v.account_id = s.account_id
  WHERE v.is_closed = 0
    AND v.side = 'asset'
    AND v.include_in_fire_portfolio = 1
    AND {own_v}
    AND {liq_v}
    AND {tax_v}
  GROUP BY LOWER(s.sector)
),
agg AS (
  SELECT
    COALESCE(SUM(usd), 0.0) AS total_inv,
    COALESCE(SUM(CASE WHEN sector IN ('tech', 'employer_stock') THEN usd ELSE 0.0 END), 0.0) AS direct_tech,
    COALESCE(SUM(CASE WHEN sector = 'broad_us_equity' THEN usd * 0.30 ELSE 0.0 END), 0.0) AS implicit_sp500_tech,
    COALESCE(SUM(CASE WHEN sector = 'broad_us_equity' THEN usd * 0.70 ELSE 0.0 END), 0.0) AS us_non_tech_eq,
    COALESCE(SUM(CASE WHEN sector = 'broad_intl_equity' THEN usd ELSE 0.0 END), 0.0) AS intl_eq,
    COALESCE(SUM(CASE WHEN sector IN ('bonds_treasury', 'bonds_corp') THEN usd ELSE 0.0 END), 0.0) AS bonds_usd
  FROM inv_sec
),
tech_earners AS (
  SELECT COALESCE(GROUP_CONCAT(label, ', '), 'None') AS earners
  FROM meta_household_earners
  WHERE LOWER(industry_sector) = 'tech'
)
SELECT
  1 AS ord,
  'Effective Tech Exposure (Direct + ~30% Implicit S&P 500)' AS "Exposure Dimension",
  ROUND(a.direct_tech, 2) AS "Direct ($)",
  ROUND(a.implicit_sp500_tech, 2) AS "Implicit Index ($)",
  ROUND(a.direct_tech + a.implicit_sp500_tech, 2) AS "Total Effective ($)",
  ROUND(CASE WHEN a.total_inv > 0 THEN ((a.direct_tech + a.implicit_sp500_tech) / a.total_inv) * 100.0 ELSE 0.0 END, 1) AS "% of Investable",
  te.earners AS "Correlated Career",
  CASE
    WHEN te.earners != 'None' AND a.total_inv > 0 AND ((a.direct_tech + a.implicit_sp500_tech) / a.total_inv) >= 0.25 THEN '🚨 DOUBLE JEOPARDY'
    WHEN te.earners != 'None' THEN '🟡 MONITOR CORRELATION'
    ELSE '🟢 LOW CORRELATION'
  END AS "Risk Verdict"
FROM agg a, tech_earners te
UNION ALL
SELECT
  2,
  'US Non-Tech Equity (~70% of Broad US Index)',
  ROUND(a.us_non_tech_eq, 2),
  0.0,
  ROUND(a.us_non_tech_eq, 2),
  ROUND(CASE WHEN a.total_inv > 0 THEN (a.us_non_tech_eq / a.total_inv) * 100.0 ELSE 0.0 END, 1),
  '-',
  '🟢 CORE GROWTH'
FROM agg a
UNION ALL
SELECT
  3,
  'International Equity (Ex-US Geographic Hedge)',
  ROUND(a.intl_eq, 2),
  0.0,
  ROUND(a.intl_eq, 2),
  ROUND(CASE WHEN a.total_inv > 0 THEN (a.intl_eq / a.total_inv) * 100.0 ELSE 0.0 END, 1),
  '-',
  CASE
    WHEN a.total_inv > 0 AND (a.intl_eq / a.total_inv) < 0.10 THEN '🟡 UNDERWEIGHT (<10%)'
    ELSE '🟢 DIVERSIFIED'
  END
FROM agg a
UNION ALL
SELECT
  4,
  'Fixed Income / Treasury Ballast',
  ROUND(a.bonds_usd, 2),
  0.0,
  ROUND(a.bonds_usd, 2),
  ROUND(CASE WHEN a.total_inv > 0 THEN (a.bonds_usd / a.total_inv) * 100.0 ELSE 0.0 END, 1),
  '-',
  '🔵 CRASH BALLAST'
FROM agg a
ORDER BY ord ASC
""",
            overrides=[
                {"matcher": {"id": "byName", "options": "ord"}, "properties": [{"id": "custom.hidden", "value": True}]},
                unit_override("Direct ($)", "currencyUSD"),
                unit_override("Implicit Index ($)", "currencyUSD"),
                unit_override("Total Effective ($)", "currencyUSD"),
                unit_override("% of Investable", "percent"),
                {"matcher": {"id": "byName", "options": "Risk Verdict"}, "properties": [{"id": "custom.align", "value": "center"}]},
            ],
        ),
        # 10. Global Account Directory, Investment Gain & Metadata Audit
        table_panel(
            panel_id=309,
            title="All Open Accounts: Balances, Gains & Interest Rates",
            description="Complete directory of all open accounts showing balance before/after tax, money contributed vs. estimated profit, interest rate (APY), and tag status.",
            grid_pos={"h": 9, "w": 24, "x": 0, "y": 30},
            sql=f"""
WITH xfer_basis AS (
  SELECT
    t.acct AS account_id,
    ROUND(SUM(CASE WHEN t.transferred_id IS NOT NULL OR (p.transfer_acct IS NOT NULL AND p.transfer_acct != '') THEN t.amount ELSE 0 END) / 100.0, 2) AS net_transfers_usd
  FROM transactions t
  LEFT JOIN payees p ON t.description = p.id
  WHERE {SPLIT_TX_GUARD}
  GROUP BY t.acct
)
SELECT
  v.account_name AS "Account",
  UPPER(v.owner) AS "Owner",
  v.account_type AS "Type",
  v.liquidity_tier AS "Liquidity Tier",
  v.tax_treatment AS "Tax Bucket",
  v.balance_usd AS "Gross ($)",
  ROUND({after_tax_expr}, 2) AS "After-Tax ($)",
  CASE
    WHEN v.include_in_fire_portfolio = 1 THEN COALESCE(v.cost_basis_override_usd, xb.net_transfers_usd)
    ELSE NULL
  END AS "Cost Basis ($)",
  CASE
    WHEN v.include_in_fire_portfolio = 1 AND COALESCE(v.cost_basis_override_usd, xb.net_transfers_usd) > 0
      THEN ROUND(v.balance_usd - COALESCE(v.cost_basis_override_usd, xb.net_transfers_usd), 2)
    ELSE NULL
  END AS "Est. Profit ($)",
  v.apy_pct AS "Interest Rate (APY %)",
  CASE WHEN v.parse_status = 'ok' THEN '🟢 Tagged' ELSE '🟡 ' || v.parse_status END AS "Tag Status"
FROM v_account_classification v
LEFT JOIN xfer_basis xb ON xb.account_id = v.account_id
WHERE v.is_closed = 0
  AND {own_v}
  AND {liq_v}
  AND {tax_v}
ORDER BY v.liquidity_rank ASC, v.balance_usd DESC
""",
            overrides=[
                unit_override("Gross ($)", "currencyUSD"),
                unit_override("After-Tax ($)", "currencyUSD"),
                unit_override("Cost Basis ($)", "currencyUSD"),
                unit_override("Est. Profit ($)", "currencyUSD"),
                unit_override("Interest Rate (APY %)", "percent"),
                {"matcher": {"id": "byName", "options": "Tag Status"}, "properties": [{"id": "custom.align", "value": "center"}]},
            ],
        ),
        # 11. Net Worth by Owner & Future 401(k) Tax Sensitivity (Side-by-Side)
        table_panel(
            panel_id=311,
            title="Net Worth by Owner & Future 401(k) Tax Sensitivity (Side-by-Side)",
            description="Compares J, P, Joint, and Total Household side-by-side showing Gross Assets, Debts, Total Net Worth, and After-Tax Financial Net Worth (excl. cars) under 15%, 20%, and 30% future 401(k) tax rates.",
            grid_pos={"h": 7, "w": 24, "x": 0, "y": 39},
            sql="""
WITH by_owner AS (
  SELECT
    CASE UPPER(COALESCE(v.owner, 'joint'))
      WHEN 'J' THEN 1
      WHEN 'P' THEN 2
      ELSE 3
    END AS ord,
    UPPER(COALESCE(v.owner, 'joint')) AS owner_lbl,
    ROUND(COALESCE(SUM(CASE WHEN v.side = 'asset' THEN v.balance_usd ELSE 0.0 END), 0.0), 2) AS gross_assets,
    ROUND(COALESCE(SUM(CASE WHEN v.side = 'liability' THEN v.balance_usd ELSE 0.0 END), 0.0), 2) AS total_debts,
    ROUND(COALESCE(SUM(v.balance_usd), 0.0), 2) AS total_nw,
    ROUND(COALESCE(SUM(CASE WHEN v.asset_class != 'vehicle' THEN CASE WHEN v.tax_treatment = 'pre_tax_deferred' THEN v.balance_usd * 0.85 ELSE v.balance_usd END ELSE 0.0 END), 0.0), 2) AS fin_15,
    ROUND(COALESCE(SUM(CASE WHEN v.asset_class != 'vehicle' THEN CASE WHEN v.tax_treatment = 'pre_tax_deferred' THEN v.balance_usd * 0.80 ELSE v.balance_usd END ELSE 0.0 END), 0.0), 2) AS fin_20,
    ROUND(COALESCE(SUM(CASE WHEN v.asset_class != 'vehicle' THEN CASE WHEN v.tax_treatment = 'pre_tax_deferred' THEN v.balance_usd * 0.70 ELSE v.balance_usd END ELSE 0.0 END), 0.0), 2) AS fin_30
  FROM v_account_classification v
  WHERE v.is_closed = 0
  GROUP BY UPPER(COALESCE(v.owner, 'joint'))
)
SELECT ord, owner_lbl AS "Owner", gross_assets AS "Gross Assets ($)", total_debts AS "Total Debts ($)", total_nw AS "Total Net Worth ($)", fin_15 AS "After-Tax Fin. NW @ 15% Tax", fin_20 AS "After-Tax Fin. NW @ 20% Tax", fin_30 AS "After-Tax Fin. NW @ 30% Tax"
FROM by_owner
UNION ALL
SELECT 4, 'Household Total', ROUND(SUM(gross_assets), 2), ROUND(SUM(total_debts), 2), ROUND(SUM(total_nw), 2), ROUND(SUM(fin_15), 2), ROUND(SUM(fin_20), 2), ROUND(SUM(fin_30), 2)
FROM by_owner
ORDER BY ord ASC
""",
            overrides=[
                {"matcher": {"id": "byName", "options": "ord"}, "properties": [{"id": "custom.hidden", "value": True}]},
                unit_override("Gross Assets ($)", "currencyUSD"),
                unit_override("Total Debts ($)", "currencyUSD"),
                unit_override("Total Net Worth ($)", "currencyUSD"),
                unit_override("After-Tax Fin. NW @ 15% Tax", "currencyUSD"),
                unit_override("After-Tax Fin. NW @ 20% Tax", "currencyUSD"),
                unit_override("After-Tax Fin. NW @ 30% Tax", "currencyUSD"),
            ],
        ),
    ]

    variables = [
        var_owner(),
        var_custom(
            name="liquidity_tier",
            label="Liquidity Tier",
            options=[
                ("All", "all"),
                ("T0 Instant", "T0_instant"),
                ("T1 Near Cash", "T1_near_cash"),
                ("T2 Taxable Liquid", "T2_taxable_liquid"),
                ("T3 Penalty-Accessible", "T3_penalty_accessible"),
                ("T4 Locked Retirement", "T4_locked_retirement"),
                ("T5 Illiquid Physical", "T5_illiquid_physical"),
                ("L0 Credit Card Float", "L0_revolving_float"),
                ("L1 Revolving Debt", "L1_revolving_debt"),
                ("L2 Installment Debt", "L2_short_installment"),
                ("L3 Long Debt", "L3_long_debt"),
            ],
            default_value="all",
        ),
        var_custom(
            name="tax_treatment",
            label="Tax Bucket",
            options=[
                ("All", "all"),
                ("Roth Tax-Free", "roth_tax_free"),
                ("Pre-Tax Deferred", "pre_tax_deferred"),
                ("Taxable Cap Gains", "taxable_cap_gains"),
                ("Taxable Interest", "taxable_interest"),
                ("HSA Triple Tax-Free", "hsa_triple_tax_free"),
                ("Exempt", "exempt"),
            ],
            default_value="all",
        ),
        var_tax_haircut("20"),
    ]

    return make_dashboard(
        uid="fin-03-assets",
        title="03 · Balance Sheet, Liquidity Ladder & Tax Location",
        description="Full asset transparency: liquidity tiering (T0-T5), after-tax value across tax buckets, Net Worth history, normalized sector exposure, and global account directory.",
        panels=panels,
        variables=variables,
        extra_tags=["assets", "liquidity", "tax"],
    )
