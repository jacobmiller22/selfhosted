import fs from "fs";
import path from "path";
import { BrowserContext, Page, Response } from "playwright-core";
import {
  buildGrafanaAuthHeaders,
  discoverTargetGrafanaFolder,
  ensureGrafanaAuthenticated
} from "../auth/grafana-auth.js";
import { ensurePrivateDir } from "../browser.js";
import { normalizeSlug, parseCurrencyToCents } from "../config.js";
import {
  GrafanaDashboardCapture,
  GrafanaPanelCapture,
  GrafanaPanelDefect,
  GrafanaQueryFrame,
  GrafanaSnapshot,
  InspectorConfig
} from "../types.js";

export interface CaptureGrafanaOptions {
  runDir: string;
  uid?: string;
  mobile?: boolean;
  kiosk?: boolean;
  headed?: boolean;
  vars?: Record<string, string>;
  from?: string;
  to?: string;
  redactPii?: boolean;
  settleMs?: number;
}

interface GrafanaDashboardSummary {
  uid: string;
  title: string;
  folderTitle?: string;
  folderUid?: string;
  url?: string;
}

interface RawGrafanaPanel {
  id: number;
  title?: string;
  type?: string;
  collapsed?: boolean;
  gridPos?: { x: number; y: number; w: number; h: number };
  targets?: Array<{ rawQueryText?: string; rawSql?: string; queryText?: string; refId?: string }>;
  panels?: RawGrafanaPanel[];
}

export function flattenGrafanaPanels(panels: RawGrafanaPanel[] | undefined): RawGrafanaPanel[] {
  const flat: RawGrafanaPanel[] = [];
  for (const p of panels || []) {
    flat.push(p);
    if (Array.isArray(p.panels) && p.panels.length > 0) {
      flat.push(...flattenGrafanaPanels(p.panels));
    }
  }
  return flat;
}

export function extractFramesFromDsQueryResponse(
  payload: unknown,
  latencyMs?: number
): GrafanaQueryFrame[] {
  if (!payload || typeof payload !== "object") return [];
  const results = (payload as { results?: Record<string, unknown> }).results;
  if (!results || typeof results !== "object") return [];

  const extracted: GrafanaQueryFrame[] = [];
  for (const [refId, entry] of Object.entries(results)) {
    if (!entry || typeof entry !== "object") continue;
    const resultObj = entry as {
      error?: string;
      frames?: Array<{
        schema?: {
          name?: string;
          refId?: string;
          fields?: Array<{ name: string; type?: string; config?: { unit?: string } }>;
        };
        data?: { values?: unknown[][] };
      }>;
    };

    if (!Array.isArray(resultObj.frames) || resultObj.frames.length === 0) {
      extracted.push({
        refId,
        fields: [],
        rows: [],
        rowCount: 0,
        error: resultObj.error,
        latencyMs
      });
      continue;
    }

    for (const frame of resultObj.frames) {
      const schemaFields = frame.schema?.fields || [];
      const values = frame.data?.values || [];
      const rowCount = values.length > 0 && Array.isArray(values[0]) ? values[0].length : 0;
      const rows: Array<Record<string, unknown>> = [];
      for (let r = 0; r < rowCount; r++) {
        const row: Record<string, unknown> = {};
        for (let c = 0; c < schemaFields.length; c++) {
          const fname = schemaFields[c]?.name || `col_${c}`;
          row[fname] = values[c]?.[r] ?? null;
        }
        rows.push(row);
      }

      extracted.push({
        refId: frame.schema?.refId || refId,
        name: frame.schema?.name,
        fields: schemaFields.map((f) => ({
          name: f.name,
          type: f.type,
          unit: f.config?.unit
        })),
        rows,
        rowCount,
        error: resultObj.error,
        latencyMs
      });
    }
  }
  return extracted;
}

export function extractPrimaryNumericFromFrames(frames: GrafanaQueryFrame[]): number | null {
  for (const frame of frames) {
    if (frame.rows.length === 0) continue;
    const lastRow = frame.rows[frame.rows.length - 1];
    for (const field of frame.fields) {
      const val = lastRow[field.name];
      if (typeof val === "number" && Number.isFinite(val)) {
        if (/time|date|epoch|timestamp/i.test(field.name)) continue;
        return val;
      }
      if (typeof val === "string") {
        const parsed = Number(val);
        if (Number.isFinite(parsed) && !/time|date/i.test(field.name)) {
          return parsed;
        }
      }
    }
  }
  return null;
}

