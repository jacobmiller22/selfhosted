import { Page } from "playwright-core";
import { InspectorConfig } from "../types.js";

export interface ActualSyncWaitOptions {
  headed?: boolean;
  syncIdleMs?: number;
  maxSyncWaitMs?: number;
}

export async function waitForActualReadyAndSynced(
  page: Page,
  options: { syncIdleMs?: number; maxSyncWaitMs?: number } = {}
): Promise<void> {
  const syncIdleMs = options.syncIdleMs ?? 1500;
  const maxWaitMs = options.maxSyncWaitMs ?? 45_000;

  let activeSyncRequests = 0;
  let lastSyncActivity = Date.now();

  const onReq = (req: { url: () => string }) => {
    const url = req.url();
    if (url.includes("/sync/") || url.includes("/account/")) {
      activeSyncRequests += 1;
      lastSyncActivity = Date.now();
    }
  };
  const onDone = (req: { url: () => string }) => {
    const url = req.url();
    if (url.includes("/sync/") || url.includes("/account/")) {
      activeSyncRequests = Math.max(0, activeSyncRequests - 1);
      lastSyncActivity = Date.now();
    }
  };

  page.on("request", onReq);
  page.on("requestfinished", onDone);
  page.on("requestfailed", onDone);

  try {
    const deadline = Date.now() + maxWaitMs;
    while (Date.now() < deadline) {
      const state = await page
        .evaluate(() => {
          const text = document.body?.innerText || "";
          const hasLoadingOverlay =
            /Loading budget|Downloading budget|Initializing|Decrypting/i.test(text) &&
            !document.querySelector('[data-testid="sidebar"], nav, [data-testid="budget-table"], [data-testid="account-list"]');
          const hasSidebar = Boolean(
            document.querySelector(
              '[data-testid="sidebar"], [data-testid="account-list"], nav a[href*="/budget"], a[href*="/accounts"]'
            )
          );
          const hasSpinningSync = Boolean(
            document.querySelector('[data-testid="sync-button"][data-syncing="true"], .syncing-spinner')
          );
          return { hasLoadingOverlay, hasSidebar, hasSpinningSync };
        })
        .catch(() => ({ hasLoadingOverlay: true, hasSidebar: false, hasSpinningSync: true }));

      const idleFor = Date.now() - lastSyncActivity;
      if (!state.hasLoadingOverlay && state.hasSidebar && !state.hasSpinningSync && activeSyncRequests === 0 && idleFor >= syncIdleMs) {
        return;
      }
      await page.waitForTimeout(250);
    }
  } finally {
    page.off("request", onReq);
    page.off("requestfinished", onDone);
    page.off("requestfailed", onDone);
  }
}

export async function ensureActualAuthenticatedAndSynced(
  page: Page,
  config: InspectorConfig,
  options: ActualSyncWaitOptions = {}
): Promise<void> {
  await page.goto(config.actualServerUrl, { waitUntil: "domcontentloaded", timeout: 30_000 });
  await page.waitForTimeout(400);

  // Stage 1: Server login screen detection
  const passwordInput = page.locator('input[type="password"]').first();
  if (await passwordInput.isVisible({ timeout: 2000 }).catch(() => false)) {
    if (config.actualPassword) {
      await passwordInput.fill(config.actualPassword);
      const submitBtn = page
        .locator('button[type="submit"], button:has-text("Sign in"), button:has-text("OK"), button:has-text("Log in")')
        .first();
      await submitBtn.click();
      await page.waitForTimeout(600);
    } else if (options.headed) {
      console.log("Waiting for manual Actual Budget login in headed browser (up to 120s)...");
      await passwordInput.waitFor({ state: "detached", timeout: 120_000 }).catch(() => {});
    } else {
      throw new Error(
        "Actual Budget login screen detected and ACTUAL_PASSWORD is not configured. " +
          "Set ACTUAL_PASSWORD in tools/ui-inspector/.env.local or run `login actual --headed`."
      );
    }
  }

  // Stage 2: Budget selection screen detection
  const budgetListVisible = await page
    .locator('text=/Select a budget|Choose a file|Your budget files/i, [data-testid="budget-list"]')
    .first()
    .isVisible({ timeout: 2500 })
    .catch(() => false);

  if (budgetListVisible) {
    let clicked = false;
    if (config.actualBudgetName) {
      const byName = page.locator(`[data-testid="budget-item"]:has-text("${config.actualBudgetName}"), button:has-text("${config.actualBudgetName}"), div:has-text("${config.actualBudgetName}")`).first();
      if (await byName.isVisible({ timeout: 1500 }).catch(() => false)) {
        await byName.click();
        clicked = true;
      }
    }
    if (!clicked && config.actualSyncId) {
      const bySyncId = page.locator(`[data-sync-id="${config.actualSyncId}"]`).first();
      if (await bySyncId.isVisible({ timeout: 1000 }).catch(() => false)) {
        await bySyncId.click();
        clicked = true;
      }
    }
    if (!clicked) {
      const firstBudget = page
        .locator('[data-testid="budget-item"], [data-testid="budget-list"] button, [data-testid="budget-list"] [role="button"]')
        .first();
      if (await firstBudget.isVisible({ timeout: 1500 }).catch(() => false)) {
        await firstBudget.click();
      }
    }

    // Optional E2E encryption password modal
    const encryptInput = page.locator('input[type="password"][placeholder*="password" i], [data-testid="encryption-password-input"]').first();
    if (await encryptInput.isVisible({ timeout: 1500 }).catch(() => false)) {
      if (!config.actualEncryptionPassword) {
        throw new Error(
          "Actual Budget prompted for an end-to-end encryption password, but ACTUAL_ENCRYPTION_PASSWORD is not set."
        );
      }
      await encryptInput.fill(config.actualEncryptionPassword);
      await page.locator('button[type="submit"], button:has-text("OK"), button:has-text("Unlock")').first().click();
    }
  }

  // Stage 3: Wait for WASM SQLite worker & CRDT sync idle
  await waitForActualReadyAndSynced(page, {
    syncIdleMs: options.syncIdleMs,
    maxSyncWaitMs: options.maxSyncWaitMs
  });
}
