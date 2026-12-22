import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { describe, it } from "node:test";
import Database from "better-sqlite3";
import { matchGrafanaFolder } from "../src/auth/grafana-auth.js";
import { resolveChromiumExecutable } from "../src/browser.js";
import { pruneOldRuns } from "../src/bundle.js";
import { hasFinanceMetaBlock, selectAccountsToCapture } from "../src/capture/actual.js";
import {
  buildDashboardUrl,
  detectPanelDefects,
  extractFramesFromDsQueryResponse,
  extractPrimaryNumericFromFrames
} from "../src/capture/grafana.js";
import {
  assertRemoteFirstUrl,
  normalizeFolderKey,
  parseCurrencyToCents,
  parseKeyValueVars,
  parseOwnerTag,
  redactSecrets
} from "../src/config.js";
import { reconcileAll, renderReconciliationReportMarkdown } from "../src/reconcile/engine.js";
import {
  buildRemoteSnapshotScript,
  loadGroundTruthFromSqlite
} from "../src/reconcile/ground-truth.js";
import { ActualSidebarAccount, ActualUiSnapshot, GrafanaSnapshot } from "../src/types.js";

function createSeededActualSqlite(
  dbPath: string,
  options: {
    withMeta?: boolean;
    unbalancedSplit?: boolean;
    exportAgeSeconds?: number;
    nowEpoch?: number;
    extraCheckingTxCents?: number;
    includeFutureTx?: boolean;
  } = {}
): void {
  const db = new Database(dbPath);
  // Default nowEpoch = 2026-09-25T12:00:00Z so 202609* transactions are <= today
  const nowEpoch = options.nowEpoch ?? Math.floor(Date.UTC(2026, 8, 25, 12, 0, 0) / 1000);
  db.exec(`
    CREATE TABLE accounts (
      id TEXT PRIMARY KEY,
      name TEXT NOT NULL,
      offbudget INTEGER DEFAULT 0,
      closed INTEGER DEFAULT 0,
      tombstone INTEGER DEFAULT 0
    );
    CREATE TABLE category_groups (
      id TEXT PRIMARY KEY,
      name TEXT NOT NULL,
      is_income INTEGER DEFAULT 0,
      tombstone INTEGER DEFAULT 0
    );
    CREATE TABLE categories (
      id TEXT PRIMARY KEY,
      name TEXT NOT NULL,
      cat_group TEXT,
      is_income INTEGER DEFAULT 0,
      tombstone INTEGER DEFAULT 0
    );
    CREATE TABLE transactions (
      id TEXT PRIMARY KEY,
      acct TEXT NOT NULL,
      date INTEGER NOT NULL,
      amount INTEGER NOT NULL,
      category TEXT,
      transferred_id TEXT,
      isParent INTEGER DEFAULT 0,
      isChild INTEGER DEFAULT 0,
      parent_id TEXT,
      tombstone INTEGER DEFAULT 0
    );
    CREATE TABLE zero_budgets (
      month INTEGER NOT NULL,
      category TEXT NOT NULL,
      amount INTEGER DEFAULT 0,
      carryover INTEGER DEFAULT 0
    );
    CREATE TABLE notes (
      id TEXT PRIMARY KEY,
      note TEXT
    );
  `);

  db.exec(`
    INSERT INTO accounts (id, name, offbudget, closed, tombstone) VALUES
      ('acct-chk', '360 Checking [J]', 0, 0, 0),
      ('acct-cc', 'Savor Card [J]', 0, 0, 0),
      ('acct-cd', 'Earmarked CD [Joint]', 1, 0, 0),
      ('acct-401k', '401(k) [P]', 1, 0, 0),
      ('acct-profile', 'Household Profile [Meta]', 1, 0, 0),
      ('acct-closed', 'Old Bank', 0, 1, 0);

    INSERT INTO category_groups (id, name, is_income, tombstone) VALUES
      ('grp-inc', 'Income', 1, 0),
      ('grp-living', 'Living', 0, 0);

    INSERT INTO categories (id, name, cat_group, is_income, tombstone) VALUES
      ('cat-pay', 'Payroll', 'grp-inc', 1, 0),
      ('cat-groc', 'Groceries', 'grp-living', 0, 0),
      ('cat-home', 'Home Maintenance', 'grp-living', 0, 0);

    -- Income: +$6,000.00
    INSERT INTO transactions (id, acct, date, amount, category, transferred_id, isParent, isChild, tombstone) VALUES
      ('tx-pay', 'acct-chk', 20260901, 600000, 'cat-pay', NULL, 0, 0, 0),
      -- Split parent (-$150.00) + 2 children (-$100.00 Groceries, -$50.00 Home Maint)
      ('tx-sp-parent', 'acct-chk', 20260905, -15000, NULL, NULL, 1, 0, 0),
      ('tx-sp-c1', 'acct-chk', 20260905, -10000, 'cat-groc', NULL, 0, 1, 0),
      ('tx-sp-c2', 'acct-chk', 20260905, ${options.unbalancedSplit ? -4000 : -5000}, 'cat-home', NULL, 0, 1, 0),
      -- Refund in Groceries (+$20.00) -> net groceries = $80.00
      ('tx-refund', 'acct-chk', 20260907, 2000, 'cat-groc', NULL, 0, 0, 0),
      -- Transfer from Checking to CC (-$500 checking, +$500 CC; must be excluded from spend/income)
      ('tx-xfer-out', 'acct-chk', 20260910, -50000, NULL, 'tx-xfer-in', 0, 0, 0),
      ('tx-xfer-in', 'acct-cc', 20260910, 50000, NULL, 'tx-xfer-out', 0, 0, 0),
      -- Credit card expense (-$800.00) -> CC float = -$300.00
      ('tx-cc-spend', 'acct-cc', 20260912, -80000, 'cat-groc', NULL, 0, 0, 0),
      -- Off-budget Earmarked CD (+$10,000.00, include_in_runway = 0!)
      ('tx-cd', 'acct-cd', 20260901, 1000000, NULL, NULL, 0, 0, 0),
      -- Off-budget 401k balance (+$50,000.00)
      ('tx-401k', 'acct-401k', 20260901, 5000000, NULL, NULL, 0, 0, 0),
      -- Deleted tombstone tx (must be ignored)
      ('tx-del', 'acct-chk', 20260915, -999999, 'cat-groc', NULL, 0, 0, 1);
  `);

  if (options.includeFutureTx) {
    db.exec(
      `INSERT INTO transactions (id, acct, date, amount, category, transferred_id, isParent, isChild, tombstone)
       VALUES ('tx-future', 'acct-chk', 20261231, -50000, 'cat-groc', NULL, 0, 0, 0);`
    );
  }

  if (options.extraCheckingTxCents) {
    db.prepare(
      `INSERT INTO transactions (id, acct, date, amount, category, transferred_id, isParent, isChild, tombstone)
       VALUES ('tx-extra', 'acct-chk', 20260920, ?, 'cat-groc', NULL, 0, 0, 0)`
    ).run(options.extraCheckingTxCents);
  }

  // Envelope rollover test:
  // Home Maintenance: 202608 budgeted $200, spent $0 -> rolls +$200 into 202609;
  // 202609 budgeted $100, spent -$50 -> available = $250.
  // Groceries: 202608 budgeted $100, spent -$150 (carryover=0) -> deficit resets to $0 in 202609;
  // 202609 budgeted $1,000, spent -$880 -> available = $120.
  db.exec(`
    INSERT INTO zero_budgets (month, category, amount, carryover) VALUES
      (202608, 'cat-home', 20000, 0),
      (202609, 'cat-home', 10000, 0),
      (202608, 'cat-groc', 10000, 0),
      (202609, 'cat-groc', 100000, 0);
    INSERT INTO transactions (id, acct, date, amount, category, transferred_id, isParent, isChild, tombstone) VALUES
      ('tx-aug-groc', 'acct-chk', 20260815, -15000, 'cat-groc', NULL, 0, 0, 0);
  `);

  db.exec(`
    INSERT INTO notes (id, note) VALUES
      ('account-acct-chk', 'Primary joint checking\n\`\`\`finance-meta\nasset_class: cash\nliquidity_tier: T0_instant\n\`\`\`'),
      ('account-acct-profile', '\`\`\`finance-meta\nentity: household_profile\n\`\`\`');
  `);

  if (options.withMeta) {
    const exportedEpoch = nowEpoch - (options.exportAgeSeconds ?? 60);
    const exportedUtc = new Date(exportedEpoch * 1000).toISOString();
    db.exec(`
      CREATE TABLE meta_export_status (
        exported_at_utc TEXT,
        exported_at_epoch INTEGER,
        source_tx_count INTEGER
      );
      INSERT INTO meta_export_status VALUES ('${exportedUtc}', ${exportedEpoch}, 10);

      CREATE TABLE meta_accounts (
        account_id TEXT PRIMARY KEY,
        is_classified INTEGER,
        asset_class TEXT,
        liquidity_tier TEXT,
        tax_treatment TEXT,
        include_in_runway INTEGER DEFAULT 1
      );
      INSERT INTO meta_accounts VALUES
        ('acct-chk', 1, 'cash', 'T0_instant', 'taxable_interest', 1),
        ('acct-cc', 1, 'credit_card', 'L0_revolving_float', 'exempt', 1),
        ('acct-cd', 1, 'cd', 'T1_near_cash', 'taxable_interest', 0),
        ('acct-401k', 0, NULL, NULL, NULL, 0),
        ('acct-profile', 1, 'meta', NULL, NULL, 0);

      CREATE TABLE meta_validation_issues (
        entity_type TEXT,
        entity_id TEXT,
        entity_name TEXT,
        severity TEXT,
        code TEXT,
        message TEXT
      );
      INSERT INTO meta_validation_issues VALUES
        ('account', 'acct-401k', '401(k) [P]', 'WARN', 'UNCLASSIFIED_ACCOUNT', 'Missing finance-meta block');
    `);
  }

  db.close();
}

