"""Page 06: Life Strategy & Dollar-Utility Multi-Lens Planner (fin-06-lenses)."""

from __future__ import annotations

from typing import Any

from ..common import (
    ANCHOR_CTE,
    NON_TRANSFER_GUARD,
    SPLIT_TX_GUARD,
    bargauge_panel,
    gauge_panel,
    make_dashboard,
    stat_panel,
    table_panel,
    unit_override,
    var_custom,
)


def _baseline_financials_cte() -> str:
    """Shared live SQLite CTE computing investable portfolio, cash excess, mortgage, and monthly FCF."""
    return f"""{ANCHOR_CTE},
cash_and_port AS (
  SELECT
    COALESCE(SUM(CASE WHEN side = 'asset' AND include_in_fire_portfolio = 1 THEN after_tax_balance_usd ELSE 0.0 END), 0.0) AS ret_port_usd,
    COALESCE(SUM(CASE WHEN side = 'asset' AND liquidity_tier = 'T2_taxable_liquid' THEN balance_usd ELSE 0.0 END), 0.0) AS taxable_brok_usd,
    COALESCE(SUM(CASE WHEN include_in_runway = 1 THEN balance_usd ELSE 0.0 END), 0.0) AS runway_cash_usd
  FROM v_account_classification
  WHERE is_closed = 0
),
flow_90d AS (
  SELECT
    COALESCE(SUM(CASE WHEN COALESCE(mc.is_income, c.is_income, 0) = 1 AND COALESCE(c.name, '') != 'Starting Balances' THEN t.amount ELSE 0 END) / 100.0 / 3.0, 0.0) AS net_income_mo,
    COALESCE(-SUM(CASE WHEN COALESCE(mc.is_income, c.is_income, 0) = 0 AND mc.include_in_core_burn = 1 THEN t.amount ELSE 0 END) / 100.0 / 3.0, 0.0) AS core_burn_mo,
    COALESCE(-SUM(CASE WHEN COALESCE(mc.is_income, c.is_income, 0) = 0 AND mc.include_in_core_burn = 1 THEN t.amount * (mc.austerity_keep_pct / 100.0) ELSE 0 END) / 100.0 / 3.0, 0.0) AS austerity_burn_mo
  FROM transactions t
  JOIN accounts a ON t.acct = a.id
  JOIN categories c ON t.category = c.id
  LEFT JOIN meta_categories mc ON t.category = mc.category_id
  LEFT JOIN payees p ON t.description = p.id
  CROSS JOIN anchor_dt ad
  WHERE {SPLIT_TX_GUARD}
    AND COALESCE(a.tombstone, 0) = 0
    AND COALESCE(a.offbudget, 0) = 0
    AND {NON_TRANSFER_GUARD}
    AND t.date >= CAST(strftime('%Y%m%d', date(ad.max_iso, '-89 day')) AS INTEGER)
    AND t.date <= ad.max_d
),
capex_ttm AS (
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
    AND t.date >= CAST(strftime('%Y%m%d', date(ad.max_iso, '-364 day')) AS INTEGER)
    AND t.date <= ad.max_d
),
pretax_base AS (
  SELECT
    COALESCE(SUM(COALESCE(monthly_pretax_401k_usd, 0.0)), 0.0) AS k401_mo,
    COALESCE(SUM(COALESCE(monthly_employer_match_usd, 0.0)), 0.0) AS match_mo,
    COALESCE(SUM(COALESCE(monthly_hsa_contrib_usd, 0.0)), 0.0) AS hsa_mo,
    COALESCE(SUM(MAX(0.0, annual_401k_limit_usd - COALESCE(monthly_pretax_401k_usd, 0.0) * 12.0)), 0.0) / 12.0 AS k401_unused_mo,
    COUNT(*) AS earner_cnt
  FROM meta_household_earners
),
mtg AS (
  SELECT
    COALESCE(SUM(principal_usd), 0.0) AS principal_usd,
    COALESCE(MAX(apr_pct), 0.0) AS apr_pct,
    COALESCE(SUM(min_payment_usd), 0.0) AS min_pmt_mo
  FROM v_debt_inventory
  WHERE account_type = 'mortgage' AND pay_in_full_monthly = 0
),
base AS (
  SELECT
    cp.ret_port_usd,
    cp.taxable_brok_usd,
    cp.runway_cash_usd,
    MAX(hp.emergency_fund_floor_usd, hp.emergency_fund_target_months * (f.austerity_burn_mo + hp.monthly_cobra_usd)) AS strict_ef_usd,
    MAX(0.0, cp.runway_cash_usd - f.core_burn_mo - MAX(hp.emergency_fund_floor_usd, hp.emergency_fund_target_months * (f.austerity_burn_mo + hp.monthly_cobra_usd))) AS excess_cash_usd,
    MAX(0.0, f.net_income_mo - f.core_burn_mo - cx.capex_mo) AS fcf_mo,
    pb.k401_mo + pb.match_mo + pb.hsa_mo AS payday_ret_mo,
    pb.k401_unused_mo,
    (hp.ira_annual_limit_usd * MAX(1, pb.earner_cnt)) / 12.0 AS ira_cap_mo,
    (hp.marginal_fed_tax_pct + hp.marginal_state_tax_pct) / 100.0 AS marg_tax_rate,
    mtg.principal_usd AS mtg_bal,
    mtg.apr_pct AS mtg_apr,
    mtg.min_pmt_mo AS mtg_pmt
  FROM cash_and_port cp, flow_90d f, capex_ttm cx, pretax_base pb, mtg, meta_household_profile hp
)"""


