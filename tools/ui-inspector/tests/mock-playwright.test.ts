import assert from "node:assert/strict";
import fs from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import { describe, it } from "node:test";
import Database from "better-sqlite3";
import { launchActualContext, launchGrafanaContext, resolveChromiumExecutable } from "../src/browser.js";
import { buildAndWriteManifest, createRunDirectory, updateLatestSymlink } from "../src/bundle.js";
import { captureActualUi } from "../src/capture/actual.js";
import { captureGrafanaDashboards } from "../src/capture/grafana.js";
import { loadConfig } from "../src/config.js";
import { reconcileAll, writeReconciliationOutputs } from "../src/reconcile/engine.js";
import { loadGroundTruthFromSqlite } from "../src/reconcile/ground-truth.js";

function startMockGrafanaServer(): Promise<{ server: http.Server; baseUrl: string }> {
  return new Promise((resolve) => {
    const server = http.createServer((req, res) => {
      const url = new URL(req.url || "/", "http://127.0.0.1");
      const cookie = req.headers.cookie || "";
      const isAuthed = cookie.includes("grafana_session=valid");

      if (url.pathname === "/api/user") {
        if (!isAuthed) {
          res.writeHead(401, { "Content-Type": "application/json" });
          res.end(JSON.stringify({ message: "Unauthorized" }));
          return;
        }
        res.writeHead(200, { "Content-Type": "application/json" });
        res.end(JSON.stringify({ login: "admin", isGrafanaAdmin: true, orgRole: "Admin" }));
        return;
      }

      if (url.pathname === "/login" && req.method === "GET") {
        res.writeHead(200, { "Content-Type": "text/html" });
        res.end(`
          <html><body>
            <form method="POST" action="/login">
              <input name="user" />
              <input name="password" type="password" />
              <button type="submit">Log in</button>
            </form>
          </body></html>
        `);
        return;
      }

      if (url.pathname === "/login" && req.method === "POST") {
        res.writeHead(302, {
          "Set-Cookie": "grafana_session=valid; Path=/",
          Location: "/"
        });
        res.end();
        return;
      }

      if (url.pathname === "/api/search") {
        const type = url.searchParams.get("type");
        res.writeHead(200, { "Content-Type": "application/json" });
        if (type === "dash-folder") {
          res.end(JSON.stringify([{ id: 7, uid: "fin-intel-uid", title: "Financial Intelligence" }]));
        } else {
          res.end(
            JSON.stringify([
              {
                uid: "actual-budget-analytics",
                title: "Actual Budget Analytics",
                folderTitle: "Financial Intelligence",
                folderUid: "fin-intel-uid"
              }
            ])
          );
        }
        return;
      }

      if (url.pathname === "/api/dashboards/uid/actual-budget-analytics") {
        res.writeHead(200, { "Content-Type": "application/json" });
        res.end(
          JSON.stringify({
            dashboard: {
              uid: "actual-budget-analytics",
              title: "Actual Budget Analytics",
              panels: [
                { id: 100, type: "row", title: "1. Executive Health", collapsed: false },
                {
                  id: 106,
                  type: "stat",
                  title: "Total Net Worth (Full Balance Sheet)",
                  targets: [{ refId: "A", rawQueryText: "SELECT 53000 AS net_worth" }]
                },
                {
                  id: 102,
                  type: "stat",
                  title: "Deployable Liquid Cash (Runway Reserves)",
                  targets: [{ refId: "A", rawQueryText: "SELECT 4920 AS liquid_cash" }]
                },
                {
                  id: 200,
                  type: "row",
                  title: "2. Collapsed Diagnostics",
                  collapsed: true,
                  panels: [
                    {
                      id: 205,
                      type: "table",
                      title: "Broken Panel Probe",
                      targets: [{ refId: "A", rawQueryText: "SELECT * FROM missing_tbl" }]
                    }
                  ]
                }
              ]
            }
          })
        );
        return;
      }

      if (url.pathname === "/api/ds/query" && req.method === "POST") {
        let body = "";
        req.on("data", (c) => (body += c));
        req.on("end", () => {
          const parsed = JSON.parse(body || "{}") as { queries?: Array<{ panelId?: number; refId?: string }> };
          const pid = parsed.queries?.[0]?.panelId;
          res.writeHead(200, { "Content-Type": "application/json" });
          if (pid === 106) {
            // Intentional $1,920 understatement vs ground-truth $54,920 to verify variance flagging!
            res.end(
              JSON.stringify({
                results: {
                  A: {
                    frames: [
                      {
                        schema: { refId: "A", fields: [{ name: "net_worth", type: "number" }] },
                        data: { values: [[53000.0]] }
                      }
                    ]
                  }
                }
              })
            );
          } else if (pid === 102) {
            res.end(
              JSON.stringify({
                results: {
                  A: {
                    frames: [
                      {
                        schema: { refId: "A", fields: [{ name: "liquid_cash", type: "number" }] },
                        data: { values: [[4920.0]] }
                      }
                    ]
                  }
                }
              })
            );
          } else {
            res.end(
              JSON.stringify({
                results: {
                  A: {
                    error: "no such table: missing_tbl",
                    frames: []
                  }
                }
              })
            );
          }
        });
        return;
      }

      if (url.pathname.startsWith("/d/actual-budget-analytics")) {
        res.writeHead(200, { "Content-Type": "text/html" });
        res.end(`
          <html>
            <body style="font-family: sans-serif; margin: 0;">
              <div class="scrollbar-view" style="height: 1080px; overflow-y: auto; padding: 20px;">
                <h1>Actual Budget Analytics</h1>
                <div style="display:flex; gap:16px;">
                  <section data-panelid="106" style="border:1px solid #ccc; padding:16px; width:400px;">
                    <h3>Total Net Worth (Full Balance Sheet)</h3>
                    <div data-testid="data-testid stat-value">$53,000.00</div>
                  </section>
                  <section data-panelid="102" style="border:1px solid #ccc; padding:16px; width:400px;">
                    <h3>Deployable Liquid Cash (Runway Reserves)</h3>
                    <div data-testid="data-testid stat-value">$4,920.00</div>
                  </section>
                </div>
                <div id="row-200" class="dashboard-row--collapsed" style="margin-top:40px;">
                  <button class="dashboard-row__title" onclick="expandRow()">2. Collapsed Diagnostics</button>
                  <div id="row-200-body" style="display:none; margin-top:16px;">
                    <section data-panelid="205" style="border:1px solid red; padding:16px; width:600px;">
                      <span class="panel-info-corner--error">!</span>
                      <h3>Broken Panel Probe</h3>
                      <div>No data</div>
                    </section>
                  </div>
                </div>
              </div>
              <script>
                fetch('/api/ds/query', {
                  method: 'POST',
                  headers: { 'Content-Type': 'application/json' },
                  body: JSON.stringify({ queries: [{ panelId: 106, refId: 'A' }] })
                });
                fetch('/api/ds/query', {
                  method: 'POST',
                  headers: { 'Content-Type': 'application/json' },
                  body: JSON.stringify({ queries: [{ panelId: 102, refId: 'A' }] })
                });
                function expandRow() {
                  document.getElementById('row-200').classList.remove('dashboard-row--collapsed');
                  document.getElementById('row-200-body').style.display = 'block';
                  fetch('/api/ds/query', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ queries: [{ panelId: 205, refId: 'A' }] })
                  });
                }
              </script>
            </body>
          </html>
        `);
        return;
      }

      res.writeHead(200, { "Content-Type": "text/html" });
      res.end("<html><body>Grafana Home</body></html>");
    });

    server.listen(0, "127.0.0.1", () => {
      const addr = server.address() as { port: number };
      resolve({ server, baseUrl: `http://127.0.0.1:${addr.port}` });
    });
  });
}