describe("config, parsing, and Remote-First guards", () => {
  it("blocks localhost URLs unless allowLocal is true", () => {
    assert.throws(
      () => assertRemoteFirstUrl("GRAFANA_URL", "http://localhost:3000", false),
      /Remote-First guard blocked localhost/
    );
    assert.throws(
      () => assertRemoteFirstUrl("ACTUAL_SERVER_URL", "http://127.0.0.1:5006", false),
      /Remote-First guard blocked localhost/
    );
    assert.equal(
      assertRemoteFirstUrl("GRAFANA_URL", "http://127.0.0.1:3000/", true),
      "http://127.0.0.1:3000"
    );
    assert.equal(
      assertRemoteFirstUrl("GRAFANA_URL", "https://monitoring.cloud.jacobmiller22.com/", false),
      "https://monitoring.cloud.jacobmiller22.com"
    );
  });

  it("parses currency strings, owner tags, vars, and folder names", () => {
    assert.equal(parseCurrencyToCents("$1,234.56"), 123456);
    assert.equal(parseCurrencyToCents("-$42.50"), -4250);
    assert.equal(parseCurrencyToCents("($500.00)"), -50000);
    assert.equal(parseCurrencyToCents("$125.4K"), 12540000);
    assert.equal(parseCurrencyToCents("—"), null);

    assert.equal(parseOwnerTag("360 Checking [J]"), "j");
    assert.equal(parseOwnerTag("Venture Card [P]"), "p");
    assert.equal(parseOwnerTag("Savings Joint"), "joint");
    assert.equal(parseOwnerTag("Mortgage"), null);

    assert.equal(normalizeFolderKey("Financial Intelligence"), "financial-intelligence");
    assert.equal(normalizeFolderKey("financial_intelligence"), "financial-intelligence");

    const matched = matchGrafanaFolder(
      [{ id: 9, uid: "abc-123", title: "Financial Intelligence" }],
      "financial-intelligence"
    );
    assert.equal(matched?.uid, "abc-123");

    assert.deepEqual(parseKeyValueVars(["owner=j", "drawdown=30"]), { owner: "j", drawdown: "30" });
    assert.throws(() => parseKeyValueVars(["badvar"]), /Invalid --var/);
  });

  it("redacts passwords, tokens, and session cookies", () => {
    const out = redactSecrets(
      "Failed login superSecretPass123 with Bearer tok_987654 and grafana_session=abc123xyz",
      { grafanaPassword: "superSecretPass123", grafanaServiceAccountToken: "tok_987654" }
    );
    assert.ok(!out.includes("superSecretPass123"));
    assert.ok(!out.includes("tok_987654"));
    assert.ok(!out.includes("abc123xyz"));
    assert.ok(out.includes("[REDACTED]"));
  });
});

