import { Page } from "playwright-core";
import { InspectorConfig } from "../types.js";

export interface ActualSyncWaitOptions {
  headed?: boolean;
  syncIdleMs?: number;
  maxSyncWaitMs?: number;
  bootTimeoutMs?: number;
}

type ActualBootState = "loaded" | "login" | "picker" | "booting";

async function detectActualBootState(page: Page): Promise<ActualBootState> {
  return page
    .evaluate(() => {
      const hasSidebar = Boolean(
        document.querySelector(
          '[data-testid="sidebar"], [data-testid="sidebar-on-budget-balance"], [data-testid="sidebar-primary-buttons"], [data-testid="account-list"], nav a[href*="/budget"], a[href="/budget"]'
        )
      );
      if (hasSidebar) return "loaded" as const;

      const pw = document.querySelector('input[type="password"]') as HTMLElement | null;
      if (pw && pw.offsetParent !== null) return "login" as const;

      const hasPicker =
        Boolean(document.querySelector('[data-testid="budget-list"], [data-testid="budget-item"]')) ||
        Boolean(
          Array.from(document.querySelectorAll("button")).find((b) =>
            /Create new file|Import file/i.test(b.innerText || "")
          )
        ) ||
        /Select a budget|Choose a file|Your budget files/i.test(document.body?.innerText || "");
      if (hasPicker) return "picker" as const;

      return "booting" as const;
    })
    .catch(() => "booting" as const);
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
          const hasSidebar = Boolean(
            document.querySelector(
              '[data-testid="sidebar"], [data-testid="sidebar-on-budget-balance"], [data-testid="sidebar-primary-buttons"], [data-testid="account-list"], nav a[href*="/budget"], a[href="/budget"]'
            )
          );
          const hasLoadingOverlay =
            /Loading budget|Downloading budget|Initializing|Decrypting/i.test(text) && !hasSidebar;
          const hasSpinningSync = Boolean(
            document.querySelector('[data-testid="sync-button"][data-syncing="true"], .syncing-spinner')
          );
          return { hasLoadingOverlay, hasSidebar, hasSpinningSync };
        })
        .catch(() => ({ hasLoadingOverlay: true, hasSidebar: false, hasSpinningSync: true }));

      const idleFor = Date.now() - lastSyncActivity;
      if (
        !state.hasLoadingOverlay &&
        state.hasSidebar &&
        !state.hasSpinningSync &&
        activeSyncRequests === 0 &&
        idleFor >= syncIdleMs
      ) {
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

async function selectBudgetFromPicker(page: Page, config: InspectorConfig): Promise<void> {
  // 1. Try explicit budget name match (click left side so we don't hit the Menu dropdown button)
  if (config.actualBudgetName) {
    const byName = page
      .locator(
        `[data-testid="budget-item"]:has-text("${config.actualBudgetName}"), [role="button"]:has-text("${config.actualBudgetName}"), button:has-text("${config.actualBudgetName}")`
      )
      .first();
    if (await byName.isVisible({ timeout: 1500 }).catch(() => false)) {
      await byName.click();
      return;
    }
  }

  // 2. Try explicit sync-id data attribute
  if (config.actualSyncId) {
    const bySyncId = page.locator(`[data-sync-id="${config.actualSyncId}"]`).first();
    if (await bySyncId.isVisible({ timeout: 1000 }).catch(() => false)) {
      await bySyncId.click();
      return;
    }
  }

  // 3. Actual 26.9.0 cloud budget rows have a sibling button[aria-label="Menu"] nested inside the ~490px budget card.
  // Walk up ancestors until we find the full budget row card (width >= 200px) and click its left side (never the Menu button!).
  const cardPoint = await page
    .evaluate(() => {
      const menuBtn = document.querySelector('button[aria-label="Menu"]');
      if (!menuBtn) return null;
      let el: HTMLElement | null = menuBtn.parentElement;
      for (let depth = 0; depth < 6 && el; depth++) {
        const rect = el.getBoundingClientRect();
        if (rect.width >= 200 && rect.height >= 30) {
          return { x: rect.x + 40, y: rect.y + rect.height / 2 };
        }
        el = el.parentElement;
      }
      return null;
    })
    .catch(() => null);

  if (cardPoint) {
    await page.mouse.click(cardPoint.x, cardPoint.y);
    return;
  }

  // 4. Generic fallback for mock/test or alternate builds
  const firstBudget = page
    .locator('[data-testid="budget-item"], [data-testid="budget-list"] button, [data-testid="budget-list"] [role="button"]')
    .first();
  if (await firstBudget.isVisible({ timeout: 1500 }).catch(() => false)) {
    await firstBudget.click();
  }
}

export async function ensureActualAuthenticatedAndSynced(
  page: Page,
  config: InspectorConfig,
  options: ActualSyncWaitOptions = {}
): Promise<void> {
  await page.goto(config.actualServerUrl, { waitUntil: "domcontentloaded", timeout: 30_000 });

  // Wait for Actual 26.9.0 React/WASM SPA to finish initial boot into login, picker, or loaded budget
  const bootTimeoutMs = options.bootTimeoutMs ?? 25_000;
  const bootDeadline = Date.now() + bootTimeoutMs;
  let state: ActualBootState = "booting";
  while (Date.now() < bootDeadline) {
    state = await detectActualBootState(page);
    if (state !== "booting") break;
    await page.waitForTimeout(300);
  }

  // Stage 1: Server login screen ("Sign in to this Actual instance")
  if (state === "login") {
    const passwordInput = page.locator('input[type="password"]').first();
    if (config.actualPassword) {
      await passwordInput.waitFor({ state: "visible", timeout: 10_000 });
      await passwordInput.fill(config.actualPassword);
      const submitBtn = page
        .locator('button:has-text("Sign in"), button[type="submit"], button:has-text("OK"), button:has-text("Log in")')
        .first();
      if (await submitBtn.isVisible({ timeout: 2000 }).catch(() => false)) {
        await submitBtn.click();
      } else {
        await passwordInput.press("Enter");
      }

      // Wait for password input to detach (or retry Enter once if React form ignored click)
      const detached = await passwordInput
        .waitFor({ state: "detached", timeout: 15_000 })
        .then(() => true)
        .catch(() => false);
      if (!detached && (await passwordInput.isVisible().catch(() => false))) {
        await passwordInput.press("Enter");
        await passwordInput.waitFor({ state: "detached", timeout: 15_000 }).catch(() => {});
      }
    } else if (options.headed) {
      console.log("Waiting for manual Actual Budget login in headed browser (up to 120s)...");
      await passwordInput.waitFor({ state: "detached", timeout: 120_000 }).catch(() => {});
    } else {
      throw new Error(
        "Actual Budget login screen detected and ACTUAL_PASSWORD is not configured. " +
          "Set ACTUAL_PASSWORD in tools/ui-inspector/.env.local or run `login actual --headed`."
      );
    }

    // Wait for post-login transition into picker or directly into loaded budget
    const postDeadline = Date.now() + 25_000;
    while (Date.now() < postDeadline) {
      state = await detectActualBootState(page);
      if (state === "loaded" || state === "picker") break;
      await page.waitForTimeout(300);
    }
  }

  // Stage 2: Budget selection screen
  if (state === "picker") {
    await selectBudgetFromPicker(page, config);

    // Optional E2E encryption password modal
    const encryptInput = page
      .locator('input[type="password"][placeholder*="password" i], [data-testid="encryption-password-input"]')
      .first();
    if (await encryptInput.isVisible({ timeout: 2000 }).catch(() => false)) {
      if (!config.actualEncryptionPassword) {
        throw new Error(
          "Actual Budget prompted for an end-to-end encryption password, but ACTUAL_ENCRYPTION_PASSWORD is not set."
        );
      }
      await encryptInput.fill(config.actualEncryptionPassword);
      await page
        .locator('button[type="submit"], button:has-text("OK"), button:has-text("Unlock")')
        .first()
        .click();
    }
  }

  // Stage 3: Wait for WASM SQLite worker & CRDT sync idle
  await waitForActualReadyAndSynced(page, {
    syncIdleMs: options.syncIdleMs,
    maxSyncWaitMs: options.maxSyncWaitMs
  });
}
