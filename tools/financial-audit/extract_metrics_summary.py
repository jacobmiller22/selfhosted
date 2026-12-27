#!/usr/bin/env python3
"""
Deterministic, read-only, zero-PII financial metrics extractor for Actual Budget
analytics SQLite snapshots (`analytics.sqlite` / `db.sqlite`).

Aligned strictly with the canonical `actual-analytics-exporter` schema
(`meta_export_status`, `meta_accounts`, `meta_account_sectors`, `meta_categories`,
`meta_household_profile`, `meta_household_earners`, `meta_validation_issues`, and
views `v_account_classification`, `v_debt_inventory`, `v_tax_location`,
`v_liquidity_ladder`, `v_category_classification`, `v_sector_exposure`,
`v_envelope_balances`), with graceful fallback for pre-`meta_*` Actual SQLite DBs.
"""

from __future__ import annotations

import argparse
import datetime
import json
import sqlite3
import sys
import time
from pathlib import Path
from typing import Any

DEFAULT_DB_PATH = Path(".artifacts/ui-inspector/latest/analytics.sqlite")
DEFAULT_HURDLE_APR_PCT = 7.0
DEFAULT_PRETAX_HAIRCUT_PCT = 20.0
DEFAULT_STALE_HOURS = 24.0
DEFAULT_LTCG_TAX_PCT = 15.0
DEFAULT_MONTHLY_COBRA_USD = 1500.0
DEFAULT_EF_TARGET_MONTHS = 6.0
DEFAULT_EF_FLOOR_USD = 30000.0
DEFAULT_HSA_FAMILY_LIMIT_USD = 8550.0
DEFAULT_IRA_ANNUAL_LIMIT_USD = 7000.0
DEFAULT_CURRENT_AGE = 25
DEFAULT_SPOUSE_AGE = 25
DEFAULT_TARGET_RETIREMENT_AGE = 55
DEFAULT_ANNUAL_EXPERIENCE_BUDGET_USD = 5000.0
DEFAULT_PRIMARY_PLANNING_LENS = "dollar_utility"

LIQUIDITY_RANK_MAP = {
    "T0_instant": 0,
    "T1_near_cash": 1,
    "T2_taxable_liquid": 2,
    "T3_penalty_accessible": 3,
    "T4_locked_retirement": 4,
    "T5_illiquid_physical": 5,
    "L0_revolving_float": 6,
    "L1_revolving_debt": 7,
    "L2_short_installment": 8,
    "L3_long_debt": 9,
}

REQUIRED_ENRICHED_OBJECTS = {
    "meta_export_status",
    "meta_accounts",
    "meta_account_sectors",
    "meta_categories",
    "meta_household_profile",
    "meta_household_earners",
    "meta_validation_issues",
    "v_account_classification",
    "v_debt_inventory",
    "v_tax_location",
    "v_liquidity_ladder",
    "v_category_classification",
    "v_sector_exposure",
    "v_envelope_balances",
}

STRESS_SCENARIOS: dict[str, dict[str, Any]] = {
    "equity_bear_30": {
        "label": "Broad Equity Bear (-30%)",
        "sector_shocks": {
            "broad_us_equity": -0.30,
            "broad_intl_equity": -0.30,
            "tech": -0.35,
            "healthcare": -0.20,
            "financials": -0.30,
            "energy_industrials": -0.25,
            "employer_stock": -0.35,
            "crypto": -0.45,
            "bonds_corp": -0.05,
        },
        "job_loss_hint": None,
    },
    "severe_bear_45": {
        "label": "Severe Equity Bear (-45% Eq / -10% RE)",
        "sector_shocks": {
            "broad_us_equity": -0.45,
            "broad_intl_equity": -0.45,
            "tech": -0.50,
            "healthcare": -0.30,
            "financials": -0.45,
            "energy_industrials": -0.40,
            "employer_stock": -0.50,
            "crypto": -0.65,
            "bonds_corp": -0.10,
            "real_estate": -0.10,
        },
        "job_loss_hint": None,
    },
    "tech_growth_crash_50": {
        "label": "Tech & Growth Crash (-50% Tech / -25% Broad)",
        "sector_shocks": {
            "tech": -0.50,
            "employer_stock": -0.50,
            "broad_us_equity": -0.25,
            "broad_intl_equity": -0.15,
            "crypto": -0.60,
        },
        "job_loss_hint": "tech",
    },
    "real_estate_correction_20": {
        "label": "Real Estate Correction (-20% Property)",
        "sector_shocks": {
            "real_estate": -0.20,
            "financials": -0.15,
        },
        "job_loss_hint": "real_estate",
    },
    "correlated_recession": {
        "label": "Correlated Recession (-35% Eq / -45% Tech / -15% RE + Sector Layoff)",
        "sector_shocks": {
            "broad_us_equity": -0.35,
            "broad_intl_equity": -0.35,
            "tech": -0.45,
            "employer_stock": -0.50,
            "healthcare": -0.20,
            "financials": -0.35,
            "energy_industrials": -0.30,
            "real_estate": -0.15,
            "crypto": -0.55,
            "bonds_corp": -0.08,
        },
        "job_loss_hint": "highest_correlated_earner",
    },
}


def _r2(val: float | None) -> float:
    return round(float(val or 0.0), 2)


def _r1(val: float | None) -> float:
    return round(float(val or 0.0), 1)


def _r3(val: float | None) -> float:
    return round(float(val or 0.0), 3)


def _open_readonly_db(db_path: Path) -> sqlite3.Connection:
    if not db_path.exists():
        raise FileNotFoundError(f"SQLite snapshot not found: {db_path}")
    uri = f"file:{db_path.resolve()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _get_schema_objects(conn: sqlite3.Connection) -> set[str]:
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type IN ('table', 'view')"
    ).fetchall()
    return {str(r["name"]) for r in rows}


def _int_date_to_iso(d: int | None) -> str | None:
    if not d:
        return None
    s = str(int(d))
    if len(s) != 8:
        return None
    return f"{s[0:4]}-{s[4:6]}-{s[6:8]}"


def _shift_int_date(anchor_int: int, days_delta: int) -> int:
    iso = _int_date_to_iso(anchor_int)
    if not iso:
        return anchor_int
    dt = datetime.date.fromisoformat(iso) + datetime.timedelta(days=days_delta)
    return int(dt.strftime("%Y%m%d"))


def _compute_split_parity(conn: sqlite3.Connection) -> int:
    row = conn.execute(
        """
        SELECT
          COALESCE(SUM(CASE WHEN COALESCE(isParent, 0) = 0 THEN amount ELSE 0 END), 0) -
          COALESCE(SUM(CASE WHEN COALESCE(isChild, 0) = 0 THEN amount ELSE 0 END), 0) AS diff_cents
        FROM transactions
        WHERE COALESCE(tombstone, 0) = 0
        """
    ).fetchone()
    return int(row["diff_cents"]) if row and row["diff_cents"] is not None else 0


def _compute_anchor_date(conn: sqlite3.Connection, now_epoch: int) -> tuple[int, str, int]:
    row = conn.execute(
        """
        SELECT
          COUNT(*) AS tx_count,
          MAX(date) AS max_date
        FROM transactions
        WHERE COALESCE(tombstone, 0) = 0
          AND (isParent IS NULL OR isParent = 0)
        """
    ).fetchone()
    tx_count = int(row["tx_count"] or 0) if row else 0
    today_dt = datetime.datetime.fromtimestamp(now_epoch, tz=datetime.timezone.utc).date()
    today_int = int(today_dt.strftime("%Y%m%d"))
    raw_max = int(row["max_date"]) if row and row["max_date"] is not None else today_int
    # Clamp anchor date <= today so future-dated scheduled posts never skew rolling windows
    max_date = min(raw_max, today_int)
    anchor_iso = _int_date_to_iso(max_date) or today_dt.isoformat()
    return max_date, anchor_iso, tx_count


def _extract_export_status(
    conn: sqlite3.Connection,
    enriched: bool,
    now_epoch: int,
    stale_hours: float,
    anchor_date: int,
    tx_count: int,
    split_parity_diff_cents: int,
    data_gaps: list[dict[str, Any]],
) -> dict[str, Any]:
    if enriched:
        row = conn.execute("SELECT * FROM meta_export_status WHERE id = 1").fetchone()
        if row:
            exported_epoch = int(row["exported_at_epoch"])
            age_hours = max(0.0, (now_epoch - exported_epoch) / 3600.0)
            is_stale = age_hours > stale_hours
            coverage = float(row["classification_coverage_pct"])
            if coverage < 100.0:
                data_gaps.append(
                    {
                        "code": "INCOMPLETE_ACCOUNT_CLASSIFICATION",
                        "severity": "WARNING",
                        "message": (
                            f"Only {row['classified_open_account_count']}/{row['open_account_count']} "
                            f"open accounts ({_r1(coverage)}%) have finance-meta blocks."
                        ),
                    }
                )
            return {
                "meta_schema_present": True,
                "exported_at_utc": row["exported_at_utc"],
                "exported_at_epoch": exported_epoch,
                "age_hours": _r2(age_hours),
                "stale_threshold_hours": stale_hours,
                "is_stale": is_stale,
                "source_tx_count": int(row["source_tx_count"]),
                "source_min_tx_date": row["source_min_tx_date"],
                "source_max_tx_date": row["source_max_tx_date"],
                "open_account_count": int(row["open_account_count"]),
                "classified_open_account_count": int(row["classified_open_account_count"]),
                "classification_coverage_pct": _r1(coverage),
                "validation_error_count": int(row["validation_error_count"]),
                "validation_warning_count": int(row["validation_warning_count"]),
                "schema_version": row["schema_version"],
                "split_parity_diff_cents": split_parity_diff_cents,
            }

    # Pre-meta_* fallback
    open_cnt_row = conn.execute(
        "SELECT COUNT(*) AS cnt FROM accounts WHERE COALESCE(tombstone, 0) = 0 AND COALESCE(closed, 0) = 0"
    ).fetchone()
    open_cnt = int(open_cnt_row["cnt"]) if open_cnt_row else 0
    anchor_iso = _int_date_to_iso(anchor_date)
    age_hours_fallback: float | None = None
    is_stale_fallback = False
    if anchor_iso:
        anchor_dt = datetime.datetime.fromisoformat(anchor_iso + "T23:59:59+00:00")
        age_hours_fallback = max(0.0, (now_epoch - int(anchor_dt.timestamp())) / 3600.0)
        is_stale_fallback = age_hours_fallback > max(stale_hours, 72.0)

    data_gaps.append(
        {
            "code": "META_SCHEMA_ABSENT",
            "severity": "WARNING",
            "message": (
                "Enriched meta_* tables/views are not present in this SQLite snapshot; "
                "running in fallback_raw_actual mode. Debt APRs, tax treatments, sector exposures, "
                "pre-tax payroll savings, austerity floors, and COBRA costs use conservative defaults."
            ),
        }
    )
    return {
        "meta_schema_present": False,
        "exported_at_utc": None,
        "exported_at_epoch": None,
        "age_hours": _r2(age_hours_fallback) if age_hours_fallback is not None else None,
        "stale_threshold_hours": stale_hours,
        "is_stale": is_stale_fallback,
        "source_tx_count": tx_count,
        "source_min_tx_date": None,
        "source_max_tx_date": anchor_date,
        "open_account_count": open_cnt,
        "classified_open_account_count": 0,
        "classification_coverage_pct": 0.0,
        "validation_error_count": 0,
        "validation_warning_count": 1,
        "schema_version": "raw-actual-fallback",
        "split_parity_diff_cents": split_parity_diff_cents,
    }


