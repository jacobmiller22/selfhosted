import express from "express";
import cron from "node-cron";
import dotenv from "dotenv";
import fs from "fs";
import path from "path";
import { runReadOnlyExport } from "./actual-readonly.js";
import { ExportStatusSummary } from "./meta/enricher.js";

dotenv.config();

let SERVER_URL = process.env.ACTUAL_SERVER_URL || "https://budget.cloud.jacobmiller22.com";
if (SERVER_URL.includes("actual_server")) {
  SERVER_URL = "https://budget.cloud.jacobmiller22.com";
}
const PASSWORD = process.env.ACTUAL_PASSWORD || "";
const SYNC_ID = process.env.ACTUAL_SYNC_ID || "d87856b0-5fd1-4b3e-85bc-bf1e9244d4be";
const E2E_PASSWORD = process.env.ACTUAL_E2E_PASSWORD || undefined;
const EXPORT_CRON = process.env.EXPORT_CRON || "*/15 * * * *";
const PORT = parseInt(process.env.PORT || "3085", 10);
const ANALYTICS_EXPORT_PATH =
  process.env.ANALYTICS_EXPORT_PATH || path.resolve(process.cwd(), "export/db.sqlite");
const EXPORTER_COMMIT = process.env.SOURCE_COMMIT || undefined;

if (!PASSWORD) {
  console.error("❌ ACTUAL_PASSWORD is required for actual-analytics-exporter. Refusing to start.");
  process.exit(1);
}

let isExporting = false;
let lastExportStatus = 0; // 1 = ok, 0 = error/uninitialized
let lastSummary: ExportStatusSummary | null = null;
let lastError: string | null = null;

async function triggerExport(): Promise<{ ok: boolean; statusCode: number; summary: ExportStatusSummary | null; error: string | null }> {
  if (isExporting) {
    return { ok: false, statusCode: 409, summary: lastSummary, error: "Export already in progress" };
  }
  isExporting = true;
  try {
    const res = await runReadOnlyExport({
      serverUrl: SERVER_URL,
      password: PASSWORD,
      syncId: SYNC_ID,
      e2ePassword: E2E_PASSWORD,
      exportPath: ANALYTICS_EXPORT_PATH,
      exporterCommit: EXPORTER_COMMIT,
    });
    if (res.success && res.summary) {
      lastSummary = res.summary;
      lastExportStatus = 1;
      lastError = null;
      console.log(
        `✓ Exported ${res.exportPath} (${res.sizeBytes} bytes, txs=${res.summary.source_tx_count}, coverage=${res.summary.classification_coverage_pct}%)`
      );
      return { ok: true, statusCode: 200, summary: res.summary, error: null };
    }
    lastExportStatus = 0;
    lastError = res.error || "Unknown export error";
    console.error(`❌ Export failed: ${lastError}`);
    return { ok: false, statusCode: 500, summary: lastSummary, error: lastError };
  } finally {
    isExporting = false;
  }
}

const app = express();
app.use(express.json());

app.get("/health", (_req, res) => {
  const exists = fs.existsSync(ANALYTICS_EXPORT_PATH);
  const stats = exists ? fs.statSync(ANALYTICS_EXPORT_PATH) : null;
  const ageSec = lastSummary ? Math.max(0, Math.floor(Date.now() / 1000) - lastSummary.exported_at_epoch) : null;

  res.json({
    status: "ok",
    mode: "read-only",
    isExporting,
    lastExportAtUtc: lastSummary?.exported_at_utc ?? null,
    lastExportAgeSec: ageSec,
    lastError,
    exportPath: ANALYTICS_EXPORT_PATH,
    exists,
    sizeBytes: stats ? stats.size : 0,
    metaExportStatus: lastSummary,
  });
});

app.get("/api/export", (_req, res) => {
  const exists = fs.existsSync(ANALYTICS_EXPORT_PATH);
  const stats = exists ? fs.statSync(ANALYTICS_EXPORT_PATH) : null;
  res.json({
    path: ANALYTICS_EXPORT_PATH,
    exists,
    sizeBytes: stats ? stats.size : 0,
    modifiedAt: stats ? stats.mtime.toISOString() : null,
    metaExportStatus: lastSummary,
  });
});

app.post("/api/export", async (_req, res) => {
  const result = await triggerExport();
  res.status(result.statusCode).json(result);
});

app.get("/metrics", (_req, res) => {
  const lines = [
    "# HELP actual_export_last_status 1 if last read-only export succeeded, 0 otherwise",
    "# TYPE actual_export_last_status gauge",
    `actual_export_last_status ${lastExportStatus}`,
    "# HELP actual_export_last_success_timestamp_seconds Unix epoch of last successful export",
    "# TYPE actual_export_last_success_timestamp_seconds gauge",
    `actual_export_last_success_timestamp_seconds ${lastSummary?.exported_at_epoch ?? 0}`,
    "# HELP actual_export_tx_count Source non-tombstoned transaction count",
    "# TYPE actual_export_tx_count gauge",
    `actual_export_tx_count ${lastSummary?.source_tx_count ?? 0}`,
    "# HELP actual_export_classification_coverage_pct Percent of open accounts classified via finance-meta",
    "# TYPE actual_export_classification_coverage_pct gauge",
    `actual_export_classification_coverage_pct ${lastSummary?.classification_coverage_pct ?? 0}`,
    "# HELP actual_export_validation_errors Number of finance-meta ERROR issues",
    "# TYPE actual_export_validation_errors gauge",
    `actual_export_validation_errors ${lastSummary?.validation_error_count ?? 0}`,
    "# HELP actual_export_validation_warnings Number of finance-meta WARNING issues",
    "# TYPE actual_export_validation_warnings gauge",
    `actual_export_validation_warnings ${lastSummary?.validation_warning_count ?? 0}`,
  ];
  res.setHeader("Content-Type", "text/plain; version=0.0.4; charset=utf-8");
  res.send(lines.join("\n") + "\n");
});

app.listen(PORT, () => {
  console.log(`🚀 actual-analytics-exporter (strictly read-only) listening on :${PORT}`);
  console.log(`🕒 Cron schedule: ${EXPORT_CRON}`);
  // Initial non-blocking export on boot
  void triggerExport();
});

cron.schedule(EXPORT_CRON, () => {
  void triggerExport();
});
