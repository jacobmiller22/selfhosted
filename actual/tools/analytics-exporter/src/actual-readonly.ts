import api from "@actual-app/api";
import fs from "fs";
import path from "path";
import { enrichAnalyticsSnapshot, ExportStatusSummary } from "./meta/enricher.js";

export interface ExportResult {
  success: boolean;
  exportPath: string;
  sizeBytes: number;
  summary: ExportStatusSummary | null;
  error?: string;
}

export async function runReadOnlyExport(options: {
  serverUrl: string;
  password: string;
  syncId: string;
  e2ePassword?: string;
  exportPath: string;
  cacheDir?: string;
  exporterCommit?: string;
}): Promise<ExportResult> {
  const cacheDir = options.cacheDir || path.resolve(process.cwd(), ".actual-cache");
  if (fs.existsSync(cacheDir)) {
    fs.rmSync(cacheDir, { recursive: true, force: true });
  }
  fs.mkdirSync(cacheDir, { recursive: true });

  let connected = false;
  try {
    await api.init({
      dataDir: cacheDir,
      serverURL: options.serverUrl,
      password: options.password,
    });
    connected = true;

    const downloadOpts = options.e2ePassword ? { password: options.e2ePassword } : undefined;
    await (api as any).downloadBudget(options.syncId, downloadOpts);
    await api.shutdown();
    connected = false;

    const dbSourcePath = findCachedDb(cacheDir);
    if (!dbSourcePath) {
      throw new Error(`Could not locate db.sqlite under ${cacheDir}`);
    }

    const exportDir = path.dirname(options.exportPath);
    if (!fs.existsSync(exportDir)) {
      fs.mkdirSync(exportDir, { recursive: true });
    }

    const tempExportPath = `${options.exportPath}.tmp-${Date.now()}`;
    fs.copyFileSync(dbSourcePath, tempExportPath);

    const summary = enrichAnalyticsSnapshot(tempExportPath, {
      syncId: options.syncId,
      exporterCommit: options.exporterCommit,
    });

    try {
      fs.chmodSync(tempExportPath, 0o644);
    } catch (_) {}

    fs.renameSync(tempExportPath, options.exportPath);
    const sizeBytes = fs.statSync(options.exportPath).size;

    return {
      success: true,
      exportPath: options.exportPath,
      sizeBytes,
      summary,
    };
  } catch (err) {
    return {
      success: false,
      exportPath: options.exportPath,
      sizeBytes: 0,
      summary: null,
      error: (err as Error).message,
    };
  } finally {
    if (connected) {
      try {
        await api.shutdown();
      } catch (_) {}
    }
  }
}

function findCachedDb(cacheDir: string): string | null {
  const entries = fs.readdirSync(cacheDir, { withFileTypes: true });
  for (const entry of entries) {
    if (entry.isDirectory()) {
      const candidate = path.join(cacheDir, entry.name, "db.sqlite");
      if (fs.existsSync(candidate)) return candidate;
    }
  }
  const direct = path.join(cacheDir, "db.sqlite");
  return fs.existsSync(direct) ? direct : null;
}
