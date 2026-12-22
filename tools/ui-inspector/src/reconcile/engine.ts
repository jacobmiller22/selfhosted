import fs from "fs";
import path from "path";
import { formatCentsUsd } from "../config.js";
import {
  ActualUiSnapshot,
  GrafanaPanelDefect,
  GrafanaSnapshot,
  GroundTruthLedger,
  ReconciliationDiff,
  ReconciliationMetricRow,
  Severity,
  SuspectedRootCause
} from "../types.js";
import { findGrafanaMetric } from "./metric-registry.js";

export interface ReconcileInput {
  actualUi?: ActualUiSnapshot | null;
  actualCrdt?: GroundTruthLedger | null; // Source B
  analyticsSqlite?: GroundTruthLedger | null; // Source B'
  grafana?: GrafanaSnapshot | null; // Source C
  thresholdCents?: number; // Default 100 ($1.00)
  nowUtc?: string;
}

function worstSeverity(items: Severity[]): Severity {
  if (items.includes("FAIL")) return "FAIL";
  if (items.includes("WARN")) return "WARN";
  return "PASS";
}

function classifyDeltaSeverity(
  deltaCents: number | null,
  thresholdCents: number,
  isBalanceSheet: boolean
): Severity {
  if (deltaCents === null) return "PASS";
  const abs = Math.abs(deltaCents);
  if (abs <= thresholdCents) return "PASS";
  if (isBalanceSheet || abs > 5000) return "FAIL";
  return "WARN";
}

function diagnoseRootCause(params: {
  deltaTruthVsGrafana: number | null;
  deltaCrdtVsAnalytics: number | null;
  deltaUiVsTruth: number | null;
  thresholdCents: number;
  exportStale: boolean;
  splitUnbalanced: boolean;
  grafanaApiValue: number | null;
  grafanaDomText: string | null;
  isBalanceSheet: boolean;
  metricId: string;
}): SuspectedRootCause {
  const {
    deltaTruthVsGrafana,
    deltaCrdtVsAnalytics,
    deltaUiVsTruth,
    thresholdCents,
    exportStale,
    splitUnbalanced,
    grafanaApiValue,
    grafanaDomText,
    metricId
  } = params;

  if (splitUnbalanced) return "split_unbalanced";
  if (deltaCrdtVsAnalytics !== null && Math.abs(deltaCrdtVsAnalytics) > thresholdCents) {
    return "stale_export";
  }
  if (deltaTruthVsGrafana !== null && Math.abs(deltaTruthVsGrafana) > thresholdCents) {
    if (exportStale) return "stale_export";
    if (
      grafanaApiValue !== null &&
      Math.abs(deltaTruthVsGrafana) > 0 &&
      Math.abs(grafanaApiValue) > 100 * thresholdCents &&
      grafanaDomText &&
      !grafanaDomText.includes("$")
    ) {
      return "unit_scaling_bug";
    }
    if (metricId === "liquid_cash") return "cc_float_mismatch";
    if (metricId.startsWith("category_")) return "rollover_semantic_drift";
    if (metricId === "monthly_operating_spend") return "transfer_leak";
    return "regex_account_miss";
  }
  if (deltaUiVsTruth !== null && Math.abs(deltaUiVsTruth) > thresholdCents) {
    return "ui_sync_lag";
  }
  return "none";
}

