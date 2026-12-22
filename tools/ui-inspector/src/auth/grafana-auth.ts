import { BrowserContext, Page } from "playwright-core";
import { ensurePrivateDir, ensurePrivateFile, getGrafanaStoragePath } from "../browser.js";
import { normalizeFolderKey } from "../config.js";
import { InspectorConfig } from "../types.js";

export interface GrafanaFolderInfo {
  id: number;
  uid: string;
  title: string;
}

export function buildGrafanaAuthHeaders(config: InspectorConfig): Record<string, string> {
  if (config.grafanaServiceAccountToken) {
    return { Authorization: `Bearer ${config.grafanaServiceAccountToken}` };
  }
  return {};
}

export async function checkGrafanaSession(
  context: BrowserContext,
  config: InspectorConfig
): Promise<{ authenticated: boolean; login?: string; orgRole?: string }> {
  try {
    const res = await context.request.get(`${config.grafanaUrl}/api/user`, {
      headers: buildGrafanaAuthHeaders(config),
      timeout: 10_000
    });
    if (res.status() !== 200) {
      return { authenticated: false };
    }
    const body = (await res.json()) as { login?: string; email?: string; isGrafanaAdmin?: boolean; orgRole?: string };
    return {
      authenticated: Boolean(body && (body.login || body.email || body.isGrafanaAdmin !== undefined)),
      login: body.login || body.email,
      orgRole: body.orgRole || (body.isGrafanaAdmin ? "Admin" : undefined)
    };
  } catch {
    return { authenticated: false };
  }
}

export async function ensureGrafanaAuthenticated(
  page: Page,
  context: BrowserContext,
  config: InspectorConfig,
  options: { headed?: boolean; forceLogin?: boolean } = {}
): Promise<{ login?: string; orgRole?: string }> {
  if (!options.forceLogin) {
    const existing = await checkGrafanaSession(context, config);
    if (existing.authenticated) {
      return existing;
    }
  }

  await page.goto(`${config.grafanaUrl}/login`, { waitUntil: "domcontentloaded", timeout: 30_000 });

  const userInput = page.locator('input[name="user"], input[data-testid="data-testid Username input"]').first();
  const passInput = page.locator('input[name="password"], input[data-testid="data-testid Password input"]').first();

  if (config.grafanaPassword) {
    await userInput.waitFor({ state: "visible", timeout: 15_000 });
    await userInput.fill(config.grafanaUser);
    await passInput.fill(config.grafanaPassword);

    const submitBtn = page
      .locator('button[type="submit"], button[data-testid="data-testid Login button"]')
      .first();
    await Promise.all([
      page.waitForURL((url) => !url.pathname.startsWith("/login"), { timeout: 25_000 }).catch(() => {}),
      submitBtn.click()
    ]);

    // Dismiss optional "skip password change" screen if Grafana prompts on default creds
    const skipLink = page.locator('a:has-text("Skip"), button:has-text("Skip")').first();
    if (await skipLink.isVisible({ timeout: 1500 }).catch(() => false)) {
      await skipLink.click();
      await page.waitForLoadState("domcontentloaded").catch(() => {});
    }
  } else if (options.headed) {
    console.log("Waiting for manual Grafana login in headed browser (up to 120s)...");
    await page.waitForURL((url) => !url.pathname.startsWith("/login"), { timeout: 120_000 });
  } else {
    throw new Error(
      "Grafana session is not authenticated and GRAFANA_PASSWORD is not set. " +
        "Set GRAFANA_USER / GRAFANA_PASSWORD in tools/ui-inspector/.env.local or run `login grafana --headed`."
    );
  }

  const verified = await checkGrafanaSession(context, config);
  if (!verified.authenticated) {
    throw new Error(
      "Grafana authentication failed: /api/user did not return HTTP 200 after login. " +
        "Verify GRAFANA_USER and GRAFANA_PASSWORD in tools/ui-inspector/.env.local."
    );
  }

  ensurePrivateDir(config.authDir);
  const storagePath = getGrafanaStoragePath(config);
  await context.storageState({ path: storagePath });
  ensurePrivateFile(storagePath);
  return verified;
}

export function matchGrafanaFolder(
  folders: GrafanaFolderInfo[],
  targetFolder: string
): GrafanaFolderInfo | null {
  const targetNorm = normalizeFolderKey(targetFolder);
  for (const folder of folders) {
    if (
      normalizeFolderKey(folder.uid || "") === targetNorm ||
      normalizeFolderKey(folder.title || "") === targetNorm
    ) {
      return folder;
    }
  }
  return null;
}

export async function discoverTargetGrafanaFolder(
  context: BrowserContext,
  config: InspectorConfig
): Promise<GrafanaFolderInfo> {
  const res = await context.request.get(`${config.grafanaUrl}/api/search?type=dash-folder&limit=500`, {
    headers: buildGrafanaAuthHeaders(config),
    timeout: 15_000
  });
  if (res.status() !== 200) {
    throw new Error(`Failed to query Grafana folders (/api/search): HTTP ${res.status()}`);
  }
  const folders = (await res.json()) as GrafanaFolderInfo[];
  const matched = matchGrafanaFolder(folders, config.grafanaFolder);
  if (!matched) {
    const visible = folders.map((f) => `${f.title} (${f.uid})`).join(", ") || "(none)";
    throw new Error(
      `Grafana folder "${config.grafanaFolder}" was not found or is not visible to user "${config.grafanaUser}". ` +
        `Visible folders: ${visible}. ` +
        `Note: monitoring/grafana/enforce_folder_acls.py restricts 'financial-intelligence' to Editor and Admin roles only.`
    );
  }
  return matched;
}
