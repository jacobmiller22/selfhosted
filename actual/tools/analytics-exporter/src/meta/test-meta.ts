import { describe, it } from "node:test";
import assert from "node:assert/strict";
import Database from "better-sqlite3";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { extractFinanceMeta, upsertFinanceMetaNote } from "./parser.js";
import {
  defaultHouseholdProfile,
  validateAccountMeta,
  validateCategoryMeta,
  validateHouseholdProfileMeta,
} from "./schema.js";
import { enrichAnalyticsSnapshot } from "./enricher.js";

describe("finance-meta parser & lossless note merge", () => {
  it("preserves freeform prose and Actual #template directives", () => {
    const existing = "Payday rule:\n#template 500\n\nRemember to check statement.";
    const merged = upsertFinanceMetaNote(existing, {
      schema: 1,
      kind: "category_group",
      spend_tier: "need_fixed",
      owner: "joint",
      austerity_keep_pct: 100,
      include_in_core_burn: true,
    });
    assert.ok(merged.includes("#template 500"));
    assert.ok(merged.includes("Remember to check statement."));
    const parsed = extractFinanceMeta(merged);
    assert.equal(parsed.found, true);
    assert.equal(parsed.error, null);
    assert.equal((parsed.data as any).austerity_keep_pct, 100);
  });
});

describe("finance-meta schema validation", () => {
  it("requires debt block for liability and forbids it for asset", () => {
    const badLiab = validateAccountMeta(
      {
        schema: 1,
        kind: "account",
        owner: "joint",
        side: "liability",
        account_type: "mortgage",
        asset_class: "debt_liability",
        liquidity_tier: "L3_long_debt",
        tax_treatment: "liability_deductible",
        include_in_runway: false,
        include_in_fire_portfolio: false,
      },
      "acc-1",
      "Mortgage"
    );
    assert.ok(badLiab.issues.some((i) => i.code === "DEBT_BLOCK_REQUIRED_FOR_LIABILITY"));

    const badAsset = validateAccountMeta(
      {
        schema: 1,
        kind: "account",
        owner: "j",
        side: "asset",
        account_type: "checking",
        asset_class: "cash",
        liquidity_tier: "T0_instant",
        tax_treatment: "exempt",
        include_in_runway: true,
        include_in_fire_portfolio: false,
        debt: {
          apr_pct: 5,
          rate_type: "fixed",
          min_payment_usd: 100,
          tax_deductible: false,
          pay_in_full_monthly: false,
        },
      },
      "acc-2",
      "Checking"
    );
    assert.ok(badAsset.issues.some((i) => i.code === "DEBT_BLOCK_FORBIDDEN_FOR_ASSET"));
  });

  it("requires amortize_months for capex_amortized", () => {
    const res = validateCategoryMeta(
      {
        schema: 1,
        kind: "category",
        spend_tier: "capex_amortized",
        owner: "joint",
        austerity_keep_pct: 0,
        include_in_core_burn: false,
      },
      "category",
      "cat-1",
      "Roof"
    );
    assert.ok(res.issues.some((i) => i.code === "AMORTIZE_MONTHS_REQUIRED"));
  });

  it("supports experience_bucket spend tier and validates age-aware & dollar-utility household_profile fields with safe defaults", () => {
    const expCat = validateCategoryMeta(
      {
        schema: 1,
        kind: "category",
        spend_tier: "experience_bucket",
        owner: "joint",
        austerity_keep_pct: 0,
        include_in_core_burn: true,
      },
      "category",
      "cat-exp",
      "Travel & Memories"
    );
    assert.equal(expCat.issues.length, 0);
    assert.equal(expCat.meta?.spend_tier, "experience_bucket");

    // Backward-compatible legacy household_profile omitting all 6 new fields
    const legacyRaw: Record<string, unknown> = { ...defaultHouseholdProfile() };
    delete legacyRaw.current_age;
    delete legacyRaw.spouse_age;
    delete legacyRaw.target_retirement_age;
    delete legacyRaw.target_retirement_annual_spend_usd;
    delete legacyRaw.annual_experience_budget_usd;
    delete legacyRaw.primary_planning_lens;
    const legacyRes = validateHouseholdProfileMeta(legacyRaw, "hp-legacy", "Household Profile");
    assert.equal(legacyRes.issues.length, 0);
    assert.equal(legacyRes.meta?.current_age, 25);
    assert.equal(legacyRes.meta?.spouse_age, 25);
    assert.equal(legacyRes.meta?.target_retirement_age, 55);
    assert.equal(legacyRes.meta?.target_retirement_annual_spend_usd, null);
    assert.equal(legacyRes.meta?.annual_experience_budget_usd, 5000);
    assert.equal(legacyRes.meta?.primary_planning_lens, "dollar_utility");

    // Out-of-range age and invalid lens fail cleanly
    const badRes = validateHouseholdProfileMeta(
      {
        ...defaultHouseholdProfile(),
        current_age: 16,
        target_retirement_age: 92,
        primary_planning_lens: "yolo_mode",
      },
      "hp-bad",
      "Household Profile"
    );
    assert.equal(badRes.meta, null);
    assert.ok(badRes.issues.some((i) => i.code === "INVALID_RANGE" && i.message.includes("current_age")));
    assert.ok(badRes.issues.some((i) => i.code === "INVALID_RANGE" && i.message.includes("target_retirement_age")));
    assert.ok(badRes.issues.some((i) => i.code === "UNKNOWN_ENUM" && i.message.includes("primary_planning_lens")));
  });
});

