# Financial Planning Expert Audit Rubric & Decision Framework

This reference defines the deterministic scoring rules, reconciliation tolerances, financial formulas, and professional guardrails used by `.agents/skills/financial-planner/SKILL.md`.

---

## 1. Reconciliation Tolerances (4-Point Truth Model)

Compare across `A` (Actual UI DOM), `B` (Live Actual CRDT), `B'` (Exported `analytics.sqlite`), and `C` (Grafana DOM + `/api/ds/query`):

| Severity | Condition | Required Verdict & Action |
| :--- | :--- | :--- |
| **CRITICAL (`FAIL`)** | `abs(variance_usd) > 1.00` on Net Worth, Liquid Cash, Debt Principal, or Monthly Income/Spend; OR `split_parity_diff_cents != 0`; OR `export_status.is_stale == true` (`age_hours > 24`) | Mark reconciliation `FAIL`, diagnose exact root cause (`stale_export`, `split_double_count`, `transfer_leak`, `regex_account_miss`, `rollover_semantic_drift`, `unit_scaling_bug`, `cc_float_mismatch`), and block panel score `Accuracy` at `<= 2`. |
| **WARNING (`WARN`)** | `0.01 < abs(variance_usd) <= 1.00` (rounding drift); OR `classification_coverage_pct < 100%`; OR `meta_household_profile.is_configured == 0` | Mark `WARN`, list affected accounts/fields in Data Gaps, cap affected panel `Accuracy` at `<= 4`. |
| **CLEAN (`PASS`)** | `abs(variance_usd) <= 0.01`, fresh export (`<= 24h`), `0` split parity diff, `0` validation errors | Mark `PASS`. |

---

## 2. Grafana Dashboard Panel Scorecard (1–5 Rubric)

Evaluate every visual panel across 4 weighted dimensions:

| Dimension | Weight | 1 (Broken) | 3 (Acceptable) | 5 (Institutional-Grade) |
| :--- | :---: | :--- | :--- | :--- |
| **Accuracy** | 40% | Hardcoded strings, double-counted splits, wrong denominator, `> $1` variance vs Actual, or `No data`/`NaN` | Correct on common path but misses edge cases (refunds, rollovers, pre-tax haircut, or stale anchor) | Matches Actual ground truth within `$0.01`, handles splits/refunds/rollovers cleanly, anchors to `MAX(t.date)` |
| **Actionability** | 25% | Pure vanity stat or vague label with no threshold or decision rule | Shows useful trend/number but user must do external math to act | Directly answers a capital allocation, budget pacing, debt payoff, or risk-mitigation decision with clear thresholds |
| **Signal-to-Noise** | 20% | Redundant with another panel, bloated text banner, or unwired template filters | Useful info but cluttered with low-value columns/rows | High insight density per pixel, every column earns its place, all dashboard variables wired |
| **Visual Clarity** | 15% | Clipped text, wrong unit (`m` vs `mo`), unreadable table/legend in Playwright PNG | Legible in desktop 1920x1080 with minor alignment or color-semantic quirks | Immediately scannable in PNG capture, consistent currency/percent formatting, intuitive green/yellow/red semantics |

**Weighted Score** = `0.40 * Accuracy + 0.25 * Actionability + 0.20 * Signal-to-Noise + 0.15 * Visual Clarity`.

### Panel Verdict Mapping
- **`KEEP`**: Weighted Score `>= 4.0` AND `Accuracy >= 4` AND panel belongs on its current page.
- **`FIX`**: Panel belongs on its page, `Actionability >= 3`, but `Accuracy < 4` or `Visual Clarity < 4` (provide exact SQL/panel config patch).
- **`MOVE (<target-page>)`**: Panel is valuable (`Actionability >= 3`) but violates page focus (e.g., debt or FIRE panel sitting on Cash Flow page).
- **`DROP`**: Weighted Score `< 2.5` OR strictly redundant with a stronger panel OR decorative/bloat markdown banner.

---

## 3. Canonical Financial Modeling Formulas

All formulas align strictly with `actual/tools/analytics-exporter/src/meta/enricher.ts`:

### A. Net Worth & Liquidity Tiering
- **Split-Safe Account Balance**: `SUM(t.amount) / 100.0` where `COALESCE(t.tombstone, 0) = 0 AND (t.isParent IS NULL OR t.isParent = 0)`.
- **Total Balance-Sheet Net Worth**: Sum of all open (`is_closed = 0`) asset and liability accounts at gross market value.
- **After-Tax Account Balance**:
  - `pre_tax_deferred`: `balance_usd * (1 - pre_tax_retirement_haircut_pct / 100)` (default `20.0%`).
  - All other treatments (`exempt`, `roth_tax_free`, `hsa_triple_tax_free`, `taxable_cap_gains`, `taxable_interest`, liabilities): `balance_usd` (note embedded capital gains tax on `taxable_cap_gains` in liquidation stress tests using `ltcg_tax_pct` and `cost_basis_override_usd` when available).