describe("Grafana DataFrame extraction & defect detection", () => {
  it("extracts DataFrames and detects query errors, No data, NaN, unit bugs, and truncation", () => {
    const frames = extractFramesFromDsQueryResponse({
      results: {
        A: {
          frames: [
            {
              schema: {
                refId: "A",
                fields: [
                  { name: "time", type: "time" },
                  { name: "net_worth", type: "number", config: { unit: "currencyUSD" } }
                ]
              },
              data: { values: [[1700000000], [54920.0]] }
            }
          ]
        }
      }
    });
    assert.equal(frames.length, 1);
    assert.equal(frames[0].rowCount, 1);
    assert.equal(extractPrimaryNumericFromFrames(frames), 54920);

    const defects = detectPanelDefects({
      id: 106,
      title: "Total Net Worth",
      type: "stat",
      rawSqlTargets: ["SELECT 1"],
      domText: "Total Net Worth NaN No data",
      hasDomErrorBadge: true,
      primaryNumericValue: 25_000_000,
      primaryDisplayText: "25000000",
      tableTruncated: true,
      frames: [{ refId: "A", fields: [], rows: [], rowCount: 0, error: "SQLite error" }]
    });
    const kinds = new Set(defects.map((d) => d.kind));
    assert.ok(kinds.has("query_error"));
    assert.ok(kinds.has("no_data"));
    assert.ok(kinds.has("nan_or_null"));
    assert.ok(kinds.has("broken_unit_suspect"));
    assert.ok(kinds.has("table_truncated_or_clipped"));

    const url = buildDashboardUrl("https://monitoring.cloud.jacobmiller22.com", "fin-05", {
      kiosk: true,
      vars: { owner: "j", "var-drawdown": "30" }
    });
    assert.ok(url.includes("var-owner=j"));
    assert.ok(url.includes("var-drawdown=30"));
  });
});

