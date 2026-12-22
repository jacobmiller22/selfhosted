import fs from "fs";
import path from "path";
import { Page } from "playwright-core";
import { ensureActualAuthenticatedAndSynced } from "../auth/actual-auth.js";
import { ensurePrivateDir } from "../browser.js";
import { normalizeSlug, parseCurrencyToCents, parseOwnerTag } from "../config.js";
import {
  ActualAccountRegisterCapture,
  ActualBudgetGroupRow,
  ActualBudgetMonthCapture,
  ActualReportCard,
  ActualScheduleEntry,
  ActualSidebarAccount,
  ActualUiSnapshot,
  InspectorConfig
} from "../types.js";

export interface CaptureActualOptions {
  runDir: string;
  months?: number;
  accountsMode?: string; // "all-open" | "sample" | comma-separated account names/ids
  mobile?: boolean;
  headed?: boolean;
  redactPii?: boolean;
  syncIdleMs?: number;
  maxSyncWaitMs?: number;
}

export function hasFinanceMetaBlock(noteText: string | null | undefined): boolean {
  if (!noteText) return false;
  return /```finance-meta[\s\S]*?```/i.test(noteText);
}

export function selectAccountsToCapture(
  accounts: ActualSidebarAccount[],
  mode: string = "all-open"
): ActualSidebarAccount[] {
  const openAccounts = accounts.filter((a) => a.group !== "closed");
  const trimmed = (mode || "all-open").trim().toLowerCase();

  if (trimmed === "all-open" || trimmed === "all") {
    return openAccounts;
  }

  if (trimmed === "sample") {
    const picked = new Map<string, ActualSidebarAccount>();
    const pickFirst = (pred: (a: ActualSidebarAccount) => boolean) => {
      const found = openAccounts.find((a) => !picked.has(a.name) && pred(a));
      if (found) picked.set(found.name, found);
    };

    // Always include Household Profile if present
    pickFirst((a) => /household\s+profile/i.test(a.name));
    pickFirst((a) => a.group === "onbudget" && /checking/i.test(a.name));
    pickFirst((a) => a.group === "onbudget" && /saving|hysa/i.test(a.name));
    pickFirst((a) => /card|visa|mastercard|amex|discover|savor|quicksilver|venture/i.test(a.name));
    pickFirst((a) => a.group === "offbudget" && /401|ira|roth|brokerage|hsa|invest/i.test(a.name));
    pickFirst((a) => a.group === "offbudget" && ((a.balanceCents ?? 0) < 0 || /mortgage|loan|auto|debt/i.test(a.name)));

    // Fallback: ensure at least 3 open accounts if heuristic didn't match
    for (const a of openAccounts) {
      if (picked.size >= 6) break;
      if (!picked.has(a.name)) picked.set(a.name, a);
    }
    return Array.from(picked.values());
  }

  // Comma-separated filter by name substring or ID
  const tokens = trimmed
    .split(",")
    .map((t) => t.trim())
    .filter(Boolean);
  return openAccounts.filter((a) => {
    if (/household\s+profile/i.test(a.name)) return true;
    return tokens.some(
      (tok) => a.name.toLowerCase().includes(tok) || (a.id && a.id.toLowerCase() === tok)
    );
  });
}

async function applyActualPiiBlurIfRequested(page: Page, redactPii?: boolean): Promise<void> {
  if (!redactPii) return;
  await page.addStyleTag({
    content: `
      [data-testid*="balance"], [data-testid*="amount"], [data-testid="account-balance"] {
        filter: blur(5px) !important;
      }
    `
  });
}