def _load_household_profile(
    conn: sqlite3.Connection,
    enriched: bool,
    hurdle_override: float | None,
    haircut_override: float | None,
    data_gaps: list[dict[str, Any]],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    if enriched:
        hp = conn.execute("SELECT * FROM meta_household_profile WHERE id = 1").fetchone()
        earner_rows = conn.execute(
            "SELECT * FROM meta_household_earners ORDER BY owner_key ASC"
        ).fetchall()
        if hp:
            hp_keys = set(hp.keys())

            def _opt_int(col: str, default: int) -> int:
                if col in hp_keys and hp[col] is not None:
                    return int(hp[col])
                return default

            def _opt_float(col: str, default: float | None) -> float | None:
                if col in hp_keys and hp[col] is not None:
                    return float(hp[col])
                return default

            def _opt_str(col: str, default: str) -> str:
                if col in hp_keys and hp[col] is not None and str(hp[col]).strip():
                    return str(hp[col]).strip()
                return default

            profile = {
                "is_configured": bool(hp["is_configured"]),
                "filing_status": hp["filing_status"],
                "marginal_fed_tax_pct": float(hp["marginal_fed_tax_pct"]),
                "marginal_state_tax_pct": float(hp["marginal_state_tax_pct"]),
                "effective_tax_pct": float(hp["effective_tax_pct"]),
                "ltcg_tax_pct": float(hp["ltcg_tax_pct"]),
                "pre_tax_retirement_haircut_pct": (
                    float(haircut_override)
                    if haircut_override is not None
                    else float(hp["pre_tax_retirement_haircut_pct"])
                ),
                "emergency_fund_target_months": float(hp["emergency_fund_target_months"]),
                "emergency_fund_floor_usd": float(hp["emergency_fund_floor_usd"]),
                "monthly_cobra_usd": float(hp["monthly_cobra_usd"]),
                "high_apr_debt_hurdle_pct": (
                    float(hurdle_override)
                    if hurdle_override is not None
                    else float(hp["high_apr_debt_hurdle_pct"])
                ),
                "hsa_family_limit_usd": float(hp["hsa_family_limit_usd"]),
                "ira_annual_limit_usd": float(hp["ira_annual_limit_usd"]),
                "fire_default_real_return_pct": float(hp["fire_default_real_return_pct"]),
                "fire_default_swr_pct": float(hp["fire_default_swr_pct"]),
                "fire_lean_annual_usd": hp["fire_lean_annual_usd"],
                "fire_core_annual_usd": hp["fire_core_annual_usd"],
                "fire_fat_annual_usd": hp["fire_fat_annual_usd"],
                "current_age": _opt_int("current_age", DEFAULT_CURRENT_AGE),
                "spouse_age": _opt_int("spouse_age", DEFAULT_SPOUSE_AGE),
                "target_retirement_age": _opt_int("target_retirement_age", DEFAULT_TARGET_RETIREMENT_AGE),
                "target_retirement_annual_spend_usd": _opt_float("target_retirement_annual_spend_usd", None),
                "annual_experience_budget_usd": float(
                    _opt_float("annual_experience_budget_usd", DEFAULT_ANNUAL_EXPERIENCE_BUDGET_USD)
                    or DEFAULT_ANNUAL_EXPERIENCE_BUDGET_USD
                ),
                "primary_planning_lens": _opt_str("primary_planning_lens", DEFAULT_PRIMARY_PLANNING_LENS),
            }
            if not profile["is_configured"]:
                data_gaps.append(
                    {
                        "code": "UNCONFIGURED_HOUSEHOLD_PROFILE",
                        "severity": "WARNING",
                        "message": (
                            "meta_household_profile is using default assumptions (tax brackets, "
                            "COBRA cost, EF target, hurdle rate). Populate the Household Profile "
                            "finance-meta note in Actual Budget for exact household math."
                        ),
                    }
                )
            earners = []
            for e in earner_rows:
                earner_dict = {
                    "owner_key": str(e["owner_key"]).lower(),
                    "label": str(e["label"]),
                    "industry_sector": str(e["industry_sector"]).lower(),
                    "employer_401k_match_pct": float(e["employer_401k_match_pct"]),
                    "annual_401k_limit_usd": float(e["annual_401k_limit_usd"]),
                    "hsa_eligible": bool(e["hsa_eligible"]),
                    "monthly_pretax_401k_usd": (
                        float(e["monthly_pretax_401k_usd"])
                        if e["monthly_pretax_401k_usd"] is not None
                        else None
                    ),
                    "monthly_employer_match_usd": (
                        float(e["monthly_employer_match_usd"])
                        if e["monthly_employer_match_usd"] is not None
                        else None
                    ),
                    "monthly_hsa_contrib_usd": (
                        float(e["monthly_hsa_contrib_usd"])
                        if e["monthly_hsa_contrib_usd"] is not None
                        else None
                    ),
                }
                if earner_dict["monthly_pretax_401k_usd"] is None:
                    data_gaps.append(
                        {
                            "code": "MISSING_PRETAX_401K_CONTRIB",
                            "severity": "WARNING",
                            "message": (
                                f"Earner '{earner_dict['owner_key']}' has null monthly_pretax_401k_usd; "
                                "True Savings Rate and FOO Rung 5 401(k) gap omit unrecorded payroll deferrals."
                            ),
                        }
                    )
                if earner_dict["monthly_employer_match_usd"] is None:
                    data_gaps.append(
                        {
                            "code": "MISSING_EMPLOYER_MATCH",
                            "severity": "WARNING",
                            "message": (
                                f"Earner '{earner_dict['owner_key']}' has null monthly_employer_match_usd; "
                                "verify 100% employer match capture in FOO Rung 2."
                            ),
                        }
                    )
                if earner_dict["hsa_eligible"] and earner_dict["monthly_hsa_contrib_usd"] is None:
                    data_gaps.append(
                        {
                            "code": "MISSING_HSA_CONTRIB",
                            "severity": "WARNING",
                            "message": (
                                f"HSA-eligible earner '{earner_dict['owner_key']}' has null monthly_hsa_contrib_usd."
                            ),
                        }
                    )
                earners.append(earner_dict)
            return profile, earners

    # Fallback default profile
    profile = {
        "is_configured": False,
        "filing_status": "mfj",
        "marginal_fed_tax_pct": 22.0,
        "marginal_state_tax_pct": 5.0,
        "effective_tax_pct": 16.0,
        "ltcg_tax_pct": DEFAULT_LTCG_TAX_PCT,
        "pre_tax_retirement_haircut_pct": (
            float(haircut_override) if haircut_override is not None else DEFAULT_PRETAX_HAIRCUT_PCT
        ),
        "emergency_fund_target_months": DEFAULT_EF_TARGET_MONTHS,
        "emergency_fund_floor_usd": DEFAULT_EF_FLOOR_USD,
        "monthly_cobra_usd": DEFAULT_MONTHLY_COBRA_USD,
        "high_apr_debt_hurdle_pct": (
            float(hurdle_override) if hurdle_override is not None else DEFAULT_HURDLE_APR_PCT
        ),
        "hsa_family_limit_usd": DEFAULT_HSA_FAMILY_LIMIT_USD,
        "ira_annual_limit_usd": DEFAULT_IRA_ANNUAL_LIMIT_USD,
        "fire_default_real_return_pct": 7.0,
        "fire_default_swr_pct": 4.0,
        "fire_lean_annual_usd": None,
        "fire_core_annual_usd": None,
        "fire_fat_annual_usd": None,
        "current_age": DEFAULT_CURRENT_AGE,
        "spouse_age": DEFAULT_SPOUSE_AGE,
        "target_retirement_age": DEFAULT_TARGET_RETIREMENT_AGE,
        "target_retirement_annual_spend_usd": None,
        "annual_experience_budget_usd": DEFAULT_ANNUAL_EXPERIENCE_BUDGET_USD,
        "primary_planning_lens": DEFAULT_PRIMARY_PLANNING_LENS,
    }
    earners = [
        {
            "owner_key": "j",
            "label": "J",
            "industry_sector": "unknown",
            "employer_401k_match_pct": 0.0,
            "annual_401k_limit_usd": 23500.0,
            "hsa_eligible": False,
            "monthly_pretax_401k_usd": None,
            "monthly_employer_match_usd": None,
            "monthly_hsa_contrib_usd": None,
        },
        {
            "owner_key": "p",
            "label": "P",
            "industry_sector": "unknown",
            "employer_401k_match_pct": 0.0,
            "annual_401k_limit_usd": 23500.0,
            "hsa_eligible": False,
            "monthly_pretax_401k_usd": None,
            "monthly_employer_match_usd": None,
            "monthly_hsa_contrib_usd": None,
        },
    ]
    return profile, earners


def _load_accounts(
    conn: sqlite3.Connection,
    enriched: bool,
    haircut_pct: float,
) -> list[dict[str, Any]]:
    if enriched:
        rows = conn.execute(
            """
            SELECT *
            FROM v_account_classification
            WHERE is_closed = 0
            ORDER BY liquidity_rank ASC, balance_usd DESC
            """
        ).fetchall()
        accounts: list[dict[str, Any]] = []
        for idx, r in enumerate(rows, start=1):
            bal = float(r["balance_usd"] or 0.0)
            tax_t = str(r["tax_treatment"])
            if tax_t == "pre_tax_deferred":
                after_tax = round(bal * (1.0 - haircut_pct / 100.0), 2)
            else:
                after_tax = round(bal, 2)
            owner = str(r["owner"]).lower()
            acct_type = str(r["account_type"])
            liq_tier = str(r["liquidity_tier"])
            accounts.append(
                {
                    "account_id": str(r["account_id"]),
                    "account_name": str(r["account_name"]),
                    "account_ref": f"{owner}:{acct_type}:{liq_tier}#{idx}",
                    "owner": owner,
                    "side": str(r["side"]),
                    "account_type": acct_type,
                    "asset_class": str(r["asset_class"]),
                    "liquidity_tier": liq_tier,
                    "liquidity_rank": int(r["liquidity_rank"]),
                    "tax_treatment": tax_t,
                    "include_in_runway": bool(r["include_in_runway"]),
                    "include_in_fire_portfolio": bool(r["include_in_fire_portfolio"]),
                    "early_withdrawal_penalty_pct": float(r["early_withdrawal_penalty_pct"] or 0.0),
                    "cost_basis_override_usd": (
                        float(r["cost_basis_override_usd"])
                        if r["cost_basis_override_usd"] is not None
                        else None
                    ),
                    "is_classified": bool(r["is_classified"]),
                    "offbudget": bool(r["offbudget"]),
                    "balance_usd": round(bal, 2),
                    "after_tax_balance_usd": after_tax,
                }
            )
        return accounts

    # Raw Actual fallback: compute balances from transactions with isParent = 0
    rows = conn.execute(
        """
        SELECT
          a.id AS account_id,
          a.name AS account_name,
          COALESCE(a.offbudget, 0) AS offbudget,
          ROUND(COALESCE(SUM(t.amount), 0) / 100.0, 2) AS balance_usd
        FROM accounts a
        LEFT JOIN transactions t
          ON t.acct = a.id
          AND COALESCE(t.tombstone, 0) = 0
          AND (t.isParent IS NULL OR t.isParent = 0)
        WHERE COALESCE(a.tombstone, 0) = 0
          AND COALESCE(a.closed, 0) = 0
        GROUP BY a.id, a.name, a.offbudget
        ORDER BY balance_usd DESC
        """
    ).fetchall()
    accounts = []
    for idx, r in enumerate(rows, start=1):
        bal = float(r["balance_usd"] or 0.0)
        offbudget = bool(r["offbudget"])
        side = "liability" if bal < 0 else "asset"
        if not offbudget:
            liq_tier = "L0_revolving_float" if bal < 0 else "T0_instant"
            acct_type = "credit_card" if bal < 0 else "checking"
            asset_class = "debt_liability" if bal < 0 else "cash"
            include_runway = True
        else:
            liq_tier = "L3_long_debt" if bal < 0 else "T4_locked_retirement"
            acct_type = "other"
            asset_class = "debt_liability" if bal < 0 else "other"
            include_runway = False
        tax_t = "liability_non_deductible" if side == "liability" else "exempt"
        accounts.append(
            {
                "account_id": str(r["account_id"]),
                "account_name": str(r["account_name"]),
                "account_ref": f"joint:{acct_type}:{liq_tier}#{idx}",
                "owner": "joint",
                "side": side,
                "account_type": acct_type,
                "asset_class": asset_class,
                "liquidity_tier": liq_tier,
                "liquidity_rank": LIQUIDITY_RANK_MAP[liq_tier],
                "tax_treatment": tax_t,
                "include_in_runway": include_runway,
                "include_in_fire_portfolio": False,
                "early_withdrawal_penalty_pct": 0.0,
                "cost_basis_override_usd": None,
                "is_classified": False,
                "offbudget": offbudget,
                "balance_usd": round(bal, 2),
                "after_tax_balance_usd": round(bal, 2),
            }
        )
    return accounts


def _compute_envelopes(
    conn: sqlite3.Connection,
    enriched: bool,
    anchor_month: int,
    include_account_names: bool,
) -> dict[str, Any]:
    if enriched:
        rows = conn.execute(
            """
            SELECT
              eb.month,
              eb.category_id,
              eb.category_name,
              eb.group_name,
              eb.spend_tier,
              eb.carry_in_usd,
              eb.budgeted_usd,
              eb.activity_usd,
              eb.carryover_flag,
              eb.available_usd,
              COALESCE(mc.include_in_core_burn, 0) AS include_in_core_burn
            FROM v_envelope_balances eb
            LEFT JOIN meta_categories mc ON mc.category_id = eb.category_id
            WHERE eb.month = ?
            """,
            (anchor_month,),
        ).fetchall()
    else:
        # Check if zero_budgets table exists with carryover column
        cols = {
            str(r["name"])
            for r in conn.execute("PRAGMA table_info(zero_budgets)").fetchall()
        }
        if not cols:
            return {
                "month": anchor_month,
                "total_carry_in_usd": 0.0,
                "total_budgeted_usd": 0.0,
                "total_activity_usd": 0.0,
                "total_available_usd": 0.0,
                "positive_rollover_reserves_usd": 0.0,
                "deficit_category_count": 0,
                "deficit_total_usd": 0.0,
                "top_deficits": [],
            }
        carryover_expr = "COALESCE(zb.carryover, 0)" if "carryover" in cols else "0"
        rows = conn.execute(
            f"""
            WITH RECURSIVE
            months_raw AS (
              SELECT DISTINCT month FROM zero_budgets
              UNION
              SELECT DISTINCT CAST(substr(CAST(date AS TEXT), 1, 6) AS INTEGER) AS month
              FROM transactions
              WHERE COALESCE(tombstone, 0) = 0 AND date IS NOT NULL
            ),
            months_ordered AS (
              SELECT month, ROW_NUMBER() OVER (ORDER BY month ASC) AS rn
              FROM months_raw
              WHERE month IS NOT NULL
            ),
            cat_activity AS (
              SELECT
                CAST(substr(CAST(t.date AS TEXT), 1, 6) AS INTEGER) AS month,
                t.category AS category_id,
                SUM(t.amount) AS activity_cents
              FROM transactions t
              JOIN accounts a ON t.acct = a.id
              LEFT JOIN payees p ON t.description = p.id
              WHERE COALESCE(t.tombstone, 0) = 0
                AND COALESCE(a.tombstone, 0) = 0
                AND COALESCE(a.offbudget, 0) = 0
                AND (t.isParent IS NULL OR t.isParent = 0)
                AND t.transferred_id IS NULL
                AND (p.transfer_acct IS NULL OR p.transfer_acct = '')
                AND t.category IS NOT NULL
              GROUP BY 1, 2
            ),
            cat_month AS (
              SELECT
                m.rn,
                m.month,
                c.id AS category_id,
                c.name AS category_name,
                COALESCE(g.name, 'Unknown') AS group_name,
                COALESCE(zb.amount, 0) AS budgeted_cents,
                COALESCE(ca.activity_cents, 0) AS activity_cents,
                {carryover_expr} AS carryover_flag
              FROM months_ordered m
              CROSS JOIN categories c
              LEFT JOIN category_groups g ON c.cat_group = g.id
              LEFT JOIN zero_budgets zb ON zb.month = m.month AND zb.category = c.id
              LEFT JOIN cat_activity ca ON ca.month = m.month AND ca.category_id = c.id
              WHERE COALESCE(c.tombstone, 0) = 0 AND COALESCE(c.is_income, 0) = 0
            ),
            envelope_walk AS (
              SELECT
                rn, month, category_id, category_name, group_name,
                0 AS carry_in_cents,
                budgeted_cents,
                activity_cents,
                carryover_flag,
                budgeted_cents + activity_cents AS ending_cents
              FROM cat_month
              WHERE rn = 1
              UNION ALL
              SELECT
                cm.rn, cm.month, cm.category_id, cm.category_name, cm.group_name,
                CASE
                  WHEN ew.ending_cents >= 0 OR ew.carryover_flag = 1 THEN ew.ending_cents
                  ELSE 0
                END AS carry_in_cents,
                cm.budgeted_cents,
                cm.activity_cents,
                cm.carryover_flag,
                (CASE WHEN ew.ending_cents >= 0 OR ew.carryover_flag = 1 THEN ew.ending_cents ELSE 0 END)
                  + cm.budgeted_cents + cm.activity_cents AS ending_cents
              FROM cat_month cm
              JOIN envelope_walk ew ON ew.category_id = cm.category_id AND cm.rn = ew.rn + 1
            )
            SELECT
              month,
              category_id,
              category_name,
              group_name,
              'unclassified' AS spend_tier,
              ROUND(carry_in_cents / 100.0, 2) AS carry_in_usd,
              ROUND(budgeted_cents / 100.0, 2) AS budgeted_usd,
              ROUND(activity_cents / 100.0, 2) AS activity_usd,
              carryover_flag,
              ROUND(ending_cents / 100.0, 2) AS available_usd,
              CASE
                WHEN LOWER(group_name) LIKE '%one-time%' OR LOWER(group_name) LIKE '%investment%' OR LOWER(group_name) LIKE '%saving%' THEN 0
                ELSE 1
              END AS include_in_core_burn
            FROM envelope_walk
            WHERE month = ?
            """,
            (anchor_month,),
        ).fetchall()

    total_carry_in = sum(float(r["carry_in_usd"] or 0.0) for r in rows)
    total_budgeted = sum(float(r["budgeted_usd"] or 0.0) for r in rows)
    total_activity = sum(float(r["activity_usd"] or 0.0) for r in rows)
    total_available = sum(float(r["available_usd"] or 0.0) for r in rows)
    positive_reserves = sum(max(0.0, float(r["available_usd"] or 0.0)) for r in rows)

    deficits = [r for r in rows if float(r["available_usd"] or 0.0) < -0.005]
    op_deficits = [r for r in deficits if int(r["include_in_core_burn"] or 0) == 1]
    deficits.sort(key=lambda r: float(r["available_usd"] or 0.0))
    top_deficits = []
    for idx, r in enumerate(deficits[:10], start=1):
        entry: dict[str, Any] = {
            "category_ref": f"{r['spend_tier']}#{idx}",
            "spend_tier": r["spend_tier"],
            "include_in_core_burn": bool(r["include_in_core_burn"]),
            "carry_in_usd": _r2(r["carry_in_usd"]),
            "budgeted_usd": _r2(r["budgeted_usd"]),
            "activity_usd": _r2(r["activity_usd"]),
            "available_usd": _r2(r["available_usd"]),
            "carryover_flag": int(r["carryover_flag"] or 0),
        }
        if include_account_names:
            entry["category_name"] = r["category_name"]
            entry["group_name"] = r["group_name"]
        top_deficits.append(entry)

    return {
        "month": anchor_month,
        "total_carry_in_usd": _r2(total_carry_in),
        "total_budgeted_usd": _r2(total_budgeted),
        "total_activity_usd": _r2(total_activity),
        "total_available_usd": _r2(total_available),
        "positive_rollover_reserves_usd": _r2(positive_reserves),
        "deficit_category_count": len(deficits),
        "deficit_total_usd": _r2(abs(sum(float(r["available_usd"] or 0.0) for r in deficits))),
        "operational_deficit_category_count": len(op_deficits),
        "operational_deficit_total_usd": _r2(abs(sum(float(r["available_usd"] or 0.0) for r in op_deficits))),
        "top_deficits": top_deficits,
    }


def _compute_cashflow(
    conn: sqlite3.Connection,
    enriched: bool,
    anchor_date: int,
    profile: dict[str, Any],
    earners: list[dict[str, Any]],
) -> dict[str, Any]:
    start_90d = _shift_int_date(anchor_date, -89)
    start_365d = _shift_int_date(anchor_date, -364)

    if enriched:
        # 90-day income by effective earner owner:
        # 1) Gracefully includes tombstoned categories referenced by active transactions via LEFT JOIN meta_categories
        # 2) When income is in a joint category ("Income"), falls back to receiving account owner (meta_accounts.owner)
        inc_rows = conn.execute(
            """
            SELECT
              LOWER(
                CASE
                  WHEN LOWER(COALESCE(mc.owner, 'joint')) != 'joint' THEN mc.owner
                  WHEN c.name LIKE '%[J]%' THEN 'j'
                  WHEN c.name LIKE '%[P]%' THEN 'p'
                  WHEN LOWER(COALESCE(ma.owner, 'joint')) != 'joint' THEN ma.owner
                  ELSE 'joint'
                END
              ) AS owner,
              SUM(t.amount) / 100.0 AS total_usd
            FROM transactions t
            JOIN accounts a ON t.acct = a.id
            JOIN categories c ON t.category = c.id
            LEFT JOIN meta_accounts ma ON ma.account_id = t.acct
            LEFT JOIN meta_categories mc ON t.category = mc.category_id
            LEFT JOIN payees p ON t.description = p.id
            WHERE COALESCE(t.tombstone, 0) = 0
              AND COALESCE(a.tombstone, 0) = 0
              AND COALESCE(a.offbudget, 0) = 0
              AND (t.isParent IS NULL OR t.isParent = 0)
              AND t.transferred_id IS NULL
              AND (p.transfer_acct IS NULL OR p.transfer_acct = '')
              AND COALESCE(mc.is_income, c.is_income, 0) = 1
              AND COALESCE(c.name, '') != 'Starting Balances'
              AND t.date >= ? AND t.date <= ?
            GROUP BY 1
            """,
            (start_90d, anchor_date),
        ).fetchall()

        # 90-day net expense by category (netting refunds!)
        exp_90_rows = conn.execute(
            """
            SELECT
              mc.category_id,
              mc.spend_tier,
              LOWER(COALESCE(mc.owner, 'joint')) AS owner,
              mc.austerity_keep_pct,
              mc.amortize_months,
              mc.include_in_core_burn,
              -SUM(t.amount) / 100.0 AS net_spend_usd
            FROM transactions t
            JOIN accounts a ON t.acct = a.id
            JOIN meta_categories mc ON t.category = mc.category_id
            LEFT JOIN payees p ON t.description = p.id
            WHERE COALESCE(t.tombstone, 0) = 0
              AND COALESCE(a.tombstone, 0) = 0
              AND COALESCE(a.offbudget, 0) = 0
              AND (t.isParent IS NULL OR t.isParent = 0)
              AND t.transferred_id IS NULL
              AND (p.transfer_acct IS NULL OR p.transfer_acct = '')
              AND mc.is_income = 0
              AND mc.spend_tier NOT IN ('savings_transfer', 'ignore')
              AND t.date >= ? AND t.date <= ?
            GROUP BY mc.category_id, mc.spend_tier, mc.owner, mc.austerity_keep_pct,
                     mc.amortize_months, mc.include_in_core_burn
            """,
            (start_90d, anchor_date),
        ).fetchall()

        # 365-day net expense by category (for TTM core & CapEx amortization)
        exp_365_rows = conn.execute(
            """
            SELECT
              mc.category_id,
              mc.spend_tier,
              mc.amortize_months,
              mc.include_in_core_burn,
              -SUM(t.amount) / 100.0 AS net_spend_usd
            FROM transactions t
            JOIN accounts a ON t.acct = a.id
            JOIN meta_categories mc ON t.category = mc.category_id
            LEFT JOIN payees p ON t.description = p.id
            WHERE COALESCE(t.tombstone, 0) = 0
              AND COALESCE(a.tombstone, 0) = 0
              AND COALESCE(a.offbudget, 0) = 0
              AND (t.isParent IS NULL OR t.isParent = 0)
              AND t.transferred_id IS NULL
              AND (p.transfer_acct IS NULL OR p.transfer_acct = '')
              AND mc.is_income = 0
              AND mc.spend_tier NOT IN ('savings_transfer', 'ignore')
              AND t.date >= ? AND t.date <= ?
            GROUP BY mc.category_id, mc.spend_tier, mc.amortize_months, mc.include_in_core_burn
            """,
            (start_365d, anchor_date),
        ).fetchall()
    else:
        inc_rows = conn.execute(
            """
            SELECT
              CASE
                WHEN c.name LIKE '%[J]%' THEN 'j'
                WHEN c.name LIKE '%[P]%' THEN 'p'
                ELSE 'joint'
              END AS owner,
              SUM(t.amount) / 100.0 AS total_usd
            FROM transactions t
            JOIN accounts a ON t.acct = a.id
            JOIN categories c ON t.category = c.id
            LEFT JOIN payees p ON t.description = p.id
            WHERE COALESCE(t.tombstone, 0) = 0
              AND COALESCE(a.tombstone, 0) = 0
              AND COALESCE(a.offbudget, 0) = 0
              AND (t.isParent IS NULL OR t.isParent = 0)
              AND t.transferred_id IS NULL
              AND (p.transfer_acct IS NULL OR p.transfer_acct = '')
              AND COALESCE(c.is_income, 0) = 1
              AND t.date >= ? AND t.date <= ?
            GROUP BY 1
            """,
            (start_90d, anchor_date),
        ).fetchall()

        exp_90_rows = conn.execute(
            """
            SELECT
              c.id AS category_id,
              CASE
                WHEN LOWER(COALESCE(g.name, '')) LIKE '%one-time%' THEN 'capex_amortized'
                ELSE 'need_variable'
              END AS spend_tier,
              'joint' AS owner,
              CASE
                WHEN LOWER(COALESCE(g.name, '')) LIKE '%one-time%' THEN 0.0
                WHEN LOWER(COALESCE(g.name, '')) LIKE '%fun%' THEN 25.0
                ELSE 85.0
              END AS austerity_keep_pct,
              CASE
                WHEN LOWER(COALESCE(g.name, '')) LIKE '%one-time%' THEN 60
                ELSE NULL
              END AS amortize_months,
              CASE
                WHEN LOWER(COALESCE(g.name, '')) LIKE '%one-time%' THEN 0
                ELSE 1
              END AS include_in_core_burn,
              -SUM(t.amount) / 100.0 AS net_spend_usd
            FROM transactions t
            JOIN accounts a ON t.acct = a.id
            JOIN categories c ON t.category = c.id
            LEFT JOIN category_groups g ON c.cat_group = g.id
            LEFT JOIN payees p ON t.description = p.id
            WHERE COALESCE(t.tombstone, 0) = 0
              AND COALESCE(a.tombstone, 0) = 0
              AND COALESCE(a.offbudget, 0) = 0
              AND (t.isParent IS NULL OR t.isParent = 0)
              AND t.transferred_id IS NULL
              AND (p.transfer_acct IS NULL OR p.transfer_acct = '')
              AND COALESCE(c.is_income, 0) = 0
              AND LOWER(COALESCE(g.name, '')) NOT LIKE '%investment%'
              AND LOWER(COALESCE(g.name, '')) NOT LIKE '%saving%'
              AND t.date >= ? AND t.date <= ?
            GROUP BY c.id
            """,
            (start_90d, anchor_date),
        ).fetchall()

        exp_365_rows = conn.execute(
            """
            SELECT
              c.id AS category_id,
              CASE
                WHEN LOWER(COALESCE(g.name, '')) LIKE '%one-time%' THEN 'capex_amortized'
                ELSE 'need_variable'
              END AS spend_tier,
              CASE
                WHEN LOWER(COALESCE(g.name, '')) LIKE '%one-time%' THEN 60
                ELSE NULL
              END AS amortize_months,
              CASE
                WHEN LOWER(COALESCE(g.name, '')) LIKE '%one-time%' THEN 0
                ELSE 1
              END AS include_in_core_burn,
              -SUM(t.amount) / 100.0 AS net_spend_usd
            FROM transactions t
            JOIN accounts a ON t.acct = a.id
            JOIN categories c ON t.category = c.id
            LEFT JOIN category_groups g ON c.cat_group = g.id
            LEFT JOIN payees p ON t.description = p.id
            WHERE COALESCE(t.tombstone, 0) = 0
              AND COALESCE(a.tombstone, 0) = 0
              AND COALESCE(a.offbudget, 0) = 0
              AND (t.isParent IS NULL OR t.isParent = 0)
              AND t.transferred_id IS NULL
              AND (p.transfer_acct IS NULL OR p.transfer_acct = '')
              AND COALESCE(c.is_income, 0) = 0
              AND LOWER(COALESCE(g.name, '')) NOT LIKE '%investment%'
              AND LOWER(COALESCE(g.name, '')) NOT LIKE '%saving%'
              AND t.date >= ? AND t.date <= ?
            GROUP BY c.id
            """,
            (start_365d, anchor_date),
        ).fetchall()

    income_by_owner: dict[str, float] = {"j": 0.0, "p": 0.0, "joint": 0.0}
    for r in inc_rows:
        own = str(r["owner"]).lower()
        income_by_owner[own] = income_by_owner.get(own, 0.0) + float(r["total_usd"] or 0.0) / 3.0
    monthly_net_income = sum(income_by_owner.values())

    monthly_core_burn = 0.0
    monthly_austerity_burn = 0.0
    spend_by_tier_90d_monthly: dict[str, float] = {}
    for r in exp_90_rows:
        net_m = float(r["net_spend_usd"] or 0.0) / 3.0
        tier = str(r["spend_tier"])
        spend_by_tier_90d_monthly[tier] = spend_by_tier_90d_monthly.get(tier, 0.0) + net_m
        if int(r["include_in_core_burn"] or 0) == 1:
            monthly_core_burn += net_m
            keep_pct = float(r["austerity_keep_pct"] if r["austerity_keep_pct"] is not None else 100.0)
            monthly_austerity_burn += net_m * (keep_pct / 100.0)

    ttm_core_spend = 0.0
    monthly_amortized_capex = 0.0
    for r in exp_365_rows:
        net_y = float(r["net_spend_usd"] or 0.0)
        if int(r["include_in_core_burn"] or 0) == 1:
            ttm_core_spend += net_y
        if str(r["spend_tier"]) == "capex_amortized" and net_y > 0:
            months = int(r["amortize_months"] or 60)
            monthly_amortized_capex += net_y / max(1, months)

    monthly_core_burn = max(0.0, monthly_core_burn)
    monthly_austerity_burn = max(0.0, monthly_austerity_burn)
    monthly_cobra = float(profile["monthly_cobra_usd"])
    monthly_austerity_plus_cobra = monthly_austerity_burn + monthly_cobra
    monthly_all_in_burn = monthly_core_burn + monthly_amortized_capex

    # Pre-tax payroll savings from meta_household_earners
    pretax_401k = sum(float(e["monthly_pretax_401k_usd"] or 0.0) for e in earners)
    employer_match = sum(float(e["monthly_employer_match_usd"] or 0.0) for e in earners)
    pretax_hsa = sum(float(e["monthly_hsa_contrib_usd"] or 0.0) for e in earners)
    monthly_pretax_savings = pretax_401k + employer_match + pretax_hsa

    monthly_fcf = monthly_net_income - monthly_all_in_burn
    net_savings_rate = (
        ((monthly_net_income - monthly_core_burn) / monthly_net_income) * 100.0
        if monthly_net_income > 0
        else 0.0
    )
    true_denom = monthly_net_income + monthly_pretax_savings
    true_num = (monthly_net_income - monthly_core_burn) + monthly_pretax_savings
    true_savings_rate = (true_num / true_denom) * 100.0 if true_denom > 0 else 0.0

    return {
        "anchor_date": anchor_date,
        "window_90d_start": start_90d,
        "window_365d_start": start_365d,
        "monthly_net_income_usd": _r2(monthly_net_income),
        "monthly_income_by_owner_usd": {k: _r2(v) for k, v in income_by_owner.items()},
        "monthly_pretax_401k_usd": _r2(pretax_401k),
        "monthly_employer_match_usd": _r2(employer_match),
        "monthly_pretax_hsa_usd": _r2(pretax_hsa),
        "monthly_pretax_savings_total_usd": _r2(monthly_pretax_savings),
        "monthly_core_burn_usd": _r2(monthly_core_burn),
        "monthly_austerity_burn_usd": _r2(monthly_austerity_burn),
        "monthly_cobra_usd": _r2(monthly_cobra),
        "monthly_austerity_plus_cobra_usd": _r2(monthly_austerity_plus_cobra),
        "monthly_amortized_capex_usd": _r2(monthly_amortized_capex),
        "monthly_all_in_burn_usd": _r2(monthly_all_in_burn),
        "ttm_core_spend_usd": _r2(ttm_core_spend),
        "ttm_all_in_spend_usd": _r2(ttm_core_spend + monthly_amortized_capex * 12.0),
        "monthly_free_cash_flow_usd": _r2(monthly_fcf),
        "net_savings_rate_pct": _r1(net_savings_rate),
        "true_savings_rate_pct": _r1(true_savings_rate),
        "monthly_spend_by_tier_usd": {k: _r2(v) for k, v in sorted(spend_by_tier_90d_monthly.items())},
    }


def _extract_debt_inventory(
    conn: sqlite3.Connection,
    enriched: bool,
    accounts: list[dict[str, Any]],
    profile: dict[str, Any],
    include_account_names: bool,
) -> dict[str, Any]:
    hurdle_apr = float(profile["high_apr_debt_hurdle_pct"])
    marg_tax = (float(profile["marginal_fed_tax_pct"]) + float(profile["marginal_state_tax_pct"])) / 100.0
    ref_by_id = {a["account_id"]: a["account_ref"] for a in accounts}

    debts: list[dict[str, Any]] = []
    if enriched:
        rows = conn.execute("SELECT * FROM v_debt_inventory").fetchall()
        for idx, r in enumerate(rows, start=1):
            principal = float(r["principal_usd"] or 0.0)
            apr = float(r["apr_pct"] or 0.0)
            pay_in_full = bool(r["pay_in_full_monthly"])
            tax_ded = bool(r["tax_deductible"])
            if pay_in_full:
                eff_apr = 0.0
                action = "FLOAT_TRANSACTOR"
            else:
                eff_apr = apr * (1.0 - marg_tax) if tax_ded else apr
                action = "PAY_OFF_PRIORITY" if eff_apr >= hurdle_apr else "MIN_PAY_INVEST_SURPLUS"
            monthly_interest = 0.0 if pay_in_full else principal * (apr / 100.0) / 12.0
            annual_interest = 0.0 if pay_in_full else principal * (apr / 100.0)
            item: dict[str, Any] = {
                "account_ref": ref_by_id.get(str(r["account_id"]), f"debt#{idx}"),
                "owner": str(r["owner"]).lower(),
                "account_type": str(r["account_type"]),
                "liquidity_tier": str(r["liquidity_tier"]),
                "principal_usd": _r2(principal),
                "apr_pct": _r3(apr),
                "effective_apr_pct": _r3(eff_apr),
                "rate_type": str(r["rate_type"]),
                "min_payment_usd": _r2(r["min_payment_usd"]),
                "months_to_maturity": r["months_to_maturity"],
                "tax_deductible": tax_ded,
                "pay_in_full_monthly": pay_in_full,
                "monthly_interest_burn_usd": _r2(monthly_interest),
                "annual_interest_burn_usd": _r2(annual_interest),
                "hurdle_spread_pct": _r3(eff_apr - hurdle_apr),
                "vs_hurdle_action": action,
            }
            if include_account_names:
                item["account_name"] = str(r["account_name"])
            debts.append(item)
    else:
        for a in accounts:
            if a["side"] != "liability":
                continue
            principal = abs(float(a["balance_usd"]))
            pay_in_full = a["liquidity_tier"] == "L0_revolving_float"
            item = {
                "account_ref": a["account_ref"],
                "owner": a["owner"],
                "account_type": a["account_type"],
                "liquidity_tier": a["liquidity_tier"],
                "principal_usd": _r2(principal),
                "apr_pct": None,
                "effective_apr_pct": None,
                "rate_type": "unknown",
                "min_payment_usd": None,
                "months_to_maturity": None,
                "tax_deductible": False,
                "pay_in_full_monthly": pay_in_full,
                "monthly_interest_burn_usd": 0.0,
                "annual_interest_burn_usd": 0.0,
                "hurdle_spread_pct": None,
                "vs_hurdle_action": "FLOAT_TRANSACTOR" if pay_in_full else "APR_DATA_GAP",
            }
            if include_account_names:
                item["account_name"] = a["account_name"]
            debts.append(item)

    debts.sort(key=lambda d: (d["pay_in_full_monthly"], -(d["effective_apr_pct"] or 0.0), -d["principal_usd"]))

    non_float = [d for d in debts if not d["pay_in_full_monthly"]]
    cc_float = [d for d in debts if d["pay_in_full_monthly"]]
    total_non_float = sum(d["principal_usd"] for d in non_float)
    total_float = sum(d["principal_usd"] for d in cc_float)
    w_apr = (
        sum(d["principal_usd"] * (d["apr_pct"] or 0.0) for d in non_float) / total_non_float
        if total_non_float > 0
        else 0.0
    )
    w_eff_apr = (
        sum(d["principal_usd"] * (d["effective_apr_pct"] or 0.0) for d in non_float) / total_non_float
        if total_non_float > 0
        else 0.0
    )
    high_apr_total = sum(d["principal_usd"] for d in non_float if d["vs_hurdle_action"] == "PAY_OFF_PRIORITY")
    moderate_apr_total = sum(
        d["principal_usd"]
        for d in non_float
        if d["vs_hurdle_action"] == "MIN_PAY_INVEST_SURPLUS"
        and (d["effective_apr_pct"] or 0.0) >= 4.0
    )

    return {
        "hurdle_apr_pct": _r2(hurdle_apr),
        "total_debt_excl_float_usd": _r2(total_non_float),
        "credit_card_float_usd": _r2(total_float),
        "weighted_avg_apr_pct": _r3(w_apr),
        "weighted_avg_effective_apr_pct": _r3(w_eff_apr),
        "total_monthly_min_payment_usd": _r2(sum(d["min_payment_usd"] or 0.0 for d in non_float)),
        "total_monthly_interest_burn_usd": _r2(sum(d["monthly_interest_burn_usd"] for d in non_float)),
        "total_annual_interest_burn_usd": _r2(sum(d["annual_interest_burn_usd"] for d in non_float)),
        "high_apr_debt_total_usd": _r2(high_apr_total),
        "moderate_apr_debt_total_usd": _r2(moderate_apr_total),
        "debts": debts,
    }


def _extract_sector_exposure(
    conn: sqlite3.Connection,
    enriched: bool,
    accounts: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, dict[str, float]]]:
    """Returns (sector_summary_list, account_id -> {sector: weight})."""
    acct_sector_weights: dict[str, dict[str, float]] = {}
    if enriched:
        sec_rows = conn.execute("SELECT * FROM v_sector_exposure").fetchall()
        summary = [
            {
                "sector": str(r["sector"]),
                "exposure_usd": _r2(r["exposure_usd"]),
                "pct_of_investable": _r1(r["pct_of_investable"]),
                "correlated_earners": r["correlated_earners"],
            }
            for r in sec_rows
        ]
        w_rows = conn.execute(
            "SELECT account_id, sector, weight FROM meta_account_sectors"
        ).fetchall()
        for w in w_rows:
            acct_sector_weights.setdefault(str(w["account_id"]), {})[str(w["sector"])] = float(
                w["weight"]
            )
        return summary, acct_sector_weights

    # Fallback: group open assets under cash or other
    totals: dict[str, float] = {}
    for a in accounts:
        if a["side"] != "asset":
            continue
        sec = "cash" if a["liquidity_tier"] in ("T0_instant", "T1_near_cash") else "other"
        acct_sector_weights[a["account_id"]] = {sec: 1.0}
        totals[sec] = totals.get(sec, 0.0) + max(0.0, a["balance_usd"])
    total_assets = sum(totals.values())
    summary = [
        {
            "sector": sec,
            "exposure_usd": _r2(val),
            "pct_of_investable": _r1((val / total_assets) * 100.0) if total_assets > 0 else 0.0,
            "correlated_earners": None,
        }
        for sec, val in sorted(totals.items(), key=lambda kv: -kv[1])
    ]
    return summary, acct_sector_weights


