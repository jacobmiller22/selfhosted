import { parseCurrencyToCents } from "../config.js";
import { GrafanaPanelCapture, GrafanaSnapshot } from "../types.js";

export interface GrafanaMetricMatch {
  metricId: string;
  dashboardUid: string;
  panelId: number;
  panelTitle: string;
  apiValueCents: number | null;
  domText: string | null;
  pngPath: string | null;
}

export interface MetricMatcherRule {
  metricId: string;
  label: string;
  titlePatterns: RegExp[];
  excludeTitlePatterns?: RegExp[];
  preferredPanelIds?: number[];
}

export const METRIC_MATCHER_RULES: MetricMatcherRule[] = [
  {
    metricId: "net_worth",
    label: "Total Net Worth (Full Balance Sheet)",
    preferredPanelIds: [106],
    titlePatterns: [/\btotal net worth\b/i, /\bnet worth\b/i],
    excludeTitlePatterns: [/after[- ]tax|financial net worth|trend|history/i]
  },
  {
    metricId: "liquid_cash",
    label: "Deployable Liquid Cash (Runway Reserves)",
    preferredPanelIds: [102],
    titlePatterns: [/\bdeployable liquid cash\b/i, /\bliquid cash\b/i, /\bdeployable.*cash\b/i, /\bcash in hand\b/i],
    excludeTitlePatterns: [/\bliquidity runway\b/i, /\bsimulated runway\b/i, /\bjob[- ]loss runway\b/i, /\bmonths\b/i, /\btrend\b/i]
  },
  {
    metricId: "monthly_income",
    label: "Monthly Income",
    titlePatterns: [/\bmonthly income\b/i, /\btotal income\b/i, /\bhousehold income\b/i],
    excludeTitlePatterns: [/rate|%|allocation|50\/30\/20/i]
  },
  {
    metricId: "monthly_operating_spend",
    label: "Monthly Operating Spend",
    titlePatterns: [/\bmonthly.*spend\b/i, /\boperating spend\b/i, /\bliving burn\b/i, /\bmonthly burn\b/i],
    excludeTitlePatterns: [/runway|velocity|curve|heatmap|volatility|pareto/i]
  }
];

function extractPanelValueCents(panel: GrafanaPanelCapture): number | null {
  if (panel.primaryNumericValue !== null && Number.isFinite(panel.primaryNumericValue)) {
    return Math.round(panel.primaryNumericValue * 100);
  }
  if (panel.primaryDisplayText) {
    return parseCurrencyToCents(panel.primaryDisplayText);
  }
  return null;
}

export function findGrafanaMetric(
  grafana: GrafanaSnapshot | null | undefined,
  metricId: string
): GrafanaMetricMatch | null {
  if (!grafana) return null;
  const rule = METRIC_MATCHER_RULES.find((r) => r.metricId === metricId);
  if (!rule) return null;

  const candidates: Array<{
    score: number;
    dashboardUid: string;
    panel: GrafanaPanelCapture;
  }> = [];

  for (const dash of grafana.dashboards) {
    for (const panel of dash.panels) {
      if (panel.type === "row" || panel.type === "text") continue;
      if (rule.excludeTitlePatterns?.some((re) => re.test(panel.title))) continue;

      let score = 0;
      if (rule.preferredPanelIds?.includes(panel.id)) score += 10;
      if (rule.titlePatterns.some((re) => re.test(panel.title))) score += 20;
      if (panel.type === "stat" || panel.type === "gauge") score += 5;
      if (score >= 20) {
        candidates.push({ score, dashboardUid: dash.uid, panel });
      }
    }
  }

  candidates.sort((a, b) => b.score - a.score);
  const best = candidates[0];
  if (!best) return null;

  return {
    metricId,
    dashboardUid: best.dashboardUid,
    panelId: best.panel.id,
    panelTitle: best.panel.title,
    apiValueCents: extractPanelValueCents(best.panel),
    domText: best.panel.primaryDisplayText || best.panel.domText.slice(0, 120),
    pngPath: best.panel.pngPath
  };
}
