import fs from "fs";
import path from "path";
import { ensurePrivateDir } from "./browser.js";
import {
  ActualUiSnapshot,
  GrafanaSnapshot,
  ReconciliationDiff,
  RunManifest,
  Severity
} from "./types.js";

export function formatRunId(date: Date = new Date()): string {
  const pad = (n: number) => String(n).padStart(2, "0");
  return [
    date.getUTCFullYear(),
    pad(date.getUTCMonth() + 1),
    pad(date.getUTCDate()),
    "-",
    pad(date.getUTCHours()),
    pad(date.getUTCMinutes()),
    pad(date.getUTCSeconds())
  ].join("");
}

export function createRunDirectory(outputDir: string, runId?: string): {
  runId: string;
  runDir: string;
} {
  ensurePrivateDir(outputDir);
  const id = runId || formatRunId();
  const runDir = path.join(outputDir, id);
  ensurePrivateDir(runDir);
  return { runId: id, runDir };
}

export function updateLatestSymlink(outputDir: string, runId: string): string {
  const latestPath = path.join(outputDir, "latest");
  try {
    const stat = fs.lstatSync(latestPath);
    if (stat.isSymbolicLink() || stat.isFile()) {
      fs.unlinkSync(latestPath);
    }
  } catch {
    // Does not exist yet
  }
  fs.symlinkSync(runId, latestPath);
  return latestPath;
}

export function buildAndWriteManifest(params: {
  runId: string;
  runDir: string;
  grafana?: GrafanaSnapshot | null;
  actualUi?: ActualUiSnapshot | null;
  analyticsSqlitePath?: string | null;
  reconciliation?: ReconciliationDiff | null;
}): RunManifest {
  const { runId, runDir, grafana, actualUi, analyticsSqlitePath, reconciliation } = params;
  const rel = (p: string | null | undefined): string | null =>
    p && fs.existsSync(p) ? path.relative(runDir, p) : null;

  const overallVerdict: Severity =
    reconciliation?.overallVerdict ||
    (grafana && grafana.totalDefects > 0 ? "WARN" : "PASS");

  const manifest: RunManifest = {
    schemaVersion: "1.0.0",
    runId,
    generatedAtUtc: new Date().toISOString(),
    runDir,
    overallVerdict,
    files: {
      manifest: "manifest.json",
      grafanaSnapshot: rel(path.join(runDir, "grafana_snapshot.json")),
      actualUiSnapshot: rel(path.join(runDir, "actual_ui_snapshot.json")),
      analyticsSqlite: rel(analyticsSqlitePath),
      reconciliationDiff: rel(path.join(runDir, "reconciliation_diff.json")),
      reconciliationReport: rel(path.join(runDir, "reconciliation_report.md"))
    },
    dashboards: (grafana?.dashboards || []).map((d) => ({
      uid: d.uid,
      title: d.title,
      rowPngs: d.rowPngs,
      panelPngs: d.panelPngs,
      defectPanelPngs: d.defectPanelPngs,
      mobileRowPngs: d.mobileRowPngs || [],
      defectCount: d.defects.length
    })),
    actualCaptures: {
      sidebarPng: actualUi?.sidebarPng || null,
      budgetBandPngs: (actualUi?.budgetMonths || []).flatMap((m) => m.bandPngs),
      accountRegisterPngs: (actualUi?.accountRegisters || [])
        .map((a) => a.registerPng)
        .filter((p): p is string => Boolean(p)),
      accountNotesPngs: (actualUi?.accountRegisters || [])
        .map((a) => a.notesPng)
        .filter((p): p is string => Boolean(p)),
      schedulesPng: actualUi?.schedulesPng || null,
      reportsPng: actualUi?.reportsPng || null
    },
    summary: {
      pass: reconciliation?.counts.pass ?? 0,
      warn: reconciliation?.counts.warn ?? 0,
      fail: reconciliation?.counts.fail ?? 0,
      grafanaDefects: grafana?.totalDefects ?? reconciliation?.counts.grafanaDefects ?? 0,
      unclassifiedOpenAccountCount:
        reconciliation?.metadataCoverage.unclassifiedOpenAccounts.length ?? 0,
      metaValidationIssueCount:
        reconciliation?.metadataCoverage.metaValidationIssues.length ?? 0,
      metaSchemaPresent: reconciliation?.metadataCoverage.metaSchemaPresent ?? false
    }
  };

  fs.writeFileSync(path.join(runDir, "manifest.json"), JSON.stringify(manifest, null, 2), "utf8");
  return manifest;
}

export function pruneOldRuns(
  outputDir: string,
  keepDays: number,
  nowMs: number = Date.now()
): string[] {
  if (!fs.existsSync(outputDir) || keepDays < 0) return [];
  const cutoffMs = nowMs - keepDays * 86_400_000;
  const removed: string[] = [];

  for (const entry of fs.readdirSync(outputDir, { withFileTypes: true })) {
    if (!entry.isDirectory()) continue;
    if (entry.name.startsWith(".") || entry.name === "latest") continue;
    // Match timestamp run directories YYYYMMDD-HHMMSS
    if (!/^\d{8}-\d{6}/.test(entry.name)) continue;

    const fullPath = path.join(outputDir, entry.name);
    const stat = fs.statSync(fullPath);
    if (stat.mtimeMs < cutoffMs) {
      fs.rmSync(fullPath, { recursive: true, force: true });
      removed.push(entry.name);
    }
  }
  return removed;
}
