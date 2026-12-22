import { execFileSync } from "child_process";
import fs from "fs";
import path from "path";
import Database from "better-sqlite3";
import { ensurePrivateDir } from "../browser.js";
import { hasFinanceMetaBlock } from "../capture/actual.js";
import { parseOwnerTag } from "../config.js";
import {
  AccountTruthRow,
  CategoryMonthTruthRow,
  ExportStatusInfo,
  GroundTruthLedger,
  InspectorConfig,
  MetaValidationIssue,
  SplitParityCheck
} from "../types.js";

function tableExists(db: Database.Database, name: string): boolean {
  const row = db
    .prepare("SELECT 1 AS ok FROM sqlite_master WHERE type IN ('table','view') AND name = ?")
    .get(name) as { ok?: number } | undefined;
  return Boolean(row?.ok);
}

function getTableColumns(db: Database.Database, tableName: string): Set<string> {
  if (!tableExists(db, tableName)) return new Set();
  const rows = db.prepare(`PRAGMA table_info(${tableName})`).all() as Array<{ name: string }>;
  return new Set(rows.map((r) => r.name));
}

function intDateToMonth(dateInt: number): string {
  const s = String(dateInt);
  if (s.length >= 6) {
    return `${s.slice(0, 4)}-${s.slice(4, 6)}`;
  }
  return "unknown";
}

function intMonthToString(monthInt: number): string {
  const s = String(monthInt);
  if (s.length === 6) return `${s.slice(0, 4)}-${s.slice(4, 6)}`;
  return s;
}

function epochToTodayIntDate(epochSec: number): number {
  const d = new Date(epochSec * 1000);
  const yyyy = d.getUTCFullYear();
  const mm = String(d.getUTCMonth() + 1).padStart(2, "0");
  const dd = String(d.getUTCDate()).padStart(2, "0");
  return Number(`${yyyy}${mm}${dd}`);
}