async function extractSidebarAccounts(page: Page): Promise<{
  onBudgetTotalCents: number | null;
  offBudgetTotalCents: number | null;
  closedTotalCents: number | null;
  accounts: ActualSidebarAccount[];
}> {
  // Expand closed accounts section if collapsed (read-only UI toggle)
  const closedToggle = page
    .locator('[data-testid="closed-accounts-toggle"], button:has-text("Closed Accounts")')
    .first();
  if (await closedToggle.isVisible({ timeout: 1000 }).catch(() => false)) {
    const expanded = await closedToggle.getAttribute("aria-expanded").catch(() => null);
    if (expanded === "false" || expanded === null) {
      await closedToggle.click().catch(() => {});
      await page.waitForTimeout(200);
    }
  }

  const raw = await page.evaluate(() => {
    const accounts: Array<{
      id: string | null;
      name: string;
      group: "onbudget" | "offbudget" | "closed";
      balanceText: string;
      hasBankSyncBadge: boolean;
    }> = [];

    const onEl = (document.querySelector('[data-testid="sidebar-on-budget-balance"]') ||
      document.querySelector('[data-testid="__global!onbudget-accounts-balance"]') ||
      document.querySelector('[data-testid="onbudget-total"]') ||
      document.querySelector('[data-account-group="onbudget"] [data-testid="group-total"]')) as HTMLElement | null;
    const offEl = (document.querySelector('[data-testid="sidebar-off-budget-balance"]') ||
      document.querySelector('[data-testid="__global!offbudget-accounts-balance"]') ||
      document.querySelector('[data-testid="offbudget-total"]') ||
      document.querySelector('[data-account-group="offbudget"] [data-testid="group-total"]')) as HTMLElement | null;
    const closedEl = (document.querySelector('[data-testid="sidebar-closed-accounts-balance"]') ||
      document.querySelector('[data-testid="closed-total"]') ||
      document.querySelector('[data-account-group="closed"] [data-testid="group-total"]')) as HTMLElement | null;

    const onBudgetTotalText = onEl ? onEl.innerText.trim() : null;
    const offBudgetTotalText = offEl ? offEl.innerText.trim() : null;
    const closedTotalText = closedEl ? closedEl.innerText.trim() : null;

    const links = Array.from(
      document.querySelectorAll('a[href*="/accounts/"], [data-testid="account-item"]')
    );
    let currentSection: "onbudget" | "offbudget" | "closed" = "onbudget";
    for (const el of links) {
      const href = el.getAttribute("href") || "";
      const idMatch = href.match(/\/accounts\/([^/?#]+)/);
      const id = el.getAttribute("data-account-id") || (idMatch ? idMatch[1] : null);
      if (id === "onbudget") {
        currentSection = "onbudget";
        continue;
      }
      if (id === "offbudget") {
        currentSection = "offbudget";
        continue;
      }
      if (id === "closed") {
        currentSection = "closed";
        continue;
      }
      if (!id || id === "all" || href.endsWith("/accounts")) continue;

      const groupAttr =
        el.getAttribute("data-account-group") ||
        el.closest("[data-account-group]")?.getAttribute("data-account-group") ||
        currentSection;
      const group: "onbudget" | "offbudget" | "closed" =
        groupAttr === "offbudget" ? "offbudget" : groupAttr === "closed" ? "closed" : "onbudget";

      const nameEl = el.querySelector('[data-testid="account-name"], .account-name') as HTMLElement | null;
      const balEl = (el.querySelector('[data-testid="account-balance"], .account-balance') ||
        (id ? document.querySelector(`[data-testid="__global!balance-${id}"]`) : null)) as HTMLElement | null;

      let name = nameEl ? nameEl.innerText.trim() : "";
      let balanceText = balEl ? balEl.innerText.trim() : "";
      if (!name) {
        const parts = ((el as HTMLElement).innerText || "")
          .split(/\n+/)
          .map((s) => s.trim())
          .filter(Boolean);
        name = parts[0] || "";
        balanceText = parts[1] || "";
      }
      if (!name) continue;

      const hasBankSyncBadge = Boolean(
        el.querySelector('[data-testid="bank-sync-badge"], [aria-label*="sync" i]')
      );
      accounts.push({ id, name, group, balanceText, hasBankSyncBadge });
    }

    return { onBudgetTotalText, offBudgetTotalText, closedTotalText, accounts };
  });

  const parsedAccounts: ActualSidebarAccount[] = raw.accounts.map((a) => ({
    id: a.id,
    name: a.name,
    group: a.group,
    balanceText: a.balanceText,
    balanceCents: parseCurrencyToCents(a.balanceText),
    ownerTag: parseOwnerTag(a.name),
    hasBankSyncBadge: a.hasBankSyncBadge
  }));

  const sumGroup = (g: "onbudget" | "offbudget" | "closed"): number | null => {
    const items = parsedAccounts.filter((a) => a.group === g && a.balanceCents !== null);
    if (items.length === 0) return null;
    return items.reduce((acc, a) => acc + (a.balanceCents || 0), 0);
  };

  return {
    onBudgetTotalCents: parseCurrencyToCents(raw.onBudgetTotalText) ?? sumGroup("onbudget"),
    offBudgetTotalCents: parseCurrencyToCents(raw.offBudgetTotalText) ?? sumGroup("offbudget"),
    closedTotalCents: parseCurrencyToCents(raw.closedTotalText) ?? sumGroup("closed"),
    accounts: parsedAccounts
  };
}

async function captureBudgetMonth(
  page: Page,
  actualDir: string,
  runDir: string,
  fallbackMonth: string
): Promise<ActualBudgetMonthCapture> {
  const meta = await page.evaluate((fbMonth) => {
    const monthEl = document.querySelector('[data-testid="budget-month"], [data-budget-month]') as HTMLElement | null;
    const month =
      monthEl?.getAttribute("data-budget-month") ||
      monthEl?.innerText?.trim() ||
      fbMonth;
    const toBudgetEl = document.querySelector('[data-testid="to-budget-amount"]') as HTMLElement | null;
    const toBudgetText = toBudgetEl ? toBudgetEl.innerText.trim() : null;

    const groups: Array<{
      name: string;
      categories: Array<{
        name: string;
        budgetedText: string;
        spentText: string;
        balanceText: string;
        hasNote: boolean;
        isOverspent: boolean;
        isIncome: boolean;
      }>;
    }> = [];

    const groupNodes = Array.from(document.querySelectorAll('[data-testid="category-group"]'));
    for (const gNode of groupNodes) {
      const gName =
        (gNode.querySelector('[data-testid="category-group-name"]') as HTMLElement | null)?.innerText.trim() ||
        "Uncategorized";
      const isIncomeGroup = gNode.getAttribute("data-is-income") === "true" || /income/i.test(gName);
      const cats: Array<{
        name: string;
        budgetedText: string;
        spentText: string;
        balanceText: string;
        hasNote: boolean;
        isOverspent: boolean;
        isIncome: boolean;
      }> = [];
      for (const cNode of Array.from(gNode.querySelectorAll('[data-testid="category-row"]'))) {
        const cName =
          (cNode.querySelector('[data-testid="category-name"]') as HTMLElement | null)?.innerText.trim() || "";
        if (!cName) continue;
        const budgetedText =
          (cNode.querySelector('[data-testid="category-budgeted"]') as HTMLElement | null)?.innerText.trim() || "0.00";
        const spentText =
          (cNode.querySelector('[data-testid="category-spent"]') as HTMLElement | null)?.innerText.trim() || "0.00";
        const balanceText =
          (cNode.querySelector('[data-testid="category-balance"]') as HTMLElement | null)?.innerText.trim() || "0.00";
        const hasNote = Boolean(cNode.querySelector('[data-testid="category-note-icon"]'));
        const isOverspent =
          cNode.getAttribute("data-overspent") === "true" || balanceText.startsWith("-");
        cats.push({
          name: cName,
          budgetedText,
          spentText,
          balanceText,
          hasNote,
          isOverspent,
          isIncome: isIncomeGroup
        });
      }
      groups.push({ name: gName, categories: cats });
    }

    return { month, toBudgetText, groups };
  }, fallbackMonth);

  const monthSlug = normalizeSlug(meta.month) || fallbackMonth;
  const bandPngs: string[] = [];

  const scrollHeight = await page.evaluate(() => {
    const el =
      (document.querySelector('[data-testid="budget-table"]') as HTMLElement | null) ||
      (document.scrollingElement as HTMLElement);
    return el ? el.scrollHeight : window.innerHeight;
  });

  let band = 0;
  for (let y = 0; y <= Math.max(0, scrollHeight - 200); y += 750) {
    await page.evaluate((top) => {
      const el =
        (document.querySelector('[data-testid="budget-table"]') as HTMLElement | null) ||
        (document.scrollingElement as HTMLElement);
      if (el) el.scrollTop = top;
      window.scrollTo(0, top);
    }, y);
    await page.waitForTimeout(200);
    band += 1;
    const rel = path.relative(
      runDir,
      path.join(actualDir, `01-budget-${monthSlug}-band-${String(band).padStart(2, "0")}.png`)
    );
    await page.screenshot({ path: path.join(runDir, rel) });
    bandPngs.push(rel);
    if (scrollHeight <= 1080) break;
  }

  const parsedGroups: ActualBudgetGroupRow[] = meta.groups.map((g) => {
    const categories = g.categories.map((c) => ({
      name: c.name,
      budgetedText: c.budgetedText,
      budgetedCents: parseCurrencyToCents(c.budgetedText),
      spentText: c.spentText,
      spentCents: parseCurrencyToCents(c.spentText),
      balanceText: c.balanceText,
      balanceCents: parseCurrencyToCents(c.balanceText),
      hasNote: c.hasNote,
      isOverspent: c.isOverspent,
      isIncome: c.isIncome
    }));
    return {
      name: g.name,
      budgetedCents: categories.reduce((acc, c) => acc + (c.budgetedCents || 0), 0),
      spentCents: categories.reduce((acc, c) => acc + (c.spentCents || 0), 0),
      balanceCents: categories.reduce((acc, c) => acc + (c.balanceCents || 0), 0),
      categories
    };
  });

  return {
    month: meta.month,
    toBudgetText: meta.toBudgetText,
    toBudgetCents: parseCurrencyToCents(meta.toBudgetText),
    bandPngs,
    groups: parsedGroups
  };
}

export async function captureActualUi(
  page: Page,
  config: InspectorConfig,
  options: CaptureActualOptions
): Promise<ActualUiSnapshot> {
  const actualDir = path.join(options.runDir, "actual");
  ensurePrivateDir(actualDir);

  await page.setViewportSize({ width: 1920, height: 1080 });
  await ensureActualAuthenticatedAndSynced(page, config, {
    headed: options.headed,
    syncIdleMs: options.syncIdleMs,
    maxSyncWaitMs: options.maxSyncWaitMs
  });
  await applyActualPiiBlurIfRequested(page, options.redactPii);

  // 1. Sidebar Accounts
  const sidebarData = await extractSidebarAccounts(page);
  const sidebarRel = path.relative(options.runDir, path.join(actualDir, "00-sidebar-accounts.png"));
  const sidebarLoc = page.locator('[data-testid="sidebar"], nav').first();
  if (await sidebarLoc.isVisible({ timeout: 1000 }).catch(() => false)) {
    await sidebarLoc.screenshot({ path: path.join(options.runDir, sidebarRel) });
  } else {
    await page.screenshot({ path: path.join(options.runDir, sidebarRel) });
  }

  // 2. Budget View (Current + Prior Months)
  const budgetMonths: ActualBudgetMonthCapture[] = [];
  const budgetLink = page.locator('a[href*="/budget"], [data-testid="nav-budget"]').first();
  if (await budgetLink.isVisible({ timeout: 1500 }).catch(() => false)) {
    await budgetLink.click();
    await page.waitForTimeout(300);
  } else {
    await page.goto(`${config.actualServerUrl}/budget`, { waitUntil: "domcontentloaded" }).catch(() => {});
  }

  const numMonths = Math.max(1, options.months ?? 2);
  const now = new Date();
  for (let m = 0; m < numMonths; m++) {
    const dt = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth() - m, 1));
    const fallbackMonth = `${dt.getUTCFullYear()}-${String(dt.getUTCMonth() + 1).padStart(2, "0")}`;
    const captured = await captureBudgetMonth(page, actualDir, options.runDir, fallbackMonth);
    budgetMonths.push(captured);

    if (m < numMonths - 1) {
      const prevBtn = page
        .locator('[data-testid="prev-month-button"], button[aria-label*="Previous month" i]')
        .first();
      if (await prevBtn.isVisible({ timeout: 1500 }).catch(() => false)) {
        await prevBtn.click();
        await page.waitForTimeout(350);
      } else {
        break;
      }
    }
  }

  // 3. Account Registers & Read-Only Account Notes Drawers (default: all-open)
  const targetAccounts = selectAccountsToCapture(
    sidebarData.accounts,
    options.accountsMode || "all-open"
  );
  const accountRegisters: ActualAccountRegisterCapture[] = [];

  for (const acct of targetAccounts) {
    const slug = normalizeSlug(acct.name) || acct.id || "account";
    if (acct.id) {
      await page
        .goto(`${config.actualServerUrl}/accounts/${encodeURIComponent(acct.id)}`, {
          waitUntil: "domcontentloaded",
          timeout: 20_000
        })
        .catch(() => {});
    } else {
      const link = page.locator(`a:has-text("${acct.name}")`).first();
      if (await link.isVisible({ timeout: 1000 }).catch(() => false)) {
        await link.click();
      }
    }
    await page.waitForTimeout(300);

    const registerRel = path.relative(options.runDir, path.join(actualDir, `02-account-${slug}.png`));
    await page.screenshot({ path: path.join(options.runDir, registerRel) });

    const regData = await page.evaluate(() => {
      const clearedEl = document.querySelector('[data-testid="cleared-balance"]') as HTMLElement | null;
      const unclearedEl = document.querySelector('[data-testid="uncleared-balance"]') as HTMLElement | null;
      const workingEl = document.querySelector('[data-testid="working-balance"]') as HTMLElement | null;
      const clearedText = clearedEl ? clearedEl.innerText.trim() : null;
      const unclearedText = unclearedEl ? unclearedEl.innerText.trim() : null;
      const workingText = workingEl ? workingEl.innerText.trim() : null;

      const txRows = Array.from(document.querySelectorAll('[data-testid="transaction-row"]'))
        .slice(0, 20)
        .map((row) => ({
          date: (row.querySelector('[data-testid="tx-date"]') as HTMLElement | null)?.innerText.trim() || "",
          payee: (row.querySelector('[data-testid="tx-payee"]') as HTMLElement | null)?.innerText.trim() || "",
          category: (row.querySelector('[data-testid="tx-category"]') as HTMLElement | null)?.innerText.trim() || "",
          amountText: (row.querySelector('[data-testid="tx-amount"]') as HTMLElement | null)?.innerText.trim() || "",
          cleared: row.getAttribute("data-cleared") !== "false"
        }));

      return { clearedText, unclearedText, workingText, txRows };
    });

    // Open Account Notes drawer strictly read-only, extract text, then press Escape to close
    let noteText: string | null = null;
    let notesRel: string | null = null;
    const notesBtn = page
      .locator('[data-testid="account-notes-button"], button[aria-label*="Notes" i], button:has-text("Notes")')
      .first();
    if (await notesBtn.isVisible({ timeout: 1000 }).catch(() => false)) {
      await notesBtn.click();
      await page.waitForTimeout(250);

      noteText = await page.evaluate(() => {
        const el = (document.querySelector('[data-testid="account-notes-content"]') ||
          document.querySelector('[data-testid="notes-drawer"] textarea') ||
          document.querySelector('[data-testid="notes-drawer"]')) as
          | HTMLTextAreaElement
          | HTMLElement
          | null;
        if (!el) return null;
        if ("value" in el && typeof el.value === "string") return el.value;
        return el.innerText || null;
      });

      notesRel = path.relative(options.runDir, path.join(actualDir, `02-account-${slug}-notes.png`));
      await page.screenshot({ path: path.join(options.runDir, notesRel) });

      await page.keyboard.press("Escape").catch(() => {});
      await page.waitForTimeout(150);
    }

    accountRegisters.push({
      accountId: acct.id,
      accountName: acct.name,
      group: acct.group,
      ownerTag: acct.ownerTag,
      clearedBalanceCents: parseCurrencyToCents(regData.clearedText),
      unclearedBalanceCents: parseCurrencyToCents(regData.unclearedText),
      workingBalanceCents: parseCurrencyToCents(regData.workingText) ?? acct.balanceCents,
      noteText,
      hasFinanceMetaBlock: hasFinanceMetaBlock(noteText),
      registerPng: registerRel,
      notesPng: notesRel,
      sampleTransactions: regData.txRows.map((t) => ({
        date: t.date,
        payee: t.payee,
        category: t.category,
        amountText: t.amountText,
        amountCents: parseCurrencyToCents(t.amountText),
        cleared: t.cleared
      }))
    });
  }

  // 4. Schedules
  let schedulesPng: string | null = null;
  const schedules: ActualScheduleEntry[] = [];
  const schedLink = page.locator('a[href*="/schedules"], [data-testid="nav-schedules"]').first();
  if (await schedLink.isVisible({ timeout: 1000 }).catch(() => false)) {
    await schedLink.click();
    await page.waitForTimeout(300);
    schedulesPng = path.relative(options.runDir, path.join(actualDir, "03-schedules.png"));
    await page.screenshot({ path: path.join(options.runDir, schedulesPng) });
    const rawSched = await page.evaluate(() =>
      Array.from(document.querySelectorAll('[data-testid="schedule-row"]')).map((r) => ({
        name: (r.querySelector('[data-testid="schedule-name"]') as HTMLElement | null)?.innerText.trim() || "",
        nextDate: (r.querySelector('[data-testid="schedule-date"]') as HTMLElement | null)?.innerText.trim() || "",
        amountText: (r.querySelector('[data-testid="schedule-amount"]') as HTMLElement | null)?.innerText.trim() || "",
        status: (r.querySelector('[data-testid="schedule-status"]') as HTMLElement | null)?.innerText.trim() || ""
      }))
    );
    for (const s of rawSched) {
      schedules.push({ ...s, amountCents: parseCurrencyToCents(s.amountText) });
    }
  }

  // 5. Reports
  let reportsPng: string | null = null;
  const reportCards: ActualReportCard[] = [];
  const reportsLink = page.locator('a[href*="/reports"], [data-testid="nav-reports"]').first();
  if (await reportsLink.isVisible({ timeout: 1000 }).catch(() => false)) {
    await reportsLink.click();
    await page.waitForTimeout(300);
    reportsPng = path.relative(options.runDir, path.join(actualDir, "04-reports.png"));
    await page.screenshot({ path: path.join(options.runDir, reportsPng) });
    const rawCards = await page.evaluate(() =>
      Array.from(document.querySelectorAll('[data-testid="report-card"]')).map((c) => ({
        title: (c.querySelector('[data-testid="report-title"]') as HTMLElement | null)?.innerText.trim() || "",
        valueText: (c.querySelector('[data-testid="report-value"]') as HTMLElement | null)?.innerText.trim() || ""
      }))
    );
    for (const c of rawCards) {
      reportCards.push({ ...c, valueCents: parseCurrencyToCents(c.valueText) });
    }
  }

  const snapshot: ActualUiSnapshot = {
    capturedAtUtc: new Date().toISOString(),
    actualServerUrl: config.actualServerUrl,
    sidebarPng: sidebarRel,
    onBudgetTotalCents: sidebarData.onBudgetTotalCents,
    offBudgetTotalCents: sidebarData.offBudgetTotalCents,
    closedTotalCents: sidebarData.closedTotalCents,
    accounts: sidebarData.accounts,
    budgetMonths,
    accountRegisters,
    schedulesPng,
    schedules,
    reportsPng,
    reportCards
  };

  fs.writeFileSync(
    path.join(options.runDir, "actual_ui_snapshot.json"),
    JSON.stringify(snapshot, null, 2),
    "utf8"
  );
  return snapshot;
}
