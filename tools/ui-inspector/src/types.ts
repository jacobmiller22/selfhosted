export type OwnerTag = "j" | "p" | "joint" | null;
export type Severity = "PASS" | "WARN" | "FAIL";

export type DefectKind =
  | "query_error"
  | "no_data"
  | "nan_or_null"
  | "broken_unit_suspect"
  | "table_truncated_or_clipped"
  | "stale_snapshot";

export type SuspectedRootCause =
  | "none"
  | "stale_export"
  | "split_double_count"
  | "split_unbalanced"
  | "transfer_leak"
  | "regex_account_miss"
  | "rollover_semantic_drift"
  | "unit_scaling_bug"
  | "cc_float_mismatch"
  | "panel_query_or_render_defect"
  | "ui_sync_lag"
  | "window_mismatch"
  | "unknown";

export interface InspectorConfig {
  repoRoot: string;
  grafanaUrl: string;
  grafanaUser: string;
  grafanaPassword: string;
  grafanaServiceAccountToken?: string;
  grafanaFolder: string;
  actualServerUrl: string;
  actualPassword: string;
  actualSyncId: string;
  actualBudgetName?: string;
  actualEncryptionPassword?: string;
  remoteHost: string;
  remoteAnalyticsSqlitePath: string;
  outputDir: string;
  authDir: string;
  cacheDir: string;
  chromiumExecutablePath?: string;
  allowLocal: boolean;
}

export interface GrafanaPanelDefect {
  kind: DefectKind;
  severity: "WARN" | "FAIL";
  panelId: number;
  panelTitle: string;
  message: string;
}

export interface GrafanaQueryFrame {
  refId: string;
  name?: string;
  fields: Array<{ name: string; type?: string; unit?: string }>;
  rows: Array<Record<string, unknown>>;
  rowCount: number;
  error?: string;
  latencyMs?: number;
}

export interface GrafanaPanelCapture {
  id: number;
  title: string;
  type: string;
  gridPos?: { x: number; y: number; w: number; h: number };
  rawSqlTargets: string[];
  domText: string;
  primaryNumericValue: number | null;
  primaryDisplayText: string | null;
  tableHeaders?: string[];
  tableRows?: string[][];
  tableTruncated?: boolean;
  frames: GrafanaQueryFrame[];
  pngPath: string | null;
  zoomPngPath?: string | null;
  defects: GrafanaPanelDefect[];
}

export interface GrafanaDashboardCapture {
  uid: string;
  title: string;
  folderTitle: string;
  folderUid: string;
  url: string;
  scenarioVars: Record<string, string>;
  capturedAtUtc: string;
  viewport: { width: number; height: number };
  rowPngs: string[];
  panelPngs: string[];
  defectPanelPngs: string[];
  mobileRowPngs?: string[];
  panels: GrafanaPanelCapture[];
  defects: GrafanaPanelDefect[];
}

export interface GrafanaSnapshot {
  capturedAtUtc: string;
  grafanaUrl: string;
  folderMatched: { uid: string; title: string };
  dashboards: GrafanaDashboardCapture[];
  totalPanels: number;
  totalDefects: number;
  defectsByKind: Record<string, number>;
}

export interface ActualSidebarAccount {
  id: string | null;
  name: string;
  group: "onbudget" | "offbudget" | "closed";
  balanceText: string;
  balanceCents: number | null;
  ownerTag: OwnerTag;
  hasBankSyncBadge: boolean;
}

export interface ActualBudgetCategoryRow {
  name: string;
  budgetedText: string;
  budgetedCents: number | null;
  spentText: string;
  spentCents: number | null;
  balanceText: string;
  balanceCents: number | null;
  hasNote: boolean;
  isOverspent: boolean;
  isIncome: boolean;
}

export interface ActualBudgetGroupRow {
  name: string;
  budgetedCents: number | null;
  spentCents: number | null;
  balanceCents: number | null;
  categories: ActualBudgetCategoryRow[];
}

export interface ActualBudgetMonthCapture {
  month: string; // YYYY-MM
  toBudgetText: string | null;
  toBudgetCents: number | null;
  headerSummary?: {
    availableFundsCents?: number | null;
    overspentPrevMonthCents?: number | null;
    budgetedCents?: number | null;
    forNextMonthCents?: number | null;
  };
  bandPngs: string[];
  groups: ActualBudgetGroupRow[];
}

export interface ActualAccountRegisterCapture {
  accountId: string | null;
  accountName: string;
  group: "onbudget" | "offbudget" | "closed";
  ownerTag: OwnerTag;
  clearedBalanceCents: number | null;
  unclearedBalanceCents: number | null;
  workingBalanceCents: number | null;
  noteText: string | null;
  hasFinanceMetaBlock: boolean;
  registerPng: string | null;
  notesPng: string | null;
  sampleTransactions: Array<{
    date: string;
    payee: string;
    category: string;
    amountText: string;
    amountCents: number | null;
    cleared: boolean;
  }>;
}

export interface ActualScheduleEntry {
  name: string;
  nextDate: string;
  amountText: string;
  amountCents: number | null;
  status: string;
}

export interface ActualReportCard {
  title: string;
  valueText: string;
  valueCents: number | null;
}

