import fs from "fs";
import os from "os";
import path from "path";
import { Browser, BrowserContext, chromium } from "playwright-core";
import { InspectorConfig } from "./types.js";

export function ensurePrivateDir(dirPath: string): void {
  fs.mkdirSync(dirPath, { recursive: true, mode: 0o700 });
  try {
    fs.chmodSync(dirPath, 0o700);
  } catch {
    // Non-POSIX filesystems may ignore chmod
  }
}

export function ensurePrivateFile(filePath: string): void {
  try {
    if (fs.existsSync(filePath)) {
      fs.chmodSync(filePath, 0o600);
    }
  } catch {
    // Ignore on non-POSIX
  }
}

function listCandidateBrowserDirs(cacheRoot: string, prefix: string): string[] {
  if (!fs.existsSync(cacheRoot)) return [];
  try {
    return fs
      .readdirSync(cacheRoot, { withFileTypes: true })
      .filter((d) => d.isDirectory() && d.name.startsWith(prefix))
      .map((d) => {
        const rev = Number(d.name.slice(prefix.length)) || 0;
        return { name: d.name, rev, full: path.join(cacheRoot, d.name) };
      })
      .sort((a, b) => b.rev - a.rev)
      .map((x) => x.full);
  } catch {
    return [];
  }
}

export function resolveChromiumExecutable(options: {
  explicitPath?: string;
  cacheRoots?: string[];
} = {}): string | null {
  if (options.explicitPath) {
    if (fs.existsSync(options.explicitPath)) return options.explicitPath;
    throw new Error(
      `Configured PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH does not exist: ${options.explicitPath}`
    );
  }

  // 1. Playwright's own resolved executable if installed
  try {
    const defaultPath = chromium.executablePath();
    if (defaultPath && fs.existsSync(defaultPath)) {
      return defaultPath;
    }
  } catch {
    // Continue to cache scan
  }

  // 2. Scan ms-playwright cache directories (macOS + Linux)
  const home = os.homedir();
  const cacheRoots = options.cacheRoots || [
    process.env.PLAYWRIGHT_BROWSERS_PATH || "",
    path.join(home, "Library", "Caches", "ms-playwright"),
    path.join(home, ".cache", "ms-playwright")
  ].filter(Boolean);

  const relativeExecutables = [
    path.join(
      "chrome-mac-arm64",
      "Google Chrome for Testing.app",
      "Contents",
      "MacOS",
      "Google Chrome for Testing"
    ),
    path.join(
      "chrome-mac",
      "Chromium.app",
      "Contents",
      "MacOS",
      "Chromium"
    ),
    path.join(
      "chrome-mac-x64",
      "Google Chrome for Testing.app",
      "Contents",
      "MacOS",
      "Google Chrome for Testing"
    ),
    path.join("chrome-linux", "chrome"),
    path.join("chrome-linux64", "chrome")
  ];

  for (const root of cacheRoots) {
    const fullDirs = listCandidateBrowserDirs(root, "chromium-");
    for (const dir of fullDirs) {
      for (const rel of relativeExecutables) {
        const candidate = path.join(dir, rel);
        if (fs.existsSync(candidate)) return candidate;
      }
    }

    const headlessDirs = listCandidateBrowserDirs(root, "chromium_headless_shell-");
    for (const dir of headlessDirs) {
      for (const rel of [
        path.join("chrome-headless-shell-mac-arm64", "chrome-headless-shell"),
        path.join("chrome-headless-shell-mac-x64", "chrome-headless-shell"),
        path.join("chrome-headless-shell-linux64", "chrome-headless-shell"),
        path.join("chrome-linux", "headless_shell")
      ]) {
        const candidate = path.join(dir, rel);
        if (fs.existsSync(candidate)) return candidate;
      }
    }
  }

  return null;
}

export function requireChromiumExecutable(config: InspectorConfig): string {
  const exe = resolveChromiumExecutable({ explicitPath: config.chromiumExecutablePath });
  if (!exe) {
    throw new Error(
      "No Playwright Chromium executable found. Install Chromium via `npx playwright install chromium` " +
        "or set PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH."
    );
  }
  return exe;
}

export function getGrafanaStoragePath(config: InspectorConfig): string {
  return path.join(config.authDir, "grafana-storage.json");
}

export function getActualProfileDir(config: InspectorConfig): string {
  return path.join(config.authDir, "actual-profile");
}

export async function launchGrafanaContext(
  config: InspectorConfig,
  options: { headed?: boolean; viewport?: { width: number; height: number } } = {}
): Promise<{ browser: Browser; context: BrowserContext }> {
  ensurePrivateDir(config.authDir);
  const executablePath = requireChromiumExecutable(config);
  const browser = await chromium.launch({
    executablePath,
    headless: !options.headed,
    args: ["--disable-dev-shm-usage"]
  });

  const storagePath = getGrafanaStoragePath(config);
  const hasStorage = fs.existsSync(storagePath);
  const context = await browser.newContext({
    viewport: options.viewport || { width: 1920, height: 1080 },
    storageState: hasStorage ? storagePath : undefined,
    ignoreHTTPSErrors: config.allowLocal
  });
  return { browser, context };
}

export async function launchActualContext(
  config: InspectorConfig,
  options: { headed?: boolean; ephemeral?: boolean; viewport?: { width: number; height: number } } = {}
): Promise<{ browser: Browser | null; context: BrowserContext }> {
  ensurePrivateDir(config.authDir);
  const executablePath = requireChromiumExecutable(config);
  const viewport = options.viewport || { width: 1920, height: 1080 };

  if (options.ephemeral) {
    const browser = await chromium.launch({
      executablePath,
      headless: !options.headed,
      args: ["--disable-dev-shm-usage"]
    });
    const context = await browser.newContext({
      viewport,
      ignoreHTTPSErrors: config.allowLocal
    });
    return { browser, context };
  }

  const profileDir = getActualProfileDir(config);
  ensurePrivateDir(profileDir);
  const context = await chromium.launchPersistentContext(profileDir, {
    executablePath,
    headless: !options.headed,
    viewport,
    ignoreHTTPSErrors: config.allowLocal,
    args: ["--disable-dev-shm-usage"]
  });
  return { browser: null, context };
}