export function reconcileAll(input: ReconcileInput): ReconciliationDiff {
  const thresholdCents = input.thresholdCents ?? 100;
  const generatedAtUtc = input.nowUtc || new Date().toISOString();
  const actualUi = input.actualUi ?? null;
  const crdt = input.actualCrdt ?? null;
  const analytics = input.analyticsSqlite ?? null;
  const grafana = input.grafana ?? null;

  // Primary truth prefers Live CRDT (Source B), falling back to Analytics SQLite (Source B')
  const primaryTruth = crdt || analytics;
  const metaTruth = analytics || crdt;

  const metrics: ReconciliationMetricRow[] = [];

  // 1. Export Freshness & Source B vs B' Parity
  const ageSeconds = analytics?.exportStatus.ageSeconds ?? null;
  const analyticsTxCount =
    analytics?.exportStatus.sourceTxCount ?? analytics?.exportStatus.fallbackTxCount ?? null;
  const crdtTxCount = crdt?.exportStatus.fallbackTxCount ?? null;

  let freshnessSeverity: Severity = "PASS";
  if (ageSeconds !== null && ageSeconds > 86_400) {
    freshnessSeverity = "FAIL";
  } else if (ageSeconds !== null && ageSeconds > 7_200) {
    freshnessSeverity = "WARN";
  }
  if (analyticsTxCount !== null && crdtTxCount !== null && analyticsTxCount !== crdtTxCount) {
    const txDelta = Math.abs(crdtTxCount - analyticsTxCount);
    freshnessSeverity = txDelta >= 5 ? "FAIL" : worstSeverity([freshnessSeverity, "WARN"]);
  }
  const exportStale = freshnessSeverity === "FAIL";

  metrics.push({
    metricId: "export_freshness",
    label: "Analytics SQLite Export Parity (CRDT vs Exported DB)",
    unit: "count",
    actualUiValue: null,
    actualCrdtValue: crdtTxCount,
    analyticsSqliteValue: analyticsTxCount,
    grafanaApiValue: null,
    grafanaDomText: analytics?.exportStatus.exportedAtUtc || null,
    deltaTruthVsGrafana: null,
    deltaCrdtVsAnalytics:
      crdtTxCount !== null && analyticsTxCount !== null ? crdtTxCount - analyticsTxCount : null,
    deltaUiVsTruth: null,
    severity: freshnessSeverity,
    suspectedRootCause: freshnessSeverity === "PASS" ? "none" : "stale_export",
    notes:
      ageSeconds !== null
        ? `Export age: ${Math.round(ageSeconds / 60)} min; meta_schema_present=${Boolean(analytics?.exportStatus.metaSchemaPresent)}`
        : `meta_export_status absent (pre-Phase 2 graceful fallback); latest tx date=${analytics?.exportStatus.fallbackLatestTxDate ?? "N/A"}`,
    evidenceRefs: []
  });

  // 2. Split-Transaction Parity Check
  const crdtSplit = crdt?.splitParity;
  const analyticsSplit = analytics?.splitParity;
  const splitUnbalanced = Boolean(
    (crdtSplit && !crdtSplit.isBalanced) || (analyticsSplit && !analyticsSplit.isBalanced)
  );
  const splitSeverity: Severity = splitUnbalanced ? "FAIL" : "PASS";
  if (crdtSplit || analyticsSplit) {
    const refSplit = crdtSplit || analyticsSplit!;
    metrics.push({
      metricId: "split_parity",
      label: "Split Transaction Parity (isChild=0 vs isParent=0)",
      unit: "usd",
      actualUiValue: null,
      actualCrdtValue: crdtSplit ? crdtSplit.deltaCents : null,
      analyticsSqliteValue: analyticsSplit ? analyticsSplit.deltaCents : null,
      grafanaApiValue: null,
      grafanaDomText: null,
      deltaTruthVsGrafana: null,
      deltaCrdtVsAnalytics: null,
      deltaUiVsTruth: null,
      severity: splitSeverity,
      suspectedRootCause: splitUnbalanced ? "split_unbalanced" : "none",
      notes: splitUnbalanced
        ? `Unbalanced split transactions detected: delta=${formatCentsUsd(refSplit.deltaCents)}`
        : "All split transactions balanced (SUM(isChild=0) == SUM(isParent=0)).",
      evidenceRefs: []
    });
  }

  // Helper to compare USD metric across 4 points
  const addUsdMetric = (params: {
    metricId: string;
    label: string;
    actualUiValue: number | null;
    actualCrdtValue: number | null;
    analyticsSqliteValue: number | null;
    isBalanceSheet: boolean;
    extraEvidence?: string[];
  }) => {
    const gMatch = findGrafanaMetric(grafana, params.metricId);
    const truth = params.actualCrdtValue ?? params.analyticsSqliteValue;
    const grafanaVal = gMatch?.apiValueCents ?? null;

    const deltaTruthVsGrafana =
      truth !== null && grafanaVal !== null ? truth - grafanaVal : null;
    const deltaCrdtVsAnalytics =
      params.actualCrdtValue !== null && params.analyticsSqliteValue !== null
        ? params.actualCrdtValue - params.analyticsSqliteValue
        : null;
    const deltaUiVsTruth =
      params.actualUiValue !== null && truth !== null ? params.actualUiValue - truth : null;

    const sev = worstSeverity([
      classifyDeltaSeverity(deltaTruthVsGrafana, thresholdCents, params.isBalanceSheet),
      classifyDeltaSeverity(deltaCrdtVsAnalytics, thresholdCents, params.isBalanceSheet),
      classifyDeltaSeverity(deltaUiVsTruth, thresholdCents, params.isBalanceSheet)
    ]);

    const cause = diagnoseRootCause({
      deltaTruthVsGrafana,
      deltaCrdtVsAnalytics,
      deltaUiVsTruth,
      thresholdCents,
      exportStale,
      splitUnbalanced,
      grafanaApiValue: grafanaVal,
      grafanaDomText: gMatch?.domText ?? null,
      isBalanceSheet: params.isBalanceSheet,
      metricId: params.metricId
    });

    const evidenceRefs = [...(params.extraEvidence || [])];
    if (gMatch?.pngPath) evidenceRefs.push(gMatch.pngPath);

    metrics.push({
      metricId: params.metricId,
      label: params.label,
      unit: "usd",
      actualUiValue: params.actualUiValue,
      actualCrdtValue: params.actualCrdtValue,
      analyticsSqliteValue: params.analyticsSqliteValue,
      grafanaApiValue: grafanaVal,
      grafanaDomText: gMatch?.domText ?? null,
      deltaTruthVsGrafana,
      deltaCrdtVsAnalytics,
      deltaUiVsTruth,
      severity: sev,
      suspectedRootCause: cause,
      notes: gMatch
        ? `Matched Grafana panel #${gMatch.panelId} (${gMatch.panelTitle})`
        : "No matching Grafana panel found in snapshot.",
      evidenceRefs
    });
  };

  // 3. Total Net Worth
  const actualUiNetWorth =
    actualUi &&
    actualUi.onBudgetTotalCents !== null &&
    actualUi.offBudgetTotalCents !== null
      ? actualUi.onBudgetTotalCents + actualUi.offBudgetTotalCents
      : null;

  addUsdMetric({
    metricId: "net_worth",
    label: "Total Net Worth (Full Balance Sheet)",
    actualUiValue: actualUiNetWorth,
    actualCrdtValue: crdt?.netWorthCents ?? null,
    analyticsSqliteValue: analytics?.netWorthCents ?? null,
    isBalanceSheet: true,
    extraEvidence: actualUi?.sidebarPng ? [actualUi.sidebarPng] : []
  });

  // 4. Liquid Cash (Deployable Reserves: T0 + T1 + L0 where include_in_runway = 1)
  // Apply analytics' canonical meta_accounts runway set to CRDT & Actual UI balances for apples-to-apples 4-point parity
  const runwayAccountIds =
    analytics && analytics.accounts.some((a) => !a.closed && Boolean(a.liquidityTier))
      ? new Set(
          analytics.accounts
            .filter(
              (a) =>
                !a.closed &&
                a.includeInRunway !== false &&
                (a.liquidityTier === "T0_instant" ||
                  a.liquidityTier === "T1_near_cash" ||
                  a.liquidityTier === "L0_revolving_float")
            )
            .map((a) => a.id)
        )
      : null;

  const crdtLiquidCash =
    crdt === null
      ? null
      : runwayAccountIds
        ? crdt.accounts
            .filter((a) => !a.closed && runwayAccountIds.has(a.id))
            .reduce((acc, a) => acc + a.balanceCents, 0)
        : crdt.liquidCashCents;

  const uiLiquidCash =
    actualUi === null
      ? null
      : runwayAccountIds
        ? actualUi.accounts.length > 0
          ? actualUi.accounts
              .filter((a) => a.id !== null && runwayAccountIds.has(a.id) && a.balanceCents !== null)
              .reduce((acc, a) => acc + (a.balanceCents || 0), 0)
          : null
        : actualUi.onBudgetTotalCents;

  addUsdMetric({
    metricId: "liquid_cash",
    label: "Deployable Liquid Cash (Runway Reserves)",
    actualUiValue: uiLiquidCash,
    actualCrdtValue: crdtLiquidCash,
    analyticsSqliteValue: analytics?.liquidCashCents ?? null,
    isBalanceSheet: true,
    extraEvidence: actualUi?.sidebarPng ? [actualUi.sidebarPng] : []
  });

  // 5. On-Budget & Off-Budget Sidebar Totals (UI <-> CRDT <-> Analytics)
  addUsdMetric({
    metricId: "on_budget_total",
    label: "On-Budget Accounts Total",
    actualUiValue: actualUi?.onBudgetTotalCents ?? null,
    actualCrdtValue: crdt?.onBudgetTotalCents ?? null,
    analyticsSqliteValue: analytics?.onBudgetTotalCents ?? null,
    isBalanceSheet: true,
    extraEvidence: actualUi?.sidebarPng ? [actualUi.sidebarPng] : []
  });

  addUsdMetric({
    metricId: "off_budget_total",
    label: "Off-Budget Accounts Total",
    actualUiValue: actualUi?.offBudgetTotalCents ?? null,
    actualCrdtValue: crdt?.offBudgetTotalCents ?? null,
    analyticsSqliteValue: analytics?.offBudgetTotalCents ?? null,
    isBalanceSheet: true,
    extraEvidence: actualUi?.sidebarPng ? [actualUi.sidebarPng] : []
  });

  // 6. Monthly Income & Operating Spend (Latest available month)
  const availableMonths = Object.keys(primaryTruth?.monthlyCashflow || {}).sort();
  const targetMonth =
    actualUi?.budgetMonths[0]?.month || availableMonths[availableMonths.length - 1] || null;

  if (targetMonth) {
    addUsdMetric({
      metricId: "monthly_income",
      label: `Monthly Income (${targetMonth})`,
      actualUiValue: null,
      actualCrdtValue: crdt?.monthlyCashflow[targetMonth]?.incomeCents ?? null,
      analyticsSqliteValue: analytics?.monthlyCashflow[targetMonth]?.incomeCents ?? null,
      isBalanceSheet: false
    });

    addUsdMetric({
      metricId: "monthly_operating_spend",
      label: `Monthly Operating Spend (${targetMonth})`,
      actualUiValue: null,
      actualCrdtValue: crdt?.monthlyCashflow[targetMonth]?.operatingSpendCents ?? null,
      analyticsSqliteValue: analytics?.monthlyCashflow[targetMonth]?.operatingSpendCents ?? null,
      isBalanceSheet: false
    });
  }

  // 7. Category Budget & Envelope Rollover Parity (Actual UI vs SQLite v_envelope_balances math)
  if (actualUi && primaryTruth) {
    for (const uiMonth of actualUi.budgetMonths.slice(0, 2)) {
      for (const grp of uiMonth.groups) {
        for (const uiCat of grp.categories) {
          const truthCat = primaryTruth.categoryBudgets.find(
            (c) =>
              c.month === uiMonth.month &&
              c.categoryName.toLowerCase() === uiCat.name.toLowerCase()
          );
          if (!truthCat || uiCat.balanceCents === null) continue;
          const delta = uiCat.balanceCents - truthCat.availableBalanceCents;
          if (Math.abs(delta) > thresholdCents) {
            metrics.push({
              metricId: `category_${uiMonth.month}_${uiCat.name.toLowerCase().replace(/[^a-z0-9]+/g, "_")}`,
              label: `Category Available Rollover: ${uiCat.name} (${uiMonth.month})`,
              unit: "usd",
              actualUiValue: uiCat.balanceCents,
              actualCrdtValue:
                crdt?.categoryBudgets.find(
                  (c) =>
                    c.month === uiMonth.month &&
                    c.categoryName.toLowerCase() === uiCat.name.toLowerCase()
                )?.availableBalanceCents ?? null,
              analyticsSqliteValue:
                analytics?.categoryBudgets.find(
                  (c) =>
                    c.month === uiMonth.month &&
                    c.categoryName.toLowerCase() === uiCat.name.toLowerCase()
                )?.availableBalanceCents ?? null,
              grafanaApiValue: null,
              grafanaDomText: null,
              deltaTruthVsGrafana: null,
              deltaCrdtVsAnalytics: null,
              deltaUiVsTruth: delta,
              severity: Math.abs(delta) > 5000 ? "FAIL" : "WARN",
              suspectedRootCause: "rollover_semantic_drift",
              notes: `UI Balance (${formatCentsUsd(uiCat.balanceCents)}) differs from computed envelope rollover (${formatCentsUsd(truthCat.availableBalanceCents)}).`,
              evidenceRefs: uiMonth.bandPngs.slice(0, 1)
            });
          }
        }
      }
    }
  }

  // 8. Grafana Defects & Metadata Coverage across 100% of open accounts
  const grafanaDefects: GrafanaPanelDefect[] = [];
  for (const dash of grafana?.dashboards || []) {
    grafanaDefects.push(...dash.defects);
  }

  const openAccounts = metaTruth ? metaTruth.accounts.filter((a) => !a.closed) : [];
  const unclassifiedOpenAccounts = metaTruth?.unclassifiedOpenAccounts || [];
  const metaValidationIssues = metaTruth?.metaValidationIssues || [];

  const pass = metrics.filter((m) => m.severity === "PASS").length;
  const warn = metrics.filter((m) => m.severity === "WARN").length;
  const fail = metrics.filter((m) => m.severity === "FAIL").length;
  const hasFailDefect = grafanaDefects.some((d) => d.severity === "FAIL");
  const hasWarnDefect = grafanaDefects.some((d) => d.severity === "WARN");

  const overallVerdict: Severity =
    fail > 0 || hasFailDefect ? "FAIL" : warn > 0 || hasWarnDefect ? "WARN" : "PASS";

  return {
    generatedAtUtc,
    thresholdCents,
    overallVerdict,
    sourcesPresent: {
      actualUi: Boolean(actualUi),
      actualCrdt: Boolean(crdt),
      analyticsSqlite: Boolean(analytics),
      grafana: Boolean(grafana)
    },
    exportFreshness: {
      metaSchemaPresent: Boolean(analytics?.exportStatus.metaSchemaPresent),
      exportedAtUtc: analytics?.exportStatus.exportedAtUtc ?? null,
      ageSeconds,
      analyticsTxCount,
      crdtTxCount,
      severity: freshnessSeverity
    },
    splitParity: {
      crdt: crdtSplit,
      analytics: analyticsSplit,
      severity: splitSeverity
    },
    metadataCoverage: {
      metaSchemaPresent: Boolean(metaTruth?.exportStatus.metaSchemaPresent),
      openAccountCount: openAccounts.length,
      classifiedOpenAccountCount: openAccounts.length - unclassifiedOpenAccounts.length,
      unclassifiedOpenAccounts,
      metaValidationIssues
    },
    counts: {
      pass,
      warn,
      fail,
      grafanaDefects: grafanaDefects.length
    },
    metrics,
    grafanaDefects
  };
}