def _compute_runway_and_stress(
    accounts: list[dict[str, Any]],
    cashflow: dict[str, Any],
    sector_summary: list[dict[str, Any]],
    acct_sector_weights: dict[str, dict[str, float]],
    profile: dict[str, Any],
    earners: list[dict[str, Any]],
    deployable_runway_cash: float,
    total_nw: float,
    after_tax_fin_nw: float,
    investable_gross: float,
) -> dict[str, Any]:
    inc_j = float(cashflow["monthly_income_by_owner_usd"].get("j", 0.0))
    inc_p = float(cashflow["monthly_income_by_owner_usd"].get("p", 0.0))
    inc_joint = float(cashflow["monthly_income_by_owner_usd"].get("joint", 0.0))
    inc_total = inc_j + inc_p + inc_joint

    income_modes = {
        "dual_income": inc_total,
        "j_stops_p_working": inc_p + inc_joint,
        "p_stops_j_working": inc_j + inc_joint,
        "both_stop": inc_joint,
    }
    burn_modes = {
        "normal_core_burn": float(cashflow["monthly_core_burn_usd"]),
        "austerity_plus_cobra": float(cashflow["monthly_austerity_plus_cobra_usd"]),
    }

    job_loss_matrix: dict[str, dict[str, Any]] = {}
    for mode_key, rem_inc in income_modes.items():
        job_loss_matrix[mode_key] = {}
        for burn_key, burn in burn_modes.items():
            deficit = max(0.0, burn - rem_inc)
            surplus = max(0.0, rem_inc - burn)
            if deficit <= 0.01:
                runway_mo: float | None = None
                status = "SURPLUS_SELF_SUSTAINING"
            else:
                runway_mo = _r1(max(0.0, deployable_runway_cash) / deficit)
                if runway_mo >= profile["emergency_fund_target_months"]:
                    status = "SAFE"
                elif runway_mo >= 3.0:
                    status = "CAUTION"
                else:
                    status = "CRITICAL"
            job_loss_matrix[mode_key][burn_key] = {
                "remaining_monthly_income_usd": _r2(rem_inc),
                "monthly_burn_usd": _r2(burn),
                "net_monthly_deficit_usd": _r2(deficit),
                "net_monthly_surplus_usd": _r2(surplus),
                "runway_months": runway_mo,
                "status": status,
            }

    # Liquidity waterfall survival under Both Stop + Austerity + COBRA
    survival_burn = max(1.0, burn_modes["austerity_plus_cobra"])
    t0_net = (
        sum(a["balance_usd"] for a in accounts if a["liquidity_tier"] == "T0_instant")
        + sum(a["balance_usd"] for a in accounts if a["liquidity_tier"] == "L0_revolving_float")
    )
    t1 = sum(a["balance_usd"] for a in accounts if a["liquidity_tier"] == "T1_near_cash")
    t2_gross = sum(a["balance_usd"] for a in accounts if a["liquidity_tier"] == "T2_taxable_liquid")
    # Conservative stress on T2: -30% drawdown and LTCG tax on 50% assumed embedded gain (or cost_basis_override)
    t2_stressed_after_tax = 0.0
    ltcg_rate = float(profile["ltcg_tax_pct"]) / 100.0
    for a in accounts:
        if a["liquidity_tier"] != "T2_taxable_liquid":
            continue
        stressed_val = max(0.0, a["balance_usd"] * 0.70)
        basis = (
            a["cost_basis_override_usd"]
            if a["cost_basis_override_usd"] is not None
            else a["balance_usd"] * 0.75
        )
        taxable_gain = max(0.0, stressed_val - basis)
        t2_stressed_after_tax += stressed_val - (taxable_gain * ltcg_rate)
    t3_penalty_free = sum(
        a["after_tax_balance_usd"]
        for a in accounts
        if a["liquidity_tier"] == "T3_penalty_accessible" and a["early_withdrawal_penalty_pct"] == 0.0
    )

    waterfall = [
        {
            "stage": "1_T0_instant_net_of_float",
            "available_usd": _r2(max(0.0, t0_net)),
            "months_covered": _r1(max(0.0, t0_net) / survival_burn),
        },
        {
            "stage": "2_T1_near_cash",
            "available_usd": _r2(max(0.0, t1)),
            "months_covered": _r1(max(0.0, t1) / survival_burn),
        },
        {
            "stage": "3_T2_taxable_stressed_30pct_after_ltcg",
            "available_usd": _r2(max(0.0, t2_stressed_after_tax)),
            "months_covered": _r1(max(0.0, t2_stressed_after_tax) / survival_burn),
            "unstressed_gross_usd": _r2(t2_gross),
        },
        {
            "stage": "4_T3_penalty_free_accessible",
            "available_usd": _r2(max(0.0, t3_penalty_free)),
            "months_covered": _r1(max(0.0, t3_penalty_free) / survival_burn),
        },
    ]
    cum_mo = 0.0
    for stage in waterfall:
        cum_mo += stage["months_covered"]
        stage["cumulative_months"] = _r1(cum_mo)

    # Market & sector drawdown scenarios
    re_gross = sum(
        a["balance_usd"]
        for a in accounts
        if a["side"] == "asset" and a["asset_class"] == "real_estate"
    )
    mortgage_bal = sum(
        abs(a["balance_usd"])
        for a in accounts
        if a["side"] == "liability" and a["account_type"] == "mortgage"
    )
    baseline_ltv = (mortgage_bal / re_gross) * 100.0 if re_gross > 0 else None

    # Find highest correlated earner sector
    correlated_earner_sector = None
    max_corr_exp = -1.0
    for s in sector_summary:
        if s.get("correlated_earners") and s["exposure_usd"] > max_corr_exp:
            max_corr_exp = s["exposure_usd"]
            correlated_earner_sector = {
                "sector": s["sector"],
                "exposure_usd": s["exposure_usd"],
                "earners": s["correlated_earners"],
            }

    market_scenarios: dict[str, Any] = {}
    for sc_key, sc_def in STRESS_SCENARIOS.items():
        shocks: dict[str, float] = sc_def["sector_shocks"]
        total_delta = 0.0
        after_tax_fin_delta = 0.0
        investable_delta = 0.0
        re_delta = 0.0

        for a in accounts:
            if a["side"] != "asset" or a["balance_usd"] <= 0:
                continue
            weights = acct_sector_weights.get(a["account_id"], {"other": 1.0})
            weighted_shock = sum(weights.get(sec, 0.0) * shock for sec, shock in shocks.items())
            d_gross = a["balance_usd"] * weighted_shock
            d_after_tax = a["after_tax_balance_usd"] * weighted_shock
            total_delta += d_gross
            if a["asset_class"] != "vehicle":
                after_tax_fin_delta += d_after_tax
            if a["include_in_fire_portfolio"]:
                investable_delta += d_gross
            if a["asset_class"] == "real_estate":
                re_delta += d_gross

        stressed_re = re_gross + re_delta
        stressed_ltv = (mortgage_bal / stressed_re) * 100.0 if stressed_re > 0 else None

        market_scenarios[sc_key] = {
            "label": sc_def["label"],
            "total_nw_drawdown_usd": _r2(total_delta),
            "post_shock_total_nw_usd": _r2(total_nw + total_delta),
            "after_tax_financial_nw_drawdown_usd": _r2(after_tax_fin_delta),
            "post_shock_after_tax_financial_nw_usd": _r2(after_tax_fin_nw + after_tax_fin_delta),
            "investable_drawdown_usd": _r2(investable_delta),
            "investable_drawdown_pct": _r1(
                (investable_delta / investable_gross) * 100.0 if investable_gross > 0 else 0.0
            ),
            "post_shock_investable_usd": _r2(investable_gross + investable_delta),
            "baseline_home_ltv_pct": _r1(baseline_ltv) if baseline_ltv is not None else None,
            "stressed_home_ltv_pct": _r1(stressed_ltv) if stressed_ltv is not None else None,
        }

    return {
        "job_loss_matrix": job_loss_matrix,
        "liquidity_waterfall_both_stop_austerity": waterfall,
        "market_drawdown_scenarios": market_scenarios,
        "double_jeopardy_top_correlation": correlated_earner_sector,
        "earner_industries": [
            {"owner_key": e["owner_key"], "industry_sector": e["industry_sector"]} for e in earners
        ],
    }


