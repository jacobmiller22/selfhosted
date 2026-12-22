import fs from "fs";
import path from "path";
import { fileURLToPath } from "url";
import dotenv from "dotenv";
import { InspectorConfig, OwnerTag } from "./types.js";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

export function findRepoRoot(startDir: string = __dirname): string {
  let current = path.resolve(startDir);
  for (let i = 0; i < 8; i++) {
    if (fs.existsSync(path.join(current, ".git")) || fs.existsSync(path.join(current, "AGENTS.md"))) {
      return current;
    }
    const parent = path.dirname(current);
    if (parent === current) break;
    current = parent;
  }
  return path.resolve(startDir, "..", "..", "..");
}

export function loadLocalEnv(toolDir?: string): void {
  const base = toolDir || path.resolve(__dirname, "..");
  const envLocal = path.join(base, ".env.local");
  if (fs.existsSync(envLocal)) {
    dotenv.config({ path: envLocal, override: false });
  }
  const envPlain = path.join(base, ".env");
  if (fs.existsSync(envPlain)) {
    dotenv.config({ path: envPlain, override: false });
  }
}

export function isLocalhostUrl(rawUrl: string): boolean {
  try {
    const parsed = new URL(rawUrl);
    const host = parsed.hostname.toLowerCase();
    return host === "localhost" || host === "127.0.0.1" || host === "::1" || host === "0.0.0.0";
  } catch {
    return false;
  }
}

export function assertRemoteFirstUrl(label: string, rawUrl: string, allowLocal: boolean): string {
  let parsed: URL;
  try {
    parsed = new URL(rawUrl);
  } catch {
    throw new Error(`Invalid URL for ${label}: ${rawUrl}`);
  }
  if (!["http:", "https:"].includes(parsed.protocol)) {
    throw new Error(`Unsupported protocol for ${label}: ${parsed.protocol}`);
  }
  if (!allowLocal && isLocalhostUrl(rawUrl)) {
    throw new Error(
      `Remote-First guard blocked localhost URL for ${label} (${rawUrl}). ` +
        `Production services run on remote host bjorn behind HTTPS ingress. ` +
        `Pass --allow-local only for hermetic local mock tests or explicit SSH tunnels.`
    );
  }
  return rawUrl.replace(/\/+$/, "");
}

export function loadConfig(options: {
  allowLocal?: boolean;
  outputDir?: string;
  grafanaUrl?: string;
  actualServerUrl?: string;
  grafanaFolder?: string;
  toolDir?: string;
  env?: NodeJS.ProcessEnv;
} = {}): InspectorConfig {
  if (!options.env) {
    loadLocalEnv(options.toolDir);
  }
  const env = options.env || process.env;
  const repoRoot = findRepoRoot(options.toolDir || __dirname);
  const allowLocal = Boolean(options.allowLocal || env.UI_INSPECTOR_ALLOW_LOCAL === "true");

  const grafanaUrl = assertRemoteFirstUrl(
    "GRAFANA_URL",
    options.grafanaUrl || env.GRAFANA_URL || "https://monitoring.cloud.jacobmiller22.com",
    allowLocal
  );
  const actualServerUrl = assertRemoteFirstUrl(
    "ACTUAL_SERVER_URL",
    options.actualServerUrl || env.ACTUAL_SERVER_URL || "https://budget.cloud.jacobmiller22.com",
    allowLocal
  );

  const outputDirRel = options.outputDir || env.UI_INSPECTOR_OUTPUT_DIR || ".artifacts/ui-inspector";
  const outputDir = path.isAbsolute(outputDirRel)
    ? outputDirRel
    : path.resolve(repoRoot, outputDirRel);

  const authDir = path.join(outputDir, ".auth");
  const cacheDir = path.resolve(options.toolDir || path.resolve(__dirname, ".."), ".cache");

  return {
    repoRoot,
    grafanaUrl,
    grafanaUser: env.GRAFANA_USER || "admin",
    grafanaPassword: env.GRAFANA_PASSWORD || "",
    grafanaServiceAccountToken: env.GRAFANA_SERVICE_ACCOUNT_TOKEN || undefined,
    grafanaFolder: options.grafanaFolder || env.GRAFANA_FOLDER || "financial-intelligence",
    actualServerUrl,
    actualPassword: env.ACTUAL_PASSWORD || "",
    actualSyncId: env.ACTUAL_SYNC_ID || "",
    actualBudgetName: env.ACTUAL_BUDGET_NAME || undefined,
    actualEncryptionPassword: env.ACTUAL_ENCRYPTION_PASSWORD || undefined,
    remoteHost: env.REMOTE_HOST || "bjorn",
    remoteAnalyticsSqlitePath:
      env.REMOTE_ANALYTICS_SQLITE_PATH ||
      "/var/lib/docker/volumes/actual-analytics-data/_data/db.sqlite",
    outputDir,
    authDir,
    cacheDir,
    chromiumExecutablePath: env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH || undefined,
    allowLocal
  };
}