function startMockActualServer(): Promise<{ server: http.Server; baseUrl: string }> {
  return new Promise((resolve) => {
    const sidebarHtml = `
      <nav data-testid="sidebar" style="width:280px; border-right:1px solid #ddd; padding:12px;">
        <div>
          <a data-testid="nav-budget" href="/budget">Budget</a> |
          <a data-testid="nav-schedules" href="/schedules">Schedules</a> |
          <a data-testid="nav-reports" href="/reports">Reports</a>
        </div>
        <div data-account-group="onbudget">
          <h4>For Budget <span data-testid="onbudget-total">$4,920.00</span></h4>
          <a href="/accounts/acct-chk" data-account-group="onbudget">
            <span data-testid="account-name">360 Checking [J]</span>
            <span data-testid="account-balance">$5,220.00</span>
          </a><br/>
          <a href="/accounts/acct-cc" data-account-group="onbudget">
            <span data-testid="account-name">Savor Card [J]</span>
            <span data-testid="account-balance">-$300.00</span>
          </a>
        </div>
        <div data-account-group="offbudget">
          <h4>Off Budget <span data-testid="offbudget-total">$50,000.00</span></h4>
          <a href="/accounts/acct-401k" data-account-group="offbudget">
            <span data-testid="account-name">401(k) [P]</span>
            <span data-testid="account-balance">$50,000.00</span>
          </a><br/>
          <a href="/accounts/acct-profile" data-account-group="offbudget">
            <span data-testid="account-name">Household Profile [Meta]</span>
            <span data-testid="account-balance">$0.00</span>
          </a>
        </div>
      </nav>
    `;

    const server = http.createServer((req, res) => {
      const url = new URL(req.url || "/", "http://127.0.0.1");
      const cookie = req.headers.cookie || "";
      const isAuthed = cookie.includes("actual_auth=1");

      if (!isAuthed && url.pathname === "/" && req.method === "GET") {
        res.writeHead(200, { "Content-Type": "text/html" });
        res.end(`
          <html><body>
            <form method="POST" action="/account/login">
              <input type="password" name="password" />
              <button type="submit">Sign in</button>
            </form>
          </body></html>
        `);
        return;
      }

      if (url.pathname === "/account/login" && req.method === "POST") {
        res.writeHead(302, {
          "Set-Cookie": "actual_auth=1; Path=/",
          Location: "/picker"
        });
        res.end();
        return;
      }

      if (url.pathname === "/picker") {
        res.writeHead(200, { "Content-Type": "text/html" });
        res.end(`
          <html><body style="font-family:sans-serif; padding:24px;">
            <div onclick="location.href='/budget'" style="display:flex; justify-content:space-between; width:360px; border:1px solid #ccc; padding:12px; cursor:pointer;">
              <span>Household Budget</span>
              <button aria-label="Menu" onclick="event.stopPropagation()">...</button>
            </div>
            <button>Create new file</button>
          </body></html>
        `);
        return;
      }

      if (url.pathname === "/budget" || url.pathname === "/") {
        const month = url.searchParams.get("m") || "2026-09";
        res.writeHead(200, { "Content-Type": "text/html" });
        res.end(`
          <html><body style="display:flex; font-family:sans-serif; margin:0;">
            ${sidebarHtml}
            <main style="flex:1; padding:16px;">
              <div>
                <button data-testid="prev-month-button" onclick="location.href='/budget?m=2026-08'">Prev</button>
                <span data-testid="budget-month" data-budget-month="${month}">${month}</span>
                <span data-testid="to-budget-amount">$0.00</span>
              </div>
              <div data-testid="budget-table">
                <div data-testid="category-group">
                  <div data-testid="category-group-name">Living</div>
                  <div data-testid="category-row">
                    <span data-testid="category-name">Home Maintenance</span>
                    <span data-testid="category-budgeted">$100.00</span>
                    <span data-testid="category-spent">-$50.00</span>
                    <span data-testid="category-balance">$250.00</span>
                  </div>
                </div>
              </div>
            </main>
          </body></html>
        `);
        return;
      }

      if (url.pathname.startsWith("/accounts/")) {
        const id = url.pathname.split("/").pop() || "";
        const noteBody =
          id === "acct-chk"
            ? "Primary checking\n```finance-meta\nasset_class: cash\nliquidity_tier: T0_instant\n```"
            : id === "acct-profile"
              ? "```finance-meta\nentity: household_profile\n```"
              : "Unclassified freeform note";
        res.writeHead(200, { "Content-Type": "text/html" });
        res.end(`
          <html><body style="display:flex; font-family:sans-serif; margin:0;">
            ${sidebarHtml}
            <main style="flex:1; padding:16px;">
              <h2>Account ${id}</h2>
              <div>
                <span data-testid="cleared-balance">$5,220.00</span>
                <span data-testid="uncleared-balance">$0.00</span>
                <span data-testid="working-balance">$5,220.00</span>
                <button data-testid="account-notes-button" onclick="document.getElementById('notes').style.display='block'">Notes</button>
              </div>
              <div id="notes" data-testid="notes-drawer" style="display:none; border:1px solid #888; padding:12px;">
                <textarea data-testid="account-notes-content">${noteBody}</textarea>
              </div>
              <div data-testid="transaction-row" data-cleared="true">
                <span data-testid="tx-date">2026-09-01</span>
                <span data-testid="tx-payee">Payroll Deposit</span>
                <span data-testid="tx-category">Payroll</span>
                <span data-testid="tx-amount">$6,000.00</span>
              </div>
            </main>
          </body></html>
        `);
        return;
      }

      if (url.pathname === "/schedules") {
        res.writeHead(200, { "Content-Type": "text/html" });
        res.end(`
          <html><body style="display:flex; font-family:sans-serif;">
            ${sidebarHtml}
            <main style="padding:16px;">
              <div data-testid="schedule-row">
                <span data-testid="schedule-name">Mortgage</span>
                <span data-testid="schedule-date">2026-10-01</span>
                <span data-testid="schedule-amount">-$2,500.00</span>
                <span data-testid="schedule-status">Upcoming</span>
              </div>
            </main>
          </body></html>
        `);
        return;
      }

      if (url.pathname === "/reports") {
        res.writeHead(200, { "Content-Type": "text/html" });
        res.end(`
          <html><body style="display:flex; font-family:sans-serif;">
            ${sidebarHtml}
            <main style="padding:16px;">
              <div data-testid="report-card">
                <span data-testid="report-title">Net Worth</span>
                <span data-testid="report-value">$54,920.00</span>
              </div>
            </main>
          </body></html>
        `);
        return;
      }

      res.writeHead(404);
      res.end("Not found");
    });

    server.listen(0, "127.0.0.1", () => {
      const addr = server.address() as { port: number };
      resolve({ server, baseUrl: `http://127.0.0.1:${addr.port}` });
    });
  });
}