export function detectPanelDefects(panel: {
  id: number;
  title: string;
  type: string;
  rawSqlTargets: string[];
  domText: string;
  hasDomErrorBadge: boolean;
  primaryNumericValue: number | null;
  primaryDisplayText: string | null;
  tableTruncated?: boolean;
  frames: GrafanaQueryFrame[];
}): GrafanaPanelDefect[] {
  const defects: GrafanaPanelDefect[] = [];
  if (panel.type === "row" || panel.type === "text") {
    return defects;
  }

  // 1. Query errors (API error or DOM red error badge)
  const frameErrors = panel.frames.filter((f) => Boolean(f.error)).map((f) => f.error as string);
  if (panel.hasDomErrorBadge || frameErrors.length > 0) {
    defects.push({
      kind: "query_error",
      severity: "FAIL",
      panelId: panel.id,
      panelTitle: panel.title,
      message: frameErrors.length > 0 ? frameErrors.join("; ") : "Panel rendered Grafana error badge in DOM."
    });
  }

  // 2. No data
  const totalRows = panel.frames.reduce((acc, f) => acc + f.rowCount, 0);
  const domNoData = /\bNo data(\s+to\s+show)?\b/i.test(panel.domText);
  if (domNoData || (panel.rawSqlTargets.length > 0 && panel.frames.length > 0 && totalRows === 0 && frameErrors.length === 0)) {
    defects.push({
      kind: "no_data",
      severity: "FAIL",
      panelId: panel.id,
      panelTitle: panel.title,
      message: "Panel returned 0 rows or displayed 'No data'."
    });
  }

  // 3. NaN / Infinity / null literals
  if (/\b(NaN|Infinity|-Infinity|undefined)\b/.test(panel.domText)) {
    defects.push({
      kind: "nan_or_null",
      severity: "FAIL",
      panelId: panel.id,
      panelTitle: panel.title,
      message: `Rendered panel text contains invalid numeric literal (NaN/Infinity/undefined).`
    });
  }

  // 4. Broken unit suspect (e.g., currency-titled panel displaying raw unscaled cents > 10M without $ sign, or % on $ panel)
  const looksCurrencyTitle = /\b(net worth|cash|spend|income|balance|budget|debt|burn|savings)\b/i.test(panel.title) &&
    !/rate|%|pct|months|runway|ratio|count|score|index/i.test(panel.title);
  if (looksCurrencyTitle && panel.primaryDisplayText) {
    const disp = panel.primaryDisplayText.trim();
    if (disp.endsWith("%")) {
      defects.push({
        kind: "broken_unit_suspect",
        severity: "WARN",
        panelId: panel.id,
        panelTitle: panel.title,
        message: `Currency-titled panel formatted as percentage (${disp}).`
      });
    } else if (
      panel.primaryNumericValue !== null &&
      Math.abs(panel.primaryNumericValue) > 10_000_000 &&
      !disp.includes("$")
    ) {
      defects.push({
        kind: "broken_unit_suspect",
        severity: "WARN",
        panelId: panel.id,
        panelTitle: panel.title,
        message: `Possible unscaled cents value (${panel.primaryNumericValue}) without currency unit.`
      });
    }
  }

  // 5. Truncated/clipped table (informs vision agent to inspect extracted DataFrame JSON)
  if (panel.tableTruncated) {
    defects.push({
      kind: "table_truncated_or_clipped",
      severity: "WARN",
      panelId: panel.id,
      panelTitle: panel.title,
      message: "Table panel overflows its scroll container; consult grafana_snapshot.json frames for complete rows."
    });
  }

  return defects;
}

export function buildDashboardUrl(
  baseUrl: string,
  uid: string,
  options: { kiosk?: boolean; from?: string; to?: string; vars?: Record<string, string>; viewPanel?: number }
): string {
  const url = new URL(`${baseUrl}/d/${encodeURIComponent(uid)}`);
  if (options.kiosk !== false) {
    url.searchParams.set("kiosk", "");
  }
  if (options.from) url.searchParams.set("from", options.from);
  if (options.to) url.searchParams.set("to", options.to);
  if (options.viewPanel !== undefined) url.searchParams.set("viewPanel", String(options.viewPanel));
  for (const [k, v] of Object.entries(options.vars || {})) {
    const param = k.startsWith("var-") ? k : `var-${k}`;
    url.searchParams.set(param, v);
  }
  return url.toString();
}