describe("Actual account selection & 4-point reconciliation", () => {
  it("defaults to all-open and always includes Household Profile in sample mode", () => {
    const accounts: ActualSidebarAccount[] = [
      { id: "1", name: "360 Checking [J]", group: "onbudget", balanceText: "$5,000", balanceCents: 500000, ownerTag: "j", hasBankSyncBadge: true },
      { id: "2", name: "Savings Joint", group: "onbudget", balanceText: "$10,000", balanceCents: 1000000, ownerTag: "joint", hasBankSyncBadge: false },
      { id: "3", name: "Savor Card [J]", group: "onbudget", balanceText: "-$300", balanceCents: -30000, ownerTag: "j", hasBankSyncBadge: true },
      { id: "4", name: "401(k) [P]", group: "offbudget", balanceText: "$50,000", balanceCents: 5000000, ownerTag: "p", hasBankSyncBadge: false },
      { id: "5", name: "Household Profile [Meta]", group: "offbudget", balanceText: "$0.00", balanceCents: 0, ownerTag: null, hasBankSyncBadge: false },
      { id: "6", name: "Closed Old", group: "closed", balanceText: "$0.00", balanceCents: 0, ownerTag: null, hasBankSyncBadge: false }
    ];

    const allOpen = selectAccountsToCapture(accounts, "all-open");
    assert.equal(allOpen.length, 5);
    assert.ok(allOpen.every((a) => a.group !== "closed"));

    const sample = selectAccountsToCapture(accounts, "sample");
    assert.ok(sample.some((a) => a.name.includes("Household Profile")));
    assert.ok(hasFinanceMetaBlock("notes\n```finance-meta\nasset_class: cash\n```"));
  });

  it("enforces camelCase split/transfer/rollover invariants and catches stale exports + unbalanced splits", () => {
    const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "ui-insp-unit-"));
    try {
      const nowEpoch = Math.floor(Date.UTC(2026, 8, 25, 12, 0, 0) / 1000);
      const crdtDb = path.join(tmp, "crdt.sqlite");
      const analyticsFreshDb = path.join(tmp, "analytics-fresh.sqlite");
      const analyticsStaleDb = path.join(tmp, "analytics-stale.sqlite");
      const unbalancedDb = path.join(tmp, "unbalanced.sqlite");
      const futureTxDb = path.join(tmp, "future-tx.sqlite");

      createSeededActualSqlite(crdtDb, { withMeta: false, nowEpoch });
      createSeededActualSqlite(analyticsFreshDb, { withMeta: true, exportAgeSeconds: 120, nowEpoch });
      createSeededActualSqlite(analyticsStaleDb, {
        withMeta: true,
        exportAgeSeconds: 100_000,
        nowEpoch,
        extraCheckingTxCents: -25000
      });
      createSeededActualSqlite(unbalancedDb, { unbalancedSplit: true, nowEpoch });
      createSeededActualSqlite(futureTxDb, { includeFutureTx: true, nowEpoch });

      const crdtLedger = loadGroundTruthFromSqlite(crdtDb, "actual_crdt_api", nowEpoch);
      const freshAnalytics = loadGroundTruthFromSqlite(analyticsFreshDb, "analytics_sqlite", nowEpoch);
      const staleAnalytics = loadGroundTruthFromSqlite(analyticsStaleDb, "analytics_sqlite", nowEpoch);
      const badSplitLedger = loadGroundTruthFromSqlite(unbalancedDb, "actual_crdt_api", nowEpoch);
      const futureLedger = loadGroundTruthFromSqlite(futureTxDb, "actual_crdt_api", nowEpoch);

      // Clamped anchor date <= today (20260925) and future tx excluded from monthlyCashflow
      assert.equal(futureLedger.exportStatus.fallbackLatestTxDate, 20260925);
      assert.equal(futureLedger.monthlyCashflow["2026-12"], undefined);

      // Verify split parent excluded (no double-counting) & balanced
      assert.equal(crdtLedger.splitParity.isBalanced, true);
      assert.equal(badSplitLedger.splitParity.isBalanced, false);

      // Checking = $5,220.00 (522000), CC = -$300.00 (-30000), On-budget = $4,920.00 (492000)
      // Off-budget = $10,000 CD + $50,000 401k = $60,000.00 (6000000); Net worth = $64,920.00 (6492000)
      // Deployable Liquid Cash MUST EXCLUDE the $10,000 Earmarked CD (include_in_runway = 0) -> $4,920.00!
      assert.equal(crdtLedger.onBudgetTotalCents, 492000);
      assert.equal(crdtLedger.offBudgetTotalCents, 6000000);
      assert.equal(crdtLedger.netWorthCents, 6492000);
      assert.equal(crdtLedger.liquidCashCents, 492000);
      assert.equal(freshAnalytics.liquidCashCents, 492000);
      assert.equal(crdtLedger.creditCardFloatCents, -30000);

      // September cashflow: Income = $6,000, Spend = $100 + $50 - $20 (refund!) + $800 (CC) = $930 (transfers excluded!)
      assert.equal(crdtLedger.monthlyCashflow["2026-09"].incomeCents, 600000);
      assert.equal(crdtLedger.monthlyCashflow["2026-09"].operatingSpendCents, 93000);

      // Envelope rollover verification: Home Maint 2026-09 available = $200 carry + $100 budget - $50 spend = $250 (25000)
      const homeSep = crdtLedger.categoryBudgets.find(
        (c) => c.categoryName === "Home Maintenance" && c.month === "2026-09"
      );
      assert.equal(homeSep?.availableBalanceCents, 25000);
      // Groceries 2026-08 deficit (-$50, carryover=0) resets to 0; 2026-09 = $1000 - $880 = $120 (12000)
      const grocSep = crdtLedger.categoryBudgets.find(
        (c) => c.categoryName === "Groceries" && c.month === "2026-09"
      );
      assert.equal(grocSep?.availableBalanceCents, 12000);

      // Graceful pre-meta degradation on crdtLedger vs meta coverage on freshAnalytics
      assert.equal(crdtLedger.exportStatus.metaSchemaPresent, false);
      assert.equal(freshAnalytics.exportStatus.metaSchemaPresent, true);
      assert.equal(freshAnalytics.unclassifiedOpenAccounts.length, 1);
      assert.equal(freshAnalytics.unclassifiedOpenAccounts[0].name, "401(k) [P]");
      assert.equal(freshAnalytics.metaValidationIssues.length, 1);

      const matchingUi: ActualUiSnapshot = {
        capturedAtUtc: new Date().toISOString(),
        actualServerUrl: "https://budget.cloud.jacobmiller22.com",
        sidebarPng: "actual/00-sidebar-accounts.png",
        onBudgetTotalCents: 492000,
        offBudgetTotalCents: 6000000,
        closedTotalCents: 0,
        accounts: [
          { id: "acct-chk", name: "360 Checking [J]", group: "onbudget", balanceText: "$5,220.00", balanceCents: 522000, ownerTag: "j", hasBankSyncBadge: true },
          { id: "acct-cc", name: "Savor Card [J]", group: "onbudget", balanceText: "-$300.00", balanceCents: -30000, ownerTag: "j", hasBankSyncBadge: true },
          { id: "acct-cd", name: "Earmarked CD [Joint]", group: "offbudget", balanceText: "$10,000.00", balanceCents: 1000000, ownerTag: "joint", hasBankSyncBadge: false },
          { id: "acct-401k", name: "401(k) [P]", group: "offbudget", balanceText: "$50,000.00", balanceCents: 5000000, ownerTag: "p", hasBankSyncBadge: false }
        ],
        budgetMonths: [
          {
            month: "2026-09",
            toBudgetText: "$0.00",
            toBudgetCents: 0,
            bandPngs: ["actual/01-budget-2026-09-band-01.png"],
            groups: [
              {
                name: "Living",
                budgetedCents: 110000,
                spentCents: -93000,
                balanceCents: 37000,
                categories: [
                  {
                    name: "Home Maintenance",
                    budgetedText: "$100.00",
                    budgetedCents: 10000,
                    spentText: "-$50.00",
                    spentCents: -5000,
                    balanceText: "$250.00",
                    balanceCents: 25000,
                    hasNote: false,
                    isOverspent: false,
                    isIncome: false
                  }
                ]
              }
            ]
          }
        ],
        accountRegisters: [],
        schedulesPng: null,
        schedules: [],
        reportsPng: null,
        reportCards: []
      };

      const matchingGrafana: GrafanaSnapshot = {
        capturedAtUtc: new Date().toISOString(),
        grafanaUrl: "https://monitoring.cloud.jacobmiller22.com",
        folderMatched: { uid: "fin-intel", title: "Financial Intelligence" },
        totalPanels: 2,
        totalDefects: 0,
        defectsByKind: {},
        dashboards: [
          {
            uid: "actual-budget-analytics",
            title: "Actual Budget Analytics",
            folderTitle: "Financial Intelligence",
            folderUid: "fin-intel",
            url: "https://monitoring.cloud.jacobmiller22.com/d/actual-budget-analytics",
            scenarioVars: {},
            capturedAtUtc: new Date().toISOString(),
            viewport: { width: 1920, height: 1080 },
            rowPngs: [],
            panelPngs: ["grafana/actual-budget-analytics/panels/panel-106.png"],
            defectPanelPngs: [],
            panels: [
              {
                id: 106,
                title: "Total Net Worth (Full Balance Sheet)",
                type: "stat",
                rawSqlTargets: [],
                domText: "$64,920.00",
                primaryNumericValue: 64920,
                primaryDisplayText: "$64,920.00",
                frames: [],
                pngPath: "grafana/actual-budget-analytics/panels/panel-106.png",
                defects: []
              },
              {
                id: 102,
                title: "Deployable Liquid Cash (Runway Reserves)",
                type: "stat",
                rawSqlTargets: [],
                domText: "$4,920.00",
                primaryNumericValue: 4920,
                primaryDisplayText: "$4,920.00",
                frames: [],
                pngPath: "grafana/actual-budget-analytics/panels/panel-102.png",
                defects: []
              }
            ],
            defects: []
          }
        ]
      };

      // Clean 4-point pass
      const passDiff = reconcileAll({
        actualUi: matchingUi,
        actualCrdt: crdtLedger,
        analyticsSqlite: freshAnalytics,
        grafana: matchingGrafana,
        thresholdCents: 100
      });
      assert.equal(passDiff.overallVerdict, "PASS");
      assert.equal(passDiff.counts.fail, 0);
      assert.equal(passDiff.metadataCoverage.unclassifiedOpenAccounts.length, 1);

      // Stale export & divergent analytics DB -> FAIL with stale_export root cause
      const failDiff = reconcileAll({
        actualUi: matchingUi,
        actualCrdt: crdtLedger,
        analyticsSqlite: staleAnalytics,
        grafana: matchingGrafana,
        thresholdCents: 100
      });
      assert.equal(failDiff.overallVerdict, "FAIL");
      assert.equal(failDiff.exportFreshness.severity, "FAIL");
      const nwMetric = failDiff.metrics.find((m) => m.metricId === "net_worth");
      assert.equal(nwMetric?.severity, "FAIL");
      assert.equal(nwMetric?.suspectedRootCause, "stale_export");

      const md = renderReconciliationReportMarkdown(failDiff);
      assert.ok(md.includes("4-Point Financial Reconciliation Report"));
      assert.ok(md.includes("401(k) [P]"));
    } finally {
      fs.rmSync(tmp, { recursive: true, force: true });
    }
  });

  it("builds non-root safe bjorn SQLite snapshot fallback script (readable -> exporter -> grafana)", () => {
    const script = buildRemoteSnapshotScript(
      "/var/lib/docker/volumes/actual-analytics-data/_data/db.sqlite",
      "/tmp/ui-inspector-analytics-123.sqlite"
    );
    assert.ok(script.includes('if [ -r "/var/lib/docker/volumes/actual-analytics-data/_data/db.sqlite" ]; then'));
    assert.ok(script.includes("elif docker ps --format '{{.Names}}' | grep -qx 'actual-analytics-exporter'; then"));
    assert.ok(script.includes("better-sqlite3"));
    assert.ok(script.includes("await db.backup("));
    assert.ok(script.includes('docker cp "actual-analytics-exporter:/tmp/ui-snap-ui-inspector-analytics-123.sqlite" "/tmp/ui-inspector-analytics-123.sqlite"'));
    assert.ok(script.includes('docker exec actual-analytics-exporter rm -f "/tmp/ui-snap-ui-inspector-analytics-123.sqlite"'));
    assert.ok(script.includes('docker cp "grafana:/var/lib/grafana/data/actual/db.sqlite" "/tmp/ui-inspector-analytics-123.sqlite"'));
  });
});