export function loadGroundTruthFromSqlite(
  sqlitePath: string,
  source: "actual_crdt_api" | "analytics_sqlite",
  nowEpochSec: number = Math.floor(Date.now() / 1000)
): GroundTruthLedger {
  const db = new Database(sqlitePath, { readonly: true, fileMustExist: true });
  const todayIntDate = epochToTodayIntDate(nowEpochSec);
  try {
    // 1. Export Freshness (canonical columns: exported_at_utc, exported_at_epoch, source_tx_count)
    // Clamp anchor date <= today so future-dated scheduled txs cannot skew rolling windows
    const fallbackRow = db
      .prepare(
        `SELECT MIN(MAX(date), ?) AS max_date, COUNT(*) AS tx_count
         FROM transactions
         WHERE tombstone = 0 AND (isParent IS NULL OR isParent = 0)`
      )
      .get(todayIntDate) as { max_date: number | null; tx_count: number };

    let exportStatus: ExportStatusInfo = {
      metaSchemaPresent: false,
      exportedAtUtc: null,
      exportedAtEpoch: null,
      ageSeconds: null,
      sourceTxCount: null,
      fallbackLatestTxDate: fallbackRow?.max_date ?? null,
      fallbackTxCount: fallbackRow?.tx_count ?? 0
    };

    const hasMetaExport = tableExists(db, "meta_export_status");
    const hasMetaAccounts = tableExists(db, "meta_accounts");
    const hasMetaValidation = tableExists(db, "meta_validation_issues");

    if (hasMetaExport) {
      const cols = getTableColumns(db, "meta_export_status");
      const metaRow = db.prepare("SELECT * FROM meta_export_status LIMIT 1").get() as
        | Record<string, unknown>
        | undefined;
      if (metaRow) {
        const exportedAtUtc =
          typeof metaRow.exported_at_utc === "string" ? metaRow.exported_at_utc : null;
        const exportedAtEpoch =
          typeof metaRow.exported_at_epoch === "number"
            ? metaRow.exported_at_epoch
            : exportedAtUtc
              ? Math.floor(Date.parse(exportedAtUtc) / 1000)
              : null;
        const sourceTxCount =
          typeof metaRow.source_tx_count === "number" ? metaRow.source_tx_count : null;
        exportStatus = {
          metaSchemaPresent: hasMetaAccounts || cols.has("exported_at_epoch"),
          exportedAtUtc,
          exportedAtEpoch,
          ageSeconds: exportedAtEpoch !== null ? Math.max(0, nowEpochSec - exportedAtEpoch) : null,
          sourceTxCount,
          fallbackLatestTxDate: fallbackRow?.max_date ?? null,
          fallbackTxCount: fallbackRow?.tx_count ?? 0
        };
      }
    } else if (hasMetaAccounts) {
      exportStatus.metaSchemaPresent = true;
    }

    // 2. Split-Transaction Parity Check (isChild=0 vs isParent=0)
    const parityRow = db
      .prepare(
        `SELECT
           COALESCE(SUM(CASE WHEN (t.isChild IS NULL OR t.isChild = 0) THEN t.amount ELSE 0 END), 0) AS sum_child_zero,
           COALESCE(SUM(CASE WHEN (t.isParent IS NULL OR t.isParent = 0) THEN t.amount ELSE 0 END), 0) AS sum_parent_zero
         FROM transactions t
         JOIN accounts a ON a.id = t.acct
         WHERE t.tombstone = 0 AND a.tombstone = 0 AND a.closed = 0`
      )
      .get() as { sum_child_zero: number; sum_parent_zero: number };

    const splitParity: SplitParityCheck = {
      sumIsChildZeroCents: parityRow.sum_child_zero,
      sumIsParentZeroCents: parityRow.sum_parent_zero,
      deltaCents: parityRow.sum_child_zero - parityRow.sum_parent_zero,
      isBalanced: parityRow.sum_child_zero === parityRow.sum_parent_zero
    };

    // 3. Accounts, Balances, Notes, and Metadata Coverage
    const notesMap = new Map<string, string>();
    if (tableExists(db, "notes")) {
      const noteRows = db.prepare("SELECT id, note FROM notes").all() as Array<{
        id: string;
        note: string | null;
      }>;
      for (const nr of noteRows) {
        if (nr.note) notesMap.set(nr.id, nr.note);
      }
    }

    const metaAccountMap = new Map<
      string,
      {
        is_classified?: number;
        asset_class?: string;
        liquidity_tier?: string;
        tax_status?: string;
        include_in_runway?: number;
      }
    >();
    if (hasMetaAccounts) {
      const maCols = getTableColumns(db, "meta_accounts");
      const idCol = maCols.has("account_id") ? "account_id" : "id";
      const maRows = db.prepare(`SELECT * FROM meta_accounts`).all() as Array<
        Record<string, unknown>
      >;
      for (const r of maRows) {
        const key = String(r[idCol] || "");
        if (!key) continue;
        metaAccountMap.set(key, {
          is_classified: typeof r.is_classified === "number" ? r.is_classified : undefined,
          asset_class: typeof r.asset_class === "string" ? r.asset_class : undefined,
          liquidity_tier: typeof r.liquidity_tier === "string" ? r.liquidity_tier : undefined,
          tax_status:
            typeof r.tax_treatment === "string"
              ? r.tax_treatment
              : typeof r.tax_status === "string"
                ? r.tax_status
                : undefined,
          include_in_runway:
            typeof r.include_in_runway === "number" ? r.include_in_runway : undefined
        });
      }
    }

    const rawAccounts = db
      .prepare(
        `SELECT
           a.id,
           a.name,
           COALESCE(a.offbudget, 0) AS offbudget,
           COALESCE(a.closed, 0) AS closed,
           COALESCE(SUM(CASE WHEN t.tombstone = 0 AND (t.isParent IS NULL OR t.isParent = 0) THEN t.amount ELSE 0 END), 0) AS balance_cents
         FROM accounts a
         LEFT JOIN transactions t ON t.acct = a.id
         WHERE a.tombstone = 0
         GROUP BY a.id, a.name, a.offbudget, a.closed
         ORDER BY a.offbudget ASC, a.closed ASC, a.name ASC`
      )
      .all() as Array<{
      id: string;
      name: string;
      offbudget: number;
      closed: number;
      balance_cents: number;
    }>;

    const accounts: AccountTruthRow[] = rawAccounts.map((a) => {
      const noteText = notesMap.get(`account-${a.id}`) ?? null;
      const meta = metaAccountMap.get(a.id);
      const isClassified =
        meta !== undefined
          ? meta.is_classified !== undefined
            ? meta.is_classified === 1
            : Boolean(meta.asset_class)
          : hasFinanceMetaBlock(noteText);
      return {
        id: a.id,
        name: a.name,
        offbudget: a.offbudget === 1,
        closed: a.closed === 1,
        ownerTag: parseOwnerTag(a.name),
        balanceCents: a.balance_cents,
        noteText,
        isClassified,
        assetClass: meta?.asset_class ?? null,
        liquidityTier: meta?.liquidity_tier ?? null,
        taxStatus: meta?.tax_status ?? null,
        includeInRunway: meta?.include_in_runway !== 0
      };
    });

    const openAccounts = accounts.filter((a) => !a.closed);
    const netWorthCents = openAccounts.reduce((acc, a) => acc + a.balanceCents, 0);
    const onBudgetTotalCents = openAccounts
      .filter((a) => !a.offbudget)
      .reduce((acc, a) => acc + a.balanceCents, 0);
    const offBudgetTotalCents = openAccounts
      .filter((a) => a.offbudget)
      .reduce((acc, a) => acc + a.balanceCents, 0);

    // Liquid Cash & Credit Card Float
    // Strictly align with Page 01 #102: T0_instant + T1_near_cash + L0_revolving_float where include_in_runway = 1
    let liquidCashCents = 0;
    let creditCardFloatCents = 0;
    if (hasMetaAccounts && openAccounts.some((a) => Boolean(a.liquidityTier))) {
      for (const a of openAccounts) {
        const meta = metaAccountMap.get(a.id);
        const includeInRunway = meta?.include_in_runway !== 0;
        if (!includeInRunway) continue;
        if (a.liquidityTier === "T0_instant" || a.liquidityTier === "T1_near_cash") {
          liquidCashCents += a.balanceCents;
        } else if (a.liquidityTier === "L0_revolving_float") {
          creditCardFloatCents += a.balanceCents;
          liquidCashCents += a.balanceCents;
        }
      }
    } else {
      // Fallback before meta_accounts: all open on-budget accounts represent deployable liquid cash net of CC float
      liquidCashCents = onBudgetTotalCents;
      creditCardFloatCents = openAccounts
        .filter(
          (a) =>
            !a.offbudget &&
            (a.balanceCents < 0 ||
              /card|visa|mastercard|amex|discover|savor|quicksilver|venture/i.test(a.name))
        )
        .reduce((acc, a) => acc + a.balanceCents, 0);
    }

    // 4. Monthly Cashflow (Income vs Operating Spend; exclude transfers via transferred_id, clamp <= today)
    const txMonthly = db
      .prepare(
        `SELECT
           t.date,
           t.amount,
           COALESCE(c.is_income, 0) AS is_income
         FROM transactions t
         JOIN accounts a ON a.id = t.acct
         LEFT JOIN categories c ON c.id = t.category
         WHERE t.tombstone = 0
           AND a.tombstone = 0
           AND a.offbudget = 0
           AND (t.isParent IS NULL OR t.isParent = 0)
           AND (t.transferred_id IS NULL OR t.transferred_id = '')
           AND t.date IS NOT NULL
           AND t.date <= ?`
      )
      .all(todayIntDate) as Array<{ date: number; amount: number; is_income: number }>;

    const monthlyCashflow: GroundTruthLedger["monthlyCashflow"] = {};
    for (const row of txMonthly) {
      const month = intDateToMonth(row.date);
      if (!monthlyCashflow[month]) {
        monthlyCashflow[month] = { incomeCents: 0, operatingSpendCents: 0, netSavingsCents: 0 };
      }
      if (row.is_income === 1) {
        monthlyCashflow[month].incomeCents += row.amount;
      } else {
        // Expense amounts are negative; net outflows = -sum(amount) (naturally nets refunds!)
        monthlyCashflow[month].operatingSpendCents += -row.amount;
      }
    }
    for (const m of Object.keys(monthlyCashflow)) {
      monthlyCashflow[m].netSavingsCents =
        monthlyCashflow[m].incomeCents - monthlyCashflow[m].operatingSpendCents;
    }

    // 5. Category Budgets & Actual Envelope Rollover Semantics (zero_budgets.carryover is 0/1 deficit flag)
    const categoryBudgets: CategoryMonthTruthRow[] = [];
    if (tableExists(db, "zero_budgets") && tableExists(db, "categories")) {
      const catMeta = db
        .prepare(
          `SELECT c.id, c.name, COALESCE(c.is_income, 0) AS is_income, COALESCE(g.name, 'Uncategorized') AS group_name
           FROM categories c
           LEFT JOIN category_groups g ON g.id = c.cat_group
           WHERE c.tombstone = 0`
        )
        .all() as Array<{ id: string; name: string; is_income: number; group_name: string }>;

      const budgetRows = db
        .prepare(
          `SELECT month, category, COALESCE(amount, 0) AS amount, COALESCE(carryover, 0) AS carryover
           FROM zero_budgets
           ORDER BY category ASC, month ASC`
        )
        .all() as Array<{ month: number; category: string; amount: number; carryover: number }>;

      const activityRows = db
        .prepare(
          `SELECT
             CAST(substr(CAST(t.date AS TEXT), 1, 6) AS INTEGER) AS month,
             t.category AS category,
             COALESCE(SUM(t.amount), 0) AS activity
           FROM transactions t
           JOIN accounts a ON a.id = t.acct
           WHERE t.tombstone = 0
             AND a.tombstone = 0
             AND a.offbudget = 0
             AND (t.isParent IS NULL OR t.isParent = 0)
             AND t.category IS NOT NULL
           GROUP BY month, t.category`
        )
        .all() as Array<{ month: number; category: string; activity: number }>;

      const activityMap = new Map<string, number>();
      const monthsByCategory = new Map<string, Set<number>>();
      for (const a of activityRows) {
        activityMap.set(`${a.category}:${a.month}`, a.activity);
        if (!monthsByCategory.has(a.category)) monthsByCategory.set(a.category, new Set());
        monthsByCategory.get(a.category)!.add(a.month);
      }

      const budgetMap = new Map<string, { amount: number; carryover: boolean }>();
      for (const b of budgetRows) {
        budgetMap.set(`${b.category}:${b.month}`, {
          amount: b.amount,
          carryover: b.carryover === 1
        });
        if (!monthsByCategory.has(b.category)) monthsByCategory.set(b.category, new Set());
        monthsByCategory.get(b.category)!.add(b.month);
      }

      for (const cat of catMeta) {
        const months = Array.from(monthsByCategory.get(cat.id) || []).sort((a, b) => a - b);
        let runningAvailable = 0;
        let prevCarryover = false;
        for (const mInt of months) {
          const b = budgetMap.get(`${cat.id}:${mInt}`) || { amount: 0, carryover: false };
          const activity = activityMap.get(`${cat.id}:${mInt}`) || 0;
          // Actual Budget rollover rule: positive balance rolls forward; negative resets to 0 unless prev month carryover=1
          const carriedIn = runningAvailable >= 0 || prevCarryover ? runningAvailable : 0;
          runningAvailable = carriedIn + b.amount + activity;
          prevCarryover = b.carryover;

          categoryBudgets.push({
            categoryId: cat.id,
            categoryName: cat.name,
            groupName: cat.group_name,
            isIncome: cat.is_income === 1,
            month: intMonthToString(mInt),
            budgetedCents: b.amount,
            spentCents: activity,
            carryoverFlag: b.carryover,
            availableBalanceCents: runningAvailable
          });
        }
      }
    }

    // 6. Metadata validation issues & unclassified open accounts across 100% of open accounts
    const metaValidationIssues: MetaValidationIssue[] = [];
    if (hasMetaValidation) {
      const rows = db.prepare("SELECT * FROM meta_validation_issues").all() as Array<
        Record<string, unknown>
      >;
      for (const r of rows) {
        metaValidationIssues.push({
          entityType: String(r.entity_type || "unknown"),
          entityId: String(r.entity_id || ""),
          entityName: r.entity_name ? String(r.entity_name) : undefined,
          severity: String(r.severity || "WARN"),
          code: String(r.code || "VALIDATION_ISSUE"),
          message: String(r.message || "")
        });
      }
    }

    const unclassifiedOpenAccounts = openAccounts
      .filter((a) => !a.isClassified)
      .map((a) => ({
        id: a.id,
        name: a.name,
        offbudget: a.offbudget,
        balanceCents: a.balanceCents
      }));

    return {
      source,
      sqlitePath,
      capturedAtUtc: new Date(nowEpochSec * 1000).toISOString(),
      exportStatus,
      splitParity,
      netWorthCents,
      onBudgetTotalCents,
      offBudgetTotalCents,
      liquidCashCents,
      creditCardFloatCents,
      accounts,
      monthlyCashflow,
      categoryBudgets,
      metaValidationIssues,
      unclassifiedOpenAccounts
    };
  } finally {
    db.close();
  }
}