function seedFixtureDb(dbPath: string): void {
  const db = new Database(dbPath);
  const nowEpoch = Math.floor(Date.now() / 1000);
  db.exec(`
    CREATE TABLE accounts (id TEXT PRIMARY KEY, name TEXT, offbudget INTEGER, closed INTEGER, tombstone INTEGER);
    CREATE TABLE category_groups (id TEXT PRIMARY KEY, name TEXT, is_income INTEGER, tombstone INTEGER);
    CREATE TABLE categories (id TEXT PRIMARY KEY, name TEXT, cat_group TEXT, is_income INTEGER, tombstone INTEGER);
    CREATE TABLE transactions (id TEXT PRIMARY KEY, acct TEXT, date INTEGER, amount INTEGER, category TEXT, transferred_id TEXT, isParent INTEGER, isChild INTEGER, tombstone INTEGER);
    CREATE TABLE zero_budgets (month INTEGER, category TEXT, amount INTEGER, carryover INTEGER);
    CREATE TABLE notes (id TEXT PRIMARY KEY, note TEXT);
    CREATE TABLE meta_export_status (exported_at_utc TEXT, exported_at_epoch INTEGER, source_tx_count INTEGER);
    CREATE TABLE meta_accounts (account_id TEXT PRIMARY KEY, is_classified INTEGER, asset_class TEXT, liquidity_tier TEXT, tax_treatment TEXT);

    INSERT INTO accounts VALUES
      ('acct-chk', '360 Checking [J]', 0, 0, 0),
      ('acct-cc', 'Savor Card [J]', 0, 0, 0),
      ('acct-401k', '401(k) [P]', 1, 0, 0),
      ('acct-profile', 'Household Profile [Meta]', 1, 0, 0);
    INSERT INTO category_groups VALUES ('g1', 'Living', 0, 0);
    INSERT INTO categories VALUES ('c1', 'Home Maintenance', 'g1', 0, 0);
    INSERT INTO transactions VALUES
      ('t1', 'acct-chk', 20260901, 522000, NULL, NULL, 0, 0, 0),
      ('t2', 'acct-cc', 20260902, -30000, 'c1', NULL, 0, 0, 0),
      ('t3', 'acct-401k', 20260901, 5000000, NULL, NULL, 0, 0, 0);
    INSERT INTO zero_budgets VALUES (202609, 'c1', 10000, 0);
    INSERT INTO meta_export_status VALUES ('${new Date(nowEpoch * 1000).toISOString()}', ${nowEpoch}, 3);
    INSERT INTO meta_accounts VALUES
      ('acct-chk', 1, 'cash', 'T0_instant', 'taxable_interest'),
      ('acct-cc', 1, 'credit_card', 'L0_revolving_float', 'exempt'),
      ('acct-401k', 0, NULL, NULL, NULL),
      ('acct-profile', 1, 'meta', NULL, NULL);
  `);
  db.close();
}