export function renderReconciliationReportMarkdown(diff: ReconciliationDiff): string {
  const fmt = (m: ReconciliationMetricRow, v: number | null): string => {
    if (v === null) return "—";
    if (m.unit === "usd") return formatCentsUsd(v);
    return String(v);
  };

  const lines: string[] = [
    `# 4-Point Financial Reconciliation Report`,
    ``,
    `- **Generated (UTC)**: ${diff.generatedAtUtc}`,
    `- **Overall Verdict**: **${diff.overallVerdict}** (Pass: ${diff.counts.pass}, Warn: ${diff.counts.warn}, Fail: ${diff.counts.fail}, Grafana Defects: ${diff.counts.grafanaDefects})`,
    `- **Variance Threshold**: ${formatCentsUsd(diff.thresholdCents)}`,
    `- **Sources**: Actual UI=${diff.sourcesPresent.actualUi ? "yes" : "no"} | Live CRDT=${diff.sourcesPresent.actualCrdt ? "yes" : "no"} | Analytics SQLite=${diff.sourcesPresent.analyticsSqlite ? "yes" : "no"} | Grafana=${diff.sourcesPresent.grafana ? "yes" : "no"}`,
    `- **Metadata Coverage**: ${diff.metadataCoverage.classifiedOpenAccountCount}/${diff.metadataCoverage.openAccountCount} open accounts classified (\`meta_schema_present=${diff.metadataCoverage.metaSchemaPresent}\`, validation issues=${diff.metadataCoverage.metaValidationIssues.length})`,
    ``,
    `## Reconciled Metrics`,
    ``,
    `| Metric | Actual UI (A) | Live CRDT (B) | Analytics DB (B') | Grafana (C) | Delta (Truth-Grafana) | Severity | Suspected Cause |`,
    `| :--- | ---: | ---: | ---: | ---: | ---: | :--- | :--- |`
  ];

  for (const m of diff.metrics) {
    lines.push(
      `| ${m.label} | ${fmt(m, m.actualUiValue)} | ${fmt(m, m.actualCrdtValue)} | ${fmt(m, m.analyticsSqliteValue)} | ${fmt(m, m.grafanaApiValue)} | ${fmt(m, m.deltaTruthVsGrafana)} | ${m.severity} | \`${m.suspectedRootCause}\` |`
    );
  }

  if (diff.grafanaDefects.length > 0) {
    lines.push(``, `## Grafana Visual & Query Defects`, ``);
    for (const d of diff.grafanaDefects) {
      lines.push(`- **[${d.severity}]** Panel #${d.panelId} (${d.panelTitle}) — \`${d.kind}\`: ${d.message}`);
    }
  }

  if (diff.metadataCoverage.unclassifiedOpenAccounts.length > 0) {
    lines.push(``, `## Unclassified Open Accounts (${diff.metadataCoverage.unclassifiedOpenAccounts.length})`, ``);
    for (const a of diff.metadataCoverage.unclassifiedOpenAccounts) {
      lines.push(`- ${a.name} (${a.offbudget ? "Off-Budget" : "On-Budget"})`);
    }
  }

  return lines.join("\n") + "\n";
}

export function writeReconciliationOutputs(runDir: string, diff: ReconciliationDiff): {
  diffJsonPath: string;
  reportMdPath: string;
} {
  const diffJsonPath = path.join(runDir, "reconciliation_diff.json");
  const reportMdPath = path.join(runDir, "reconciliation_report.md");
  fs.writeFileSync(diffJsonPath, JSON.stringify(diff, null, 2), "utf8");
  fs.writeFileSync(reportMdPath, renderReconciliationReportMarkdown(diff), "utf8");
  return { diffJsonPath, reportMdPath };
}
