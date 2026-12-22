#!/usr/bin/env node
import fs from "fs";
import path from "path";
import { Command } from "commander";
import { ensureActualAuthenticatedAndSynced } from "./auth/actual-auth.js";
import { discoverTargetGrafanaFolder, ensureGrafanaAuthenticated } from "./auth/grafana-auth.js";
import {
  launchActualContext,
  launchGrafanaContext,
  resolveChromiumExecutable
} from "./browser.js";
import {
  buildAndWriteManifest,
  createRunDirectory,
  pruneOldRuns,
  updateLatestSymlink
} from "./bundle.js";
import { captureActualUi } from "./capture/actual.js";
import { captureGrafanaDashboards } from "./capture/grafana.js";
import { loadConfig, parseKeyValueVars, redactSecrets } from "./config.js";
import { reconcileAll, writeReconciliationOutputs } from "./reconcile/engine.js";
import {
  loadGroundTruthFromSqlite,
  snapshotRemoteAnalyticsSqlite,
  syncActualCrdtToLocalSqlite
} from "./reconcile/ground-truth.js";
import { ActualUiSnapshot, GrafanaSnapshot, GroundTruthLedger } from "./types.js";

function collectOption(value: string, prev: string[]): string[] {
  return [...prev, value];
}

export function createCli(): Command {
  const program = new Command();
  program
    .name("ui-inspector")
    .description("Playwright UI Inspector & 4-point Actual-vs-Grafana reconciliation engine")
    .version("1.0.0")
    .option("--allow-local", "Allow localhost URLs (strictly for hermetic mock tests or tunnels)", false)
    .option("--output-dir <dir>", "Override output directory (default: .artifacts/ui-inspector)");

  // --- login ---
  program
    .command("login [target]")
    .description("Authenticate and persist gitignored session state (grafana | actual | all)")
    .option("--headed", "Launch visible Chromium window for interactive login", false)
    .action(async (target: string = "all", cmdOpts: { headed?: boolean }) => {
      const rootOpts = program.opts();
      const config = loadConfig({ allowLocal: rootOpts.allowLocal, outputDir: rootOpts.outputDir });
      const normalized = target.toLowerCase();

      if (normalized === "grafana" || normalized === "all") {
        const { browser, context } = await launchGrafanaContext(config, { headed: cmdOpts.headed });
        try {
          const page = await context.newPage();
          const user = await ensureGrafanaAuthenticated(page, context, config, {
            headed: cmdOpts.headed,
            forceLogin: true
          });
          const folder = await discoverTargetGrafanaFolder(context, config);
          console.log(
            `✓ Grafana authenticated as ${user.login || config.grafanaUser}; verified folder "${folder.title}" (${folder.uid}).`
          );
        } finally {
          await context.close();
          await browser.close();
        }
      }

      if (normalized === "actual" || normalized === "all") {
        const { browser, context } = await launchActualContext(config, { headed: cmdOpts.headed });
        try {
          const page = context.pages()[0] || (await context.newPage());
          await ensureActualAuthenticatedAndSynced(page, config, { headed: cmdOpts.headed });
          console.log(`✓ Actual Budget authenticated and WASM/CRDT synced (${config.actualServerUrl}).`);
        } finally {
          await context.close();
          if (browser) await browser.close();
        }
      }
    });

  // --- capture-grafana ---
  program
    .command("capture-grafana")
    .description("Capture Financial Intelligence Grafana dashboards, PNGs, and /api/ds/query DataFrames")
    .option("--uid <uid>", "Capture only a single dashboard UID")
    .option("--folder <folder>", "Grafana folder name/UID (default: financial-intelligence)")
    .option("--mobile", "Also capture mobile viewport (390x844)", false)
    .option("--no-kiosk", "Disable Grafana ?kiosk mode")
    .option("--var <key=value>", "Grafana template variable override (repeatable)", collectOption, [])
    .option("--from <from>", "Grafana time range 'from'")
    .option("--to <to>", "Grafana time range 'to'")
    .option("--headed", "Run Chromium headed", false)
    .option("--redact-pii", "Blur sensitive values in screenshots", false)
    .option("--run-dir <dir>", "Write into an existing run directory")
    .action(async (cmdOpts) => {
      const rootOpts = program.opts();
      const config = loadConfig({
        allowLocal: rootOpts.allowLocal,
        outputDir: rootOpts.outputDir,
        grafanaFolder: cmdOpts.folder
      });
      const vars = parseKeyValueVars(cmdOpts.var);
      const { runId, runDir } = cmdOpts.runDir
        ? { runId: path.basename(cmdOpts.runDir), runDir: path.resolve(cmdOpts.runDir) }
        : createRunDirectory(config.outputDir);

      const { browser, context } = await launchGrafanaContext(config, { headed: cmdOpts.headed });
      try {
        const page = await context.newPage();
        const snap = await captureGrafanaDashboards(page, context, config, {
          runDir,
          uid: cmdOpts.uid,
          mobile: cmdOpts.mobile,
          kiosk: cmdOpts.kiosk,
          headed: cmdOpts.headed,
          vars,
          from: cmdOpts.from,
          to: cmdOpts.to,
          redactPii: cmdOpts.redactPii
        });
        buildAndWriteManifest({ runId, runDir, grafana: snap });
        if (!cmdOpts.runDir) updateLatestSymlink(config.outputDir, runId);
        console.log(
          `✓ Captured ${snap.dashboards.length} Grafana dashboard(s), ${snap.totalPanels} panel(s), ${snap.totalDefects} defect(s) -> ${runDir}`
        );
      } finally {
        await context.close();
        await browser.close();
      }
    });

  // --- capture-actual ---
  program
    .command("capture-actual")
    .description("Read-only capture of Actual Budget UI (sidebar, budgets, registers, notes, schedules, reports)")
    .option("--months <n>", "Number of budget months to capture", "2")
    .option("--accounts <mode>", "Accounts to capture: all-open | sample | <csv>", "all-open")
    .option("--mobile", "Also capture mobile viewport", false)
    .option("--ephemeral", "Use ephemeral browser context instead of persistent IndexedDB profile", false)
    .option("--headed", "Run Chromium headed", false)
    .option("--redact-pii", "Blur sensitive balances in screenshots", false)
    .option("--run-dir <dir>", "Write into an existing run directory")
    .action(async (cmdOpts) => {
      const rootOpts = program.opts();
      const config = loadConfig({ allowLocal: rootOpts.allowLocal, outputDir: rootOpts.outputDir });
      const { runId, runDir } = cmdOpts.runDir
        ? { runId: path.basename(cmdOpts.runDir), runDir: path.resolve(cmdOpts.runDir) }
        : createRunDirectory(config.outputDir);

      const { browser, context } = await launchActualContext(config, {
        headed: cmdOpts.headed,
        ephemeral: cmdOpts.ephemeral
      });
      try {
        const page = context.pages()[0] || (await context.newPage());
        const snap = await captureActualUi(page, config, {
          runDir,
          months: Number(cmdOpts.months),
          accountsMode: cmdOpts.accounts,
          mobile: cmdOpts.mobile,
          headed: cmdOpts.headed,
          redactPii: cmdOpts.redactPii
        });
        buildAndWriteManifest({ runId, runDir, actualUi: snap });
        if (!cmdOpts.runDir) updateLatestSymlink(config.outputDir, runId);
        console.log(
          `✓ Captured Actual Budget UI: ${snap.accounts.length} sidebar account(s), ${snap.accountRegisters.length} register(s), ${snap.budgetMonths.length} budget month(s) -> ${runDir}`
        );
      } finally {
        await context.close();
        if (browser) await browser.close();
      }
    });

  // --- reconcile ---
  program
    .command("reconcile")
    .description("Execute 4-point reconciliation (Actual UI <-> Live CRDT <-> Analytics SQLite <-> Grafana)")
    .option("--run-dir <dir>", "Run bundle directory (default: .artifacts/ui-inspector/latest)")
    .option("--sqlite <path>", "Local path to exported analytics.sqlite (Source B')")
    .option("--crdt-sqlite <path>", "Local path to Actual CRDT db.sqlite (Source B; skips live API sync)")
    .option("--skip-remote-sqlite", "Do not SSH snapshot analytics.sqlite from remote host", false)
    .option("--skip-crdt", "Skip live @actual-app/api CRDT sync (Source B)", false)
    .option("--threshold-cents <cents>", "Variance tolerance in cents (default: 100 = $1.00)", "100")
    .action(async (cmdOpts) => {
      const rootOpts = program.opts();
      const config = loadConfig({ allowLocal: rootOpts.allowLocal, outputDir: rootOpts.outputDir });
      const runDir = cmdOpts.runDir
        ? path.resolve(cmdOpts.runDir)
        : fs.realpathSync(path.join(config.outputDir, "latest"));
      const runId = path.basename(runDir);

      const grafanaPath = path.join(runDir, "grafana_snapshot.json");
      const actualPath = path.join(runDir, "actual_ui_snapshot.json");
      const grafana: GrafanaSnapshot | null = fs.existsSync(grafanaPath)
        ? (JSON.parse(fs.readFileSync(grafanaPath, "utf8")) as GrafanaSnapshot)
        : null;
      const actualUi: ActualUiSnapshot | null = fs.existsSync(actualPath)
        ? (JSON.parse(fs.readFileSync(actualPath, "utf8")) as ActualUiSnapshot)
        : null;

      let analyticsPath: string | null = cmdOpts.sqlite ? path.resolve(cmdOpts.sqlite) : null;
      if (!analyticsPath && !cmdOpts.skipRemoteSqlite) {
        const defaultDest = path.join(runDir, "analytics.sqlite");
        analyticsPath = snapshotRemoteAnalyticsSqlite(config, defaultDest);
      }
      const analyticsLedger: GroundTruthLedger | null = analyticsPath
        ? loadGroundTruthFromSqlite(analyticsPath, "analytics_sqlite")
        : null;

      let crdtLedger: GroundTruthLedger | null = null;
      if (cmdOpts.crdtSqlite) {
        crdtLedger = loadGroundTruthFromSqlite(path.resolve(cmdOpts.crdtSqlite), "actual_crdt_api");
      } else if (!cmdOpts.skipCrdt && config.actualPassword && config.actualSyncId) {
        const crdtDbPath = await syncActualCrdtToLocalSqlite(config);
        crdtLedger = loadGroundTruthFromSqlite(crdtDbPath, "actual_crdt_api");
      }

      const diff = reconcileAll({
        actualUi,
        actualCrdt: crdtLedger,
        analyticsSqlite: analyticsLedger,
        grafana,
        thresholdCents: Number(cmdOpts.thresholdCents)
      });
      writeReconciliationOutputs(runDir, diff);
      buildAndWriteManifest({
        runId,
        runDir,
        grafana,
        actualUi,
        analyticsSqlitePath: analyticsPath,
        reconciliation: diff
      });

      console.log(
        `✓ 4-Point Reconciliation [${diff.overallVerdict}]: pass=${diff.counts.pass}, warn=${diff.counts.warn}, fail=${diff.counts.fail}, defects=${diff.counts.grafanaDefects} -> ${runDir}`
      );
      if (diff.overallVerdict === "FAIL") {
        process.exitCode = 2;
      }
    });

  // --- audit-bundle ---
  program
    .command("audit-bundle")
    .description("Run complete capture-grafana + capture-actual + 4-point reconcile bundle")
    .option("--dry-run", "Validate config, Chromium resolution, and planned capture without mutating files", false)
    .option("--accounts <mode>", "Actual accounts mode (default: all-open)", "all-open")
    .option("--months <n>", "Actual budget months to capture (default: 2)", "2")
    .option("--mobile", "Include mobile viewport captures", false)
    .option("--var <key=value>", "Grafana template variable override (repeatable)", collectOption, [])
    .option("--sqlite <path>", "Use local analytics.sqlite instead of SSH snapshot from bjorn")
    .option("--crdt-sqlite <path>", "Use local CRDT db.sqlite instead of live @actual-app/api sync")
    .option("--skip-remote-sqlite", "Skip SSH snapshot of analytics.sqlite", false)
    .option("--skip-crdt", "Skip live @actual-app/api sync", false)
    .option("--threshold-cents <cents>", "Variance tolerance in cents (default: 100)", "100")
    .option("--prune-days <days>", "Auto-prune capture bundles older than N days (default: 14)", "14")
    .option("--headed", "Run Chromium headed", false)
    .option("--ephemeral", "Use ephemeral Actual context", false)
    .option("--redact-pii", "Blur sensitive values in screenshots", false)
    .action(async (cmdOpts) => {
      const rootOpts = program.opts();
      const config = loadConfig({ allowLocal: rootOpts.allowLocal, outputDir: rootOpts.outputDir });
      const vars = parseKeyValueVars(cmdOpts.var);
      const chromiumExe = resolveChromiumExecutable({ explicitPath: config.chromiumExecutablePath });

      if (cmdOpts.dryRun) {
        const plan = {
          mode: "dry-run",
          grafanaUrl: config.grafanaUrl,
          grafanaFolder: config.grafanaFolder,
          grafanaUser: config.grafanaUser,
          grafanaAuthConfigured: Boolean(config.grafanaPassword || config.grafanaServiceAccountToken),
          actualServerUrl: config.actualServerUrl,
          actualAuthConfigured: Boolean(config.actualPassword),
          actualSyncIdConfigured: Boolean(config.actualSyncId),
          accountsMode: cmdOpts.accounts,
          months: Number(cmdOpts.months),
          pruneDays: Number(cmdOpts.pruneDays),
          thresholdCents: Number(cmdOpts.thresholdCents),
          scenarioVars: vars,
          remoteHost: config.remoteHost,
          outputDir: config.outputDir,
          chromiumExecutable: chromiumExe || "NOT_FOUND"
        };
        console.log(JSON.stringify(plan, null, 2));
        return;
      }

      const { runId, runDir } = createRunDirectory(config.outputDir);

      // 1. Capture Grafana
      let grafanaSnap: GrafanaSnapshot;
      {
        const { browser, context } = await launchGrafanaContext(config, { headed: cmdOpts.headed });
        try {
          const page = await context.newPage();
          grafanaSnap = await captureGrafanaDashboards(page, context, config, {
            runDir,
            mobile: cmdOpts.mobile,
            headed: cmdOpts.headed,
            vars,
            redactPii: cmdOpts.redactPii
          });
        } finally {
          await context.close();
          await browser.close();
        }
      }

      // 2. Capture Actual Budget UI (strictly read-only)
      let actualSnap: ActualUiSnapshot;
      {
        const { browser, context } = await launchActualContext(config, {
          headed: cmdOpts.headed,
          ephemeral: cmdOpts.ephemeral
        });
        try {
          const page = context.pages()[0] || (await context.newPage());
          actualSnap = await captureActualUi(page, config, {
            runDir,
            months: Number(cmdOpts.months),
            accountsMode: cmdOpts.accounts,
            mobile: cmdOpts.mobile,
            headed: cmdOpts.headed,
            redactPii: cmdOpts.redactPii
          });
        } finally {
          await context.close();
          if (browser) await browser.close();
        }
      }

      // 3. 4-Point Reconciliation
      let analyticsPath: string | null = cmdOpts.sqlite ? path.resolve(cmdOpts.sqlite) : null;
      if (!analyticsPath && !cmdOpts.skipRemoteSqlite) {
        analyticsPath = snapshotRemoteAnalyticsSqlite(config, path.join(runDir, "analytics.sqlite"));
      }
      const analyticsLedger: GroundTruthLedger | null = analyticsPath
        ? loadGroundTruthFromSqlite(analyticsPath, "analytics_sqlite")
        : null;

      let crdtLedger: GroundTruthLedger | null = null;
      if (cmdOpts.crdtSqlite) {
        crdtLedger = loadGroundTruthFromSqlite(path.resolve(cmdOpts.crdtSqlite), "actual_crdt_api");
      } else if (!cmdOpts.skipCrdt && config.actualPassword && config.actualSyncId) {
        const crdtDbPath = await syncActualCrdtToLocalSqlite(config);
        crdtLedger = loadGroundTruthFromSqlite(crdtDbPath, "actual_crdt_api");
      }

      const diff = reconcileAll({
        actualUi: actualSnap,
        actualCrdt: crdtLedger,
        analyticsSqlite: analyticsLedger,
        grafana: grafanaSnap,
        thresholdCents: Number(cmdOpts.thresholdCents)
      });
      writeReconciliationOutputs(runDir, diff);
      buildAndWriteManifest({
        runId,
        runDir,
        grafana: grafanaSnap,
        actualUi: actualSnap,
        analyticsSqlitePath: analyticsPath,
        reconciliation: diff
      });
      updateLatestSymlink(config.outputDir, runId);

      // 4. Prune old bundles
      const pruned = pruneOldRuns(config.outputDir, Number(cmdOpts.pruneDays));
      console.log(
        `✓ Audit bundle complete [${diff.overallVerdict}] -> ${runDir} (pruned ${pruned.length} old run(s))`
      );
      if (diff.overallVerdict === "FAIL") {
        process.exitCode = 2;
      }
    });

  // --- prune ---
  program
    .command("prune")
    .description("Purge local capture bundles older than --days")
    .option("--days <n>", "Retention window in days (default: 14)", "14")
    .action((cmdOpts) => {
      const rootOpts = program.opts();
      const config = loadConfig({ allowLocal: rootOpts.allowLocal, outputDir: rootOpts.outputDir });
      const removed = pruneOldRuns(config.outputDir, Number(cmdOpts.days));
      console.log(`✓ Pruned ${removed.length} bundle(s) older than ${cmdOpts.days} day(s).`);
    });

  return program;
}

const isDirectExecution =
  process.argv[1] &&
  (process.argv[1].endsWith("cli.ts") || process.argv[1].endsWith("cli.js"));

if (isDirectExecution) {
  const cli = createCli();
  cli.parseAsync(process.argv).catch((err: unknown) => {
    const msg = err instanceof Error ? err.message : String(err);
    const config = (() => {
      try {
        return loadConfig({ allowLocal: true });
      } catch {
        return {};
      }
    })();
    console.error(`ERROR: ${redactSecrets(msg, config)}`);
    process.exit(1);
  });
}