def build_life_strategy_dashboard() -> dict[str, Any]:
    cur_age = "CAST('$current_age' AS INTEGER)"
    ret_age = "CAST('$target_retirement_age' AS INTEGER)"
    ret_spend = "CAST('$retirement_annual_spend' AS REAL)"
    exp_yr = "CAST('$annual_experience_budget' AS REAL)"
    exp_mo = f"({exp_yr} / 12.0)"
    r_real = "(CAST('$real_return_pct' AS REAL) / 100.0)"
    swr = "(CAST('$swr_pct' AS REAL) / 100.0)"

    panels: list[dict[str, Any]] = [
        # 1. Compact Multi-Lens Guide Banner (#601)
        {
            "id": 601,
            "title": "Plain-English Guide: Life Strategy & 4 Ways to Use Your Surplus",
            "description": "Plain-English guide to Coast-FIRE, Dollar-Utility, Mortgage Side-Fund, Tax Savings, and Over-Saving.",
            "type": "text",
            "gridPos": {"h": 4, "w": 24, "x": 0, "y": 0},
            "options": {
                "mode": "markdown",
                "content": (
                    "**Plain-English Glossary** — Use the top dials to test different ages, spending, and experience budgets:\n"
                    "- **Coast-FIRE**: Having enough invested *today* that compound growth alone covers your target retirement — even if you stop saving extra.\n"
                    "- **Mortgage Side-Fund**: Cash + brokerage money kept liquid so you *could* pay off the mortgage if an AI/tech downturn hits (instead of locking cash in house equity).\n"
                    "- **Tax Savings (Tax Alpha)**: Taxes saved by using pre-tax accounts without cutting your lifestyle · **Over-Saving**: Flagged if you're on track for 2.5×+ your retirement target by age 75."
                ),
            },
        },
        # 2. Coast-FIRE Readiness (%) (#602)
        gauge_panel(
            panel_id=602,
            title="Coast-FIRE Readiness: Already Funded for Age $target_retirement_age?",
            description="Shows how close your current investments are to growing on their own (at $real_return_pct%/yr after inflation) to fund $retirement_annual_spend/yr by age $target_retirement_age.",
            grid_pos={"h": 5, "w": 6, "x": 0, "y": 4},
            unit="percent",
            min_val=0,
            max_val=150,
            thresholds=[
                {"color": "red", "value": None},
                {"color": "yellow", "value": 60},
                {"color": "green", "value": 100},
            ],
            sql=f"""
WITH RECURSIVE
params AS (
  SELECT MAX(0, {ret_age} - {cur_age}) AS yrs, ({ret_spend} / {swr}) AS fire_target
),
comp(yr, fac) AS (
  SELECT 0, 1.0
  UNION ALL
  SELECT yr + 1, fac * (1.0 + {r_real}) FROM comp WHERE yr < 55
),
port AS (
  SELECT COALESCE(SUM(after_tax_balance_usd), 0.0) AS port_usd
  FROM v_account_classification
  WHERE is_closed = 0 AND side = 'asset' AND include_in_fire_portfolio = 1
)
SELECT
  ROUND(
    MIN(200.0, (port.port_usd / MAX(1.0, p.fire_target / c.fac)) * 100.0),
    1
  ) AS "Coast-FIRE Readiness (%)"
FROM port, params p
JOIN comp c ON c.yr = MIN(55, p.yrs)
""",
        ),
        # 3. Coast-FIRE Surplus / Gap Today ($) (#603)
        stat_panel(
            panel_id=603,
            title="Coast-FIRE Cushion / Gap Today",
            description="Current investments minus the exact lump sum needed today to coast to Age $target_retirement_age. Green/positive means Coast-FIRE is already reached!",
            grid_pos={"h": 5, "w": 6, "x": 6, "y": 4},
            unit="currencyUSD",
            thresholds=[
                {"color": "red", "value": None},
                {"color": "yellow", "value": -50000},
                {"color": "green", "value": 0},
            ],
            sql=f"""
WITH RECURSIVE
params AS (
  SELECT MAX(0, {ret_age} - {cur_age}) AS yrs, ({ret_spend} / {swr}) AS fire_target
),
comp(yr, fac) AS (
  SELECT 0, 1.0
  UNION ALL
  SELECT yr + 1, fac * (1.0 + {r_real}) FROM comp WHERE yr < 55
),
port AS (
  SELECT COALESCE(SUM(after_tax_balance_usd), 0.0) AS port_usd
  FROM v_account_classification
  WHERE is_closed = 0 AND side = 'asset' AND include_in_fire_portfolio = 1
)
SELECT
  ROUND(port.port_usd - (p.fire_target / c.fac), 2) AS "Coast-FIRE Surplus / Gap ($)"
FROM port, params p
JOIN comp c ON c.yr = MIN(55, p.yrs)
""",
        ),
        # 4. Annual Experience Bucket Utilization (%) (#604)
        gauge_panel(
            panel_id=604,
            title="Experience Budget Spent This Year (vs. $annual_experience_budget/yr Goal)",
            description="Year-to-date spending on experiences/fun vs. your Annual Experience Budget. Yellow below 50% warns you might be under-living; green (50–105%) is intentional enjoyment.",
            grid_pos={"h": 5, "w": 6, "x": 12, "y": 4},
            unit="percent",
            min_val=0,
            max_val=150,
            thresholds=[
                {"color": "yellow", "value": None},
                {"color": "green", "value": 50},
                {"color": "orange", "value": 110},
                {"color": "red", "value": 130},
            ],
            sql=f"""
WITH {ANCHOR_CTE},
has_exp_tier AS (
  SELECT COUNT(*) AS cnt FROM meta_categories WHERE spend_tier = 'experience_bucket'
),
ytd_exp AS (
  SELECT
    COALESCE(-SUM(t.amount) / 100.0, 0.0) AS spent_usd
  FROM transactions t
  JOIN accounts a ON t.acct = a.id
  JOIN meta_categories mc ON t.category = mc.category_id
  LEFT JOIN payees p ON t.description = p.id
  CROSS JOIN anchor_dt ad
  CROSS JOIN has_exp_tier he
  WHERE {SPLIT_TX_GUARD}
    AND COALESCE(a.tombstone, 0) = 0
    AND COALESCE(a.offbudget, 0) = 0
    AND {NON_TRANSFER_GUARD}
    AND mc.is_income = 0
    AND (
      (he.cnt > 0 AND mc.spend_tier = 'experience_bucket')
      OR (he.cnt = 0 AND mc.spend_tier = 'want_discretionary')
    )
    AND t.date >= CAST(substr(CAST(ad.max_d AS TEXT), 1, 4) || '0101' AS INTEGER)
    AND t.date <= ad.max_d
)
SELECT
  ROUND(MIN(200.0, (MAX(0.0, y.spent_usd) / MAX(1.0, {exp_yr})) * 100.0), 1) AS "Experience Utilization (%)"
FROM ytd_exp y
""",
        ),
        # 5. Mortgage Side-Fund Payoff ETA (Years) (#605)
        stat_panel(
            panel_id=605,
            title="Years Until Side-Fund Can Pay Off Mortgage",
            description="Years until your Taxable Brokerage + Truly Free Cash (above BOTH your 1-month checking buffer and locked 6-month Emergency Fund) grows large enough to wipe out the mortgage if you ever choose to.",
            grid_pos={"h": 5, "w": 6, "x": 18, "y": 4},
            unit="suffix: yrs",
            thresholds=[
                {"color": "green", "value": None},
                {"color": "yellow", "value": 8},
                {"color": "orange", "value": 12},
            ],
            sql=f"""
WITH RECURSIVE
{_baseline_financials_cte()},
sim(yr, side_bal, mtg_rem) AS (
  SELECT
    0,
    b.taxable_brok_usd + b.excess_cash_usd,
    b.mtg_bal
  FROM base b
  UNION ALL
  SELECT
    s.yr + 1,
    s.side_bal * (1.0 + {r_real}) + ((MAX(0.0, b.fcf_mo - {exp_mo}) - MIN(MAX(0.0, b.fcf_mo - {exp_mo}) * 0.50, b.ira_cap_mo + b.k401_unused_mo)) * 12.0),
    MAX(0.0, s.mtg_rem * (1.0 + (b.mtg_apr / 100.0)) - (b.mtg_pmt * 12.0))
  FROM sim s
  CROSS JOIN base b
  WHERE s.yr < 30 AND s.mtg_rem > 1.0 AND s.side_bal < s.mtg_rem
)
SELECT
  ROUND(COALESCE((SELECT MIN(yr) FROM sim WHERE side_bal >= mtg_rem), 30), 1) AS "Side-Fund Payoff ETA (yrs)"
FROM base
""",
        ),
        # 6. 4-Lens Monthly FCF Allocation Comparison (#606, w=24)
        table_panel(
            panel_id=606,
            title="4 Ways to Split Your Leftover Monthly Cash",
            description="Compares 4 strategies side-by-side: Experience Budget, Paycheck 401k/HSA, Extra Retirement, Mortgage Side-Fund, Tax Savings, and Mortgage Payoff ETA.",
            grid_pos={"h": 7, "w": 24, "x": 0, "y": 9},
            sql=f"""
WITH RECURSIVE
{_baseline_financials_cte()},
lenses AS (
  SELECT
    1 AS ord,
    '🌟 Dollar-Utility (Primary)' AS lens,
    MIN(b.fcf_mo, {exp_mo}) AS exp_alloc,
    b.payday_ret_mo AS payday_ret,
    MIN(MAX(0.0, b.fcf_mo - {exp_mo}) * 0.50, b.ira_cap_mo + b.k401_unused_mo) AS extra_tax_adv,
    MAX(0.0, b.fcf_mo - {exp_mo}) - MIN(MAX(0.0, b.fcf_mo - {exp_mo}) * 0.50, b.ira_cap_mo + b.k401_unused_mo) AS side_fund_mo,
    0.50 AS pretax_share
  FROM base b
  UNION ALL
  SELECT
    2,
    '🛡️ AI-Resilience Fortress',
    MIN(b.fcf_mo, {exp_mo} * 0.50),
    b.payday_ret_mo,
    MIN(MAX(0.0, b.fcf_mo - ({exp_mo} * 0.50)) * 0.25, b.ira_cap_mo),
    MAX(0.0, b.fcf_mo - ({exp_mo} * 0.50)) * 0.75,
    0.0
  FROM base b
  UNION ALL
  SELECT
    3,
    '⛵ Coast-FIRE Optionality',
    MIN(b.fcf_mo, {exp_mo}),
    b.payday_ret_mo,
    0.0,
    MAX(0.0, b.fcf_mo - {exp_mo}),
    0.0
  FROM base b
  UNION ALL
  SELECT
    4,
    '🏛️ Tax-Efficiency Max',
    MIN(b.fcf_mo, {exp_mo} * 0.50),
    b.payday_ret_mo,
    MIN(MAX(0.0, b.fcf_mo - ({exp_mo} * 0.50)), b.ira_cap_mo + b.k401_unused_mo),
    MAX(0.0, MAX(0.0, b.fcf_mo - ({exp_mo} * 0.50)) - (b.ira_cap_mo + b.k401_unused_mo)),
    0.65
  FROM base b
),
mtg_sim(ord, yr, side_bal, mtg_rem) AS (
  SELECT l.ord, 0, b.taxable_brok_usd + b.excess_cash_usd, b.mtg_bal
  FROM lenses l CROSS JOIN base b
  UNION ALL
  SELECT
    s.ord,
    s.yr + 1,
    s.side_bal * (1.0 + {r_real}) + (l.side_fund_mo * 12.0),
    MAX(0.0, s.mtg_rem * (1.0 + (b.mtg_apr / 100.0)) - (b.mtg_pmt * 12.0))
  FROM mtg_sim s
  JOIN lenses l ON l.ord = s.ord
  CROSS JOIN base b
  WHERE s.yr < 30 AND s.mtg_rem > 1.0 AND s.side_bal < s.mtg_rem
),
payoff_yr AS (
  SELECT ord, MIN(CASE WHEN side_bal >= mtg_rem THEN yr END) AS yrs
  FROM mtg_sim
  GROUP BY ord
)
SELECT
  l.lens AS "Strategy Lens",
  ROUND(l.exp_alloc, 2) AS "Experience ($/mo)",
  ROUND(l.payday_ret, 2) AS "Paycheck 401k/HSA ($/mo)",
  ROUND(l.extra_tax_adv, 2) AS "Extra Retirement ($/mo)",
  ROUND(l.side_fund_mo, 2) AS "Mortgage Side-Fund ($/mo)",
  ROUND(l.extra_tax_adv * l.pretax_share * 12.0 * b.marg_tax_rate, 2) AS "Est. Tax Savings ($/yr)",
  CASE
    WHEN b.mtg_bal <= 1.0 THEN 'Paid Off'
    WHEN p.yrs IS NULL THEN printf('Age %d+ (>30 yrs)', {cur_age} + 30)
    ELSE printf('Age %d (+%d yrs)', {cur_age} + p.yrs, p.yrs)
  END AS "Mortgage Payoff ETA"
FROM lenses l
CROSS JOIN base b
LEFT JOIN payoff_yr p ON p.ord = l.ord
ORDER BY l.ord ASC
""",
            overrides=[
                unit_override("Experience ($/mo)", "currencyUSD"),
                unit_override("Paycheck 401k/HSA ($/mo)", "currencyUSD"),
                unit_override("Extra Retirement ($/mo)", "currencyUSD"),
                unit_override("Mortgage Side-Fund ($/mo)", "currencyUSD"),
                unit_override("Est. Tax Savings ($/yr)", "currencyUSD"),
            ],
        ),
        # 7. Retirement-Age Sensitivity Matrix (45 / 50 / 55 / 60 / 65) (#607, w=12)
        table_panel(
            panel_id=607,
            title="How Much Do I Need Invested Today to Retire at Age 45–65?",
            description="Shows how much you need invested today to coast to each retirement age, your current surplus/gap, and what your portfolio grows to with $0 extra saved vs. 5 more years of paycheck savings.",
            grid_pos={"h": 8, "w": 12, "x": 0, "y": 16},
            sql=f"""
WITH RECURSIVE
{_baseline_financials_cte()},
comp(yr, fac) AS (
  SELECT 0, 1.0
  UNION ALL
  SELECT yr + 1, fac * (1.0 + {r_real}) FROM comp WHERE yr < 50
),
five_yr_sim(yr, bal) AS (
  SELECT 0, b.ret_port_usd FROM base b
  UNION ALL
  SELECT
    s.yr + 1,
    s.bal * (1.0 + {r_real}) + (CASE WHEN s.yr < 5 THEN b.payday_ret_mo * 12.0 ELSE 0.0 END)
  FROM five_yr_sim s
  CROSS JOIN base b
  WHERE s.yr < 50
),
ages(target_age) AS (
  SELECT 45 UNION ALL SELECT 50 UNION ALL SELECT 55 UNION ALL SELECT 60 UNION ALL SELECT 65
)
SELECT
  'Age ' || a.target_age AS "Retire Age",
  ROUND(({ret_spend} / {swr}) / c.fac, 2) AS "Needed Today",
  ROUND(b.ret_port_usd - (({ret_spend} / {swr}) / c.fac), 2) AS "Surplus / Gap",
  ROUND(b.ret_port_usd * c.fac, 2) AS "If $0 Added From Today",
  ROUND(f.bal, 2) AS "If Paycheck Only for 5 Yrs"
FROM ages a
CROSS JOIN base b
JOIN comp c ON c.yr = MIN(50, MAX(0, a.target_age - {cur_age}))
JOIN five_yr_sim f ON f.yr = MIN(50, MAX(0, a.target_age - {cur_age}))
ORDER BY a.target_age ASC
""",
            overrides=[
                unit_override("Needed Today", "currencyUSD"),
                {
                    "matcher": {"id": "byName", "options": "Surplus / Gap"},
                    "properties": [
                        {"id": "unit", "value": "currencyUSD"},
                        {"id": "color", "value": {"mode": "thresholds"}},
                        {"id": "thresholds", "value": {"mode": "absolute", "steps": [{"color": "red", "value": None}, {"color": "green", "value": 0}]}},
                    ],
                },
                unit_override("If $0 Added From Today", "currencyUSD"),
                unit_override("If Paycheck Only for 5 Yrs", "currencyUSD"),
            ],
        ),
        # 8. Age 25 -> 75 Over-Saving & Wealth Trajectory Across 4 Lenses (#608, w=12)
        table_panel(
            panel_id=608,
            title="Projected Wealth at Retirement, Age 65 & Age 75 (In Today's Dollars)",
            description="Shows how much wealth each strategy builds by your Target Retirement Age, Age 65, and Age 75 (after spending $retirement_annual_spend/yr in retirement) to spot Over-Saving.",
            grid_pos={"h": 8, "w": 12, "x": 12, "y": 16},
            sql=f"""
WITH RECURSIVE
{_baseline_financials_cte()},
lens_pace AS (
  SELECT 1 AS ord, '🌟 Dollar-Utility' AS lens, (b.payday_ret_mo + MAX(0.0, b.fcf_mo - {exp_mo})) * 12.0 AS add_yr FROM base b
  UNION ALL
  SELECT 2, '🛡️ AI-Resilience', (b.payday_ret_mo + MAX(0.0, b.fcf_mo - ({exp_mo} * 0.50))) * 12.0 FROM base b
  UNION ALL
  SELECT 3, '⛵ Coast-FIRE (Payday Only)', (b.payday_ret_mo) * 12.0 FROM base b
  UNION ALL
  SELECT 4, '🏛️ Tax-Efficiency Max', (b.payday_ret_mo + MAX(0.0, b.fcf_mo - ({exp_mo} * 0.50)) * (1.0 + b.marg_tax_rate * 0.50)) * 12.0 FROM base b
),
sim(ord, age, bal) AS (
  SELECT lp.ord, {cur_age}, b.ret_port_usd + b.excess_cash_usd
  FROM lens_pace lp CROSS JOIN base b
  UNION ALL
  SELECT
    s.ord,
    s.age + 1,
    MAX(
      0.0,
      CASE
        WHEN s.age < {ret_age} THEN s.bal * (1.0 + {r_real}) + lp.add_yr
        ELSE s.bal * (1.0 + {r_real}) - {ret_spend}
      END
    )
  FROM sim s
  JOIN lens_pace lp ON lp.ord = s.ord
  WHERE s.age < 75
),
snap AS (
  SELECT
    ord,
    MAX(CASE WHEN age = {ret_age} THEN bal END) AS at_target,
    MAX(CASE WHEN age = 65 THEN bal END) AS at_65,
    MAX(CASE WHEN age = 75 THEN bal END) AS at_75
  FROM sim
  GROUP BY ord
)
SELECT
  lp.lens AS "Lens",
  ROUND(COALESCE(sn.at_target, 0.0), 0) AS "At Target Retire Age",
  ROUND(COALESCE(sn.at_65, 0.0), 0) AS "At Age 65",
  ROUND(COALESCE(sn.at_75, 0.0), 0) AS "At Age 75",
  CASE
    WHEN COALESCE(sn.at_75, 0.0) >= ({ret_spend} / {swr}) * 2.5 THEN '⚠️ OVER-SAVING'
    WHEN COALESCE(sn.at_75, 0.0) >= ({ret_spend} / {swr}) * 0.8 THEN '🟢 BALANCED'
    ELSE '🟡 TIGHT'
  END AS "Balance"
FROM lens_pace lp
JOIN snap sn ON sn.ord = lp.ord
ORDER BY lp.ord ASC
""",
            overrides=[
                unit_override("At Target Retire Age", "currencyUSD"),
                unit_override("At Age 65", "currencyUSD"),
                unit_override("At Age 75", "currencyUSD"),
                {"matcher": {"id": "byName", "options": "Balance"}, "properties": [{"id": "custom.align", "value": "center"}]},
            ],
        ),
        # 9. Normal-Cost Tax Hygiene Checklist (Zero Lifestyle Sacrifice) (#609, w=24)
        table_panel(
            panel_id=609,
            title="Smart Tax Moves That Don't Cut Into Your Lifestyle",
            description="Easy tax wins (like capturing 100% employer match, maxing HSA, and swapping low-yield HYSA for state-tax-exempt Treasuries) that cost zero lifestyle.",
            grid_pos={"h": 7, "w": 24, "x": 0, "y": 24},
            sql="""
WITH earner_agg AS (
  SELECT
    COUNT(*) AS n_earners,
    COALESCE(SUM(COALESCE(monthly_employer_match_usd, 0.0) * 12.0), 0.0) AS match_yr,
    COALESCE(SUM(COALESCE(monthly_hsa_contrib_usd, 0.0) * 12.0), 0.0) AS hsa_yr,
    SUM(CASE WHEN hsa_eligible = 1 THEN 1 ELSE 0 END) AS hsa_elig_cnt
  FROM meta_household_earners
),
hysa AS (
  SELECT
    COALESCE(SUM(balance_usd), 0.0) AS bal_usd,
    COALESCE(SUM(balance_usd * COALESCE(apy_pct, 3.5)) / NULLIF(SUM(balance_usd), 0.0), 3.5) AS avg_apy
  FROM v_account_classification
  WHERE is_closed = 0 AND account_type = 'hysa'
),
roth AS (
  SELECT
    COALESCE(SUM(balance_usd), 0.0) AS roth_bal
  FROM v_account_classification
  WHERE is_closed = 0 AND tax_treatment = 'roth_tax_free'
)
SELECT
  1 AS ord,
  '1. Full Employer 401(k) Match Capture' AS "Zero-Sacrifice Move",
  printf('$%.0f/yr match logged', e.match_yr) AS "Current Live State",
  'Instant 50–100% return' AS "Est. Annual Benefit",
  CASE WHEN e.match_yr > 0 THEN '🟢 VERIFY 100% CAPTURE' ELSE '🟡 SET IN PROFILE' END AS "Status"
FROM earner_agg e
UNION ALL
SELECT
  2,
  '2. Triple-Tax-Free HSA Maximization',
  printf('$%.0f / $%.0f cap', e.hsa_yr, hp.hsa_family_limit_usd),
  printf('~$%.0f/yr tax saved', e.hsa_yr * ((hp.marginal_fed_tax_pct + hp.marginal_state_tax_pct + 7.65) / 100.0)),
  CASE
    WHEN e.hsa_elig_cnt = 0 THEN 'ℹ️ NOT ELIGIBLE'
    WHEN e.hsa_yr >= hp.hsa_family_limit_usd - 1.0 THEN '🟢 MAXED'
    ELSE '🟡 TOP UP TO CAP'
  END
FROM earner_agg e, meta_household_profile hp
UNION ALL
SELECT
  3,
  '3. State-Tax-Exempt Treasury Swap vs HYSA',
  printf('$%.0f HYSA @ %.2f%%', h.bal_usd, h.avg_apy),
  printf('+$%.0f/yr after-tax @ 4.25%% T-Bill', MAX(0.0, h.bal_usd * ((0.0425 * (1.0 - hp.marginal_fed_tax_pct / 100.0)) - ((h.avg_apy / 100.0) * (1.0 - (hp.marginal_fed_tax_pct + hp.marginal_state_tax_pct) / 100.0))))),
  CASE WHEN h.bal_usd > 10000 AND h.avg_apy < 4.0 THEN '🔵 FREE YIELD UPGRADE' ELSE '🟢 OPTIMIZED' END
FROM hysa h, meta_household_profile hp
UNION ALL
SELECT
  4,
  '4. Roth IRA Penalty-Free Contribution Bridge',
  printf('$%.0f Roth bal ($%.0f/yr cap)', r.roth_bal, hp.ira_annual_limit_usd * MAX(1, e.n_earners)),
  'Tax-free growth + penalty-free basis',
  '🔵 CPA CHECK: MAGI / FORM 8606'
FROM roth r, earner_agg e, meta_household_profile hp
ORDER BY ord ASC
""",
            overrides=[
                {"matcher": {"id": "byName", "options": "ord"}, "properties": [{"id": "custom.hidden", "value": True}]},
                {"matcher": {"id": "byName", "options": "Status"}, "properties": [{"id": "custom.align", "value": "center"}]},
            ],
        ),
        # 10. Experience Budget Scenarios ($3k-$18k/yr Side-by-Side) (#610, w=12)
        table_panel(
            panel_id=610,
            title="Experience Budget Scenarios ($3k–$18k/yr Side-by-Side)",
            description="Shows how changing your Annual Experience Budget affects your monthly Mortgage Side-Fund, Mortgage Payoff Age, and projected Target-Age / Age-75 wealth under the Dollar-Utility plan.",
            grid_pos={"h": 7, "w": 12, "x": 0, "y": 31},
            sql=f"""
WITH RECURSIVE
{_baseline_financials_cte()},
budgets(ord, exp_yr) AS (
  SELECT 1, 3000.0
  UNION ALL SELECT 2, 5000.0
  UNION ALL SELECT 3, 8000.0
  UNION ALL SELECT 4, 12000.0
  UNION ALL SELECT 5, 18000.0
),
alloc AS (
  SELECT
    bu.ord,
    bu.exp_yr,
    MIN(b.fcf_mo, bu.exp_yr / 12.0) AS exp_alloc,
    MAX(0.0, b.fcf_mo - (bu.exp_yr / 12.0)) - MIN(MAX(0.0, b.fcf_mo - (bu.exp_yr / 12.0)) * 0.50, b.ira_cap_mo + b.k401_unused_mo) AS side_fund_mo,
    (b.payday_ret_mo + MAX(0.0, b.fcf_mo - (bu.exp_yr / 12.0))) * 12.0 AS add_yr
  FROM budgets bu
  CROSS JOIN base b
),
mtg_sim(ord, yr, side_bal, mtg_rem) AS (
  SELECT a.ord, 0, b.taxable_brok_usd + b.excess_cash_usd, b.mtg_bal
  FROM alloc a CROSS JOIN base b
  UNION ALL
  SELECT
    s.ord,
    s.yr + 1,
    s.side_bal * (1.0 + {r_real}) + (a.side_fund_mo * 12.0),
    MAX(0.0, s.mtg_rem * (1.0 + (b.mtg_apr / 100.0)) - (b.mtg_pmt * 12.0))
  FROM mtg_sim s
  JOIN alloc a ON a.ord = s.ord
  CROSS JOIN base b
  WHERE s.yr < 30 AND s.mtg_rem > 1.0 AND s.side_bal < s.mtg_rem
),
payoff_yr AS (
  SELECT ord, MIN(CASE WHEN side_bal >= mtg_rem THEN yr END) AS yrs
  FROM mtg_sim
  GROUP BY ord
),
w_sim(ord, age, bal) AS (
  SELECT a.ord, {cur_age}, b.ret_port_usd + b.excess_cash_usd
  FROM alloc a CROSS JOIN base b
  UNION ALL
  SELECT
    s.ord,
    s.age + 1,
    MAX(0.0, CASE WHEN s.age < {ret_age} THEN s.bal * (1.0 + {r_real}) + a.add_yr ELSE s.bal * (1.0 + {r_real}) - {ret_spend} END)
  FROM w_sim s
  JOIN alloc a ON a.ord = s.ord
  WHERE s.age < 75
),
w_snap AS (
  SELECT
    ord,
    MAX(CASE WHEN age = {ret_age} THEN bal END) AS at_target,
    MAX(CASE WHEN age = 75 THEN bal END) AS at_75
  FROM w_sim
  GROUP BY ord
)
SELECT
  printf('$%.0f/yr', a.exp_yr) AS "Annual Experiences",
  ROUND(a.exp_alloc, 2) AS "Monthly Budget",
  ROUND(a.side_fund_mo, 2) AS "Side-Fund ($/mo)",
  CASE
    WHEN b.mtg_bal <= 1.0 THEN 'Paid Off'
    WHEN p.yrs IS NULL THEN printf('Age %d+', {cur_age} + 30)
    ELSE printf('Age %d (+%dy)', {cur_age} + p.yrs, p.yrs)
  END AS "Mortgage Payoff ETA",
  ROUND(COALESCE(ws.at_target, 0.0), 0) AS "Wealth @ Target Age",
  ROUND(COALESCE(ws.at_75, 0.0), 0) AS "Wealth @ Age 75"
FROM alloc a
CROSS JOIN base b
LEFT JOIN payoff_yr p ON p.ord = a.ord
JOIN w_snap ws ON ws.ord = a.ord
ORDER BY a.ord ASC
""",
            overrides=[
                unit_override("Monthly Budget", "currencyUSD"),
                unit_override("Side-Fund ($/mo)", "currencyUSD"),
                unit_override("Wealth @ Target Age", "currencyUSD"),
                unit_override("Wealth @ Age 75", "currencyUSD"),
            ],
        ),
        # 11. Coast-FIRE Readiness Across Return & Lifestyle Presets (%) (#611, w=12)
        bargauge_panel(
            panel_id=611,
            title="Coast-FIRE Readiness Across Return & Lifestyle Presets (%)",
            description="Visual comparison of how close your current investments are to Coast-FIRE for Age $target_retirement_age across Conservative (5%), Moderate (6%), and Historical (7%) growth rates and different retirement spending levels.",
            grid_pos={"h": 7, "w": 12, "x": 12, "y": 31},
            unit="percent",
            min_val=0,
            max_val=150,
            thresholds=[
                {"color": "red", "value": None},
                {"color": "yellow", "value": 60},
                {"color": "green", "value": 100},
            ],
            sql=f"""
WITH RECURSIVE
comp(yr, f5, f6, f7) AS (
  SELECT 0, 1.0, 1.0, 1.0
  UNION ALL
  SELECT yr + 1, f5 * 1.05, f6 * 1.06, f7 * 1.07 FROM comp WHERE yr < 55
),
port AS (
  SELECT COALESCE(SUM(after_tax_balance_usd), 0.0) AS port_usd
  FROM v_account_classification
  WHERE is_closed = 0 AND side = 'asset' AND include_in_fire_portfolio = 1
),
c AS (
  SELECT f5, f6, f7 FROM comp WHERE yr = MIN(55, MAX(0, {ret_age} - {cur_age}))
),
presets(ord, label, spend, fac) AS (
  SELECT 1, '5% Conservative · $50k/yr Lean', 50000.0, c.f5 FROM c
  UNION ALL SELECT 2, '5% Conservative · $65k/yr Core', 65000.0, c.f5 FROM c
  UNION ALL SELECT 3, '6% Moderate · $65k/yr Core', 65000.0, c.f6 FROM c
  UNION ALL SELECT 4, '6% Moderate · $80k/yr Comfy', 80000.0, c.f6 FROM c
  UNION ALL SELECT 5, '7% Historical · $65k/yr Core', 65000.0, c.f7 FROM c
  UNION ALL SELECT 6, '7% Historical · $100k/yr Fat', 100000.0, c.f7 FROM c
)
SELECT
  p.label AS "Scenario",
  ROUND(MIN(150.0, (port.port_usd / MAX(1.0, (p.spend / {swr}) / p.fac)) * 100.0), 1) AS "Readiness (%)"
FROM presets p, port
ORDER BY p.ord ASC
""",
        ),
        # 12. Retirement Lifestyle & Growth-Rate Sensitivity Matrix ($50k-$100k/yr) (#612, w=24)
        table_panel(
            panel_id=612,
            title="Retirement Lifestyle & Growth-Rate Sensitivity Matrix ($50k–$100k/yr)",
            description="Side-by-side matrix of Target Portfolio needed (at $swr_pct% withdrawal rate) and Coast-FIRE amount needed today at 5% Conservative, 6% Moderate, and 7% Historical growth across 4 retirement spending levels.",
            grid_pos={"h": 8, "w": 24, "x": 0, "y": 38},
            sql=f"""
WITH RECURSIVE
comp(yr, f5, f6, f7) AS (
  SELECT 0, 1.0, 1.0, 1.0
  UNION ALL
  SELECT yr + 1, f5 * 1.05, f6 * 1.06, f7 * 1.07 FROM comp WHERE yr < 55
),
port AS (
  SELECT COALESCE(SUM(after_tax_balance_usd), 0.0) AS port_usd
  FROM v_account_classification
  WHERE is_closed = 0 AND side = 'asset' AND include_in_fire_portfolio = 1
),
c AS (
  SELECT f5, f6, f7 FROM comp WHERE yr = MIN(55, MAX(0, {ret_age} - {cur_age}))
),
lifestyles(ord, label, spend) AS (
  SELECT 1, '$50k/yr · Lean Lifestyle', 50000.0
  UNION ALL SELECT 2, '$65k/yr · Core Lifestyle', 65000.0
  UNION ALL SELECT 3, '$80k/yr · Comfortable', 80000.0
  UNION ALL SELECT 4, '$100k/yr · Fat / Travel+', 100000.0
)
SELECT
  l.label AS "Retirement Lifestyle",
  ROUND(l.spend / {swr}, 0) AS "Target Nest Egg ($)",
  ROUND((l.spend / {swr}) / c.f5, 0) AS "Needed Today @ 5%",
  ROUND((l.spend / {swr}) / c.f6, 0) AS "Needed Today @ 6%",
  ROUND((l.spend / {swr}) / c.f7, 0) AS "Needed Today @ 7%",
  ROUND((port.port_usd / MAX(1.0, (l.spend / {swr}) / c.f6)) * 100.0, 1) AS "Readiness @ 6% (%)",
  ROUND((port.port_usd / MAX(1.0, (l.spend / {swr}) / c.f7)) * 100.0, 1) AS "Readiness @ 7% (%)"
FROM lifestyles l, c, port
ORDER BY l.ord ASC
""",
            overrides=[
                unit_override("Target Nest Egg ($)", "currencyUSD"),
                unit_override("Needed Today @ 5%", "currencyUSD"),
                unit_override("Needed Today @ 6%", "currencyUSD"),
                unit_override("Needed Today @ 7%", "currencyUSD"),
                unit_override("Readiness @ 6% (%)", "percent"),
                unit_override("Readiness @ 7% (%)", "percent"),
            ],
        ),
    ]

    variables = [
        var_custom(
            name="current_age",
            label="Current Age",
            options=[("25", "25"), ("30", "30"), ("35", "35"), ("40", "40")],
            default_value="25",
        ),
        var_custom(
            name="target_retirement_age",
            label="Target Retirement Age",
            options=[("40", "40"), ("45", "45"), ("50", "50"), ("55", "55"), ("60", "60"), ("65", "65")],
            default_value="55",
        ),
        var_custom(
            name="retirement_annual_spend",
            label="Target Retirement Spend $/yr",
            options=[("$50k", "50000"), ("$65k", "65000"), ("$80k", "80000"), ("$100k", "100000")],
            default_value="65000",
        ),
        var_custom(
            name="annual_experience_budget",
            label="Annual Experience Budget $/yr",
            options=[("$3k", "3000"), ("$5k", "5000"), ("$8k", "8000"), ("$12k", "12000"), ("$18k", "18000")],
            default_value="5000",
        ),
        var_custom(
            name="real_return_pct",
            label="Growth After Inflation %",
            options=[("5%", "5"), ("6%", "6"), ("7%", "7")],
            default_value="6",
        ),
        var_custom(
            name="swr_pct",
            label="Safe Withdrawal Rate %",
            options=[("3.5%", "3.5"), ("4.0%", "4.0"), ("4.5%", "4.5")],
            default_value="4.0",
        ),
    ]

    return make_dashboard(
        uid="fin-06-lenses",
        title="06 · Life Strategy & Dollar-Utility Multi-Lens Planner",
        description="Age-aware Dollar-Utility planner comparing 4 strategic capital allocation lenses (Dollar-Utility Primary, AI-Resilience, Coast-FIRE, Tax-Max), Experience Bucket utilization, Mortgage Side-Fund ETA, and Age 25-75 wealth trajectories.",
        panels=panels,
        variables=variables,
        extra_tags=["life-strategy", "dollar-utility", "coast-fire"],
    )
