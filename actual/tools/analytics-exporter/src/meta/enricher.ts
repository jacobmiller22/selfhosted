import Database from "better-sqlite3";
import {
  AccountMeta,
  CategoryMeta,
  defaultHouseholdProfile,
  defaultSectorsForAssetClass,
  HouseholdProfileMeta,
  LIQUIDITY_RANK,
  SCHEMA_VERSION,
  ValidationIssue,
  validateAccountMeta,
  validateCategoryMeta,
  validateHouseholdProfileMeta,
} from "./schema.js";
import { extractFinanceMeta } from "./parser.js";

export interface EnrichOptions {
  syncId: string;
  exporterCommit?: string;
}

export interface ExportStatusSummary {
  exported_at_utc: string;
  exported_at_epoch: number;
  actual_sync_id: string;
  source_tx_count: number;
  source_min_tx_date: number | null;
  source_max_tx_date: number | null;
  open_account_count: number;
  classified_open_account_count: number;
  classification_coverage_pct: number;
  validation_error_count: number;
  validation_warning_count: number;
  schema_version: string;
  exporter_commit: string | null;
}

interface RawAccountRow {
  id: string;
  name: string;
  closed: number;
  offbudget: number;
  tombstone: number;
}

interface RawCategoryRow {
  id: string;
  name: string;
  cat_group: string;
  is_income: number;
  hidden: number;
  tombstone: number;
}

interface RawGroupRow {
  id: string;
  name: string;
  is_income: number;
  hidden: number;
  tombstone: number;
}

interface RawNoteRow {
  id: string;
  note: string | null;
}

function inferBracketOwner(name: string): "j" | "p" | "joint" {
  const lower = name.toLowerCase();
  if (lower.includes("[p]")) return "p";
  if (lower.includes("[j]")) return "j";
  return "joint";
}