export function normalizeSlug(value: string): string {
  return value
    .toLowerCase()
    .trim()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "");
}

export function normalizeFolderKey(value: string): string {
  return value
    .toLowerCase()
    .trim()
    .replace(/[\s_]+/g, "-")
    .replace(/-+/g, "-");
}

export function parseOwnerTag(accountName: string): OwnerTag {
  const lower = accountName.toLowerCase();
  if (/\[j\]/i.test(accountName)) return "j";
  if (/\[p\]/i.test(accountName)) return "p";
  if (/\[joint\]/i.test(accountName) || /\bjoint\b/.test(lower)) return "joint";
  return null;
}

export function parseCurrencyToCents(raw: string | number | null | undefined): number | null {
  if (raw === null || raw === undefined) return null;
  if (typeof raw === "number") {
    if (!Number.isFinite(raw)) return null;
    return Math.round(raw * 100);
  }
  const trimmed = raw.trim();
  if (!trimmed || trimmed === "-" || trimmed === "—" || /^n\/?a$/i.test(trimmed)) return null;

  // Handle parentheses accounting negatives e.g. ($1,234.56)
  const isParenNegative = trimmed.startsWith("(") && trimmed.endsWith(")");
  const cleaned = trimmed
    .replace(/[−–—]/g, "-")
    .replace(/[(),$\s]/g, "")
    .replace(/USD$/i, "");

  // Handle suffixes like K / M (e.g. $125.4K, $1.2M)
  const suffixMatch = cleaned.match(/^([+-]?\d+(?:\.\d+)?)([kKmMbB])$/);
  if (suffixMatch) {
    const base = Number(suffixMatch[1]);
    if (!Number.isFinite(base)) return null;
    const mult =
      suffixMatch[2].toLowerCase() === "k"
        ? 1_000
        : suffixMatch[2].toLowerCase() === "m"
          ? 1_000_000
          : 1_000_000_000;
    const val = base * mult;
    return Math.round((isParenNegative ? -Math.abs(val) : val) * 100);
  }

  if (!/^[+-]?\d+(\.\d+)?$/.test(cleaned)) return null;
  const num = Number(cleaned);
  if (!Number.isFinite(num)) return null;
  return Math.round((isParenNegative ? -Math.abs(num) : num) * 100);
}

export function formatCentsUsd(cents: number | null | undefined): string {
  if (cents === null || cents === undefined || !Number.isFinite(cents)) return "N/A";
  const sign = cents < 0 ? "-" : "";
  const abs = Math.abs(cents) / 100;
  return `${sign}$${abs.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

export function parseKeyValueVars(rawVars: string[] | undefined): Record<string, string> {
  const result: Record<string, string> = {};
  for (const entry of rawVars || []) {
    const idx = entry.indexOf("=");
    if (idx <= 0) {
      throw new Error(`Invalid --var entry "${entry}". Expected key=value.`);
    }
    const key = entry.slice(0, idx).trim();
    const val = entry.slice(idx + 1).trim();
    if (!key) throw new Error(`Invalid --var entry "${entry}". Empty key.`);
    result[key] = val;
  }
  return result;
}

export function redactSecrets(input: string, config: Partial<InspectorConfig>): string {
  let out = input;
  const secrets = [
    config.grafanaPassword,
    config.grafanaServiceAccountToken,
    config.actualPassword,
    config.actualEncryptionPassword
  ].filter((s): s is string => Boolean(s && s.length >= 3));

  for (const secret of secrets) {
    out = out.split(secret).join("[REDACTED]");
  }
  // Mask bearer tokens and cookies if present in error logs
  out = out.replace(/(Bearer\s+)[A-Za-z0-9._\-+=]+/gi, "$1[REDACTED]");
  out = out.replace(/(grafana_session|sessionid|user-token)=([^;\s]+)/gi, "$1=[REDACTED]");
  return out;
}