async function applyPiiBlurIfRequested(page: Page, redactPii?: boolean): Promise<void> {
  if (!redactPii) return;
  await page.addStyleTag({
    content: `
      [data-testid*="panel"] span, [data-testid*="panel"] td, .react-grid-item span {
        filter: blur(5px) !important;
      }
    `
  });
}

async function waitForGrafanaQueriesIdle(
  page: Page,
  getInFlightCount: () => number,
  settleMs: number
): Promise<void> {
  const minStableMs = Math.max(300, settleMs);
  const deadline = Date.now() + 15_000;
  let lastSignature = "";
  let stableSince = Date.now();

  while (Date.now() < deadline) {
    const snap = await page
      .evaluate(() => {
        const spinners = document.querySelectorAll(
          '[data-testid="Spinner"], .panel-loading, [aria-label="Loading"], [data-testid="data-testid Panel loading bar"]'
        ).length;
        const vh = window.innerHeight || 1080;
        const panels = Array.from(
          document.querySelectorAll('[data-panelid], [data-viz-panel-key^="panel-"]')
        );
        let visiblePanels = 0;
        let populatedPanels = 0;
        const sigParts: string[] = [];
        for (const p of panels) {
          const rect = p.getBoundingClientRect();
          if (rect.width <= 0 || rect.height <= 0) continue;
          if (rect.bottom < 0 || rect.top > vh) continue;
          visiblePanels += 1;
          const text = ((p as HTMLElement).innerText || "").trim();
          const hasVisual = Boolean(p.querySelector("canvas, svg, table, [role='table']"));
          if (text.length > 0 || hasVisual) {
            populatedPanels += 1;
          }
          sigParts.push(`${text.length}:${hasVisual ? 1 : 0}:${text.slice(0, 40)}`);
        }
        return {
          spinners,
          visiblePanels,
          populatedPanels,
          signature: sigParts.join("|")
        };
      })
      .catch(() => ({ spinners: 1, visiblePanels: 0, populatedPanels: 0, signature: "" }));

    const allPopulated = snap.visiblePanels === 0 || snap.populatedPanels >= snap.visiblePanels;
    if (getInFlightCount() > 0 || snap.spinners > 0 || !allPopulated) {
      lastSignature = snap.signature;
      stableSince = Date.now();
    } else if (snap.signature !== lastSignature) {
      lastSignature = snap.signature;
      stableSince = Date.now();
    } else if (Date.now() - stableSince >= minStableMs) {
      return;
    }
    await page.waitForTimeout(150);
  }
}

