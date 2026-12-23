#!/usr/bin/env python3
"""
Unit & contract tests for the Phase 3 Financial Planning Expert skill artifacts
and deterministic read-only SQLite extractor (`tools/financial-audit/extract_metrics_summary.py`).

Uses real SQLite databases (no mocked cursors) to verify:
1. Split-transaction non-double-counting (`isParent = 0`) + unbalanced split parity detection
2. Refund/reimbursement netting in operating spend
3. Actual Budget `zero_budgets.carryover` rollover semantics (`v_envelope_balances` & raw fallback)
4. `austerity_keep_pct` survival math + `monthly_cobra_usd` dual-earner runway
5. Pre-tax retirement haircut (`after_tax_financial_net_worth_usd` vs `total_balance_sheet_net_worth_usd`)
6. Debt inventory, effective after-tax APR, and `7.0%` hurdle-rate verdicts
7. Personalized 7-rung FOO waterfall allocation & market/sector stress matrix
8. Strict zero-PII output guarantee (no raw account names, payees, descriptions, notes, or sync IDs)
9. Graceful fallback when `meta_*` tables/views are absent
10. Skill/reference artifact integrity (frontmatter, rubric, subagent prompt)
"""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
EXTRACTOR_PATH = REPO_ROOT / "tools" / "financial-audit" / "extract_metrics_summary.py"
SKILL_DIR = REPO_ROOT / ".agents" / "skills" / "financial-planner"

sys.path.insert(0, str(EXTRACTOR_PATH.parent))
import extract_metrics_summary as extractor  # noqa: E402