describe("Hermetic Mock-Server Playwright E2E", () => {
  const chromiumExe = resolveChromiumExecutable();

  it(
    "captures mock Grafana 11.2 + Actual 26.9.0 in real Chromium and detects intentional variance & panel error",
    { skip: !chromiumExe ? "No local Chromium binary installed" : false },
    async () => {
      const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "ui-insp-e2e-"));
      const grafanaSrv = await startMockGrafanaServer();
      const actualSrv = await startMockActualServer();

      try {
        const outputDir = path.join(tmp, "artifacts");
        const fixtureDb = path.join(tmp, "analytics.sqlite");
        seedFixtureDb(fixtureDb);

        const config = loadConfig({
          allowLocal: true,
          outputDir,
          grafanaUrl: grafanaSrv.baseUrl,
          actualServerUrl: actualSrv.baseUrl,
          env: {
            GRAFANA_USER: "admin",
            GRAFANA_PASSWORD: "mock-password",
            ACTUAL_PASSWORD: "mock-actual-password",
            ACTUAL_SYNC_ID: "mock-sync-id"
          }
        });

        const { runId, runDir } = createRunDirectory(config.outputDir, "20261222-120000");

        // 1. Real Chromium Grafana capture
        const gLaunch = await launchGrafanaContext(config);
        let grafanaSnap;
        try {
          const gPage = await gLaunch.context.newPage();
          grafanaSnap = await captureGrafanaDashboards(gPage, gLaunch.context, config, {
            runDir,
            settleMs: 150,
            vars: { owner: "all" }
          });
        } finally {
          await gLaunch.context.close();
          await gLaunch.browser.close();
        }

        assert.equal(grafanaSnap.dashboards.length, 1);
        const dash = grafanaSnap.dashboards[0];
        assert.ok(dash.rowPngs.length >= 1);
        assert.equal(dash.panels.length, 3);
        // Verify collapsed row panel #205 was expanded and flagged with query_error + no_data!
        const brokenPanel = dash.panels.find((p) => p.id === 205);
        assert.ok(brokenPanel, "Collapsed row panel 205 must be captured");
        assert.ok(brokenPanel.defects.some((d) => d.kind === "query_error"));
        assert.ok(brokenPanel.defects.some((d) => d.kind === "no_data"));
        // Verify real non-empty PNG files exist
        for (const relPng of [...dash.rowPngs, ...dash.panelPngs]) {
          const stat = fs.statSync(path.join(runDir, relPng));
          assert.ok(stat.size > 500, `Expected non-empty PNG for ${relPng}`);
        }

        // 2. Real Chromium Actual Budget capture (all-open default)
        const aLaunch = await launchActualContext(config, { ephemeral: true });
        let actualSnap;
        try {
          const aPage = aLaunch.context.pages()[0] || (await aLaunch.context.newPage());
          actualSnap = await captureActualUi(aPage, config, {
            runDir,
            months: 2,
            accountsMode: "all-open",
            syncIdleMs: 150,
            maxSyncWaitMs: 5000
          });
        } finally {
          await aLaunch.context.close();
          if (aLaunch.browser) await aLaunch.browser.close();
        }

        assert.equal(actualSnap.accounts.length, 4);
        assert.equal(actualSnap.onBudgetTotalCents, 492000);
        assert.equal(actualSnap.offBudgetTotalCents, 5000000);
        assert.equal(actualSnap.budgetMonths.length, 2);
        assert.equal(actualSnap.accountRegisters.length, 4);
        const chkReg = actualSnap.accountRegisters.find((r) => r.accountId === "acct-chk");
        assert.equal(chkReg?.hasFinanceMetaBlock, true);
        assert.ok(chkReg?.notesPng && fs.statSync(path.join(runDir, chkReg.notesPng)).size > 500);
        assert.equal(actualSnap.schedules.length, 1);
        assert.equal(actualSnap.reportCards.length, 1);

        // 3. 4-Point Mechanical Reconciliation
        const analyticsLedger = loadGroundTruthFromSqlite(fixtureDb, "analytics_sqlite");
        const crdtLedger = loadGroundTruthFromSqlite(fixtureDb, "actual_crdt_api");
        const diff = reconcileAll({
          actualUi: actualSnap,
          actualCrdt: crdtLedger,
          analyticsSqlite: analyticsLedger,
          grafana: grafanaSnap,
          thresholdCents: 100
        });
        writeReconciliationOutputs(runDir, diff);
        const manifest = buildAndWriteManifest({
          runId,
          runDir,
          grafana: grafanaSnap,
          actualUi: actualSnap,
          analyticsSqlitePath: fixtureDb,
          reconciliation: diff
        });
        updateLatestSymlink(config.outputDir, runId);

        // Intentional $1,920 Net Worth understatement in mock Grafana + Panel 205 error MUST trigger FAIL!
        assert.equal(diff.overallVerdict, "FAIL");
        const nw = diff.metrics.find((m) => m.metricId === "net_worth");
        assert.equal(nw?.severity, "FAIL");
        assert.equal(nw?.deltaTruthVsGrafana, 192000);
        const lc = diff.metrics.find((m) => m.metricId === "liquid_cash");
        assert.equal(lc?.severity, "PASS");
        assert.equal(manifest.summary.unclassifiedOpenAccountCount, 1);
        assert.ok(fs.existsSync(path.join(runDir, "manifest.json")));
        assert.ok(fs.existsSync(path.join(runDir, "reconciliation_diff.json")));
        assert.ok(fs.existsSync(path.join(runDir, "reconciliation_report.md")));
      } finally {
        grafanaSrv.server.close();
        actualSrv.server.close();
        fs.rmSync(tmp, { recursive: true, force: true });
      }
    }
  );
});