def _compute_foo_allocation(
    accounts: list[dict[str, Any]],
    cashflow: dict[str, Any],
    debt_inventory: dict[str, Any],
    profile: dict[str, Any],
    earners: list[dict[str, Any]],
    deployable_runway_cash: float,
) -> dict[str, Any]:
    monthly_fcf = float(cashflow["monthly_free_cash_flow_usd"])
    remaining_fcf = max(0.0, monthly_fcf)
    rungs: list[dict[str, Any]] = []

    # Rung 1: T0 checking buffer (>= 1 mo core burn net of CC float)
    t0_net = (
        sum(a["balance_usd"] for a in accounts if a["liquidity_tier"] == "T0_instant")
        + sum(a["balance_usd"] for a in accounts if a["liquidity_tier"] == "L0_revolving_float")
    )
    t0_target = float(cashflow["monthly_core_burn_usd"])
    t0_gap = max(0.0, t0_target - t0_net)
    alloc_1 = min(remaining_fcf, t0_gap)
    remaining_fcf -= alloc_1
    rungs.append(
        {
            "rung": 1,
            "name": "t0_checking_and_deductible_buffer",
            "status": "FUNDED" if t0_gap <= 0.01 else "GAP",
            "current_usd": _r2(t0_net),
            "target_usd": _r2(t0_target),
            "gap_usd": _r2(t0_gap),
            "suggested_monthly_allocation_usd": _r2(alloc_1),
        }
    )

    # Rung 2: Employer 401k match (payroll check)
    match_data_missing = any(
        e["employer_401k_match_pct"] > 0 and e["monthly_employer_match_usd"] is None for e in earners
    )
    all_match_unset = all(e["monthly_employer_match_usd"] is None for e in earners)
    rungs.append(
        {
            "rung": 2,
            "name": "employer_401k_match",
            "status": "DATA_GAP" if (match_data_missing or all_match_unset) else "VERIFY_PAYROLL",
            "current_monthly_match_usd": _r2(cashflow["monthly_employer_match_usd"]),
            "gap_usd": None,
            "suggested_monthly_allocation_usd": 0.0,
            "note": "Funded via payroll deferral before net take-home; verify 100% employer match capture.",
        }
    )

    # Rung 3: High-APR Debt Elimination (effective APR >= hurdle)
    high_apr_gap = float(debt_inventory["high_apr_debt_total_usd"])
    alloc_3 = min(remaining_fcf, high_apr_gap)
    remaining_fcf -= alloc_3
    rungs.append(
        {
            "rung": 3,
            "name": "high_apr_debt_avalanche",
            "hurdle_apr_pct": debt_inventory["hurdle_apr_pct"],
            "status": "FUNDED" if high_apr_gap <= 0.01 else "PRIORITY_PAYOFF",
            "gap_usd": _r2(high_apr_gap),
            "suggested_monthly_allocation_usd": _r2(alloc_3),
        }
    )

    # Rung 4: Calibrated Emergency Fund (T0+T1 net of CC float)
    ef_target = max(
        float(profile["emergency_fund_floor_usd"]),
        float(profile["emergency_fund_target_months"]) * float(cashflow["monthly_austerity_plus_cobra_usd"]),
    )
    ef_gap = max(0.0, ef_target - deployable_runway_cash)
    alloc_4 = min(remaining_fcf, ef_gap)
    remaining_fcf -= alloc_4
    rungs.append(
        {
            "rung": 4,
            "name": "calibrated_emergency_fund",
            "status": "FUNDED" if ef_gap <= 0.01 else "GAP",
            "current_usd": _r2(deployable_runway_cash),
            "target_usd": _r2(ef_target),
            "gap_usd": _r2(ef_gap),
            "suggested_monthly_allocation_usd": _r2(alloc_4),
        }
    )

    # Rung 5: Tax-Advantaged Maximization (HSA -> Roth IRA -> Remaining 401k)
    hsa_eligible_any = any(e["hsa_eligible"] for e in earners)
    hsa_annual_cur = sum(float(e["monthly_hsa_contrib_usd"] or 0.0) * 12.0 for e in earners)
    hsa_annual_gap = max(0.0, float(profile["hsa_family_limit_usd"]) - hsa_annual_cur) if hsa_eligible_any else 0.0
    hsa_monthly_gap = hsa_annual_gap / 12.0

    ira_annual_cap = float(profile["ira_annual_limit_usd"]) * max(1, len(earners))
    ira_monthly_target = ira_annual_cap / 12.0

    k401_annual_gap = 0.0
    k401_known = any(e["monthly_pretax_401k_usd"] is not None for e in earners)
    if k401_known:
        for e in earners:
            cur_y = float(e["monthly_pretax_401k_usd"] or 0.0) * 12.0
            k401_annual_gap += max(0.0, float(e["annual_401k_limit_usd"]) - cur_y)
    k401_monthly_gap = k401_annual_gap / 12.0

    tax_adv_monthly_need = hsa_monthly_gap + ira_monthly_target + k401_monthly_gap
    alloc_5 = min(remaining_fcf, tax_adv_monthly_need)
    remaining_fcf -= alloc_5
    rungs.append(
        {
            "rung": 5,
            "name": "tax_advantaged_maximization",
            "status": "ACTIVE_ROUTING" if tax_adv_monthly_need > 0 else "MAXED",
            "hsa_monthly_gap_usd": _r2(hsa_monthly_gap),
            "ira_monthly_target_usd": _r2(ira_monthly_target),
            "k401_monthly_gap_usd": _r2(k401_monthly_gap) if k401_known else None,
            "suggested_monthly_allocation_usd": _r2(alloc_5),
            "cpa_verification_note": "Verify MAGI limits and Form 8606 pro-rata rule before Backdoor Roth IRA.",
        }
    )

    # Rung 6: Moderate-APR debt (4% <= eff_apr < hurdle)
    mod_debt = float(debt_inventory["moderate_apr_debt_total_usd"])
    rungs.append(
        {
            "rung": 6,
            "name": "moderate_apr_debt_vs_invest",
            "status": "EVALUATE" if mod_debt > 0 else "NONE",
            "moderate_apr_debt_usd": _r2(mod_debt),
            "suggested_monthly_allocation_usd": 0.0,
            "note": "Compare after-tax debt APR vs risk-adjusted expected taxable return.",
        }
    )

    # Rung 7: Taxable Brokerage Penalty-Free FIRE Bridge & Targeted Goals
    alloc_7 = remaining_fcf
    remaining_fcf = 0.0
    rungs.append(
        {
            "rung": 7,
            "name": "taxable_bridge_and_goals",
            "status": "ACTIVE_ROUTING" if alloc_7 > 0 else "DEFERRED_TO_HIGHER_RUNGS",
            "suggested_monthly_allocation_usd": _r2(alloc_7),
        }
    )

    return {
        "monthly_free_cash_flow_usd": _r2(monthly_fcf),
        "rungs": rungs,
    }