export function enrichAnalyticsSnapshot(
  dbPath: string,
  options: EnrichOptions
): ExportStatusSummary {
  const db = new Database(dbPath);
  try {
    db.pragma("journal_mode = DELETE");
    db.pragma("foreign_keys = OFF");

    const nowDate = new Date();
    const exportedAtUtc = nowDate.toISOString();
    const exportedAtEpoch = Math.floor(nowDate.getTime() / 1000);
    const todayYyyymmdd =
      nowDate.getUTCFullYear() * 10000 +
      (nowDate.getUTCMonth() + 1) * 100 +
      nowDate.getUTCDate();

    let summary!: ExportStatusSummary;

    const runTx = db.transaction(() => {
      // 1. Read source tables
      const accounts = db
        .prepare(
          "SELECT id, name, COALESCE(closed,0) AS closed, COALESCE(offbudget,0) AS offbudget, COALESCE(tombstone,0) AS tombstone FROM accounts WHERE COALESCE(tombstone,0) = 0"
        )
        .all() as RawAccountRow[];

      const categories = db
        .prepare(
          `SELECT id, name, cat_group, COALESCE(is_income,0) AS is_income, COALESCE(hidden,0) AS hidden, COALESCE(tombstone,0) AS tombstone
           FROM categories
           WHERE COALESCE(tombstone,0) = 0
              OR id IN (
                SELECT DISTINCT category
                FROM transactions
                WHERE COALESCE(tombstone,0) = 0 AND category IS NOT NULL
              )`
        )
        .all() as RawCategoryRow[];

      const groups = db
        .prepare(
          `SELECT id, name, COALESCE(is_income,0) AS is_income, COALESCE(hidden,0) AS hidden, COALESCE(tombstone,0) AS tombstone
           FROM category_groups
           WHERE COALESCE(tombstone,0) = 0
              OR id IN (
                SELECT DISTINCT cat_group
                FROM categories
                WHERE cat_group IS NOT NULL
                  AND id IN (
                    SELECT DISTINCT category
                    FROM transactions
                    WHERE COALESCE(tombstone,0) = 0 AND category IS NOT NULL
                  )
              )`
        )
        .all() as RawGroupRow[];

      const notes = db
        .prepare("SELECT id, note FROM notes")
        .all() as RawNoteRow[];
      const noteMap = new Map(notes.map((n) => [n.id, n.note || ""]));

      const txStats = db
        .prepare(
          "SELECT COUNT(*) AS cnt, MIN(date) AS min_d, MAX(date) AS max_d FROM transactions WHERE COALESCE(tombstone,0) = 0 AND (isParent IS NULL OR isParent = 0)"
        )
        .get() as { cnt: number; min_d: number | null; max_d: number | null };

      // Account balances from ledger (tombstone = 0 AND isParent = 0)
      const acctBalances = new Map<string, number>();
      const balRows = db
        .prepare(
          "SELECT acct, COALESCE(SUM(amount), 0) AS cents FROM transactions WHERE COALESCE(tombstone,0) = 0 AND (isParent IS NULL OR isParent = 0) GROUP BY acct"
        )
        .all() as Array<{ acct: string; cents: number }>;
      for (const r of balRows) {
        acctBalances.set(r.acct, r.cents);
      }

      // Check split parity (isParent=0 sum vs isChild=0 sum)
      const splitDiff = db
        .prepare(
          `SELECT COALESCE(SUM(CASE WHEN COALESCE(isParent,0)=0 THEN amount ELSE 0 END), 0) -
                  COALESCE(SUM(CASE WHEN COALESCE(isChild,0)=0 THEN amount ELSE 0 END), 0) AS diff
           FROM transactions WHERE COALESCE(tombstone,0) = 0`
        )
        .get() as { diff: number };

      const issues: ValidationIssue[] = [];
      if (splitDiff && Math.abs(splitDiff.diff) > 0) {
        issues.push({
          entity_type: "household_profile",
          entity_id: "split-parity",
          entity_name: "Transactions Split Parity",
          severity: "WARNING",
          code: "UNBALANCED_SPLIT_TRANSACTIONS",
          message: `Split parent vs child sum differs by ${splitDiff.diff} cents`,
        });
      }

      // 2. Locate Household Profile (scan account notes for kind: household_profile, fallback to 'household-profile' note)
      let householdMeta: HouseholdProfileMeta = defaultHouseholdProfile();
      let householdConfigured = 0;
      let householdProfileAccountId: string | null = null;

      for (const acct of accounts) {
        const noteText = noteMap.get(`account-${acct.id}`);
        if (!noteText) continue;
        const parsed = extractFinanceMeta(noteText);
        if (parsed.found && parsed.data && (parsed.data as Record<string, unknown>).kind === "household_profile") {
          householdProfileAccountId = acct.id;
          const res = validateHouseholdProfileMeta(parsed.data, acct.id, acct.name);
          issues.push(...res.issues);
          if (res.meta) {
            householdMeta = res.meta;
            householdConfigured = 1;
          }
          break;
        }
      }

      if (!householdProfileAccountId) {
        const fallbackNote = noteMap.get("household-profile");
        if (fallbackNote) {
          const parsed = extractFinanceMeta(fallbackNote);
          if (parsed.found) {
            if (parsed.error) {
              issues.push({
                entity_type: "household_profile",
                entity_id: "household-profile",
                entity_name: "Household Profile",
                severity: "ERROR",
                code: "YAML_PARSE_ERROR",
                message: parsed.error,
              });
            } else {
              const res = validateHouseholdProfileMeta(parsed.data, "household-profile", "Household Profile");
              issues.push(...res.issues);
              if (res.meta) {
                householdMeta = res.meta;
                householdConfigured = 1;
              }
            }
          }
        } else {
          // Check if an account named Household Profile exists without a finance-meta block yet
          const hpAcct = accounts.find((a) => a.name.toLowerCase().includes("household profile"));
          if (hpAcct) {
            householdProfileAccountId = hpAcct.id;
          }
          issues.push({
            entity_type: "household_profile",
            entity_id: hpAcct ? hpAcct.id : "household-profile",
            entity_name: hpAcct ? hpAcct.name : "Household Profile",
            severity: "WARNING",
            code: "STALE_HOUSEHOLD_PROFILE",
            message: "No finance-meta household_profile block found; using safe defaults",
          });
        }
      }

      // 3. Drop and recreate meta_* tables & v_* views cleanly
      db.exec(`
        DROP VIEW IF EXISTS v_income_transactions;
        DROP VIEW IF EXISTS v_envelope_balances;
        DROP VIEW IF EXISTS v_sector_exposure;
        DROP VIEW IF EXISTS v_category_classification;
        DROP VIEW IF EXISTS v_liquidity_ladder;
        DROP VIEW IF EXISTS v_tax_location;
        DROP VIEW IF EXISTS v_debt_inventory;
        DROP VIEW IF EXISTS v_account_classification;

        DROP TABLE IF EXISTS meta_envelope_balances;
        DROP TABLE IF EXISTS meta_export_status;
        DROP TABLE IF EXISTS meta_accounts;
        DROP TABLE IF EXISTS meta_account_sectors;
        DROP TABLE IF EXISTS meta_categories;
        DROP TABLE IF EXISTS meta_household_profile;
        DROP TABLE IF EXISTS meta_household_earners;
        DROP TABLE IF EXISTS meta_validation_issues;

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
          fire_fat_annual_usd REAL,
          current_age REAL NOT NULL,
          spouse_age REAL NOT NULL,
          target_retirement_age REAL NOT NULL,
          target_retirement_annual_spend_usd REAL,
          annual_experience_budget_usd REAL NOT NULL,
          primary_planning_lens TEXT NOT NULL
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

        CREATE TABLE meta_envelope_balances (
          month INTEGER NOT NULL,
          category_id TEXT NOT NULL,
          category_name TEXT NOT NULL,
          group_name TEXT NOT NULL,
          spend_tier TEXT NOT NULL,
          include_in_core_burn INTEGER NOT NULL,
          carry_in_usd REAL NOT NULL,
          budgeted_usd REAL NOT NULL,
          activity_usd REAL NOT NULL,
          carryover_flag INTEGER NOT NULL,
          available_usd REAL NOT NULL,
          PRIMARY KEY (month, category_id)
        );
      `);

      // 4. Populate meta_household_profile & meta_household_earners
      db.prepare(
        `INSERT INTO meta_household_profile (
          id, is_configured, filing_status, marginal_fed_tax_pct, marginal_state_tax_pct,
          effective_tax_pct, ltcg_tax_pct, pre_tax_retirement_haircut_pct,
          emergency_fund_target_months, emergency_fund_floor_usd, monthly_cobra_usd,
          high_apr_debt_hurdle_pct, hsa_family_limit_usd, ira_annual_limit_usd,
          fire_default_real_return_pct, fire_default_swr_pct,
          fire_lean_annual_usd, fire_core_annual_usd, fire_fat_annual_usd,
          current_age, spouse_age, target_retirement_age,
          target_retirement_annual_spend_usd, annual_experience_budget_usd, primary_planning_lens
        ) VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`
      ).run(
        householdConfigured,
        householdMeta.filing_status,
        householdMeta.marginal_fed_tax_pct,
        householdMeta.marginal_state_tax_pct,
        householdMeta.effective_tax_pct,
        householdMeta.ltcg_tax_pct,
        householdMeta.pre_tax_retirement_haircut_pct,
        householdMeta.emergency_fund_target_months,
        householdMeta.emergency_fund_floor_usd,
        householdMeta.monthly_cobra_usd,
        householdMeta.high_apr_debt_hurdle_pct,
        householdMeta.hsa_family_limit_usd,
        householdMeta.ira_annual_limit_usd,
        householdMeta.fire_default_real_return_pct,
        householdMeta.fire_default_swr_pct,
        householdMeta.fire_lean_annual_usd ?? null,
        householdMeta.fire_core_annual_usd ?? null,
        householdMeta.fire_fat_annual_usd ?? null,
        householdMeta.current_age ?? 25,
        householdMeta.spouse_age ?? 25,
        householdMeta.target_retirement_age ?? 55,
        householdMeta.target_retirement_annual_spend_usd ?? null,
        householdMeta.annual_experience_budget_usd ?? 5000,
        householdMeta.primary_planning_lens ?? "dollar_utility"
      );

      const insertEarner = db.prepare(
        `INSERT INTO meta_household_earners (
          owner_key, label, industry_sector, employer_401k_match_pct, annual_401k_limit_usd,
          hsa_eligible, monthly_pretax_401k_usd, monthly_employer_match_usd, monthly_hsa_contrib_usd
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)`
      );
      for (const [ownerKey, earner] of Object.entries(householdMeta.earners)) {
        insertEarner.run(
          ownerKey.toLowerCase(),
          earner.label,
          earner.industry_sector,
          earner.employer_401k_match_pct,
          earner.annual_401k_limit_usd,
          earner.hsa_eligible ? 1 : 0,
          earner.monthly_pretax_401k_usd ?? null,
          earner.monthly_employer_match_usd ?? null,
          earner.monthly_hsa_contrib_usd ?? null
        );
      }

      // 5. Populate meta_accounts & meta_account_sectors (excluding householdProfileAccountId)
      const acctNameToId = new Map(accounts.map((a) => [a.name.toLowerCase(), a.id]));
      const acctIdSet = new Set(accounts.map((a) => a.id));

      const insertAcct = db.prepare(
        `INSERT INTO meta_accounts (
          account_id, account_name, is_closed, offbudget, is_classified, owner, side,
          account_type, asset_class, liquidity_tier, liquidity_rank, tax_treatment,
          include_in_runway, include_in_fire_portfolio, apy_pct, institution,
          early_withdrawal_penalty_pct, cost_basis_override_usd,
          debt_apr_pct, debt_rate_type, debt_min_payment_usd, debt_origination_date,
          debt_maturity_date, debt_tax_deductible, debt_pay_in_full_monthly,
          linked_asset_account_id, notes_tags_json, parse_status
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`
      );
      const insertSector = db.prepare(
        "INSERT INTO meta_account_sectors (account_id, sector, weight) VALUES (?, ?, ?)"
      );

      let openAccountCount = 0;
      let classifiedOpenAccountCount = 0;

      for (const acct of accounts) {
        if (acct.id === householdProfileAccountId) {
          continue;
        }
        if (acct.closed === 0) {
          openAccountCount++;
        }

        const noteText = noteMap.get(`account-${acct.id}`);
        const parsed = extractFinanceMeta(noteText);
        let meta: AccountMeta | null = null;
        let parseStatus: "ok" | "missing" | "error" = "missing";

        if (parsed.found) {
          if (parsed.error) {
            parseStatus = "error";
            issues.push({
              entity_type: "account",
              entity_id: acct.id,
              entity_name: acct.name,
              severity: "ERROR",
              code: "YAML_PARSE_ERROR",
              message: parsed.error,
            });
          } else {
            const res = validateAccountMeta(parsed.data, acct.id, acct.name);
            issues.push(...res.issues);
            if (res.meta) {
              meta = res.meta;
              parseStatus = "ok";
            } else {
              parseStatus = "error";
            }
          }
        } else if (acct.closed === 0) {
          issues.push({
            entity_type: "account",
            entity_id: acct.id,
            entity_name: acct.name,
            severity: "WARNING",
            code: "UNCLASSIFIED_OPEN_ACCOUNT",
            message: "Open account has no finance-meta block; using fallback classification",
          });
        }

        const balCents = acctBalances.get(acct.id) || 0;
        if (meta && acct.closed === 0) {
          classifiedOpenAccountCount++;
          if (meta.side === "asset" && balCents < 0) {
            issues.push({
              entity_type: "account",
              entity_id: acct.id,
              entity_name: acct.name,
              severity: "WARNING",
              code: "NEGATIVE_BALANCE_ON_ASSET",
              message: `Asset account has negative balance ($${(balCents / 100).toFixed(2)})`,
            });
          } else if (meta.side === "liability" && balCents > 0) {
            issues.push({
              entity_type: "account",
              entity_id: acct.id,
              entity_name: acct.name,
              severity: "WARNING",
              code: "POSITIVE_BALANCE_ON_LIABILITY",
              message: `Liability account has positive balance ($${(balCents / 100).toFixed(2)})`,
            });
          }
        }

        if (meta) {
          let linkedId: string | null = null;
          if (meta.debt?.linked_asset_account) {
            const rawLink = meta.debt.linked_asset_account;
            linkedId = acctIdSet.has(rawLink) ? rawLink : acctNameToId.get(rawLink.toLowerCase()) || null;
          }
          const penaltyPct =
            meta.early_withdrawal_penalty_pct ?? (meta.tax_treatment === "pre_tax_deferred" ? 10.0 : 0.0);

          insertAcct.run(
            acct.id,
            acct.name,
            acct.closed,
            acct.offbudget,
            1,
            meta.owner,
            meta.side,
            meta.account_type,
            meta.asset_class,
            meta.liquidity_tier,
            LIQUIDITY_RANK[meta.liquidity_tier],
            meta.tax_treatment,
            meta.include_in_runway ? 1 : 0,
            meta.include_in_fire_portfolio ? 1 : 0,
            meta.apy_pct ?? null,
            meta.institution ?? null,
            penaltyPct,
            meta.cost_basis_override_usd ?? null,
            meta.debt?.apr_pct ?? null,
            meta.debt?.rate_type ?? null,
            meta.debt?.min_payment_usd ?? null,
            meta.debt?.origination_date ?? null,
            meta.debt?.maturity_date ?? null,
            meta.debt ? (meta.debt.tax_deductible ? 1 : 0) : null,
            meta.debt ? (meta.debt.pay_in_full_monthly ? 1 : 0) : null,
            linkedId,
            JSON.stringify(meta.notes_tags || []),
            parseStatus
          );

          const sectors = meta.sector_exposure || defaultSectorsForAssetClass(meta.asset_class);
          for (const [sector, weight] of Object.entries(sectors)) {
            if (typeof weight === "number" && weight > 0) {
              insertSector.run(acct.id, sector, weight);
            }
          }
        } else {
          // Safe fallback row so views never lose unclassified accounts
          const fallbackSide = balCents < 0 ? "liability" : "asset";
          const fallbackTier =
            acct.offbudget === 0
              ? balCents < 0
                ? "L0_revolving_float"
                : "T0_instant"
              : balCents < 0
                ? "L3_long_debt"
                : "T4_locked_retirement";
          insertAcct.run(
            acct.id,
            acct.name,
            acct.closed,
            acct.offbudget,
            0,
            "joint",
            fallbackSide,
            "other",
            fallbackSide === "liability" ? "debt_liability" : "other",
            fallbackTier,
            LIQUIDITY_RANK[fallbackTier],
            fallbackSide === "liability" ? "liability_non_deductible" : "exempt",
            acct.offbudget === 0 ? 1 : 0,
            0,
            null,
            null,
            0.0,
            null,
            null,
            null,
            null,
            null,
            null,
            null,
            null,
            null,
            "[]",
            parseStatus
          );
          insertSector.run(acct.id, "other", 1.0);
        }
      }

      // 6. Populate meta_categories (category note -> group note -> safe fallback)
      const groupMap = new Map(groups.map((g) => [g.id, g]));
      const groupMetaMap = new Map<string, CategoryMeta>();

      for (const grp of groups) {
        const parsed = extractFinanceMeta(noteMap.get(grp.id));
        if (parsed.found) {
          if (parsed.error) {
            issues.push({
              entity_type: "category_group",
              entity_id: grp.id,
              entity_name: grp.name,
              severity: "ERROR",
              code: "YAML_PARSE_ERROR",
              message: parsed.error,
            });
          } else {
            const res = validateCategoryMeta(parsed.data, "category_group", grp.id, grp.name);
            issues.push(...res.issues);
            if (res.meta) groupMetaMap.set(grp.id, res.meta);
          }
        } else if (grp.tombstone === 0 && grp.hidden === 0 && grp.is_income === 0) {
          issues.push({
            entity_type: "category_group",
            entity_id: grp.id,
            entity_name: grp.name,
            severity: "WARNING",
            code: "UNCLASSIFIED_ACTIVE_CATEGORY_GROUP",
            message: "Active category group has no finance-meta block; using defaults",
          });
        }
      }

      const insertCat = db.prepare(
        `INSERT INTO meta_categories (
          category_id, category_name, group_id, group_name, is_income, is_hidden,
          spend_tier, owner, austerity_keep_pct, amortize_months, include_in_core_burn, source
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`
      );

      for (const cat of categories) {
        const grp = groupMap.get(cat.cat_group);
        const grpName = grp?.name || "Unknown";
        const grpHidden = grp?.hidden || 0;
        const isHidden = cat.hidden === 1 || cat.tombstone === 1 || grpHidden === 1 ? 1 : 0;
        const isIncome = cat.is_income === 1 || grp?.is_income === 1 ? 1 : 0;
        const bracketOwner = inferBracketOwner(cat.name);

        let catMeta: CategoryMeta | null = null;
        let source: "category" | "group" | "default" = "default";

        const parsed = extractFinanceMeta(noteMap.get(cat.id));
        if (parsed.found) {
          if (parsed.error) {
            issues.push({
              entity_type: "category",
              entity_id: cat.id,
              entity_name: cat.name,
              severity: "ERROR",
              code: "YAML_PARSE_ERROR",
              message: parsed.error,
            });
          } else {
            const res = validateCategoryMeta(parsed.data, "category", cat.id, cat.name);
            issues.push(...res.issues);
            if (res.meta) {
              catMeta = res.meta;
              source = "category";
            }
          }
        }

        if (!catMeta && groupMetaMap.has(cat.cat_group)) {
          catMeta = groupMetaMap.get(cat.cat_group)!;
          source = "group";
        }

        if (catMeta) {
          const resolvedOwner =
            source === "group" && catMeta.owner === "joint" && bracketOwner !== "joint"
              ? bracketOwner
              : catMeta.owner;
          insertCat.run(
            cat.id,
            cat.name,
            cat.cat_group,
            grpName,
            isIncome,
            isHidden,
            catMeta.spend_tier,
            resolvedOwner,
            catMeta.austerity_keep_pct,
            catMeta.amortize_months ?? null,
            catMeta.include_in_core_burn ? 1 : 0,
            source
          );
        } else {
          const isSavings = grpName.toLowerCase().includes("investment") || grpName.toLowerCase().includes("saving");
          const isOneTime = grpName.toLowerCase().includes("one-time");
          const fallbackTier =
            isIncome === 1
              ? "income_primary"
              : isSavings
                ? "savings_transfer"
                : isOneTime
                  ? "capex_amortized"
                  : "want_discretionary";
          insertCat.run(
            cat.id,
            cat.name,
            cat.cat_group,
            grpName,
            isIncome,
            isHidden,
            fallbackTier,
            bracketOwner,
            isIncome === 1 ? 100 : isSavings || isOneTime ? 0 : 50,
            isOneTime ? 60 : null,
            isIncome === 0 && !isSavings && !isOneTime ? 1 : 0,
            "default"
          );
        }
      }

      // 7. Insert validation issues
      const insertIssue = db.prepare(
        "INSERT INTO meta_validation_issues (entity_type, entity_id, entity_name, severity, code, message) VALUES (?, ?, ?, ?, ?, ?)"
      );
      for (const issue of issues) {
        insertIssue.run(
          issue.entity_type,
          issue.entity_id,
          issue.entity_name,
          issue.severity,
          issue.code,
          issue.message
        );
      }

      const errorCount = issues.filter((i) => i.severity === "ERROR").length;
      const warningCount = issues.filter((i) => i.severity === "WARNING").length;
      const coveragePct =
        openAccountCount > 0 ? Math.round((classifiedOpenAccountCount / openAccountCount) * 1000) / 10 : 100.0;
      const clampedMaxTxDate =
        txStats.max_d !== null && txStats.max_d !== undefined
          ? Math.min(txStats.max_d, todayYyyymmdd)
          : null;

      summary = {
        exported_at_utc: exportedAtUtc,
        exported_at_epoch: exportedAtEpoch,
        actual_sync_id: options.syncId,
        source_tx_count: txStats.cnt || 0,
        source_min_tx_date: txStats.min_d ?? null,
        source_max_tx_date: clampedMaxTxDate,
        open_account_count: openAccountCount,
        classified_open_account_count: classifiedOpenAccountCount,
        classification_coverage_pct: coveragePct,
        validation_error_count: errorCount,
        validation_warning_count: warningCount,
        schema_version: SCHEMA_VERSION,
        exporter_commit: options.exporterCommit || null,
      };

      db.prepare(
        `INSERT INTO meta_export_status (
          id, exported_at_utc, exported_at_epoch, actual_sync_id, source_tx_count,
          source_min_tx_date, source_max_tx_date, open_account_count,
          classified_open_account_count, classification_coverage_pct,
          validation_error_count, validation_warning_count, schema_version, exporter_commit
        ) VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`
      ).run(
        summary.exported_at_utc,
        summary.exported_at_epoch,
        summary.actual_sync_id,
        summary.source_tx_count,
        summary.source_min_tx_date,
        summary.source_max_tx_date,
        summary.open_account_count,
        summary.classified_open_account_count,
        summary.classification_coverage_pct,
        summary.validation_error_count,
        summary.validation_warning_count,
        summary.schema_version,
        summary.exporter_commit
      );

      // 7b. Materialize meta_envelope_balances in O(months * categories) with indexes
      const months = (
        db
          .prepare(
            `SELECT month FROM (
               SELECT DISTINCT month FROM zero_budgets WHERE month IS NOT NULL
               UNION
               SELECT DISTINCT CAST(substr(CAST(date AS TEXT), 1, 6) AS INTEGER) AS month
               FROM transactions
               WHERE COALESCE(tombstone, 0) = 0 AND date IS NOT NULL AND date <= ?
             )
             WHERE month IS NOT NULL
             ORDER BY month ASC`
          )
          .all(todayYyyymmdd) as Array<{ month: number }>
      ).map((r) => r.month);

      const envCategories = db
        .prepare(
          `SELECT mc.category_id, mc.category_name, mc.group_name, mc.spend_tier, mc.include_in_core_burn
           FROM meta_categories mc
           JOIN categories c ON c.id = mc.category_id
           WHERE COALESCE(c.tombstone, 0) = 0 AND mc.is_income = 0`
        )
        .all() as Array<{
          category_id: string;
          category_name: string;
          group_name: string;
          spend_tier: string;
          include_in_core_burn: number;
        }>;

      const zbMap = new Map<string, { amount: number; carryover: number }>();
      for (const r of db
        .prepare("SELECT month, category, COALESCE(amount, 0) AS amount, COALESCE(carryover, 0) AS carryover FROM zero_budgets")
        .all() as Array<{ month: number; category: string; amount: number; carryover: number }>) {
        zbMap.set(`${r.month}:${r.category}`, { amount: r.amount, carryover: r.carryover });
      }

      const actMap = new Map<string, number>();
      for (const r of db
        .prepare(
          `SELECT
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
           GROUP BY 1, 2`
        )
        .all() as Array<{ month: number; category_id: string; activity_cents: number }>) {
        actMap.set(`${r.month}:${r.category_id}`, r.activity_cents);
      }

      const insertEnv = db.prepare(
        `INSERT INTO meta_envelope_balances (
          month, category_id, category_name, group_name, spend_tier, include_in_core_burn,
          carry_in_usd, budgeted_usd, activity_usd, carryover_flag, available_usd
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`
      );

      for (const cat of envCategories) {
        let prevEnding = 0;
        let prevCarryover = 0;
        for (let i = 0; i < months.length; i++) {
          const month = months[i];
          const key = `${month}:${cat.category_id}`;
          const zb = zbMap.get(key);
          const budgeted = zb ? zb.amount : 0;
          const carryoverFlag = zb ? zb.carryover : 0;
          const activity = actMap.get(key) || 0;
          const carryIn = i === 0 ? 0 : prevEnding >= 0 || prevCarryover === 1 ? prevEnding : 0;
          const ending = carryIn + budgeted + activity;
          insertEnv.run(
            month,
            cat.category_id,
            cat.category_name,
            cat.group_name,
            cat.spend_tier,
            cat.include_in_core_burn,
            Math.round((carryIn / 100) * 100) / 100,
            Math.round((budgeted / 100) * 100) / 100,
            Math.round((activity / 100) * 100) / 100,
            carryoverFlag,
            Math.round((ending / 100) * 100) / 100
          );
          prevEnding = ending;
          prevCarryover = carryoverFlag;
        }
      }

      db.exec(`
        CREATE INDEX idx_env_month_cat ON meta_envelope_balances(month, category_id);
        CREATE INDEX idx_env_cat_month ON meta_envelope_balances(category_id, month);
      `);

      // 8. Create authoritative read-only SQL views
      db.exec(`
        CREATE VIEW v_account_classification AS
        WITH bal AS (
          SELECT acct, COALESCE(SUM(amount), 0) / 100.0 AS balance_usd
          FROM transactions
          WHERE COALESCE(tombstone, 0) = 0
            AND (isParent IS NULL OR isParent = 0)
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
            END,
            2
          ) AS after_tax_balance_usd
        FROM meta_accounts m
        LEFT JOIN bal b ON b.acct = m.account_id
        CROSS JOIN meta_household_profile hp;

        CREATE VIEW v_debt_inventory AS
        SELECT
          v.account_id,
          v.account_name,
          v.owner,
          v.account_type,
          v.liquidity_tier,
          v.liquidity_rank,
          v.institution,
          ROUND(ABS(v.balance_usd), 2) AS principal_usd,
          COALESCE(v.debt_apr_pct, 0.0) AS apr_pct,
          ROUND(
            CASE
              WHEN COALESCE(v.debt_pay_in_full_monthly, 0) = 1 THEN 0.0
              WHEN COALESCE(v.debt_tax_deductible, 0) = 1 THEN
                COALESCE(v.debt_apr_pct, 0.0) * (1.0 - ((hp.marginal_fed_tax_pct + hp.marginal_state_tax_pct) / 100.0))
              ELSE COALESCE(v.debt_apr_pct, 0.0)
            END,
            3
          ) AS effective_apr_pct,
          COALESCE(v.debt_rate_type, 'fixed') AS rate_type,
          COALESCE(v.debt_min_payment_usd, 0.0) AS min_payment_usd,
          v.debt_origination_date AS origination_date,
          v.debt_maturity_date AS maturity_date,
          COALESCE(v.debt_tax_deductible, 0) AS tax_deductible,
          COALESCE(v.debt_pay_in_full_monthly, 0) AS pay_in_full_monthly,
          v.linked_asset_account_id,
          ROUND(
            CASE
              WHEN COALESCE(v.debt_pay_in_full_monthly, 0) = 1 THEN 0.0
              ELSE ABS(v.balance_usd) * (COALESCE(v.debt_apr_pct, 0.0) / 100.0) / 12.0
            END,
            2
          ) AS monthly_interest_burn_usd,
          ROUND(
            CASE
              WHEN COALESCE(v.debt_pay_in_full_monthly, 0) = 1 THEN 0.0
              ELSE ABS(v.balance_usd) * (COALESCE(v.debt_apr_pct, 0.0) / 100.0)
            END,
            2
          ) AS annual_interest_burn_usd,
          CASE
            WHEN v.debt_maturity_date IS NOT NULL THEN
              MAX(0, CAST(ROUND((julianday(v.debt_maturity_date) - julianday('now')) / 30.4375) AS INTEGER))
            ELSE NULL
          END AS months_to_maturity,
          CASE
            WHEN COALESCE(v.debt_pay_in_full_monthly, 0) = 1 THEN 'FLOAT_TRANSACTOR'
            WHEN (
              CASE
                WHEN COALESCE(v.debt_tax_deductible, 0) = 1 THEN
                  COALESCE(v.debt_apr_pct, 0.0) * (1.0 - ((hp.marginal_fed_tax_pct + hp.marginal_state_tax_pct) / 100.0))
                ELSE COALESCE(v.debt_apr_pct, 0.0)
              END
            ) >= hp.high_apr_debt_hurdle_pct THEN 'PAY_OFF_PRIORITY'
            ELSE 'MIN_PAY_INVEST_SURPLUS'
          END AS vs_hurdle_action
        FROM v_account_classification v
        CROSS JOIN meta_household_profile hp
        WHERE v.side = 'liability'
          AND v.is_closed = 0;

        CREATE VIEW v_tax_location AS
        WITH open_assets AS (
          SELECT
            tax_treatment,
            SUM(balance_usd) AS gross_usd,
            SUM(after_tax_balance_usd) AS after_tax_usd
          FROM v_account_classification
          WHERE side = 'asset' AND is_closed = 0
          GROUP BY tax_treatment
        ),
        tot AS (
          SELECT COALESCE(SUM(gross_usd), 0.0) AS total_gross FROM open_assets
        )
        SELECT
          o.tax_treatment,
          ROUND(o.gross_usd, 2) AS gross_usd,
          ROUND(o.gross_usd - o.after_tax_usd, 2) AS estimated_tax_haircut_usd,
          ROUND(o.after_tax_usd, 2) AS after_tax_usd,
          ROUND(CASE WHEN t.total_gross > 0 THEN (o.gross_usd / t.total_gross) * 100.0 ELSE 0.0 END, 1) AS pct_of_total
        FROM open_assets o
        CROSS JOIN tot t
        ORDER BY o.gross_usd DESC;

        CREATE VIEW v_liquidity_ladder AS
        WITH anchor AS (
          SELECT MIN(
            COALESCE(MAX(date), CAST(strftime('%Y%m%d', 'now') AS INTEGER)),
            CAST(strftime('%Y%m%d', 'now') AS INTEGER)
          ) AS max_d
          FROM transactions
          WHERE COALESCE(tombstone, 0) = 0
            AND date <= CAST(strftime('%Y%m%d', 'now') AS INTEGER)
        ),
        core_burn AS (
          SELECT MAX(1.0, COALESCE(SUM(-t.amount) / 100.0, 0.0) / 3.0) AS monthly_core_burn
          FROM transactions t
          JOIN meta_categories mc ON t.category = mc.category_id
          LEFT JOIN payees p ON t.description = p.id
          CROSS JOIN anchor a
          WHERE COALESCE(t.tombstone, 0) = 0
            AND (t.isParent IS NULL OR t.isParent = 0)
            AND t.transferred_id IS NULL
            AND (p.transfer_acct IS NULL OR p.transfer_acct = '')
            AND mc.include_in_core_burn = 1
            AND t.date <= a.max_d
            AND t.date >= CAST(strftime('%Y%m%d', date(
              substr(CAST(a.max_d AS TEXT),1,4)||'-'||substr(CAST(a.max_d AS TEXT),5,2)||'-'||substr(CAST(a.max_d AS TEXT),7,2),
              '-90 day'
            )) AS INTEGER)
        ),
        tiers AS (
          SELECT
            liquidity_tier,
            MIN(liquidity_rank) AS liquidity_rank,
            ROUND(SUM(balance_usd), 2) AS gross_usd,
            ROUND(SUM(after_tax_balance_usd), 2) AS after_tax_usd
          FROM v_account_classification
          WHERE is_closed = 0
          GROUP BY liquidity_tier
        )
        SELECT
          t.liquidity_tier,
          t.liquidity_rank,
          t.gross_usd,
          t.after_tax_usd,
          ROUND(SUM(t.after_tax_usd) OVER (ORDER BY t.liquidity_rank ASC), 2) AS cumulative_liquid_usd,
          ROUND(t.after_tax_usd / cb.monthly_core_burn, 1) AS months_of_core_burn_covered
        FROM tiers t
        CROSS JOIN core_burn cb
        ORDER BY t.liquidity_rank ASC;

        CREATE VIEW v_category_classification AS
        SELECT * FROM meta_categories;

        CREATE VIEW v_sector_exposure AS
        WITH investable AS (
          SELECT COALESCE(SUM(balance_usd), 0.0) AS total_investable
          FROM v_account_classification
          WHERE side = 'asset' AND is_closed = 0 AND include_in_fire_portfolio = 1
        ),
        earner_sectors AS (
          SELECT LOWER(industry_sector) AS industry_sector, GROUP_CONCAT(label, ', ') AS earners_in_sector
          FROM meta_household_earners
          GROUP BY LOWER(industry_sector)
        )
        SELECT
          s.sector,
          ROUND(SUM(v.balance_usd * s.weight), 2) AS exposure_usd,
          ROUND(
            CASE WHEN inv.total_investable > 0
              THEN (SUM(v.balance_usd * s.weight) / inv.total_investable) * 100.0
              ELSE 0.0
            END,
            1
          ) AS pct_of_investable,
          es.earners_in_sector AS correlated_earners
        FROM meta_account_sectors s
        JOIN v_account_classification v ON v.account_id = s.account_id
        CROSS JOIN investable inv
        LEFT JOIN earner_sectors es ON es.industry_sector = LOWER(s.sector)
        WHERE v.side = 'asset' AND v.is_closed = 0
        GROUP BY s.sector
        ORDER BY exposure_usd DESC;

        CREATE VIEW v_envelope_balances AS
        SELECT
          month,
          category_id,
          category_name,
          group_name,
          spend_tier,
          include_in_core_burn,
          carry_in_usd,
          budgeted_usd,
          activity_usd,
          carryover_flag,
          available_usd
        FROM meta_envelope_balances;

        CREATE VIEW v_income_transactions AS
        SELECT
          t.id AS tx_id,
          t.date,
          t.acct AS account_id,
          ma.account_name,
          t.category AS category_id,
          mc.category_name,
          CASE
            WHEN mc.owner != 'joint' THEN mc.owner
            WHEN ma.owner != 'joint' THEN ma.owner
            ELSE 'joint'
          END AS effective_owner,
          ROUND(t.amount / 100.0, 2) AS amount_usd
        FROM transactions t
        JOIN meta_categories mc ON t.category = mc.category_id
        JOIN meta_accounts ma ON t.acct = ma.account_id
        LEFT JOIN payees p ON t.description = p.id
        WHERE COALESCE(t.tombstone, 0) = 0
          AND (t.isParent IS NULL OR t.isParent = 0)
          AND t.transferred_id IS NULL
          AND (p.transfer_acct IS NULL OR p.transfer_acct = '')
          AND mc.is_income = 1;
      `);
    });

    runTx();
    db.pragma("optimize");
    return summary;
  } finally {
    db.close();
  }
}