export async function captureGrafanaDashboards(
  page: Page,
  context: BrowserContext,
  config: InspectorConfig,
  options: CaptureGrafanaOptions
): Promise<GrafanaSnapshot> {
  await ensureGrafanaAuthenticated(page, context, config, { headed: options.headed });
  const folder = await discoverTargetGrafanaFolder(context, config);

  const headers = buildGrafanaAuthHeaders(config);
  let searchRes = await context.request.get(
    `${config.grafanaUrl}/api/search?folderUIDs=${encodeURIComponent(folder.uid)}&type=dash-db&limit=200`,
    { headers, timeout: 15_000 }
  );
  let summaries: GrafanaDashboardSummary[] = searchRes.ok()
    ? ((await searchRes.json()) as GrafanaDashboardSummary[])
    : [];

  if (summaries.length === 0 && folder.id) {
    searchRes = await context.request.get(
      `${config.grafanaUrl}/api/search?folderIds=${folder.id}&type=dash-db&limit=200`,
      { headers, timeout: 15_000 }
    );
    if (searchRes.ok()) {
      summaries = (await searchRes.json()) as GrafanaDashboardSummary[];
    }
  }

  if (options.uid) {
    summaries = summaries.filter((d) => d.uid === options.uid);
  }
  summaries.sort((a, b) => a.title.localeCompare(b.title));

  const settleMs = options.settleMs ?? 450;
  const dashboards: GrafanaDashboardCapture[] = [];
  const defectsByKind: Record<string, number> = {};
  let totalPanels = 0;
  let totalDefects = 0;

  // Strictly sequential capture (concurrency = 1) to protect Grafana container RAM
  for (const summary of summaries) {
    const modelRes = await context.request.get(
      `${config.grafanaUrl}/api/dashboards/uid/${encodeURIComponent(summary.uid)}`,
      { headers, timeout: 15_000 }
    );
    const modelJson = modelRes.ok()
      ? ((await modelRes.json()) as { dashboard?: { title?: string; panels?: RawGrafanaPanel[] } })
      : { dashboard: { title: summary.title, panels: [] } };

    const flatPanels = flattenGrafanaPanels(modelJson.dashboard?.panels);
    const dashDir = path.join(options.runDir, "grafana", normalizeSlug(summary.uid));
    const rowsDir = path.join(dashDir, "rows");
    const panelsDir = path.join(dashDir, "panels");
    ensurePrivateDir(rowsDir);
    ensurePrivateDir(panelsDir);

    // Passive /api/ds/query interceptor mapped by panelId
    const framesByPanelId = new Map<number, GrafanaQueryFrame[]>();
    const unmappedFrames: GrafanaQueryFrame[] = [];
    let inFlightQueries = 0;
    const reqStartMap = new WeakMap<object, number>();

    const onRequest = (req: { url: () => string; method: () => string }) => {
      if (req.url().includes("/api/ds/query") && req.method() === "POST") {
        inFlightQueries += 1;
        reqStartMap.set(req, Date.now());
      }
    };
    const onRequestDone = (req: { url: () => string; method: () => string }) => {
      if (req.url().includes("/api/ds/query") && req.method() === "POST") {
        inFlightQueries = Math.max(0, inFlightQueries - 1);
      }
    };
    const onResponse = async (res: Response) => {
      const req = res.request();
      if (!res.url().includes("/api/ds/query") || req.method() !== "POST") return;
      const started = reqStartMap.get(req);
      const latencyMs = started ? Date.now() - started : undefined;
      try {
        const postJson = req.postDataJSON() as { queries?: Array<{ panelId?: number; refId?: string }> } | null;
        const body = await res.json();
        const frames = extractFramesFromDsQueryResponse(body, latencyMs);
        const queryPanelMap = new Map<string, number>();
        for (const q of postJson?.queries || []) {
          if (q.refId && typeof q.panelId === "number") {
            queryPanelMap.set(q.refId, q.panelId);
          }
        }
        const headerPanelId = Number(req.headers()["x-panel-id"] || "");
        for (const frame of frames) {
          const pid =
            queryPanelMap.get(frame.refId) ??
            (Number.isFinite(headerPanelId) && headerPanelId > 0 ? headerPanelId : undefined);
          if (pid !== undefined) {
            const list = framesByPanelId.get(pid) || [];
            list.push(frame);
            framesByPanelId.set(pid, list);
          } else {
            unmappedFrames.push(frame);
          }
        }
      } catch {
        // Non-JSON or aborted response
      }
    };

    page.on("request", onRequest);
    page.on("requestfinished", onRequestDone);
    page.on("requestfailed", onRequestDone);
    page.on("response", onResponse);

    try {
      await page.setViewportSize({ width: 1920, height: 1080 });
      const dashUrl = buildDashboardUrl(config.grafanaUrl, summary.uid, {
        kiosk: options.kiosk,
        from: options.from,
        to: options.to,
        vars: options.vars
      });
      await page.goto(dashUrl, { waitUntil: "domcontentloaded", timeout: 30_000 });
      await waitForGrafanaQueriesIdle(page, () => inFlightQueries, settleMs);
      await applyPiiBlurIfRequested(page, options.redactPii);

      // Expand all collapsed rows top-to-bottom
      const collapsedRows = page.locator(
        '.dashboard-row--collapsed .dashboard-row__title, [data-testid*="dashboard-row-title"][aria-expanded="false"]'
      );
      const collapsedCount = await collapsedRows.count().catch(() => 0);
      for (let i = 0; i < collapsedCount; i++) {
        await collapsedRows.nth(0).click().catch(() => {});
        await waitForGrafanaQueriesIdle(page, () => inFlightQueries, settleMs);
      }

      // Lazy-load scroll pass across Grafana's scroll container + per-row viewport band PNGs
      const rowPngs: string[] = [];
      const scrollMetrics = await page.evaluate(() => {
        const el =
          (document.querySelector('[data-testid="data-testid Scrollbar view"]') as HTMLElement | null) ||
          (document.querySelector(".scrollbar-view") as HTMLElement | null) ||
          (document.querySelector("#page-scrollbar") as HTMLElement | null) ||
          (document.scrollingElement as HTMLElement);
        return {
          scrollHeight: el ? el.scrollHeight : document.body.scrollHeight,
          clientHeight: el ? el.clientHeight : window.innerHeight
        };
      });

      const stepPx = 700;
      let bandIndex = 0;
      for (let y = 0; y <= Math.max(0, scrollMetrics.scrollHeight - 200); y += stepPx) {
        await page.evaluate((scrollTop) => {
          const el =
            (document.querySelector('[data-testid="data-testid Scrollbar view"]') as HTMLElement | null) ||
            (document.querySelector(".scrollbar-view") as HTMLElement | null) ||
            (document.querySelector("#page-scrollbar") as HTMLElement | null) ||
            (document.scrollingElement as HTMLElement);
          if (el) el.scrollTop = scrollTop;
          window.scrollTo(0, scrollTop);
        }, y);
        await waitForGrafanaQueriesIdle(page, () => inFlightQueries, settleMs);

        bandIndex += 1;
        const bandRel = path.relative(
          options.runDir,
          path.join(rowsDir, `row-${String(bandIndex).padStart(2, "0")}.png`)
        );
        await page.screenshot({ path: path.join(options.runDir, bandRel) });
        rowPngs.push(bandRel);
        if (scrollMetrics.scrollHeight <= scrollMetrics.clientHeight + 50) break;
      }

      // Per-panel DOM extraction & cropped PNGs
      const panelCaptures: GrafanaPanelCapture[] = [];
      const panelPngs: string[] = [];
      const defectPanelPngs: string[] = [];
      const dashDefects: GrafanaPanelDefect[] = [];

      for (const rawPanel of flatPanels) {
        const panelType = rawPanel.type || "unknown";
        const panelTitle = rawPanel.title || `Panel ${rawPanel.id}`;
        if (panelType === "row") continue;

        const selector = `[data-panelid="${rawPanel.id}"], [data-viz-panel-key="panel-${rawPanel.id}"], #panel-${rawPanel.id}`;
        const panelLoc = page.locator(selector).first();
        const visible = await panelLoc.isVisible({ timeout: 1000 }).catch(() => false);

        let pngRel: string | null = null;
        let domText = "";
        let hasDomErrorBadge = false;
        let primaryDisplayText: string | null = null;
        let tableHeaders: string[] | undefined;
        let tableRows: string[][] | undefined;
        let tableTruncated = false;

        if (visible) {
          await panelLoc.scrollIntoViewIfNeeded().catch(() => {});
          await waitForGrafanaQueriesIdle(page, () => inFlightQueries, 250);

          const extracted = await panelLoc.evaluate((node) => {
            const text = (node as HTMLElement).innerText || "";
            const hasErr = Boolean(
              node.querySelector(
                '.panel-info-corner--error, [data-testid*="panel-status-error"], [aria-label*="Panel header error"]'
              )
            );
            const valueEl = node.querySelector(
              '[data-testid="data-testid stat-value"], .flot-text, [class*="BigValue"], [data-testid="panel-value"]'
            ) as HTMLElement | null;

            const headers = Array.from(node.querySelectorAll("thead th, [role='columnheader']"))
              .map((h) => (h as HTMLElement).innerText.trim())
              .filter(Boolean);
            const rows: string[][] = [];
            const trs = Array.from(node.querySelectorAll("tbody tr, [role='rowgroup'] [role='row']"));
            for (const tr of trs.slice(0, 50)) {
              const cells = Array.from(tr.querySelectorAll("td, [role='cell']")).map((c) =>
                (c as HTMLElement).innerText.trim()
              );
              if (cells.length > 0) rows.push(cells);
            }

            const scrollable = node.querySelector('[role="table"], .scrollbar-view, table') as HTMLElement | null;
            const truncated = scrollable
              ? scrollable.scrollHeight > scrollable.clientHeight + 4 ||
                scrollable.scrollWidth > scrollable.clientWidth + 4
              : false;

            return {
              text,
              hasErr,
              primaryDisplayText: valueEl ? valueEl.innerText.trim() : null,
              headers,
              rows,
              truncated
            };
          });

          domText = extracted.text;
          hasDomErrorBadge = extracted.hasErr;
          primaryDisplayText = extracted.primaryDisplayText;
          if (extracted.headers.length > 0) tableHeaders = extracted.headers;
          if (extracted.rows.length > 0) tableRows = extracted.rows;
          tableTruncated = extracted.truncated;

          const slug = normalizeSlug(panelTitle).slice(0, 48) || `panel-${rawPanel.id}`;
          pngRel = path.relative(
            options.runDir,
            path.join(panelsDir, `panel-${rawPanel.id}-${slug}.png`)
          );
          await panelLoc.screenshot({ path: path.join(options.runDir, pngRel) }).catch(() => {
            pngRel = null;
          });
          if (pngRel) panelPngs.push(pngRel);
        }

        const frames = framesByPanelId.get(rawPanel.id) || [];
        const rawSqlTargets = (rawPanel.targets || [])
          .map((t) => t.rawQueryText || t.rawSql || t.queryText || "")
          .filter(Boolean);

        let primaryNumericValue = extractPrimaryNumericFromFrames(frames);
        if (primaryNumericValue === null && primaryDisplayText) {
          const parsedCents = parseCurrencyToCents(primaryDisplayText);
          if (parsedCents !== null) primaryNumericValue = parsedCents / 100;
        }

        const defects = detectPanelDefects({
          id: rawPanel.id,
          title: panelTitle,
          type: panelType,
          rawSqlTargets,
          domText,
          hasDomErrorBadge,
          primaryNumericValue,
          primaryDisplayText,
          tableTruncated,
          frames
        });

        for (const d of defects) {
          dashDefects.push(d);
          defectsByKind[d.kind] = (defectsByKind[d.kind] || 0) + 1;
          totalDefects += 1;
        }
        if (defects.length > 0 && pngRel) {
          defectPanelPngs.push(pngRel);
        }

        panelCaptures.push({
          id: rawPanel.id,
          title: panelTitle,
          type: panelType,
          gridPos: rawPanel.gridPos,
          rawSqlTargets,
          domText,
          primaryNumericValue,
          primaryDisplayText,
          tableHeaders,
          tableRows,
          tableTruncated,
          frames,
          pngPath: pngRel,
          defects
        });
        totalPanels += 1;
      }

      // Optional mobile viewport capture
      const mobileRowPngs: string[] = [];
      if (options.mobile) {
        await page.setViewportSize({ width: 390, height: 844 });
        await page.waitForTimeout(300);
        const mobileRel = path.relative(options.runDir, path.join(rowsDir, "mobile-01.png"));
        await page.screenshot({ path: path.join(options.runDir, mobileRel) });
        mobileRowPngs.push(mobileRel);
        await page.setViewportSize({ width: 1920, height: 1080 });
      }

      dashboards.push({
        uid: summary.uid,
        title: modelJson.dashboard?.title || summary.title,
        folderTitle: folder.title,
        folderUid: folder.uid,
        url: dashUrl,
        scenarioVars: options.vars || {},
        capturedAtUtc: new Date().toISOString(),
        viewport: { width: 1920, height: 1080 },
        rowPngs,
        panelPngs,
        defectPanelPngs,
        mobileRowPngs,
        panels: panelCaptures,
        defects: dashDefects
      });
    } finally {
      page.off("request", onRequest);
      page.off("requestfinished", onRequestDone);
      page.off("requestfailed", onRequestDone);
      page.off("response", onResponse);
    }

    // Gentle pacing between dashboards to respect Grafana 120M/256M RAM limits
    if (summaries.length > 1) {
      await page.waitForTimeout(500);
    }
  }

  const snapshot: GrafanaSnapshot = {
    capturedAtUtc: new Date().toISOString(),
    grafanaUrl: config.grafanaUrl,
    folderMatched: { uid: folder.uid, title: folder.title },
    dashboards,
    totalPanels,
    totalDefects,
    defectsByKind
  };

  fs.writeFileSync(
    path.join(options.runDir, "grafana_snapshot.json"),
    JSON.stringify(snapshot, null, 2),
    "utf8"
  );
  return snapshot;
}