def _simulate_mortgage_side_fund_eta(
    starting_side_fund: float,
    monthly_side_fund_add: float,
    mtg_bal: float,
    mtg_apr_pct: float,
    mtg_min_pmt: float,
    real_return: float,
    max_years: int = 30,
) -> int | None:
    """Return integer years until taxable/cash side-fund >= remaining mortgage balance."""
    if mtg_bal <= 1.0:
        return 0
    side = max(0.0, starting_side_fund)
    rem = max(0.0, mtg_bal)
    if side >= rem:
        return 0
    for yr in range(1, max_years + 1):
        side = side * (1.0 + real_return) + (max(0.0, monthly_side_fund_add) * 12.0)
        rem = max(0.0, rem * (1.0 + (mtg_apr_pct / 100.0)) - (mtg_min_pmt * 12.0))
        if side >= rem:
            return yr
    return None


def _compute_life_strategy_lenses(
    conn: sqlite3.Connection,
    enriched: bool,
    anchor_date: int,
    accounts: list[dict[str, Any]],
    cashflow: dict[str, Any],
    debt_inventory: dict[str, Any],
    profile: dict[str, Any],
    earners: list[dict[str, Any]],
    deployable_runway_cash: float,
    investable_after_tax: float,
) -> dict[str, Any]:
    """Compute age-aware Coast-FIRE, Experience Bucket utilization, Mortgage Side-Fund ETA, and 4-Lens comparison."""
    current_age = int(profile.get("current_age", DEFAULT_CURRENT_AGE))
    spouse_age = int(profile.get("spouse_age", DEFAULT_SPOUSE_AGE))
    target_ret_age = int(profile.get("target_retirement_age", DEFAULT_TARGET_RETIREMENT_AGE))
    primary_lens = str(profile.get("primary_planning_lens", DEFAULT_PRIMARY_PLANNING_LENS))
    exp_budget_yr = max(1.0, float(profile.get("annual_experience_budget_usd", DEFAULT_ANNUAL_EXPERIENCE_BUDGET_USD)))
    exp_budget_mo = exp_budget_yr / 12.0

    explicit_ret_spend = profile.get("target_retirement_annual_spend_usd")
    fire_core_annual = profile.get("fire_core_annual_usd")
    if explicit_ret_spend is not None and float(explicit_ret_spend) > 0:
        eff_ret_spend = float(explicit_ret_spend)
    elif fire_core_annual is not None and float(fire_core_annual) > 0:
        eff_ret_spend = float(fire_core_annual)
    elif float(cashflow["monthly_core_burn_usd"]) > 0:
        eff_ret_spend = max(24000.0, float(cashflow["monthly_core_burn_usd"]) * 12.0)
    else:
        eff_ret_spend = 65000.0

    r_real = float(profile.get("fire_default_real_return_pct", 6.0)) / 100.0
    swr = max(0.01, float(profile.get("fire_default_swr_pct", 4.0)) / 100.0)
    fire_target = eff_ret_spend / swr
    payday_ret_mo = float(cashflow["monthly_pretax_savings_total_usd"])

    def _coast_for_age(age: int) -> dict[str, Any]:
        yrs = max(0, age - current_age)
        fac = (1.0 + r_real) ** yrs
        coast_needed = fire_target / fac
        surplus = investable_after_tax - coast_needed
        readiness = min(200.0, (investable_after_tax / max(1.0, coast_needed)) * 100.0)
        pure_coast_val = investable_after_tax * fac
        five_yr_val = investable_after_tax
        for y in range(yrs):
            five_yr_val = five_yr_val * (1.0 + r_real) + (payday_ret_mo * 12.0 if y < 5 else 0.0)
        return {
            "target_age": age,
            "years_to_target": yrs,
            "fire_target_usd": _r2(fire_target),
            "coast_needed_today_usd": _r2(coast_needed),
            "surplus_or_gap_usd": _r2(surplus),
            "readiness_pct": _r1(readiness),
            "pure_coast_value_at_age_usd": _r2(pure_coast_val),
            "five_yr_payday_baseline_at_age_usd": _r2(five_yr_val),
        }

    coast_target = _coast_for_age(target_ret_age)
    coast_matrix = [_coast_for_age(age) for age in (45, 50, 55, 60, 65)]

    # Annual Experience Bucket YTD Utilization
    ytd_start = int(f"{str(anchor_date)[:4]}0101")
    exp_source = "want_discretionary_fallback"
    ytd_exp_spent = 0.0
    if enriched:
        cnt_row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM meta_categories WHERE spend_tier = 'experience_bucket'"
        ).fetchone()
        has_exp_tier = bool(cnt_row and int(cnt_row["cnt"]) > 0)
        target_tier = "experience_bucket" if has_exp_tier else "want_discretionary"
        exp_source = "experience_bucket" if has_exp_tier else "want_discretionary_fallback"
        exp_row = conn.execute(
            """
            SELECT COALESCE(-SUM(t.amount) / 100.0, 0.0) AS spent_usd
            FROM transactions t
            JOIN accounts a ON t.acct = a.id
            JOIN meta_categories mc ON t.category = mc.category_id
            LEFT JOIN payees p ON t.description = p.id
            WHERE COALESCE(t.tombstone, 0) = 0
              AND COALESCE(a.tombstone, 0) = 0
              AND COALESCE(a.offbudget, 0) = 0
              AND (t.isParent IS NULL OR t.isParent = 0)
              AND t.transferred_id IS NULL
              AND (p.transfer_acct IS NULL OR p.transfer_acct = '')
              AND mc.is_income = 0
              AND mc.spend_tier = ?
              AND t.date >= ? AND t.date <= ?
            """,
            (target_tier, ytd_start, anchor_date),
        ).fetchone()
        ytd_exp_spent = max(0.0, float(exp_row["spent_usd"] or 0.0)) if exp_row else 0.0
    else:
        exp_row = conn.execute(
            """
            SELECT COALESCE(-SUM(t.amount) / 100.0, 0.0) AS spent_usd
            FROM transactions t
            JOIN accounts a ON t.acct = a.id
            JOIN categories c ON t.category = c.id
            LEFT JOIN category_groups g ON c.cat_group = g.id
            LEFT JOIN payees p ON t.description = p.id
            WHERE COALESCE(t.tombstone, 0) = 0
              AND COALESCE(a.tombstone, 0) = 0
              AND COALESCE(a.offbudget, 0) = 0
              AND (t.isParent IS NULL OR t.isParent = 0)
              AND t.transferred_id IS NULL
              AND (p.transfer_acct IS NULL OR p.transfer_acct = '')
              AND COALESCE(c.is_income, 0) = 0
              AND (LOWER(COALESCE(g.name, '')) LIKE '%fun%' OR LOWER(COALESCE(g.name, '')) LIKE '%travel%')
              AND t.date >= ? AND t.date <= ?
            """,
            (ytd_start, anchor_date),
        ).fetchone()
        ytd_exp_spent = max(0.0, float(exp_row["spent_usd"] or 0.0)) if exp_row else 0.0

    exp_util_pct = min(200.0, (ytd_exp_spent / exp_budget_yr) * 100.0)
    if exp_util_pct < 50.0:
        exp_status = "UNDER_LIVING_RISK"
    elif exp_util_pct <= 110.0:
        exp_status = "INTENTIONAL_JOY"
    else:
        exp_status = "OVER_BUDGET"

    # Mortgage Side-Fund & 4-Lens Allocation Comparison
    taxable_brok = sum(
        a["balance_usd"]
        for a in accounts
        if a["side"] == "asset" and a["liquidity_tier"] == "T2_taxable_liquid"
    )
    strict_ef = max(
        float(profile["emergency_fund_floor_usd"]),
        float(profile["emergency_fund_target_months"]) * float(cashflow["monthly_austerity_plus_cobra_usd"]),
    )
    excess_cash = max(
        0.0,
        deployable_runway_cash - float(cashflow["monthly_core_burn_usd"]) - strict_ef,
    )
    starting_side_fund = taxable_brok + excess_cash

    mortgages = [
        d for d in debt_inventory["debts"] if d["account_type"] == "mortgage" and not d["pay_in_full_monthly"]
    ]
    mtg_bal = sum(float(d["principal_usd"]) for d in mortgages)
    mtg_apr = max((float(d["apr_pct"] or 0.0) for d in mortgages), default=0.0)
    mtg_min_pmt = sum(float(d["min_payment_usd"] or 0.0) for d in mortgages)

    fcf_mo = max(0.0, float(cashflow["monthly_free_cash_flow_usd"]))
    ira_cap_mo = (float(profile["ira_annual_limit_usd"]) * max(1, len(earners))) / 12.0
    k401_unused_mo = (
        sum(
            max(0.0, float(e["annual_401k_limit_usd"]) - float(e["monthly_pretax_401k_usd"] or 0.0) * 12.0)
            for e in earners
        )
        / 12.0
    )
    marg_tax_rate = (float(profile["marginal_fed_tax_pct"]) + float(profile["marginal_state_tax_pct"])) / 100.0

    # Lens definitions matching Page 06 (#606 and #608)
    surplus_full_exp = max(0.0, fcf_mo - exp_budget_mo)
    surplus_half_exp = max(0.0, fcf_mo - (exp_budget_mo * 0.50))

    du_extra_tax = min(surplus_full_exp * 0.50, ira_cap_mo + k401_unused_mo)
    du_side_fund = surplus_full_exp - du_extra_tax

    res_extra_tax = min(surplus_half_exp * 0.25, ira_cap_mo)
    res_side_fund = surplus_half_exp * 0.75

    tm_extra_tax = min(surplus_half_exp, ira_cap_mo + k401_unused_mo)
    tm_side_fund = max(0.0, surplus_half_exp - (ira_cap_mo + k401_unused_mo))

    lens_specs = [
        ("dollar_utility", "Dollar-Utility (Primary)", min(fcf_mo, exp_budget_mo), du_extra_tax, du_side_fund, 0.50, (payday_ret_mo + surplus_full_exp) * 12.0),
        ("resilience", "AI-Resilience Fortress", min(fcf_mo, exp_budget_mo * 0.50), res_extra_tax, res_side_fund, 0.0, (payday_ret_mo + surplus_half_exp) * 12.0),
        ("coast_fire", "Coast-FIRE Optionality", min(fcf_mo, exp_budget_mo), 0.0, surplus_full_exp, 0.0, payday_ret_mo * 12.0),
        ("tax_max", "Tax-Efficiency Max", min(fcf_mo, exp_budget_mo * 0.50), tm_extra_tax, tm_side_fund, 0.65, (payday_ret_mo + surplus_half_exp * (1.0 + marg_tax_rate * 0.50)) * 12.0),
    ]

    four_lens_comparison: list[dict[str, Any]] = []
    primary_mtg_eta: int | None = None
    for lens_key, label, exp_alloc, extra_tax, side_mo, pretax_share, annual_add in lens_specs:
        eta_yrs = _simulate_mortgage_side_fund_eta(
            starting_side_fund=starting_side_fund,
            monthly_side_fund_add=side_mo,
            mtg_bal=mtg_bal,
            mtg_apr_pct=mtg_apr,
            mtg_min_pmt=mtg_min_pmt,
            real_return=r_real,
        )
        if lens_key == "dollar_utility":
            primary_mtg_eta = eta_yrs

        bal = investable_after_tax + excess_cash
        snaps: dict[int, float] = {current_age: bal}
        for age in range(current_age, 75):
            if age < target_ret_age:
                bal = max(0.0, bal * (1.0 + r_real) + annual_add)
            else:
                bal = max(0.0, bal * (1.0 + r_real) - eff_ret_spend)
            snaps[age + 1] = bal

        at_target = snaps.get(target_ret_age, bal)
        at_65 = snaps.get(65, bal)
        at_75 = snaps.get(75, bal)
        over_saving = at_75 >= (fire_target * 2.5)

        four_lens_comparison.append(
            {
                "lens_key": lens_key,
                "label": label,
                "is_primary": lens_key == primary_lens,
                "monthly_experience_usd": _r2(exp_alloc),
                "monthly_payday_ret_base_usd": _r2(payday_ret_mo),
                "monthly_extra_tax_adv_usd": _r2(extra_tax),
                "monthly_side_fund_usd": _r2(side_mo),
                "est_annual_tax_alpha_usd": _r2(extra_tax * pretax_share * 12.0 * marg_tax_rate),
                "projected_mtg_payoff_years": eta_yrs,
                "projected_mtg_payoff_age": (current_age + eta_yrs) if eta_yrs is not None else None,
                "projected_wealth_at_target_age_usd": _r2(at_target),
                "projected_wealth_at_65_usd": _r2(at_65),
                "projected_wealth_at_75_usd": _r2(at_75),
                "over_saving_flag": over_saving,
            }
        )

    return {
        "primary_planning_lens": primary_lens,
        "current_age": current_age,
        "spouse_age": spouse_age,
        "target_retirement_age": target_ret_age,
        "target_retirement_annual_spend_usd": _r2(eff_ret_spend),
        "real_return_pct": _r2(r_real * 100.0),
        "swr_pct": _r2(swr * 100.0),
        "coast_fire": {
            "target": coast_target,
            "sensitivity_matrix": coast_matrix,
        },
        "experience_bucket": {
            "source": exp_source,
            "annual_budget_usd": _r2(exp_budget_yr),
            "ytd_spent_usd": _r2(ytd_exp_spent),
            "utilization_pct": _r1(exp_util_pct),
            "status": exp_status,
        },
        "mortgage_side_fund": {
            "starting_side_fund_usd": _r2(starting_side_fund),
            "remaining_mortgage_usd": _r2(mtg_bal),
            "primary_lens_payoff_eta_years": primary_mtg_eta,
            "primary_lens_payoff_age": (current_age + primary_mtg_eta) if primary_mtg_eta is not None else None,
        },
        "four_lens_comparison": four_lens_comparison,
    }