- **After-Tax Financial Net Worth (Primary Wealth KPI alongside Total NW)**:
  - Sum of `after_tax_balance_usd` across all open accounts **excluding depreciating `asset_class = 'vehicle'`**.
- **Liquidity Ladder (`liquidity_rank 0..9`)**:
  - Assets: `T0_instant` (0), `T1_near_cash` (1), `T2_taxable_liquid` (2), `T3_penalty_accessible` (3), `T4_locked_retirement` (4), `T5_illiquid_physical` (5).
  - Liabilities: `L0_revolving_float` (6), `L1_revolving_debt` (7), `L2_short_installment` (8), `L3_long_debt` (9).
- **Deployable Runway Cash**: Sum of `balance_usd` for open accounts where `include_in_runway = 1` (nets `L0_revolving_float` against `T0_instant`/`T1_near_cash` so unbilled credit card charges are never double-counted as emergency savings).

### B. Cash Flow, Net Spend & Actual Envelope Rollovers
- **Refund-Netted Spend**: `-SUM(t.amount) / 100.0` (never `WHERE t.amount < 0`), excluding internal transfers (`t.transferred_id IS NULL AND (p.transfer_acct IS NULL OR p.transfer_acct = '')`), split parents (`isParent = 0`), and off-budget accounts (`a.offbudget = 0`).
- **Austerity Survival Burn**: `SUM(cat_monthly_core_burn * (meta_categories.austerity_keep_pct / 100.0))` where `include_in_core_burn = 1`.
  - Note: `austerity_keep_pct` is `% KEPT` (`100` = mandatory fixed bill kept 100%; `0` = fully cuttable discretionary want).
- **Austerity + COBRA Burn**: `monthly_austerity_burn_usd + meta_household_profile.monthly_cobra_usd`.
- **True Savings Rate (%)**:
  $$\text{True Savings Rate} = \frac{(\text{Net Take-Home} - \text{Core Living Burn}) + \text{Pre-Tax 401k} + \text{Employer Match} + \text{HSA}}{\text{Net Take-Home} + \text{Pre-Tax 401k} + \text{Employer Match} + \text{HSA}} \times 100$$
- **Actual Envelope Available Balance (`v_envelope_balances`)**: Month-by-month recursive walk where `carry_in = ending_prev` if `ending_prev >= 0 OR carryover_flag = 1`, else `0`; `available = carry_in + budgeted + activity`.

### C. Debt Hurdle-Rate Math (`7.0%` Default Hurdle)
- **Effective After-Tax APR**:
  - If `pay_in_full_monthly = 1`: `0.0%` (`FLOAT_TRANSACTOR`).
  - If `tax_deductible = 1`: `apr_pct * (1 - (marginal_fed_tax_pct + marginal_state_tax_pct) / 100)`.
  - Else: `apr_pct`.
- **Hurdle Verdict** (default `high_apr_debt_hurdle_pct = 7.0%`):
  - `FLOAT_TRANSACTOR`: Paid in full monthly — monitor `T0_instant >= L0_revolving_float` coverage.
  - `PAY_OFF_PRIORITY`: `effective_apr_pct >= hurdle_apr_pct` — guaranteed risk-free return beats expected equity hurdle; pay in avalanche order (`effective_apr_pct DESC`).
  - `MIN_PAY_INVEST_SURPLUS`: `effective_apr_pct < hurdle_apr_pct` — pay scheduled minimums and route surplus to higher-expected-return tax-advantaged/taxable investments (flag `4.0% <= effective_apr_pct < hurdle_apr_pct` as a moderate-rate judgment zone).