export function buildRemoteSnapshotScript(remoteSrc: string, remoteTmp: string): string {
  const containerTmp = `/tmp/ui-snap-${path.basename(remoteTmp)}`;
  return [
    `if [ -r "${remoteSrc}" ]; then`,
    `  if command -v sqlite3 >/dev/null 2>&1; then`,
    `    sqlite3 "${remoteSrc}" ".backup '${remoteTmp}'"`,
    `  else`,
    `    python3 -c "import sqlite3; s=sqlite3.connect('file:${remoteSrc}?mode=ro', uri=True); d=sqlite3.connect('${remoteTmp}'); s.backup(d); d.close(); s.close()"`,
    `  fi`,
    `elif docker ps --format '{{.Names}}' | grep -qx 'actual-analytics-exporter'; then`,
    `  docker exec actual-analytics-exporter node --input-type=module -e "import Database from 'better-sqlite3'; const db = new Database('/app/export/db.sqlite', { readonly: true }); try { await db.backup('${containerTmp}'); } finally { db.close(); }"`,
    `  docker cp "actual-analytics-exporter:${containerTmp}" "${remoteTmp}"`,
    `  docker exec actual-analytics-exporter rm -f "${containerTmp}" || true`,
    `else`,
    `  docker cp "grafana:/var/lib/grafana/data/actual/db.sqlite" "${remoteTmp}"`,
    `fi`
  ].join("\n");
}