def extract_metrics_summary(
    db_path: Path,
    hurdle_apr_override: float | None = None,
    pretax_haircut_override: float | None = None,
    stale_hours: float = DEFAULT_STALE_HOURS,
    now_epoch: int | None = None,
    include_account_names: bool = False,
) -> dict[str, Any]:
    now_ts = int(now_epoch if now_epoch is not None else time.time())
    conn = _open_readonly_db(db_path)
    try:
        objects = _get_schema_objects(conn)
        enriched = REQUIRED_ENRICHED_OBJECTS.issubset(objects)
        data_gaps: list[dict[str, Any]] = []

        anchor_date, anchor_iso, tx_count = _compute_anchor_date(conn, now_ts)
        anchor_month = int(str(anchor_date)[:6])
        split_parity_diff = _compute_split_parity(conn)

        export_status = _extract_export_status(
            conn=conn,
            enriched=enriched,
            now_epoch=now_ts,
            stale_hours=stale_hours,
            anchor_date=anchor_date,
            tx_count=tx_count,
            split_parity_diff_cents=split_parity_diff,
            data_gaps=data_gaps,
        )

        profile, earners = _load_household_profile(
            conn=conn,
            enriched=enriched,
            hurdle_override=hurdle_apr_override,
            haircut_override=pretax_haircut_override,
            data_gaps=data_gaps,
        )

        haircut_pct = float(profile["pre_tax_retirement_haircut_pct"])
        accounts = _load_accounts(conn=conn, enriched=enriched, haircut_pct=haircut_pct)

        # Balance sheet aggregates
        total_assets = sum(a["balance_usd"] for a in accounts if a["side"] == "asset")
        total_liabilities = sum(abs(a["balance_usd"]) for a in accounts if a["side"] == "liability")
        total_nw = sum(a["balance_usd"] for a in accounts)
        after_tax_total_nw = sum(a["after_tax_balance_usd"] for a in accounts)
        after_tax_fin_nw = sum(
            a["after_tax_balance_usd"] for a in accounts if a["asset_class"] != "vehicle"
        )
        vehicle_assets = sum(
            a["balance_usd"] for a in accounts if a["side"] == "asset" and a["asset_class"] == "vehicle"
        )
        investable_gross = sum(
            a["balance_usd"]
            for a in accounts
            if a["side"] == "asset" and a["include_in_fire_portfolio"]
        )
        investable_after_tax = sum(
            a["after_tax_balance_usd"]
            for a in accounts
            if a["side"] == "asset" and a["include_in_fire_portfolio"]
        )
        penalty_free_bridge = sum(
            a["after_tax_balance_usd"]
            for a in accounts
            if a["side"] == "asset"
            and a["include_in_fire_portfolio"]
            and a["liquidity_tier"] in ("T2_taxable_liquid", "T3_penalty_accessible")
            and a["early_withdrawal_penalty_pct"] == 0.0
        )
        gross_t0_t1 = sum(
            a["balance_usd"]
            for a in accounts
            if a["liquidity_tier"] in ("T0_instant", "T1_near_cash")
        )
        cc_float = sum(
            abs(a["balance_usd"])
            for a in accounts
            if a["liquidity_tier"] == "L0_revolving_float"
        )
        deployable_runway_cash = sum(
            a["balance_usd"] for a in accounts if a["include_in_runway"]
        )

        # Cash flow & envelopes
        cashflow = _compute_cashflow(
            conn=conn,
            enriched=enriched,
            anchor_date=anchor_date,
            profile=profile,
            earners=earners,
        )
        envelopes = _compute_envelopes(
            conn=conn,
            enriched=enriched,
            anchor_month=anchor_month,
            include_account_names=include_account_names,
        )

        # Liquidity ladder (computed consistently with haircut override & core burn)
        core_burn_denom = max(1.0, float(cashflow["monthly_core_burn_usd"]))
        liq_groups: dict[str, dict[str, Any]] = {}
        for a in accounts:
            tier = a["liquidity_tier"]
            grp = liq_groups.setdefault(
                tier,
                {
                    "liquidity_tier": tier,
                    "liquidity_rank": a["liquidity_rank"],
                    "account_count": 0,
                    "gross_usd": 0.0,
                    "after_tax_usd": 0.0,
                },
            )
            grp["account_count"] += 1
            grp["gross_usd"] += a["balance_usd"]
            grp["after_tax_usd"] += a["after_tax_balance_usd"]

        by_liquidity_tier = sorted(liq_groups.values(), key=lambda g: g["liquidity_rank"])
        cum_after_tax = 0.0
        for g in by_liquidity_tier:
            cum_after_tax += g["after_tax_usd"]
            g["gross_usd"] = _r2(g["gross_usd"])
            g["after_tax_usd"] = _r2(g["after_tax_usd"])
            g["cumulative_after_tax_usd"] = _r2(cum_after_tax)
            g["months_of_core_burn_covered"] = _r1(g["after_tax_usd"] / core_burn_denom)

        # Tax location (assets only)
        tax_groups: dict[str, dict[str, float]] = {}
        for a in accounts:
            if a["side"] != "asset":
                continue
            tt = a["tax_treatment"]
            tg = tax_groups.setdefault(tt, {"gross_usd": 0.0, "after_tax_usd": 0.0})
            tg["gross_usd"] += a["balance_usd"]
            tg["after_tax_usd"] += a["after_tax_balance_usd"]

        by_tax_location = []
        for tt, vals in sorted(tax_groups.items(), key=lambda kv: -kv[1]["gross_usd"]):
            gross = vals["gross_usd"]
            after_t = vals["after_tax_usd"]
            by_tax_location.append(
                {
                    "tax_treatment": tt,
                    "gross_usd": _r2(gross),
                    "estimated_tax_haircut_usd": _r2(gross - after_t),
                    "after_tax_usd": _r2(after_t),
                    "pct_of_total_assets": _r1((gross / total_assets) * 100.0 if total_assets > 0 else 0.0),
                }
            )

        # By owner
        by_owner: dict[str, dict[str, float]] = {}
        for a in accounts:
            ow = a["owner"]
            ob = by_owner.setdefault(
                ow, {"assets_usd": 0.0, "liabilities_usd": 0.0, "gross_nw_usd": 0.0, "after_tax_nw_usd": 0.0}
            )
            if a["side"] == "asset":
                ob["assets_usd"] += a["balance_usd"]
            else:
                ob["liabilities_usd"] += abs(a["balance_usd"])
            ob["gross_nw_usd"] += a["balance_usd"]
            ob["after_tax_nw_usd"] += a["after_tax_balance_usd"]
        by_owner_clean = {
            ow: {k: _r2(v) for k, v in vals.items()} for ow, vals in sorted(by_owner.items())
        }

        debt_inventory = _extract_debt_inventory(
            conn=conn,
            enriched=enriched,
            accounts=accounts,
            profile=profile,
            include_account_names=include_account_names,
        )

        sector_summary, acct_sector_weights = _extract_sector_exposure(
            conn=conn,
            enriched=enriched,
            accounts=accounts,
        )

        stress_tests = _compute_runway_and_stress(
            accounts=accounts,
            cashflow=cashflow,
            sector_summary=sector_summary,
            acct_sector_weights=acct_sector_weights,
            profile=profile,
            earners=earners,
            deployable_runway_cash=deployable_runway_cash,
            total_nw=total_nw,
            after_tax_fin_nw=after_tax_fin_nw,
            investable_gross=investable_gross,
        )

        foo_plan = _compute_foo_allocation(
            accounts=accounts,
            cashflow=cashflow,
            debt_inventory=debt_inventory,
            profile=profile,
            earners=earners,
            deployable_runway_cash=deployable_runway_cash,
        )

        life_strategy = _compute_life_strategy_lenses(
            conn=conn,
            enriched=enriched,
            anchor_date=anchor_date,
            accounts=accounts,
            cashflow=cashflow,
            debt_inventory=debt_inventory,
            profile=profile,
            earners=earners,
            deployable_runway_cash=deployable_runway_cash,
            investable_after_tax=investable_after_tax,
        )

        validation_issues: list[dict[str, Any]] = []
        if enriched:
            v_rows = conn.execute(
                "SELECT entity_type, severity, code, message, entity_id, entity_name FROM meta_validation_issues"
            ).fetchall()
            ref_by_id = {a["account_id"]: a["account_ref"] for a in accounts}
            for idx, r in enumerate(v_rows, start=1):
                vi: dict[str, Any] = {
                    "entity_type": str(r["entity_type"]),
                    "entity_ref": ref_by_id.get(str(r["entity_id"]), f"{r['entity_type']}#{idx}"),
                    "severity": str(r["severity"]),
                    "code": str(r["code"]),
                    "message": str(r["message"]),
                }
                if include_account_names:
                    vi["entity_name"] = str(r["entity_name"])
                validation_issues.append(vi)

        if split_parity_diff != 0:
            data_gaps.append(
                {
                    "code": "UNBALANCED_SPLIT_TRANSACTIONS",
                    "severity": "ERROR",
                    "message": f"Split parent vs child transaction sum differs by {split_parity_diff} cents.",
                }
            )

        return {
            "schema_mode": "enriched" if enriched else "fallback_raw_actual",
            "pii_redacted": not include_account_names,
            "generated_at_utc": datetime.datetime.fromtimestamp(
                now_ts, tz=datetime.timezone.utc
            ).isoformat(),
            "anchor_date_iso": anchor_iso,
            "export_status": export_status,
            "household_profile": profile,
            "balance_sheet": {
                "total_assets_usd": _r2(total_assets),
                "total_liabilities_usd": _r2(total_liabilities),
                "total_balance_sheet_net_worth_usd": _r2(total_nw),
                "after_tax_total_net_worth_usd": _r2(after_tax_total_nw),
                "after_tax_financial_net_worth_usd": _r2(after_tax_fin_nw),
                "vehicle_assets_excluded_from_financial_nw_usd": _r2(vehicle_assets),
                "investable_portfolio_gross_usd": _r2(investable_gross),
                "investable_portfolio_after_tax_usd": _r2(investable_after_tax),
                "penalty_free_bridge_usd": _r2(penalty_free_bridge),
                "gross_t0_t1_cash_usd": _r2(gross_t0_t1),
                "credit_card_float_usd": _r2(cc_float),
                "net_t0_t1_after_float_usd": _r2(gross_t0_t1 - cc_float),
                "deployable_runway_cash_usd": _r2(deployable_runway_cash),
                "by_liquidity_tier": by_liquidity_tier,
                "by_tax_location": by_tax_location,
                "by_owner": by_owner_clean,
            },
            "cashflow": cashflow,
            "envelopes": envelopes,
            "debt_inventory": debt_inventory,
            "sector_exposure": sector_summary,
            "runway_and_stress_tests": stress_tests,
            "foo_allocation_plan": foo_plan,
            "life_strategy_lenses": life_strategy,
            "validation_issues": validation_issues,
            "data_gaps": data_gaps,
        }
    finally:
        conn.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Read-only, zero-PII financial metrics summary extractor for Actual Budget SQLite."
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=DEFAULT_DB_PATH,
        help="Path to read-only analytics.sqlite / db.sqlite snapshot",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Optional output path for metrics_summary.json (prints to stdout if omitted)",
    )
    parser.add_argument(
        "--hurdle-apr",
        type=float,
        default=None,
        help="Override debt payoff-vs-invest hurdle APR percentage (default: household profile or 7.0)",
    )
    parser.add_argument(
        "--pretax-haircut-pct",
        type=float,
        default=None,
        help="Override pre-tax retirement haircut percentage (default: household profile or 20.0)",
    )
    parser.add_argument(
        "--stale-hours",
        type=float,
        default=DEFAULT_STALE_HOURS,
        help="Snapshot staleness warning threshold in hours (default: 24.0)",
    )
    parser.add_argument(
        "--now-epoch",
        type=int,
        default=None,
        help="Optional UTC Unix epoch override for deterministic testing",
    )
    parser.add_argument(
        "--include-account-names",
        action="store_true",
        help="Include local account/category labels (for local gitignored audit reports only)",
    )
    args = parser.parse_args(argv)

    summary = extract_metrics_summary(
        db_path=args.db,
        hurdle_apr_override=args.hurdle_apr,
        pretax_haircut_override=args.pretax_haircut_pct,
        stale_hours=args.stale_hours,
        now_epoch=args.now_epoch,
        include_account_names=args.include_account_names,
    )

    payload = json.dumps(summary, indent=2, sort_keys=False) + "\n"
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = args.out.with_suffix(args.out.suffix + ".tmp")
        tmp_path.write_text(payload, encoding="utf-8")
        tmp_path.replace(args.out)
    else:
        sys.stdout.write(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