describe("enrichAnalyticsSnapshot SQLite ETL", () => {
  it("materializes meta_* tables, 7 views, split-safe balances, rollover math, and DELETE journal_mode", () => {
    const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "exporter-test-"));
    const dbPath = path.join(tmpDir, "db.sqlite");
    const db = new Database(dbPath);
    db.exec(`
      CREATE TABLE accounts (id TEXT PRIMARY KEY, name TEXT, offbudget INTEGER DEFAULT 0, closed INTEGER DEFAULT 0, tombstone INTEGER DEFAULT 0);
      CREATE TABLE category_groups (id TEXT PRIMARY KEY, name TEXT, is_income INTEGER DEFAULT 0, hidden INTEGER DEFAULT 0, tombstone INTEGER DEFAULT 0);
      CREATE TABLE categories (id TEXT PRIMARY KEY, name TEXT, cat_group TEXT, is_income INTEGER DEFAULT 0, hidden INTEGER DEFAULT 0, tombstone INTEGER DEFAULT 0);
      CREATE TABLE payees (id TEXT PRIMARY KEY, name TEXT, transfer_acct TEXT, tombstone INTEGER DEFAULT 0);
      CREATE TABLE notes (id TEXT PRIMARY KEY, note TEXT);
      CREATE TABLE zero_budgets (id TEXT PRIMARY KEY, month INTEGER, category TEXT, amount INTEGER DEFAULT 0, carryover INTEGER DEFAULT 0);
      CREATE TABLE transactions (id TEXT PRIMARY KEY, isParent INTEGER DEFAULT 0, isChild INTEGER DEFAULT 0, date INTEGER, amount INTEGER, acct TEXT, category TEXT, description TEXT, imported_description TEXT, transferred_id TEXT, tombstone INTEGER DEFAULT 0);

      INSERT INTO accounts VALUES ('a-chk', 'Checking [J]', 0, 0, 0);
      INSERT INTO accounts VALUES ('a-mtg', 'Mortgage', 1, 0, 0);
      INSERT INTO accounts VALUES ('a-hp', 'Household Profile', 1, 0, 0);

      INSERT INTO category_groups VALUES ('g-exp', 'Expected', 0, 0, 0);
      INSERT INTO categories VALUES ('c-groc', 'Groceries', 'g-exp', 0, 0, 0);

      INSERT INTO zero_budgets VALUES ('zb1', 202611, 'c-groc', 50000, 0);
      INSERT INTO zero_budgets VALUES ('zb2', 202612, 'c-groc', 50000, 0);

      -- Split transaction: parent -10000, children -6000 and -4000 (must NOT double count!)
      INSERT INTO transactions VALUES ('t-open', 0, 0, 20261101, 500000, 'a-chk', NULL, NULL, 'Opening', NULL, 0);
      INSERT INTO transactions VALUES ('t-par', 1, 0, 20261110, -10000, 'a-chk', NULL, NULL, 'Target', NULL, 0);
      INSERT INTO transactions VALUES ('t-ch1', 0, 1, 20261110, -6000, 'a-chk', 'c-groc', NULL, 'Target', NULL, 0);
      INSERT INTO transactions VALUES ('t-ch2', 0, 1, 20261110, -4000, 'a-chk', 'c-groc', NULL, 'Target', NULL, 0);
      INSERT INTO transactions VALUES ('t-mtg', 0, 0, 20261101, -30000000, 'a-mtg', NULL, NULL, 'Loan', NULL, 0);
    `);

    const hpNote = upsertFinanceMetaNote("", defaultHouseholdProfile());
    const chkNote = upsertFinanceMetaNote("Primary checking", {
      schema: 1,
      kind: "account",
      owner: "j",
      side: "asset",
      account_type: "checking",
      asset_class: "cash",
      liquidity_tier: "T0_instant",
      tax_treatment: "exempt",
      include_in_runway: true,
      include_in_fire_portfolio: false,
    });
    const mtgNote = upsertFinanceMetaNote("", {
      schema: 1,
      kind: "account",
      owner: "joint",
      side: "liability",
      account_type: "mortgage",
      asset_class: "debt_liability",
      liquidity_tier: "L3_long_debt",
      tax_treatment: "liability_deductible",
      include_in_runway: false,
      include_in_fire_portfolio: false,
      debt: {
        apr_pct: 6.0,
        rate_type: "fixed",
        min_payment_usd: 2000,
        maturity_date: "2041-01-01",
        tax_deductible: true,
        pay_in_full_monthly: false,
      },
    });
    db.prepare("INSERT INTO notes VALUES (?, ?)").run("account-a-hp", hpNote);
    db.prepare("INSERT INTO notes VALUES (?, ?)").run("account-a-chk", chkNote);
    db.prepare("INSERT INTO notes VALUES (?, ?)").run("account-a-mtg", mtgNote);
    db.close();

    const summary = enrichAnalyticsSnapshot(dbPath, { syncId: "test-sync", exporterCommit: "abc123" });
    assert.equal(summary.open_account_count, 2); // Household Profile excluded!
    assert.equal(summary.classified_open_account_count, 2);
    assert.equal(summary.classification_coverage_pct, 100);
    assert.equal(summary.validation_error_count, 0);

    const verifyDb = new Database(dbPath, { readonly: true });
    const jm = verifyDb.pragma("journal_mode", { simple: true });
    assert.equal(String(jm).toLowerCase(), "delete");

    const chkRow = verifyDb
      .prepare("SELECT balance_usd FROM v_account_classification WHERE account_id = 'a-chk'")
      .get() as { balance_usd: number };
    assert.equal(chkRow.balance_usd, 4900); // 5000 - 100 (NOT 5000 - 200)

    const envDec = verifyDb
      .prepare("SELECT carry_in_usd, budgeted_usd, available_usd FROM v_envelope_balances WHERE month = 202612 AND category_id = 'c-groc'")
      .get() as { carry_in_usd: number; budgeted_usd: number; available_usd: number };
    assert.equal(envDec.carry_in_usd, 400); // 500 - 100 rolled forward
    assert.equal(envDec.available_usd, 900);

    const debtRow = verifyDb
      .prepare("SELECT principal_usd, monthly_interest_burn_usd FROM v_debt_inventory WHERE account_id = 'a-mtg'")
      .get() as { principal_usd: number; monthly_interest_burn_usd: number };
    assert.equal(debtRow.principal_usd, 300000);
    assert.equal(debtRow.monthly_interest_burn_usd, 1500);

    // Verify meta_envelope_balances is materialized with idx_env_month_cat index
    const envTable = verifyDb
      .prepare("SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'meta_envelope_balances'")
      .get() as { name: string } | undefined;
    assert.equal(envTable?.name, "meta_envelope_balances");
    const envIdx = verifyDb
      .prepare("SELECT name FROM sqlite_master WHERE type = 'index' AND name = 'idx_env_month_cat'")
      .get() as { name: string } | undefined;
    assert.equal(envIdx?.name, "idx_env_month_cat");

    const hpRow = verifyDb
      .prepare(
        "SELECT current_age, spouse_age, target_retirement_age, target_retirement_annual_spend_usd, annual_experience_budget_usd, primary_planning_lens FROM meta_household_profile WHERE id = 1"
      )
      .get() as {
        current_age: number;
        spouse_age: number;
        target_retirement_age: number;
        target_retirement_annual_spend_usd: number | null;
        annual_experience_budget_usd: number;
        primary_planning_lens: string;
      };
    assert.deepEqual(hpRow, {
      current_age: 25,
      spouse_age: 25,
      target_retirement_age: 55,
      target_retirement_annual_spend_usd: null,
      annual_experience_budget_usd: 5000,
      primary_planning_lens: "dollar_utility",
    });

    verifyDb.close();
    fs.rmSync(tmpDir, { recursive: true, force: true });
  });

  it("preserves tombstoned income categories referenced by active txs, attributes joint income by account owner, and clamps future anchor date", () => {
    const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "exporter-migrated-test-"));
    const dbPath = path.join(tmpDir, "db.sqlite");
    const db = new Database(dbPath);
    const futureYear = new Date().getUTCFullYear() + 1;
    const futureDate = futureYear * 10000 + 115;

    db.exec(`
      CREATE TABLE accounts (id TEXT PRIMARY KEY, name TEXT, offbudget INTEGER DEFAULT 0, closed INTEGER DEFAULT 0, tombstone INTEGER DEFAULT 0);
      CREATE TABLE category_groups (id TEXT PRIMARY KEY, name TEXT, is_income INTEGER DEFAULT 0, hidden INTEGER DEFAULT 0, tombstone INTEGER DEFAULT 0);
      CREATE TABLE categories (id TEXT PRIMARY KEY, name TEXT, cat_group TEXT, is_income INTEGER DEFAULT 0, hidden INTEGER DEFAULT 0, tombstone INTEGER DEFAULT 0);
      CREATE TABLE payees (id TEXT PRIMARY KEY, name TEXT, transfer_acct TEXT, tombstone INTEGER DEFAULT 0);
      CREATE TABLE notes (id TEXT PRIMARY KEY, note TEXT);
      CREATE TABLE zero_budgets (id TEXT PRIMARY KEY, month INTEGER, category TEXT, amount INTEGER DEFAULT 0, carryover INTEGER DEFAULT 0);
      CREATE TABLE transactions (id TEXT PRIMARY KEY, isParent INTEGER DEFAULT 0, isChild INTEGER DEFAULT 0, date INTEGER, amount INTEGER, acct TEXT, category TEXT, description TEXT, imported_description TEXT, transferred_id TEXT, tombstone INTEGER DEFAULT 0);

      INSERT INTO accounts VALUES ('a-chk-j', 'Checking [J]', 0, 0, 0);
      INSERT INTO accounts VALUES ('a-chk-p', 'Checking [P]', 0, 0, 0);
      INSERT INTO accounts VALUES ('a-hp', 'Household Profile', 1, 0, 0);

      INSERT INTO category_groups VALUES ('g-inc', 'Income', 1, 0, 0);
      INSERT INTO category_groups VALUES ('g-exp', 'Expected', 0, 0, 0);
      INSERT INTO categories VALUES ('c-inc-joint', 'Income', 'g-inc', 1, 0, 0);
      INSERT INTO categories VALUES ('c-inc-old-p', 'Salary [P]', 'g-inc', 1, 0, 1);
      INSERT INTO categories VALUES ('c-inc-unused-tomb', 'Deleted Unused', 'g-inc', 1, 0, 1);
      INSERT INTO categories VALUES ('c-groc', 'Groceries', 'g-exp', 0, 0, 0);

      -- Active tx referencing tombstoned category c-inc-old-p
      INSERT INTO transactions VALUES ('t-p-old', 0, 0, 20261115, 400000, 'a-chk-p', 'c-inc-old-p', NULL, 'Employer P', NULL, 0);
      -- Active tx referencing joint Income category into [J] account
      INSERT INTO transactions VALUES ('t-j-new', 0, 0, 20261201, 500000, 'a-chk-j', 'c-inc-joint', NULL, 'Employer J', NULL, 0);
      -- Future-dated scheduled tx that must NOT push source_max_tx_date past today
      INSERT INTO transactions VALUES ('t-future', 0, 0, ${futureDate}, -5000, 'a-chk-j', 'c-groc', NULL, 'Future', NULL, 0);
    `);

    db.prepare("INSERT INTO notes VALUES (?, ?)").run("account-a-hp", upsertFinanceMetaNote("", defaultHouseholdProfile()));
    db.prepare("INSERT INTO notes VALUES (?, ?)").run(
      "account-a-chk-j",
      upsertFinanceMetaNote("", {
        schema: 1,
        kind: "account",
        owner: "j",
        side: "asset",
        account_type: "checking",
        asset_class: "cash",
        liquidity_tier: "T0_instant",
        tax_treatment: "exempt",
        include_in_runway: true,
        include_in_fire_portfolio: false,
      })
    );
    db.prepare("INSERT INTO notes VALUES (?, ?)").run(
      "account-a-chk-p",
      upsertFinanceMetaNote("", {
        schema: 1,
        kind: "account",
        owner: "p",
        side: "asset",
        account_type: "checking",
        asset_class: "cash",
        liquidity_tier: "T0_instant",
        tax_treatment: "exempt",
        include_in_runway: true,
        include_in_fire_portfolio: false,
      })
    );
    db.prepare("INSERT INTO notes VALUES (?, ?)").run(
      "g-inc",
      upsertFinanceMetaNote("", {
        schema: 1,
        kind: "category_group",
        spend_tier: "income_primary",
        owner: "joint",
        austerity_keep_pct: 100,
        include_in_core_burn: false,
      })
    );
    db.close();

    const summary = enrichAnalyticsSnapshot(dbPath, { syncId: "test-migrated" });
    const now = new Date();
    const todayYyyymmdd =
      now.getUTCFullYear() * 10000 + (now.getUTCMonth() + 1) * 100 + now.getUTCDate();
    assert.ok(summary.source_max_tx_date !== null && summary.source_max_tx_date <= todayYyyymmdd);

    const verifyDb = new Database(dbPath, { readonly: true });
    // Tombstoned category with active tx IS preserved with inferred [P] owner
    const oldP = verifyDb
      .prepare("SELECT is_income, is_hidden, owner FROM meta_categories WHERE category_id = 'c-inc-old-p'")
      .get() as { is_income: number; is_hidden: number; owner: string } | undefined;
    assert.deepEqual(oldP, { is_income: 1, is_hidden: 1, owner: "p" });

    // Unused tombstoned category is NOT included
    const unused = verifyDb
      .prepare("SELECT category_id FROM meta_categories WHERE category_id = 'c-inc-unused-tomb'")
      .get();
    assert.equal(unused, undefined);

    // Joint Income tx deposited into [J] account attributes to 'j' via v_income_transactions
    const incRows = verifyDb
      .prepare("SELECT tx_id, effective_owner, amount_usd FROM v_income_transactions ORDER BY tx_id")
      .all() as Array<{ tx_id: string; effective_owner: string; amount_usd: number }>;
    assert.deepEqual(incRows, [
      { tx_id: "t-j-new", effective_owner: "j", amount_usd: 5000 },
      { tx_id: "t-p-old", effective_owner: "p", amount_usd: 4000 },
    ]);

    verifyDb.close();
    fs.rmSync(tmpDir, { recursive: true, force: true });
  });
});

describe("strict read-only daemon guarantee", () => {
  it("never imports or calls @actual-app/api mutation methods in daemon files", () => {
    const srcDir = path.resolve(import.meta.dirname, "..");
    const indexSrc = fs.readFileSync(path.join(srcDir, "index.ts"), "utf-8");
    const roSrc = fs.readFileSync(path.join(srcDir, "actual-readonly.ts"), "utf-8");
    const forbidden = ["updateTransaction", "importTransactions", "updateAccount", "updateNote", "batchBudgetUpdates"];
    for (const fn of forbidden) {
      assert.equal(indexSrc.includes(fn), false, `index.ts must not reference ${fn}`);
      assert.equal(roSrc.includes(fn), false, `actual-readonly.ts must not reference ${fn}`);
    }
  });
});