export function snapshotRemoteAnalyticsSqlite(
  config: InspectorConfig,
  destPath: string
): string {
  ensurePrivateDir(path.dirname(destPath));
  const remoteTmp = `/tmp/ui-inspector-analytics-${Date.now()}.sqlite`;
  const host = config.remoteHost;
  const remoteSrc = config.remoteAnalyticsSqlitePath;

  // Verify SSH reachability per RHVP
  execFileSync("ssh", ["-o", "BatchMode=yes", "-o", "ConnectTimeout=5", host, "echo ok"], {
    stdio: "pipe"
  });

  try {
    // Safe read-only SQLite snapshot handling non-root SSH users on bjorn (/var/lib/docker is 0710 root:root)
    const backupScript = buildRemoteSnapshotScript(remoteSrc, remoteTmp);

    execFileSync("ssh", ["-o", "BatchMode=yes", host, backupScript], { stdio: "pipe" });
    execFileSync("scp", ["-q", `${host}:${remoteTmp}`, destPath], { stdio: "pipe" });
    try {
      fs.chmodSync(destPath, 0o600);
    } catch {
      // ignore
    }
    return destPath;
  } finally {
    try {
      execFileSync("ssh", ["-o", "BatchMode=yes", host, `rm -f "${remoteTmp}"`], { stdio: "pipe" });
    } catch {
      // ignore cleanup failures
    }
  }
}