def _seed_raw_actual_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE accounts (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            closed INTEGER DEFAULT 0,
            offbudget INTEGER DEFAULT 0,
            tombstone INTEGER DEFAULT 0
        );
        CREATE TABLE category_groups (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            is_income INTEGER DEFAULT 0,
            hidden INTEGER DEFAULT 0,
            tombstone INTEGER DEFAULT 0
        );
        CREATE TABLE categories (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            cat_group TEXT NOT NULL,
            is_income INTEGER DEFAULT 0,
            hidden INTEGER DEFAULT 0,
            tombstone INTEGER DEFAULT 0
        );
        CREATE TABLE payees (
            id TEXT PRIMARY KEY,
            name TEXT,
            transfer_acct TEXT,
            tombstone INTEGER DEFAULT 0
        );
        CREATE TABLE transactions (
            id TEXT PRIMARY KEY,
            isParent INTEGER DEFAULT 0,
            isChild INTEGER DEFAULT 0,
            date INTEGER,
            amount INTEGER,
            acct TEXT,
            category TEXT,
            description TEXT,
            imported_description TEXT,
            transferred_id TEXT,
            tombstone INTEGER DEFAULT 0
        );
        CREATE TABLE zero_budgets (
            id TEXT PRIMARY KEY,
            month INTEGER,
            category TEXT,
            amount INTEGER,
            carryover INTEGER DEFAULT 0
        );
        CREATE TABLE notes (
            id TEXT PRIMARY KEY,
            note TEXT
        );
        """
    )


def _seed_enriched_views_and_meta(conn: sqlite3.Connection, exported_epoch: int = 1797940800) -> None:
    """Create canonical meta_* tables and all 7 views matching enricher.ts."""
    conn.executescript(
        f"""
        CREATE TABLE meta_export_status (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            exported_at_utc TEXT NOT NULL,
            exported_at_epoch INTEGER NOT NULL,
            actual_sync_id TEXT NOT NULL,
            source_tx_count INTEGER NOT NULL,
            source_min_tx_date INTEGER,
            source_max_tx_date INTEGER,
            open_account_count INTEGER NOT NULL,
            classified_open_account_count INTEGER NOT NULL,
            classification_coverage_pct REAL NOT NULL,
            validation_error_count INTEGER NOT NULL,
            validation_warning_count INTEGER NOT NULL,
            schema_version TEXT NOT NULL,
            exporter_commit TEXT
        );
        CREATE TABLE meta_accounts (
            account_id TEXT PRIMARY KEY,
            account_name TEXT NOT NULL,
            is_closed INTEGER NOT NULL,
            offbudget INTEGER NOT NULL,
            is_classified INTEGER NOT NULL,
            owner TEXT NOT NULL,
            side TEXT NOT NULL,
            account_type TEXT NOT NULL,
            asset_class TEXT NOT NULL,
            liquidity_tier TEXT NOT NULL,
            liquidity_rank INTEGER NOT NULL,
            tax_treatment TEXT NOT NULL,
            include_in_runway INTEGER NOT NULL,
            include_in_fire_portfolio INTEGER NOT NULL,
            apy_pct REAL,
            institution TEXT,
            early_withdrawal_penalty_pct REAL NOT NULL,
            cost_basis_override_usd REAL,
            debt_apr_pct REAL,
            debt_rate_type TEXT,
            debt_min_payment_usd REAL,
            debt_origination_date TEXT,
            debt_maturity_date TEXT,
            debt_tax_deductible INTEGER,
            debt_pay_in_full_monthly INTEGER,
            linked_asset_account_id TEXT,
            notes_tags_json TEXT NOT NULL,
            parse_status TEXT NOT NULL
        );
        CREATE TABLE meta_account_sectors (
            account_id TEXT NOT NULL,
            sector TEXT NOT NULL,
            weight REAL NOT NULL,
            PRIMARY KEY (account_id, sector)
        );
        CREATE TABLE meta_categories (
            category_id TEXT PRIMARY KEY,
            category_name TEXT NOT NULL,
            group_id TEXT NOT NULL,
            group_name TEXT NOT NULL,
            is_income INTEGER NOT NULL,
            is_hidden INTEGER NOT NULL,
            spend_tier TEXT NOT NULL,
            owner TEXT NOT NULL,
            austerity_keep_pct REAL NOT NULL,
            amortize_months INTEGER,
            include_in_core_burn INTEGER NOT NULL,
            source TEXT NOT NULL
        );
        CREATE TABLE meta_household_profile (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            is_configured INTEGER NOT NULL,
            filing_status TEXT NOT NULL,
            marginal_fed_tax_pct REAL NOT NULL,
            marginal_state_tax_pct REAL NOT NULL,
            effective_tax_pct REAL NOT NULL,
            ltcg_tax_pct REAL NOT NULL,
            pre_tax_retirement_haircut_pct REAL NOT NULL,
            emergency_fund_target_months REAL NOT NULL,
            emergency_fund_floor_usd REAL NOT NULL,
            monthly_cobra_usd REAL NOT NULL,
            high_apr_debt_hurdle_pct REAL NOT NULL,
            hsa_family_limit_usd REAL NOT NULL,
            ira_annual_limit_usd REAL NOT NULL,
            fire_default_real_return_pct REAL NOT NULL,
            fire_default_swr_pct REAL NOT NULL,
            fire_lean_annual_usd REAL,
            fire_core_annual_usd REAL,
            fire_fat_annual_usd REAL
        );
        CREATE TABLE meta_household_earners (
            owner_key TEXT PRIMARY KEY,
            label TEXT NOT NULL,
            industry_sector TEXT NOT NULL,
            employer_401k_match_pct REAL NOT NULL,
            annual_401k_limit_usd REAL NOT NULL,
            hsa_eligible INTEGER NOT NULL,
            monthly_pretax_401k_usd REAL,
            monthly_employer_match_usd REAL,
            monthly_hsa_contrib_usd REAL
        );
        CREATE TABLE meta_validation_issues (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            entity_type TEXT NOT NULL,
            entity_id TEXT NOT NULL,
            entity_name TEXT NOT NULL,
            severity TEXT NOT NULL,
            code TEXT NOT NULL,
            message TEXT NOT NULL
        );

        INSERT INTO meta_household_profile VALUES (
            1, 1, 'mfj', 24.0, 5.0, 18.0, 15.0, 20.0,
            6.0, 30000.0, 1200.0, 7.0, 8550.0, 7000.0,
            7.0, 4.0, 42000.0, 60000.0, 90000.0
        );
        INSERT INTO meta_household_earners VALUES
            ('j', 'J', 'tech', 4.0, 23500.0, 1, 1500.0, 500.0, 350.0),
            ('p', 'P', 'healthcare', 3.0, 23500.0, 0, 1000.0, 300.0, 0.0);

        INSERT INTO meta_export_status VALUES (
            1, '2026-12-22T12:00:00Z', {exported_epoch}, 'secret-sync-id-do-not-leak',
            20, 20260801, 20261015, 8, 8, 100.0, 0, 0, '2.0.0', 'abc123'
        );

        -- Accounts: Checking, HYSA, CC Float, Taxable Brokerage, Trad 401k, Home, Vehicle, High-APR Loan, Mortgage
        INSERT INTO accounts VALUES
            ('a_chk', 'Secret Checking 9999', 0, 0, 0),
            ('a_hysa', 'Joint HYSA 8888', 0, 1, 0),
            ('a_cc', 'Rewards Card 7777', 0, 0, 0),
            ('a_brok', 'Fidelity Taxable 6666', 0, 1, 0),
            ('a_401k', 'Employer 401k 5555', 0, 1, 0),
            ('a_home', 'Primary Residence', 0, 1, 0),
            ('a_veh', 'Personal Truck', 0, 1, 0),
            ('a_loan', 'Auto Loan 4444', 0, 1, 0),
            ('a_mtg', 'Home Mortgage 3333', 0, 1, 0);

        INSERT INTO meta_accounts VALUES
            ('a_chk', 'Secret Checking 9999', 0, 0, 1, 'joint', 'asset', 'checking', 'cash', 'T0_instant', 0, 'exempt', 1, 0, 0.5, 'SecretBank', 0.0, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, '[]', 'ok'),
            ('a_hysa', 'Joint HYSA 8888', 0, 1, 1, 'joint', 'asset', 'hysa', 'cash', 'T1_near_cash', 1, 'taxable_interest', 1, 0, 4.5, 'SecretBank', 0.0, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, '[]', 'ok'),
            ('a_cc', 'Rewards Card 7777', 0, 0, 1, 'j', 'liability', 'credit_card', 'debt_liability', 'L0_revolving_float', 6, 'liability_non_deductible', 1, 0, NULL, 'SecretBank', 0.0, NULL, 24.99, 'variable', 50.0, NULL, NULL, 0, 1, NULL, '[]', 'ok'),
            ('a_brok', 'Fidelity Taxable 6666', 0, 1, 1, 'j', 'asset', 'brokerage', 'us_equity', 'T2_taxable_liquid', 2, 'taxable_cap_gains', 0, 1, NULL, 'Fidelity', 0.0, 40000.0, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, '[]', 'ok'),
            ('a_401k', 'Employer 401k 5555', 0, 1, 1, 'j', 'asset', 'trad_401k', 'us_equity', 'T4_locked_retirement', 4, 'pre_tax_deferred', 0, 1, NULL, 'Vanguard', 10.0, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, '[]', 'ok'),
            ('a_home', 'Primary Residence', 0, 1, 1, 'joint', 'asset', 'real_estate', 'real_estate', 'T5_illiquid_physical', 5, 'exempt', 0, 0, NULL, NULL, 0.0, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, '[]', 'ok'),
            ('a_veh', 'Personal Truck', 0, 1, 1, 'j', 'asset', 'vehicle', 'vehicle', 'T5_illiquid_physical', 5, 'exempt', 0, 0, NULL, NULL, 0.0, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, '[]', 'ok'),
            ('a_loan', 'Auto Loan 4444', 0, 1, 1, 'p', 'liability', 'auto_loan', 'debt_liability', 'L2_short_installment', 8, 'liability_non_deductible', 0, 0, NULL, 'CreditUnion', 0.0, NULL, 8.5, 'fixed', 400.0, '2024-01-01', '2028-01-01', 0, 0, 'a_veh', '[]', 'ok'),
            ('a_mtg', 'Home Mortgage 3333', 0, 1, 1, 'joint', 'liability', 'mortgage', 'debt_liability', 'L3_long_debt', 9, 'liability_deductible', 0, 0, NULL, 'BigMortgage', 0.0, NULL, 6.0, 'fixed', 2000.0, '2025-01-01', '2040-01-01', 1, 0, 'a_home', '[]', 'ok');

        INSERT INTO meta_account_sectors VALUES
            ('a_chk', 'cash', 1.0),
            ('a_hysa', 'cash', 1.0),
            ('a_brok', 'tech', 0.6),
            ('a_brok', 'broad_us_equity', 0.4),
            ('a_401k', 'broad_us_equity', 0.7),
            ('a_401k', 'broad_intl_equity', 0.3),
            ('a_home', 'real_estate', 1.0),
            ('a_veh', 'other', 1.0);

        INSERT INTO category_groups VALUES
            ('g_inc', 'Income', 1, 0, 0),
            ('g_need', 'Essentials', 0, 0, 0),
            ('g_fun', 'Fun', 0, 0, 0),
            ('g_capex', 'One-Time', 0, 0, 0);

        INSERT INTO categories VALUES
            ('c_inc_j', 'Income [J]', 'g_inc', 1, 0, 0),
            ('c_inc_p', 'Income [P]', 'g_inc', 1, 0, 0),
            ('c_housing', 'Housing', 'g_need', 0, 0, 0),
            ('c_dining', 'Dining Out', 'g_fun', 0, 0, 0),
            ('c_sink', 'Auto Maintenance', 'g_need', 0, 0, 0),
            ('c_capex', 'Home CapEx', 'g_capex', 0, 0, 0);

        INSERT INTO meta_categories VALUES
            ('c_inc_j', 'Income [J]', 'g_inc', 'Income', 1, 0, 'income_primary', 'j', 100.0, NULL, 0, 'category'),
            ('c_inc_p', 'Income [P]', 'g_inc', 'Income', 1, 0, 'income_primary', 'p', 100.0, NULL, 0, 'category'),
            ('c_housing', 'Housing', 'g_need', 'Essentials', 0, 0, 'need_fixed', 'joint', 100.0, NULL, 1, 'category'),
            ('c_dining', 'Dining Out', 'g_fun', 'Fun', 0, 0, 'want_discretionary', 'joint', 20.0, NULL, 1, 'category'),
            ('c_sink', 'Auto Maintenance', 'g_need', 'Essentials', 0, 0, 'need_variable', 'joint', 50.0, NULL, 1, 'category'),
            ('c_capex', 'Home CapEx', 'g_capex', 'One-Time', 0, 0, 'capex_amortized', 'joint', 0.0, 60, 0, 'category');

        INSERT INTO payees VALUES
            ('p_emp_j', 'Private Employer J Inc', NULL, 0),
            ('p_emp_p', 'Private Hospital P', NULL, 0),
            ('p_landlord', 'Secret Mortgage Co', NULL, 0),
            ('p_rest', 'Fancy Steakhouse', NULL, 0),
            ('p_xfer', 'Transfer Savings', 'a_hysa', 0);

        -- Opening off-budget & bank balances (date 20260801)
        INSERT INTO transactions (id, isParent, isChild, date, amount, acct, category, description, imported_description, transferred_id, tombstone) VALUES
            ('t_open_chk', 0, 0, 20260701, 1500000, 'a_chk', NULL, NULL, 'Opening Bal', NULL, 0),
            ('t_open_hysa', 0, 0, 20260701, 2000000, 'a_hysa', NULL, NULL, 'Opening HYSA', NULL, 0),
            ('t_open_brok', 0, 0, 20260701, 5000000, 'a_brok', NULL, NULL, 'Opening Brok', NULL, 0),
            ('t_open_401k', 0, 0, 20260701, 10000000, 'a_401k', NULL, NULL, 'Opening 401k', NULL, 0),
            ('t_open_home', 0, 0, 20260701, 50000000, 'a_home', NULL, NULL, 'Home Value', NULL, 0),
            ('t_open_veh', 0, 0, 20260701, 2500000, 'a_veh', NULL, NULL, 'Truck Value', NULL, 0),
            ('t_open_loan', 0, 0, 20260701, -1000000, 'a_loan', NULL, NULL, 'Auto Loan Bal', NULL, 0),
            ('t_open_mtg', 0, 0, 20260701, -30000000, 'a_mtg', NULL, NULL, 'Mortgage Bal', NULL, 0),

            -- Income over 90d window (20260801..20261015): J = $18,000 ($6k/mo), P = $12,000 ($4k/mo)
            ('t_inc_j1', 0, 0, 20260815, 600000, 'a_chk', 'c_inc_j', 'p_emp_j', 'PAYROLL J', NULL, 0),
            ('t_inc_j2', 0, 0, 20260915, 600000, 'a_chk', 'c_inc_j', 'p_emp_j', 'PAYROLL J', NULL, 0),
            ('t_inc_j3', 0, 0, 20261015, 600000, 'a_chk', 'c_inc_j', 'p_emp_j', 'PAYROLL J', NULL, 0),
            ('t_inc_p1', 0, 0, 20260815, 400000, 'a_chk', 'c_inc_p', 'p_emp_p', 'PAYROLL P', NULL, 0),
            ('t_inc_p2', 0, 0, 20260915, 400000, 'a_chk', 'c_inc_p', 'p_emp_p', 'PAYROLL P', NULL, 0),
            ('t_inc_p3', 0, 0, 20261015, 400000, 'a_chk', 'c_inc_p', 'p_emp_p', 'PAYROLL P', NULL, 0),

            -- Housing: $3,000/mo ($9,000 over 90d)
            ('t_h1', 0, 0, 20260805, -300000, 'a_chk', 'c_housing', 'p_landlord', 'MTG', NULL, 0),
            ('t_h2', 0, 0, 20260905, -300000, 'a_chk', 'c_housing', 'p_landlord', 'MTG', NULL, 0),
            ('t_h3', 0, 0, 20261005, -300000, 'a_chk', 'c_housing', 'p_landlord', 'MTG', NULL, 0),

            -- SPLIT TRANSACTION on CC: parent = -300000 ($3,000), children = -200000 dining + -100000 sink
            -- Must NOT double count!
            ('t_split_parent', 1, 0, 20260910, -300000, 'a_cc', NULL, 'p_rest', 'SPLIT PARENT', NULL, 0),
            ('t_split_c1', 0, 1, 20260910, -200000, 'a_cc', 'c_dining', 'p_rest', 'DINING PART', NULL, 0),
            ('t_split_c2', 0, 1, 20260910, -100000, 'a_cc', 'c_sink', 'p_rest', 'SINK PART', NULL, 0),

            -- REFUND on Dining (+$500 on CC) -> Net dining 90d = $1,500 ($500/mo), CC float = -$2,500
            ('t_refund', 0, 0, 20261002, 50000, 'a_cc', 'c_dining', 'p_rest', 'REFUND', NULL, 0),

            -- Internal transfer Checking -> HYSA (must be excluded from spend)
            ('t_xfer_out', 0, 0, 20261001, -500000, 'a_chk', NULL, 'p_xfer', 'XFER', 't_xfer_in', 0),
            ('t_xfer_in', 0, 0, 20261001, 500000, 'a_hysa', NULL, 'p_xfer', 'XFER', 't_xfer_out', 0),

            -- CapEx One-Time ($6,000 amortized over 60 mos = $100/mo)
            ('t_capex', 0, 0, 20260920, -600000, 'a_chk', 'c_capex', 'p_landlord', 'ROOF', NULL, 0);

        -- Envelopes across 202609 and 202610 verifying positive carryover rollover
        INSERT INTO zero_budgets VALUES
            ('zb1', 202609, 'c_sink', 150000, 0),   -- +$1500 budgeted, -$1000 spent -> +$500 carry-in to Oct
            ('zb2', 202610, 'c_sink', 20000, 0),    -- +$500 carry-in + $200 = +$700 available
            ('zb3', 202610, 'c_housing', 250000, 0); -- $2500 budgeted - $3000 spent = -$500 deficit

        CREATE VIEW v_account_classification AS
        WITH bal AS (
            SELECT acct, COALESCE(SUM(amount), 0) / 100.0 AS balance_usd
            FROM transactions
            WHERE COALESCE(tombstone, 0) = 0 AND (isParent IS NULL OR isParent = 0)
            GROUP BY acct
        )
        SELECT
            m.*,
            ROUND(COALESCE(b.balance_usd, 0.0), 2) AS balance_usd,
            ROUND(
                CASE
                    WHEN m.tax_treatment = 'pre_tax_deferred' THEN
                        COALESCE(b.balance_usd, 0.0) * (1.0 - (hp.pre_tax_retirement_haircut_pct / 100.0))
                    ELSE COALESCE(b.balance_usd, 0.0)
                END, 2
            ) AS after_tax_balance_usd
        FROM meta_accounts m
        LEFT JOIN bal b ON b.acct = m.account_id
        CROSS JOIN meta_household_profile hp;

        CREATE VIEW v_debt_inventory AS
        SELECT
            v.account_id, v.account_name, v.owner, v.account_type,
            v.liquidity_tier, v.liquidity_rank, v.institution,
            ROUND(ABS(v.balance_usd), 2) AS principal_usd,
            COALESCE(v.debt_apr_pct, 0.0) AS apr_pct,
            ROUND(
                CASE
                    WHEN COALESCE(v.debt_pay_in_full_monthly, 0) = 1 THEN 0.0
                    WHEN COALESCE(v.debt_tax_deductible, 0) = 1 THEN
                        COALESCE(v.debt_apr_pct, 0.0) * (1.0 - ((hp.marginal_fed_tax_pct + hp.marginal_state_tax_pct) / 100.0))
                    ELSE COALESCE(v.debt_apr_pct, 0.0)
                END, 3
            ) AS effective_apr_pct,
            COALESCE(v.debt_rate_type, 'fixed') AS rate_type,
            COALESCE(v.debt_min_payment_usd, 0.0) AS min_payment_usd,
            v.debt_origination_date AS origination_date,
            v.debt_maturity_date AS maturity_date,
            COALESCE(v.debt_tax_deductible, 0) AS tax_deductible,
            COALESCE(v.debt_pay_in_full_monthly, 0) AS pay_in_full_monthly,
            v.linked_asset_account_id,
            ROUND(CASE WHEN COALESCE(v.debt_pay_in_full_monthly, 0) = 1 THEN 0.0 ELSE ABS(v.balance_usd) * (COALESCE(v.debt_apr_pct, 0.0) / 100.0) / 12.0 END, 2) AS monthly_interest_burn_usd,
            ROUND(CASE WHEN COALESCE(v.debt_pay_in_full_monthly, 0) = 1 THEN 0.0 ELSE ABS(v.balance_usd) * (COALESCE(v.debt_apr_pct, 0.0) / 100.0) END, 2) AS annual_interest_burn_usd,
            48 AS months_to_maturity,
            CASE
                WHEN COALESCE(v.debt_pay_in_full_monthly, 0) = 1 THEN 'FLOAT_TRANSACTOR'
                WHEN (CASE WHEN COALESCE(v.debt_tax_deductible, 0) = 1 THEN COALESCE(v.debt_apr_pct, 0.0) * (1.0 - ((hp.marginal_fed_tax_pct + hp.marginal_state_tax_pct) / 100.0)) ELSE COALESCE(v.debt_apr_pct, 0.0) END) >= hp.high_apr_debt_hurdle_pct THEN 'PAY_OFF_PRIORITY'
                ELSE 'MIN_PAY_INVEST_SURPLUS'
            END AS vs_hurdle_action
        FROM v_account_classification v
        CROSS JOIN meta_household_profile hp
        WHERE v.side = 'liability' AND v.is_closed = 0;

        CREATE VIEW v_tax_location AS
        SELECT tax_treatment, SUM(balance_usd) AS gross_usd,
               SUM(balance_usd - after_tax_balance_usd) AS estimated_tax_haircut_usd,
               SUM(after_tax_balance_usd) AS after_tax_usd, 100.0 AS pct_of_total
        FROM v_account_classification WHERE side = 'asset' AND is_closed = 0 GROUP BY tax_treatment;

        CREATE VIEW v_liquidity_ladder AS
        SELECT liquidity_tier, MIN(liquidity_rank) AS liquidity_rank,
               SUM(balance_usd) AS gross_usd, SUM(after_tax_balance_usd) AS after_tax_usd,
               SUM(after_tax_balance_usd) AS cumulative_liquid_usd, 1.0 AS months_of_core_burn_covered
        FROM v_account_classification WHERE is_closed = 0 GROUP BY liquidity_tier;

        CREATE VIEW v_category_classification AS SELECT * FROM meta_categories;

        CREATE VIEW v_sector_exposure AS
        WITH inv AS (
            SELECT COALESCE(SUM(balance_usd), 0.0) AS total_inv
            FROM v_account_classification WHERE side = 'asset' AND is_closed = 0 AND include_in_fire_portfolio = 1
        ),
        es AS (
            SELECT LOWER(industry_sector) AS industry_sector, GROUP_CONCAT(label, ', ') AS earners_in_sector
            FROM meta_household_earners GROUP BY LOWER(industry_sector)
        )
        SELECT
            s.sector,
            ROUND(SUM(v.balance_usd * s.weight), 2) AS exposure_usd,
            ROUND(CASE WHEN inv.total_inv > 0 THEN (SUM(v.balance_usd * s.weight) / inv.total_inv) * 100.0 ELSE 0.0 END, 1) AS pct_of_investable,
            es.earners_in_sector AS correlated_earners
        FROM meta_account_sectors s
        JOIN v_account_classification v ON v.account_id = s.account_id
        CROSS JOIN inv
        LEFT JOIN es ON es.industry_sector = LOWER(s.sector)
        WHERE v.side = 'asset' AND v.is_closed = 0
        GROUP BY s.sector ORDER BY exposure_usd DESC;

        CREATE VIEW v_envelope_balances AS
        WITH RECURSIVE
        months_raw AS (
            SELECT DISTINCT month FROM zero_budgets
            UNION
            SELECT DISTINCT CAST(substr(CAST(date AS TEXT), 1, 6) AS INTEGER) FROM transactions WHERE COALESCE(tombstone, 0) = 0 AND date IS NOT NULL
        ),
        months_ordered AS (
            SELECT month, ROW_NUMBER() OVER (ORDER BY month ASC) AS rn FROM months_raw WHERE month IS NOT NULL
        ),
        cat_activity AS (
            SELECT CAST(substr(CAST(t.date AS TEXT), 1, 6) AS INTEGER) AS month, t.category AS category_id, SUM(t.amount) AS activity_cents
            FROM transactions t JOIN accounts a ON t.acct = a.id LEFT JOIN payees p ON t.description = p.id
            WHERE COALESCE(t.tombstone, 0) = 0 AND COALESCE(a.tombstone, 0) = 0 AND COALESCE(a.offbudget, 0) = 0
              AND (t.isParent IS NULL OR t.isParent = 0) AND t.transferred_id IS NULL
              AND (p.transfer_acct IS NULL OR p.transfer_acct = '') AND t.category IS NOT NULL
            GROUP BY 1, 2
        ),
        cat_month AS (
            SELECT m.rn, m.month, c.id AS category_id, COALESCE(zb.amount, 0) AS budgeted_cents,
                   COALESCE(ca.activity_cents, 0) AS activity_cents, COALESCE(zb.carryover, 0) AS carryover_flag
            FROM months_ordered m CROSS JOIN categories c
            LEFT JOIN zero_budgets zb ON zb.month = m.month AND zb.category = c.id
            LEFT JOIN cat_activity ca ON ca.month = m.month AND ca.category_id = c.id
            WHERE COALESCE(c.tombstone, 0) = 0 AND COALESCE(c.is_income, 0) = 0
        ),
        envelope_walk AS (
            SELECT rn, month, category_id, 0 AS carry_in_cents, budgeted_cents, activity_cents, carryover_flag,
                   budgeted_cents + activity_cents AS ending_cents
            FROM cat_month WHERE rn = 1
            UNION ALL
            SELECT cm.rn, cm.month, cm.category_id,
                   CASE WHEN ew.ending_cents >= 0 OR ew.carryover_flag = 1 THEN ew.ending_cents ELSE 0 END,
                   cm.budgeted_cents, cm.activity_cents, cm.carryover_flag,
                   (CASE WHEN ew.ending_cents >= 0 OR ew.carryover_flag = 1 THEN ew.ending_cents ELSE 0 END) + cm.budgeted_cents + cm.activity_cents
            FROM cat_month cm JOIN envelope_walk ew ON ew.category_id = cm.category_id AND cm.rn = ew.rn + 1
        )
        SELECT ew.month, ew.category_id, mc.category_name, mc.group_name, mc.spend_tier,
               ROUND(ew.carry_in_cents / 100.0, 2) AS carry_in_usd,
               ROUND(ew.budgeted_cents / 100.0, 2) AS budgeted_usd,
               ROUND(ew.activity_cents / 100.0, 2) AS activity_usd,
               ew.carryover_flag,
               ROUND(ew.ending_cents / 100.0, 2) AS available_usd
        FROM envelope_walk ew JOIN meta_categories mc ON mc.category_id = ew.category_id;
        """
    )


class TestFinancialAuditExtractor(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "analytics.sqlite"
        conn = sqlite3.connect(self.db_path)
        _seed_raw_actual_schema(conn)
        _seed_enriched_views_and_meta(conn, exported_epoch=1797940800)
        conn.commit()
        conn.close()

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_enriched_balance_sheet_splits_and_after_tax_haircut(self) -> None:
        res = extractor.extract_metrics_summary(self.db_path, now_epoch=1797944400)
        self.assertEqual(res["schema_mode"], "enriched")
        self.assertFalse(res["export_status"]["is_stale"])
        self.assertEqual(res["export_status"]["split_parity_diff_cents"], 0)

        bs = res["balance_sheet"]
        # Checking: 15k + 30k income - 9k housing - 5k xfer - 6k capex = 25,000
        # HYSA: 20k + 5k xfer = 25,000
        # CC Float: -2,000 - 1,000 + 500 refund = -2,500 (split parent NOT double-counted!)
        # Brok: 50,000, 401k: 100,000, Home: 500,000, Vehicle: 25,000
        # Auto Loan: -10,000, Mortgage: -300,000
        # Total Assets = 25k + 25k + 50k + 100k + 500k + 25k = 725,000
        # Total Liabilities = 2,500 + 10,000 + 300,000 = 312,500
        # Total Balance Sheet NW = 412,500
        # Pre-tax 401k haircut (20% of 100k) = 20,000 -> After-Tax Total NW = 392,500
        # Excl Vehicle (25,000) -> After-Tax Financial NW = 367,500
        self.assertAlmostEqual(bs["total_assets_usd"], 725000.0, places=2)
        self.assertAlmostEqual(bs["total_liabilities_usd"], 312500.0, places=2)
        self.assertAlmostEqual(bs["total_balance_sheet_net_worth_usd"], 412500.0, places=2)
        self.assertAlmostEqual(bs["after_tax_total_net_worth_usd"], 392500.0, places=2)
        self.assertAlmostEqual(bs["after_tax_financial_net_worth_usd"], 367500.0, places=2)
        self.assertAlmostEqual(bs["credit_card_float_usd"], 2500.0, places=2)
        self.assertAlmostEqual(bs["deployable_runway_cash_usd"], 47500.0, places=2)

    def test_refund_netting_austerity_keep_pct_and_capex_amortization(self) -> None:
        res = extractor.extract_metrics_summary(self.db_path, now_epoch=1797944400)
        cf = res["cashflow"]
        # 90d income: J=$18k ($6k/mo) + P=$12k ($4k/mo) = $10,000/mo
        self.assertAlmostEqual(cf["monthly_net_income_usd"], 10000.0, places=2)
        self.assertAlmostEqual(cf["monthly_income_by_owner_usd"]["j"], 6000.0, places=2)
        self.assertAlmostEqual(cf["monthly_income_by_owner_usd"]["p"], 4000.0, places=2)

        # 90d Core Burn (net of $500 refund!):
        # Housing: $9,000/3 = $3,000/mo (austerity_keep_pct=100 -> $3,000)
        # Dining: ($2,000 - $500)/3 = $500/mo (austerity_keep_pct=20 -> $100)
        # Auto Maint: $1,000/3 = $333.33/mo (austerity_keep_pct=50 -> $166.67)
        # Total Core Burn = $3,833.33/mo; Austerity = $3,266.67/mo; + COBRA ($1,200) = $4,466.67/mo
        self.assertAlmostEqual(cf["monthly_core_burn_usd"], 3833.33, places=2)
        self.assertAlmostEqual(cf["monthly_austerity_burn_usd"], 3266.67, places=2)
        self.assertAlmostEqual(cf["monthly_austerity_plus_cobra_usd"], 4466.67, places=2)
        # CapEx: $6,000 / 60 mo = $100/mo
        self.assertAlmostEqual(cf["monthly_amortized_capex_usd"], 100.0, places=2)
        self.assertAlmostEqual(cf["monthly_all_in_burn_usd"], 3933.33, places=2)
        # Pre-tax savings: (1500+500+350) + (1000+300+0) = 3650/mo
        self.assertAlmostEqual(cf["monthly_pretax_savings_total_usd"], 3650.0, places=2)
        self.assertGreater(cf["true_savings_rate_pct"], cf["net_savings_rate_pct"])

    def test_envelope_rollovers_carry_in_correctly(self) -> None:
        res = extractor.extract_metrics_summary(self.db_path, now_epoch=1797944400)
        env = res["envelopes"]
        self.assertEqual(env["month"], 202610)
        # c_sink carried in +$500 from 202609 + $200 budgeted = +$700 available
        # c_dining had -$2,000 in 202609 (carryover=0 -> clamped to $0 carry-in) + $500 refund in 202610 = +$500 available
        # Total positive reserves = $700 + $500 = $1,200
        # c_housing had $2,500 budgeted - $3,000 spent = -$500 deficit (operational core-burn!)
        self.assertAlmostEqual(env["total_carry_in_usd"], 500.0, places=2)
        self.assertAlmostEqual(env["positive_rollover_reserves_usd"], 1200.0, places=2)
        self.assertEqual(env["deficit_category_count"], 1)
        self.assertAlmostEqual(env["deficit_total_usd"], 500.0, places=2)
        self.assertEqual(env["operational_deficit_category_count"], 1)
        self.assertAlmostEqual(env["operational_deficit_total_usd"], 500.0, places=2)

    def test_envelope_negative_carryover_flag_persists_deficit(self) -> None:
        conn = sqlite3.connect(self.db_path)
        # Set carryover = 1 on c_dining in 202609 so -$2,000 deficit carries into 202610 (+$500 refund -> -$1,500)
        conn.execute("INSERT INTO zero_budgets VALUES ('zb_din', 202609, 'c_dining', 0, 1)")
        conn.commit()
        conn.close()

        res = extractor.extract_metrics_summary(self.db_path, now_epoch=1797944400)
        env = res["envelopes"]
        # Carry-in: +$500 (c_sink) - $2,000 (c_dining) = -$1,500
        self.assertAlmostEqual(env["total_carry_in_usd"], -1500.0, places=2)
        # Positive reserves: only c_sink ($700)
        self.assertAlmostEqual(env["positive_rollover_reserves_usd"], 700.0, places=2)
        # Deficits: c_housing (-$500) + c_dining (-$1,500) = $2,000 across 2 categories
        self.assertEqual(env["deficit_category_count"], 2)
        self.assertAlmostEqual(env["deficit_total_usd"], 2000.0, places=2)

    def test_debt_hurdle_math_and_avalanche_ordering(self) -> None:
        res = extractor.extract_metrics_summary(self.db_path, now_epoch=1797944400)
        debt = res["debt_inventory"]
        self.assertAlmostEqual(debt["hurdle_apr_pct"], 7.0, places=2)
        self.assertAlmostEqual(debt["total_debt_excl_float_usd"], 310000.0, places=2)
        self.assertAlmostEqual(debt["credit_card_float_usd"], 2500.0, places=2)
        # Auto loan (8.5% non-deductible >= 7.0%) -> PAY_OFF_PRIORITY ($10,000)
        # Mortgage (6.0% deductible -> 6.0 * (1 - 0.29) = 4.26% < 7.0%) -> MIN_PAY_INVEST_SURPLUS
        self.assertAlmostEqual(debt["high_apr_debt_total_usd"], 10000.0, places=2)
        self.assertAlmostEqual(debt["moderate_apr_debt_total_usd"], 300000.0, places=2)

        by_type = {d["account_type"]: d for d in debt["debts"]}
        self.assertEqual(by_type["auto_loan"]["vs_hurdle_action"], "PAY_OFF_PRIORITY")
        self.assertEqual(by_type["mortgage"]["vs_hurdle_action"], "MIN_PAY_INVEST_SURPLUS")
        self.assertAlmostEqual(by_type["mortgage"]["effective_apr_pct"], 4.26, places=2)
        self.assertEqual(by_type["credit_card"]["vs_hurdle_action"], "FLOAT_TRANSACTOR")
        self.assertEqual(by_type["credit_card"]["monthly_interest_burn_usd"], 0.0)

    def test_dual_earner_runway_stress_and_foo_waterfall(self) -> None:
        res = extractor.extract_metrics_summary(self.db_path, now_epoch=1797944400)
        st = res["runway_and_stress_tests"]
        jl = st["job_loss_matrix"]
        # Both stop: deployable cash = $47,500; austerity+COBRA = $4,466.67 -> ~10.6 months
        self.assertAlmostEqual(jl["both_stop"]["austerity_plus_cobra"]["runway_months"], 10.6, places=1)
        # If J stops, P earns $4,000/mo vs $4,466.67 austerity+COBRA -> deficit $466.67/mo -> 101.8 mo
        self.assertAlmostEqual(jl["j_stops_p_working"]["austerity_plus_cobra"]["net_monthly_deficit_usd"], 466.67, places=2)
        # If P stops, J earns $6,000/mo > $4,466.67 -> self-sustaining surplus!
        self.assertEqual(jl["p_stops_j_working"]["austerity_plus_cobra"]["status"], "SURPLUS_SELF_SUSTAINING")

        # Double jeopardy detects J in tech sector (a_brok has 60% tech = $30k)
        self.assertEqual(st["double_jeopardy_top_correlation"]["sector"], "tech")
        # Real estate -20%: Home drops $500k -> $400k, Mortgage $300k -> LTV jumps 60% -> 75%
        re_sc = st["market_drawdown_scenarios"]["real_estate_correction_20"]
        self.assertAlmostEqual(re_sc["baseline_home_ltv_pct"], 60.0, places=1)
        self.assertAlmostEqual(re_sc["stressed_home_ltv_pct"], 75.0, places=1)

        # FOO waterfall: FCF = $10,000 - $3,933.33 = $6,066.67
        # Rung 1 (T0 net = $22,500 >= $3,833.33) -> FUNDED ($0)
        # Rung 3 (High-APR auto loan $10,000) -> absorbs all $6,066.67 FCF!
        foo = res["foo_allocation_plan"]
        rungs = {r["rung"]: r for r in foo["rungs"]}
        self.assertEqual(rungs[1]["status"], "FUNDED")
        self.assertEqual(rungs[3]["status"], "PRIORITY_PAYOFF")
        self.assertAlmostEqual(rungs[3]["suggested_monthly_allocation_usd"], 6066.67, places=2)
        self.assertEqual(rungs[7]["suggested_monthly_allocation_usd"], 0.0)

    def test_zero_pii_output_by_default(self) -> None:
        res = extractor.extract_metrics_summary(self.db_path, now_epoch=1797944400)
        blob = json.dumps(res)
        self.assertTrue(res["pii_redacted"])
        forbidden_pii = [
            "Secret Checking 9999",
            "Joint HYSA 8888",
            "Rewards Card 7777",
            "Private Employer J Inc",
            "Private Hospital P",
            "Fancy Steakhouse",
            "SecretBank",
            "secret-sync-id-do-not-leak",
            "PAYROLL J",
        ]
        for token in forbidden_pii:
            self.assertNotIn(token, blob, f"PII token '{token}' leaked into zero-PII metrics_summary.json")

    def test_graceful_fallback_without_meta_tables_and_cli_execution(self) -> None:
        raw_db = Path(self.tmpdir.name) / "raw_actual.sqlite"
        out_json = Path(self.tmpdir.name) / "out" / "metrics_summary.json"
        conn = sqlite3.connect(raw_db)
        _seed_raw_actual_schema(conn)
        conn.executescript(
            """
            INSERT INTO accounts VALUES ('a1', 'Checking', 0, 0, 0), ('a2', 'Card', 0, 0, 0);
            INSERT INTO category_groups VALUES ('g1', 'Essentials', 0, 0, 0), ('g2', 'Income', 1, 0, 0);
            INSERT INTO categories VALUES ('c1', 'Groceries', 'g1', 0, 0, 0), ('c2', 'Income [J]', 'g2', 1, 0, 0);
            INSERT INTO transactions (id, isParent, isChild, date, amount, acct, category, tombstone) VALUES
                ('t0', 0, 0, 20260901, 1000000, 'a1', NULL, 0),
                ('t1', 0, 0, 20261001, 500000, 'a1', 'c2', 0),
                ('t2', 0, 0, 20261005, -120000, 'a2', 'c1', 0),
                ('t3', 0, 0, 20261006, 20000, 'a2', 'c1', 0);
            INSERT INTO zero_budgets VALUES ('zb1', 202610, 'c1', 150000, 0);
            """
        )
        conn.commit()
        conn.close()

        proc = subprocess.run(
            [
                sys.executable,
                str(EXTRACTOR_PATH),
                "--db",
                str(raw_db),
                "--out",
                str(out_json),
                "--now-epoch",
                "1797944400",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, f"CLI failed: {proc.stderr}")
        self.assertTrue(out_json.exists())
        data = json.loads(out_json.read_text(encoding="utf-8"))
        self.assertEqual(data["schema_mode"], "fallback_raw_actual")
        self.assertFalse(data["export_status"]["meta_schema_present"])
        self.assertAlmostEqual(data["balance_sheet"]["total_balance_sheet_net_worth_usd"], 14000.0, places=2)
        self.assertAlmostEqual(data["balance_sheet"]["credit_card_float_usd"], 1000.0, places=2)
        self.assertTrue(any(g["code"] == "META_SCHEMA_ABSENT" for g in data["data_gaps"]))

    def test_unbalanced_split_and_stale_export_detected(self) -> None:
        conn = sqlite3.connect(self.db_path)
        conn.execute(
            "INSERT INTO transactions (id, isParent, isChild, date, amount, acct, tombstone) VALUES ('t_bad', 1, 0, 20261010, -5000, 'a_chk', 0)"
        )
        conn.commit()
        conn.close()

        # 48 hours after exported_epoch -> stale!
        res = extractor.extract_metrics_summary(self.db_path, now_epoch=1797940800 + 48 * 3600)
        self.assertTrue(res["export_status"]["is_stale"])
        self.assertEqual(res["export_status"]["split_parity_diff_cents"], 5000)
        self.assertTrue(any(g["code"] == "UNBALANCED_SPLIT_TRANSACTIONS" for g in res["data_gaps"]))

    def test_joint_income_account_owner_attribution_tombstoned_income_and_anchor_clamping(self) -> None:
        conn = sqlite3.connect(self.db_path)
        # 1) Add an earner-owned checking account for [P] and a joint "Income" category
        conn.execute("INSERT INTO accounts VALUES ('a_chk_p', 'Checking [P]', 0, 0, 0)")
        conn.execute(
            "INSERT INTO meta_accounts VALUES ('a_chk_p', 'Checking [P]', 0, 0, 1, 'p', 'asset', 'checking', 'cash', 'T0_instant', 0, 'exempt', 1, 0, NULL, NULL, 0.0, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, '[]', 'ok')"
        )
        conn.execute("INSERT INTO categories VALUES ('c_inc_joint', 'Income', 'g_inc', 1, 0, 0)")
        conn.execute(
            "INSERT INTO meta_categories VALUES ('c_inc_joint', 'Income', 'g_inc', 'Income', 1, 0, 'income_primary', 'joint', 100.0, NULL, 0, 'category')"
        )
        # Deposit $3,000 ($1,000/mo over 90d) into [P]'s checking using joint "Income" category -> must attribute to 'p'!
        conn.execute(
            "INSERT INTO transactions (id, isParent, isChild, date, amount, acct, category, tombstone) VALUES ('t_joint_to_p', 0, 0, 20261012, 300000, 'a_chk_p', 'c_inc_joint', 0)"
        )
        # 2) Tombstone a historical income category NOT in meta_categories, referenced by an active tx ($3,000 -> +$1,000/mo to 'j')
        conn.execute("INSERT INTO categories VALUES ('c_inc_old_j', 'Legacy Income [J]', 'g_inc', 1, 0, 1)")
        conn.execute(
            "INSERT INTO transactions (id, isParent, isChild, date, amount, acct, category, tombstone) VALUES ('t_tomb_j', 0, 0, 20261013, 300000, 'a_chk', 'c_inc_old_j', 0)"
        )
        # 3) Insert a future-dated tx on 2026-12-25 while now_epoch is 2026-12-22 -> anchor must clamp to 2026-12-22!
        conn.execute(
            "INSERT INTO transactions (id, isParent, isChild, date, amount, acct, category, tombstone) VALUES ('t_future', 0, 0, 20261225, -1000, 'a_chk', 'c_dining', 0)"
        )
        conn.commit()
        conn.close()

        # now_epoch = 2026-12-22T13:00:00Z -> today = 20261222; 90d window = 20260924..20261222
        res = extractor.extract_metrics_summary(self.db_path, now_epoch=1797944400)
        self.assertEqual(res["anchor_date_iso"], "2026-12-22")
        self.assertEqual(res["cashflow"]["anchor_date"], 20261222)
        # In window 20260924..20261222:
        # j: t_inc_j3 ($6,000) + t_tomb_j ($3,000) = $9,000 / 3 = $3,000/mo
        # p: t_inc_p3 ($4,000) + t_joint_to_p ($3,000) = $7,000 / 3 = $2,333.33/mo
        self.assertAlmostEqual(res["cashflow"]["monthly_income_by_owner_usd"]["j"], 3000.0, places=2)
        self.assertAlmostEqual(res["cashflow"]["monthly_income_by_owner_usd"]["p"], 2333.33, places=2)
        self.assertAlmostEqual(res["cashflow"]["monthly_income_by_owner_usd"]["joint"], 0.0, places=2)

    def test_life_strategy_lenses_defaults_and_configured_profile(self) -> None:
        # 1) Default fallback when meta_household_profile lacks the 6 new Page 06 columns
        res = extractor.extract_metrics_summary(self.db_path, now_epoch=1797944400)
        ls = res["life_strategy_lenses"]
        self.assertEqual(ls["primary_planning_lens"], "dollar_utility")
        self.assertEqual(ls["current_age"], 25)
        self.assertEqual(ls["spouse_age"], 25)
        self.assertEqual(ls["target_retirement_age"], 55)
        # Fixture fire_core_annual_usd = 60,000, SWR = 4.0% -> FIRE target = $1,500,000
        self.assertAlmostEqual(ls["target_retirement_annual_spend_usd"], 60000.0, places=2)
        self.assertAlmostEqual(ls["coast_fire"]["target"]["fire_target_usd"], 1500000.0, places=2)
        # Investable after-tax = Brok ($50k) + 401k after 20% haircut ($80k) = $130,000
        # 30 yrs @ 7% real -> factor = 1.07^30 = 7.612255 -> coast_needed = 197,050.68
        self.assertAlmostEqual(ls["coast_fire"]["target"]["coast_needed_today_usd"], 197050.68, places=0)
        self.assertEqual([row["target_age"] for row in ls["coast_fire"]["sensitivity_matrix"]], [45, 50, 55, 60, 65])
        # Experience bucket fallback to want_discretionary: dining net YTD = $1,500 / $5,000 = 30.0% -> UNDER_LIVING_RISK
        self.assertEqual(ls["experience_bucket"]["source"], "want_discretionary_fallback")
        self.assertAlmostEqual(ls["experience_bucket"]["ytd_spent_usd"], 1500.0, places=2)
        self.assertAlmostEqual(ls["experience_bucket"]["utilization_pct"], 30.0, places=1)
        self.assertEqual(ls["experience_bucket"]["status"], "UNDER_LIVING_RISK")
        # 4 lenses present and dollar_utility marked primary
        self.assertEqual(len(ls["four_lens_comparison"]), 4)
        by_lens = {row["lens_key"]: row for row in ls["four_lens_comparison"]}
        self.assertTrue(by_lens["dollar_utility"]["is_primary"])
        self.assertFalse(by_lens["tax_max"]["is_primary"])
        self.assertIsNotNone(ls["mortgage_side_fund"]["primary_lens_payoff_eta_years"])

        # 2) Explicit columns on meta_household_profile + dedicated experience_bucket category
        conn = sqlite3.connect(self.db_path)
        conn.executescript(
            """
            ALTER TABLE meta_household_profile ADD COLUMN current_age INTEGER DEFAULT 25;
            ALTER TABLE meta_household_profile ADD COLUMN spouse_age INTEGER DEFAULT 25;
            ALTER TABLE meta_household_profile ADD COLUMN target_retirement_age INTEGER DEFAULT 55;
            ALTER TABLE meta_household_profile ADD COLUMN target_retirement_annual_spend_usd REAL;
            ALTER TABLE meta_household_profile ADD COLUMN annual_experience_budget_usd REAL DEFAULT 5000.0;
            ALTER TABLE meta_household_profile ADD COLUMN primary_planning_lens TEXT DEFAULT 'dollar_utility';
            UPDATE meta_household_profile
               SET current_age = 27, spouse_age = 26, target_retirement_age = 50,
                   target_retirement_annual_spend_usd = 70000.0,
                   annual_experience_budget_usd = 6000.0,
                   primary_planning_lens = 'dollar_utility'
             WHERE id = 1;
            INSERT INTO categories VALUES ('c_travel', 'Travel Experiences', 'g_fun', 0, 0, 0);
            INSERT INTO meta_categories VALUES
                ('c_travel', 'Travel Experiences', 'g_fun', 'Fun', 0, 0, 'experience_bucket', 'joint', 0.0, NULL, 1, 'category');
            INSERT INTO transactions (id, isParent, isChild, date, amount, acct, category, tombstone) VALUES
                ('t_exp_1', 0, 0, 20260915, -420000, 'a_chk', 'c_travel', 0);
            """
        )
        conn.commit()
        conn.close()

        res2 = extractor.extract_metrics_summary(self.db_path, now_epoch=1797944400)
        ls2 = res2["life_strategy_lenses"]
        self.assertEqual(ls2["current_age"], 27)
        self.assertEqual(ls2["spouse_age"], 26)
        self.assertEqual(ls2["target_retirement_age"], 50)
        self.assertAlmostEqual(ls2["target_retirement_annual_spend_usd"], 70000.0, places=2)
        self.assertEqual(ls2["experience_bucket"]["source"], "experience_bucket")
        self.assertAlmostEqual(ls2["experience_bucket"]["ytd_spent_usd"], 4200.0, places=2)
        self.assertAlmostEqual(ls2["experience_bucket"]["utilization_pct"], 70.0, places=1)
        self.assertEqual(ls2["experience_bucket"]["status"], "INTENTIONAL_JOY")

    def test_skill_and_reference_artifacts_present_and_complete(self) -> None:
        skill_md = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
        rubric_md = (SKILL_DIR / "references" / "audit-rubric.md").read_text(encoding="utf-8")
        prompt_md = (SKILL_DIR / "references" / "subagent-prompt.md").read_text(encoding="utf-8")

        self.assertIn("name: financial-planner", skill_md)
        self.assertIn("/financial-audit", skill_md)
        self.assertIn("manifest.json", skill_md)
        self.assertIn("defectPanelPngs", skill_md)
        self.assertIn(".artifacts/financial-audit/", skill_md)
        self.assertIn("Part 1", skill_md)
        self.assertIn("Part 5", skill_md)
        self.assertIn("dollar_utility", skill_md)
        self.assertIn("4-Lens", skill_md)

        self.assertIn("austerity_keep_pct", rubric_md)
        self.assertIn("high_apr_debt_hurdle_pct = 7.0%", rubric_md)
        self.assertIn("CPA / Fee-Only CFP Verification Gate", rubric_md)
        self.assertIn("Dollar-Utility", rubric_md)
        self.assertIn("READ-ONLY", prompt_md)
        for doc_name, doc_text in [("SKILL.md", skill_md), ("audit-rubric.md", rubric_md), ("subagent-prompt.md", prompt_md)]:
            self.assertNotIn("/Users/", doc_text, f"{doc_name} must not hardcode a local user home path")


if __name__ == "__main__":
    unittest.main()