describe("browser resolver & bundle pruner", () => {
  it("picks highest cached Chromium revision and prunes only expired run dirs", () => {
    const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "ui-insp-cache-"));
    try {
      const binOld = path.join(tmp, "chromium-1100", "chrome-linux", "chrome");
      const binNew = path.join(tmp, "chromium-1248", "chrome-linux", "chrome");
      fs.mkdirSync(path.dirname(binOld), { recursive: true });
      fs.mkdirSync(path.dirname(binNew), { recursive: true });
      fs.writeFileSync(binOld, "");
      fs.writeFileSync(binNew, "");

      const found = resolveChromiumExecutable({ cacheRoots: [tmp] });
      // When Playwright's default doesn't exist, should find highest revision or a real local browser
      assert.ok(found === binNew || (found && fs.existsSync(found)));

      const outDir = path.join(tmp, "out");
      fs.mkdirSync(path.join(outDir, ".auth"), { recursive: true });
      fs.mkdirSync(path.join(outDir, "20260101-000000"), { recursive: true });
      fs.mkdirSync(path.join(outDir, "20261222-120000"), { recursive: true });

      const nowMs = Date.UTC(2026, 11, 22, 12, 0, 0);
      const oldDate = new Date(nowMs - 20 * 86_400_000);
      fs.utimesSync(path.join(outDir, "20260101-000000"), oldDate, oldDate);
      fs.utimesSync(path.join(outDir, "20261222-120000"), new Date(nowMs), new Date(nowMs));

      const removed = pruneOldRuns(outDir, 14, nowMs);
      assert.deepEqual(removed, ["20260101-000000"]);
      assert.ok(fs.existsSync(path.join(outDir, ".auth")));
      assert.ok(fs.existsSync(path.join(outDir, "20261222-120000")));
    } finally {
      fs.rmSync(tmp, { recursive: true, force: true });
    }
  });
});
