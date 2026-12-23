"""Page 06: Life Strategy & Dollar-Utility Multi-Lens Planner (fin-06-lenses)."""

from __future__ import annotations

from typing import Any

from ..common import (
    ANCHOR_CTE,
    NON_TRANSFER_GUARD,
    SPLIT_TX_GUARD,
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
    MAX(0.0, cp.runway_cash_usd - MAX(hp.emergency_fund_floor_usd, hp.emergency_fund_target_months * (f.austerity_burn_mo + hp.monthly_cobra_usd))) AS excess_cash_usd,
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
            "title": "Life Strategy & Dollar-Utility Multi-Lens Guide",
            "description": "Explains the 4 capital-allocation lenses and interactive age/experience dials.",
            "type": "text",
            "gridPos": {"h": 3, "w": 24, "x": 0, "y": 0},
            "options": {
                "mode": "markdown",
                "content": (
                    "**4 Strategic Lenses (Primary: Dollar-Utility)** — Use the top dials (`Current Age`, `Target Retirement Age`, `Annual Spend`, `Experience Budget`, `Real Return`, `SWR`) to weigh **living well in your 20s/30s** against **AI-era resilience**, **Coast-FIRE optionality**, and **tax minimization**: "
                    "**🌟 Dollar-Utility (Primary)** funds your Annual Experience Bucket first while splitting surplus across a liquid Mortgage/Flexibility Side-Fund and Roth/Tax-Advantaged compounding · "
                    "**🛡️ AI-Resilience Fortress** accelerates mortgage freedom & liquid bridge · "
                    "**⛵ Coast-FIRE Optionality** unlocks freedom once your Coast number is met · "
                    "**🏛️ Tax-Efficiency Max** maximizes Day-1 tax shelter (watch Age-75 Over-Saving Risk!)."
                ),
            },
        },
        # 2. Coast-FIRE Readiness (%) (#602)
        gauge_panel(
            panel_id=602,
            title="Coast-FIRE Readiness (Age $current_age → $target_retirement_age)",
            description="After-tax investable portfolio divided by the exact Coast-FIRE lump sum needed today to compound to $retirement_annual_spend / $swr_pct% by age $target_retirement_age with $0 extra contributions.",
            grid_pos={"h": 5, "w": 6, "x": 0, "y": 3},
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
            title="Coast-FIRE Surplus / Gap Today",
            description="Current after-tax investable portfolio minus exact Coast-FIRE principal needed today for Age $target_retirement_age. Positive = Coast-FIRE already reached!",
            grid_pos={"h": 5, "w": 6, "x": 6, "y": 3},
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
            title="Annual Experience Bucket Utilization (vs $annual_experience_budget/yr)",
            description="YTD net spend across experience_bucket (or Fun/discretionary fallback) vs your Annual Experience Budget. Yellow < 50% warns against under-living in fear; Green 50-105% is intentional joy.",
            grid_pos={"h": 5, "w": 6, "x": 12, "y": 3},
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
            title="Mortgage Side-Fund Payoff ETA",
            description="Years until Taxable Brokerage + Excess Cash above strict 6-mo EF (compounded with Dollar-Utility monthly side-fund additions after Experience Budget) crosses remaining mortgage balance.",
            grid_pos={"h": 5, "w": 6, "x": 18, "y": 3},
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
            title="4-Lens Monthly Capital Allocation Comparison (Live FCF Routing)",
            description="Compares monthly dollar allocation across Dollar-Utility (Primary), AI-Resilience Fortress, Coast-FIRE Optionality, and Tax-Efficiency Max including estimated annual tax alpha and projected mortgage side-fund payoff age.",
            grid_pos={"h": 7, "w": 24, "x": 0, "y": 8},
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
  ROUND(l.payday_ret, 2) AS "Payday Ret. Base ($/mo)",
  ROUND(l.extra_tax_adv, 2) AS "Extra Tax-Adv ($/mo)",
  ROUND(l.side_fund_mo, 2) AS "Mtg / Bridge Side-Fund ($/mo)",
  ROUND(l.extra_tax_adv * l.pretax_share * 12.0 * b.marg_tax_rate, 2) AS "Est. Tax Alpha ($/yr)",
  CASE
    WHEN b.mtg_bal <= 1.0 THEN 'Paid Off'
    WHEN p.yrs IS NULL THEN printf('Age %d+ (>30 yrs)', {cur_age} + 30)
    ELSE printf('Age %d (+%d yrs)', {cur_age} + p.yrs, p.yrs)
  END AS "Mtg Side-Fund Payoff"
FROM lenses l
CROSS JOIN base b
LEFT JOIN payoff_yr p ON p.ord = l.ord
ORDER BY l.ord ASC
""",
            overrides=[
                unit_override("Experience ($/mo)", "currencyUSD"),
                unit_override("Payday Ret. Base ($/mo)", "currencyUSD"),
                unit_override("Extra Tax-Adv ($/mo)", "currencyUSD"),
                unit_override("Mtg / Bridge Side-Fund ($/mo)", "currencyUSD"),
                unit_override("Est. Tax Alpha ($/yr)", "currencyUSD"),
            ],
        ),
        # 7. Retirement-Age Sensitivity Matrix (45 / 50 / 55 / 60 / 65) (#607, w=12)
        table_panel(
            panel_id=607,
            title="Retirement-Age Sensitivity Matrix (Coast-FIRE @ 45–65)",
            description="Shows exact Coast-FIRE principal needed today, current surplus/gap, Pure Coast value ($0 added), and 5-Yr Payday Baseline value across target retirement ages.",
            grid_pos={"h": 8, "w": 12, "x": 0, "y": 15},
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
  ROUND(({ret_spend} / {swr}) / c.fac, 2) AS "Coast Needed",
  ROUND(b.ret_port_usd - (({ret_spend} / {swr}) / c.fac), 2) AS "Surplus / Gap",
  ROUND(b.ret_port_usd * c.fac, 2) AS "Pure Coast ($0)",
  ROUND(f.bal, 2) AS "5-Yr Payday + Coast"
FROM ages a
CROSS JOIN base b
JOIN comp c ON c.yr = MIN(50, MAX(0, a.target_age - {cur_age}))
JOIN five_yr_sim f ON f.yr = MIN(50, MAX(0, a.target_age - {cur_age}))
ORDER BY a.target_age ASC
""",
            overrides=[
                unit_override("Coast Needed", "currencyUSD"),
                {
                    "matcher": {"id": "byName", "options": "Surplus / Gap"},
                    "properties": [
                        {"id": "unit", "value": "currencyUSD"},
                        {"id": "color", "value": {"mode": "thresholds"}},
                        {"id": "thresholds", "value": {"mode": "absolute", "steps": [{"color": "red", "value": None}, {"color": "green", "value": 0}]}},
                    ],
                },
                unit_override("Pure Coast ($0)", "currencyUSD"),
                unit_override("5-Yr Payday + Coast", "currencyUSD"),
            ],
        ),
        # 8. Age 25 -> 75 Over-Saving & Wealth Trajectory Across 4 Lenses (#608, w=12)
        table_panel(
            panel_id=608,
            title="Age $current_age → 75 Over-Saving & Wealth Trajectory (4 Lenses)",
            description="Compares projected real investable wealth at Target Retirement Age, Age 65, and Age 75 across all 4 lenses (assuming accumulation until target age, then drawing $retirement_annual_spend/yr) to highlight Over-Saving risk.",
            grid_pos={"h": 8, "w": 12, "x": 12, "y": 15},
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
            title="Normal-Cost Tax Hygiene Checklist (Zero Lifestyle Sacrifice)",
            description="High-ROI, zero-sacrifice tax optimizations evaluated live from meta_household_earners, meta_household_profile, and open accounts.",
            grid_pos={"h": 7, "w": 24, "x": 0, "y": 23},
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
            label="Real Return %",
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