export interface ActualUiSnapshot {
  capturedAtUtc: string;
  actualServerUrl: string;
  sidebarPng: string | null;
  onBudgetTotalCents: number | null;
  offBudgetTotalCents: number | null;
  closedTotalCents: number | null;
  accounts: ActualSidebarAccount[];
  budgetMonths: ActualBudgetMonthCapture[];
  accountRegisters: ActualAccountRegisterCapture[];
  schedulesPng: string | null;
  schedules: ActualScheduleEntry[];
  reportsPng: string | null;
  reportCards: ActualReportCard[];
}

export interface AccountTruthRow {
  id: string;
  name: string;
  offbudget: boolean;
  closed: boolean;
  ownerTag: OwnerTag;
  balanceCents: number;
  noteText: string | null;
  isClassified: boolean;
  assetClass?: string | null;
  liquidityTier?: string | null;
  taxStatus?: string | null;
  includeInRunway?: boolean;
}

export interface CategoryMonthTruthRow {
  categoryId: string;
  categoryName: string;
  groupName: string;
  isIncome: boolean;
  month: string; // YYYY-MM
  budgetedCents: number;
  spentCents: number;
  carryoverFlag: boolean;
  availableBalanceCents: number;
}

export interface MetaValidationIssue {
  entityType: string;
  entityId: string;
  entityName?: string;
  severity: string;
  code: string;
  message: string;
}

export interface ExportStatusInfo {
  metaSchemaPresent: boolean;
  exportedAtUtc: string | null;
  exportedAtEpoch: number | null;
  ageSeconds: number | null;
  sourceTxCount: number | null;
  fallbackLatestTxDate: number | null;
  fallbackTxCount: number;
}

export interface SplitParityCheck {
  sumIsChildZeroCents: number;
  sumIsParentZeroCents: number;
  deltaCents: number;
  isBalanced: boolean;
}

export interface GroundTruthLedger {
  source: "actual_crdt_api" | "analytics_sqlite";
  sqlitePath: string | null;
  capturedAtUtc: string;
  exportStatus: ExportStatusInfo;
  splitParity: SplitParityCheck;
  netWorthCents: number;
  onBudgetTotalCents: number;
  offBudgetTotalCents: number;
  liquidCashCents: number;
  creditCardFloatCents: number;
  accounts: AccountTruthRow[];
  monthlyCashflow: Record<
    string,
    {
      incomeCents: number;
      operatingSpendCents: number;
      netSavingsCents: number;
    }
  >;
  categoryBudgets: CategoryMonthTruthRow[];
  metaValidationIssues: MetaValidationIssue[];
  unclassifiedOpenAccounts: Array<{ id: string; name: string; offbudget: boolean; balanceCents: number }>;
}

export interface ReconciliationMetricRow {
  metricId: string;
  label: string;
  unit: "usd" | "count" | "seconds" | "percent";
  actualUiValue: number | null; // integer cents for usd
  actualCrdtValue: number | null; // Source B
  analyticsSqliteValue: number | null; // Source B'
  grafanaApiValue: number | null; // Source C (DataFrame)
  grafanaDomText: string | null; // Source C (DOM)
  deltaTruthVsGrafana: number | null;
  deltaCrdtVsAnalytics: number | null;
  deltaUiVsTruth: number | null;
  severity: Severity;
  suspectedRootCause: SuspectedRootCause;
  notes: string;
  evidenceRefs: string[];
}

export interface ReconciliationDiff {
  generatedAtUtc: string;
  thresholdCents: number;
  overallVerdict: Severity;
  sourcesPresent: {
    actualUi: boolean;
    actualCrdt: boolean;
    analyticsSqlite: boolean;
    grafana: boolean;
  };
  exportFreshness: {
    metaSchemaPresent: boolean;
    exportedAtUtc: string | null;
    ageSeconds: number | null;
    analyticsTxCount: number | null;
    crdtTxCount: number | null;
    severity: Severity;
  };
  splitParity: {
    crdt?: SplitParityCheck;
    analytics?: SplitParityCheck;
    severity: Severity;
  };
  metadataCoverage: {
    metaSchemaPresent: boolean;
    openAccountCount: number;
    classifiedOpenAccountCount: number;
    unclassifiedOpenAccounts: Array<{ id: string; name: string; offbudget: boolean; balanceCents: number }>;
    metaValidationIssues: MetaValidationIssue[];
  };
  counts: {
    pass: number;
    warn: number;
    fail: number;
    grafanaDefects: number;
  };
  metrics: ReconciliationMetricRow[];
  grafanaDefects: GrafanaPanelDefect[];
}

export interface RunManifest {
  schemaVersion: "1.0.0";
  runId: string;
  generatedAtUtc: string;
  runDir: string;
  overallVerdict: Severity;
  files: {
    manifest: string;
    grafanaSnapshot: string | null;
    actualUiSnapshot: string | null;
    analyticsSqlite: string | null;
    reconciliationDiff: string | null;
    reconciliationReport: string | null;
  };
  dashboards: Array<{
    uid: string;
    title: string;
    rowPngs: string[];
    panelPngs: string[];
    defectPanelPngs: string[];
    mobileRowPngs: string[];
    defectCount: number;
  }>;
  actualCaptures: {
    sidebarPng: string | null;
    budgetBandPngs: string[];
    accountRegisterPngs: string[];
    accountNotesPngs: string[];
    schedulesPng: string | null;
    reportsPng: string | null;
  };
  summary: {
    pass: number;
    warn: number;
    fail: number;
    grafanaDefects: number;
    unclassifiedOpenAccountCount: number;
    metaValidationIssueCount: number;
    metaSchemaPresent: boolean;
  };
}