export async function syncActualCrdtToLocalSqlite(
  config: InspectorConfig
): Promise<string> {
  if (!config.actualPassword || !config.actualSyncId) {
    throw new Error(
      "ACTUAL_PASSWORD and ACTUAL_SYNC_ID are required for Source B (live Actual CRDT sync)."
    );
  }
  const syncCache = path.join(config.cacheDir, "actual-crdt-sync");
  if (fs.existsSync(syncCache)) {
    fs.rmSync(syncCache, { recursive: true, force: true });
  }
  ensurePrivateDir(syncCache);

  const apiModule = (await import("@actual-app/api")) as unknown as {
    default: {
      init: (opts: { dataDir: string; serverURL: string; password: string }) => Promise<void>;
      downloadBudget: (syncId: string, opts?: { password?: string }) => Promise<void>;
      shutdown: () => Promise<void>;
    };
  };
  const api = apiModule.default;

  await api.init({
    dataDir: syncCache,
    serverURL: config.actualServerUrl,
    password: config.actualPassword
  });

  try {
    if (config.actualEncryptionPassword) {
      await api.downloadBudget(config.actualSyncId, { password: config.actualEncryptionPassword });
    } else {
      await api.downloadBudget(config.actualSyncId);
    }
  } finally {
    await api.shutdown();
  }

  // Locate downloaded db.sqlite
  const entries = fs.readdirSync(syncCache, { withFileTypes: true });
  for (const entry of entries) {
    if (entry.isDirectory()) {
      const candidate = path.join(syncCache, entry.name, "db.sqlite");
      if (fs.existsSync(candidate)) return candidate;
    }
  }
  const direct = path.join(syncCache, "db.sqlite");
  if (fs.existsSync(direct)) return direct;
  throw new Error(`Downloaded Actual CRDT budget did not produce db.sqlite in ${syncCache}`);
}