### D. Personalized 7-Rung Financial Order of Operations (FOO)
Route `Monthly Free Cash Flow (FCF) = Monthly Net Income - Core Living Burn - Amortized CapEx` strictly in order:
1. **Rung 1 — T0 Checking & Deductible Buffer**: Ensure `T0_instant - L0_revolving_float >= 1.0 × Monthly Core Burn` to prevent overdraft or float crunch.
2. **Rung 2 — Full Employer 401(k) Match**: Verify every earner captures 100% of `employer_401k_match_pct` (instant 50–100% risk-free return; flag `DATA_GAP` if `monthly_pretax_401k_usd` or `monthly_employer_match_usd` is unset).
3. **Rung 3 — High-APR Debt Elimination**: Route 100% of remaining FCF to `PAY_OFF_PRIORITY` debts (`effective_apr_pct >= 7.0%`) in strict avalanche order.
4. **Rung 4 — Calibrated Emergency Fund (`T0 + T1`)**: Fund `deployable_runway_cash_usd` up to `MAX(emergency_fund_floor_usd, emergency_fund_target_months × monthly_austerity_plus_cobra_usd)` in high-yield `T0_instant`/`T1_near_cash`.
5. **Rung 5 — Tax-Advantaged Maximization**:
   - **5a. HSA** (triple-tax-free, up to `hsa_family_limit_usd` if any earner has `hsa_eligible = 1`).
   - **5b. Roth IRA / Backdoor Roth** (up to `ira_annual_limit_usd × earner_count`; *CPA check required for MAGI limits & Traditional IRA pro-rata rule*).
   - **5c. Remaining 401(k)** (up to `annual_401k_limit_usd` per earner).
6. **Rung 6 — Moderate-APR Debt (`4.0%..hurdle`) vs Investing**: Compare guaranteed after-tax APR savings against risk-adjusted expected after-tax return (`fire_default_real_return_pct` minus tax drag).
7. **Rung 7 — Taxable Brokerage FIRE Bridge & Targeted Goals**: Fund penalty-free `T2_taxable_liquid` bridge (vital for early retirement before age 59.5), earmarked CapEx sinking funds, or optional low-APR mortgage prepayment.

### E. Age-Aware Dollar-Utility & 4-Lens Planning Framework (`primary_planning_lens`)
Always lead Part 5 with the household's configured `primary_planning_lens` (default **`dollar_utility`**) and present a side-by-side comparison across all 4 strategic lenses so the user sees the explicit trade-offs between youth/health utility, career resilience, Coast-FIRE optionality, and pure tax minimization:
- **Coast-FIRE Target Today**: For `current_age` (default `25`), `target_retirement_age` (default `55`), `target_retirement_annual_spend_usd` (or live burn), real return `r`, and SWR `w`:
  $$\text{Coast Needed Today} = \frac{\text{Target Spend} / w}{(1 + r)^{\text{Target Age} - \text{Current Age}}}$$
- **Annual Experience Bucket Guardrail (`annual_experience_budget_usd`, default `$5,000/yr`)**: Track YTD `experience_bucket` (or discretionary Fun fallback) utilization. Explicitly flag `< 50%` utilization as **Under-Living Risk** (over-hoarding during high-utility years when Coast-FIRE is already on track).
- **4 Strategic Lenses Compared Side-by-Side**:
  1. **`dollar_utility` (Primary)**: Funds `100%` of Annual Experience Bucket first, preserves zero-sacrifice payday retirement baseline (employer match + HSA), and splits remaining FCF between a liquid Mortgage/Flexibility Side-Fund (`T2` taxable) and Roth/Tax-Advantaged compounding.
  2. **`resilience` (AI-Resilience Fortress)**: Prioritizes rapid Mortgage Side-Fund & liquid bridge accumulation (`75%` of surplus) to slash fixed monthly overhead and insulate against career/sector disruption.
  3. **`coast_fire` (Coast-FIRE Optionality)**: Once Coast-FIRE surplus `>= 0` (or on track via payday baseline), routes `100%` of extra post-Experience FCF to pre-59.5 optionality, sabbatical capacity, or mortgage freedom.
  4. **`tax_max` (Tax-Efficiency Max)**: Maximizes 401(k) + Roth IRA tax shelter first (`marginal_fed + marginal_state` Day-1 tax alpha), while explicitly flagging **Age-75 Over-Saving Risk** when projected Age-75 real wealth exceeds `2.5×` the FIRE target.

---

## 4. Mandatory Professional Disclaimers

Whenever an audit recommends or analyzes any of the following, explicitly append a **[CPA / Fee-Only CFP Verification Gate]** note:
- Backdoor Roth IRA / Mega Backdoor Roth execution and IRS Form 8606 pro-rata aggregation across existing Traditional/Rollover/SEP/SIMPLE IRAs.
- Roth conversion ladders, capital-gains tax-loss/tax-gain harvesting, or AMT/ISO/RSU equity compensation elections.
- Mortgage interest itemization vs standard deduction breakeven under current federal/state SALT caps.
- Insurance coverage adequacy (term life, own-occupation disability, umbrella liability) and estate/beneficiary titling.
