export const SCHEMA_VERSION = "2.0.0";

export const OWNERS = ["j", "p", "joint"] as const;
export type Owner = (typeof OWNERS)[number];

export const SIDES = ["asset", "liability"] as const;
export type Side = (typeof SIDES)[number];

export const ACCOUNT_TYPES = [
  "checking",
  "hysa",
  "cash",
  "money_market",
  "cd",
  "credit_card",
  "brokerage",
  "trad_401k",
  "roth_401k",
  "trad_ira",
  "roth_ira",
  "hsa",
  "529",
  "esp_rsu",
  "real_estate",
  "vehicle",
  "mortgage",
  "auto_loan",
  "student_loan",
  "personal_loan",
  "heloc",
  "other",
] as const;
export type AccountType = (typeof ACCOUNT_TYPES)[number];

export const ASSET_CLASSES = [
  "cash",
  "fixed_income",
  "us_equity",
  "intl_equity",
  "balanced_equity",
  "real_estate",
  "vehicle",
  "crypto",
  "employer_equity",
  "debt_liability",
  "other",
] as const;
export type AssetClass = (typeof ASSET_CLASSES)[number];

export const LIQUIDITY_TIERS = [
  "T0_instant",
  "T1_near_cash",
  "T2_taxable_liquid",
  "T3_penalty_accessible",
  "T4_locked_retirement",
  "T5_illiquid_physical",
  "L0_revolving_float",
  "L1_revolving_debt",
  "L2_short_installment",
  "L3_long_debt",
] as const;
export type LiquidityTier = (typeof LIQUIDITY_TIERS)[number];

export const LIQUIDITY_RANK: Record<LiquidityTier, number> = {
  T0_instant: 0,
  T1_near_cash: 1,
  T2_taxable_liquid: 2,
  T3_penalty_accessible: 3,
  T4_locked_retirement: 4,
  T5_illiquid_physical: 5,
  L0_revolving_float: 6,
  L1_revolving_debt: 7,
  L2_short_installment: 8,
  L3_long_debt: 9,
};

export const TAX_TREATMENTS = [
  "exempt",
  "roth_tax_free",
  "pre_tax_deferred",
  "taxable_cap_gains",
  "taxable_interest",
  "hsa_triple_tax_free",
  "liability_deductible",
  "liability_non_deductible",
] as const;
export type TaxTreatment = (typeof TAX_TREATMENTS)[number];

export const SECTOR_KEYS = [
  "cash",
  "bonds_treasury",
  "bonds_corp",
  "broad_us_equity",
  "broad_intl_equity",
  "tech",
  "healthcare",
  "financials",
  "real_estate",
  "energy_industrials",
  "employer_stock",
  "crypto",
  "other",
] as const;
export type SectorKey = (typeof SECTOR_KEYS)[number];

export const RATE_TYPES = ["fixed", "variable", "promo_0_apr"] as const;
export type RateType = (typeof RATE_TYPES)[number];

export const SPEND_TIERS = [
  "need_fixed",
  "need_variable",
  "want_discretionary",
  "experience_bucket",
  "capex_amortized",
  "debt_service",
  "savings_transfer",
  "income_primary",
  "income_secondary",
  "income_passive",
  "ignore",
] as const;
export type SpendTier = (typeof SPEND_TIERS)[number];

export const FILING_STATUSES = ["single", "mfj", "mfs", "hoh"] as const;
export type FilingStatus = (typeof FILING_STATUSES)[number];

export const PRIMARY_PLANNING_LENSES = [
  "dollar_utility",
  "resilience",
  "coast_fire",
  "tax_max",
] as const;
export type PrimaryPlanningLens = (typeof PRIMARY_PLANNING_LENSES)[number];

export interface DebtMeta {
  apr_pct: number;
  rate_type: RateType;
  min_payment_usd: number;
  origination_date?: string | null;
  maturity_date?: string | null;
  tax_deductible: boolean;
  pay_in_full_monthly: boolean;
  linked_asset_account?: string | null;
}

export interface AccountMeta {
  schema: 1;
  kind: "account";
  owner: Owner;
  side: Side;
  account_type: AccountType;
  asset_class: AssetClass;
  liquidity_tier: LiquidityTier;
  tax_treatment: TaxTreatment;
  include_in_runway: boolean;
  include_in_fire_portfolio: boolean;
  apy_pct?: number | null;
  institution?: string | null;
  early_withdrawal_penalty_pct?: number | null;
  cost_basis_override_usd?: number | null;
  sector_exposure?: Partial<Record<SectorKey, number>>;
  notes_tags?: string[];
  debt?: DebtMeta;
}

export interface CategoryMeta {
  schema: 1;
  kind: "category" | "category_group";
  spend_tier: SpendTier;
  owner: Owner;
  austerity_keep_pct: number;
  amortize_months?: number | null;
  include_in_core_burn: boolean;
}

export interface EarnerProfileMeta {
  label: string;
  industry_sector: string;
  employer_401k_match_pct: number;
  annual_401k_limit_usd: number;
  hsa_eligible: boolean;
  monthly_pretax_401k_usd?: number | null;
  monthly_employer_match_usd?: number | null;
  monthly_hsa_contrib_usd?: number | null;
}

export interface HouseholdProfileMeta {
  schema: 1;
  kind: "household_profile";
  filing_status: FilingStatus;
  marginal_fed_tax_pct: number;
  marginal_state_tax_pct: number;
  effective_tax_pct: number;
  ltcg_tax_pct: number;
  pre_tax_retirement_haircut_pct: number;
  emergency_fund_target_months: number;
  emergency_fund_floor_usd: number;
  monthly_cobra_usd: number;
  high_apr_debt_hurdle_pct: number;
  hsa_family_limit_usd: number;
  ira_annual_limit_usd: number;
  fire_default_real_return_pct: number;
  fire_default_swr_pct: number;
  fire_lean_annual_usd?: number | null;
  fire_core_annual_usd?: number | null;
  fire_fat_annual_usd?: number | null;
  current_age?: number;
  spouse_age?: number;
  target_retirement_age?: number;
  target_retirement_annual_spend_usd?: number | null;
  annual_experience_budget_usd?: number;
  primary_planning_lens?: PrimaryPlanningLens;
  earners: Record<string, EarnerProfileMeta>;
}

export type FinanceMetaBlock = AccountMeta | CategoryMeta | HouseholdProfileMeta;

export interface ValidationIssue {
  entity_type: "account" | "category" | "category_group" | "household_profile";
  entity_id: string;
  entity_name: string;
  severity: "ERROR" | "WARNING";
  code: string;
  message: string;
}

export function defaultSectorsForAssetClass(assetClass: AssetClass): Partial<Record<SectorKey, number>> {
  switch (assetClass) {
    case "cash":
      return { cash: 1.0 };
    case "fixed_income":
      return { bonds_treasury: 0.5, bonds_corp: 0.5 };
    case "us_equity":
      return { broad_us_equity: 1.0 };
    case "intl_equity":
      return { broad_intl_equity: 1.0 };
    case "balanced_equity":
      return { broad_us_equity: 0.7, broad_intl_equity: 0.3 };
    case "real_estate":
      return { real_estate: 1.0 };
    case "employer_equity":
      return { employer_stock: 1.0 };
    case "crypto":
      return { crypto: 1.0 };
    case "vehicle":
    case "debt_liability":
    case "other":
    default:
      return { other: 1.0 };
  }
}

export function defaultHouseholdProfile(): HouseholdProfileMeta {
  return {
    schema: 1,
    kind: "household_profile",
    filing_status: "mfj",
    marginal_fed_tax_pct: 22.0,
    marginal_state_tax_pct: 5.0,
    effective_tax_pct: 16.0,
    ltcg_tax_pct: 15.0,
    pre_tax_retirement_haircut_pct: 20.0,
    emergency_fund_target_months: 6.0,
    emergency_fund_floor_usd: 30000,
    monthly_cobra_usd: 1500,
    high_apr_debt_hurdle_pct: 7.0,
    hsa_family_limit_usd: 8550,
    ira_annual_limit_usd: 7000,
    fire_default_real_return_pct: 7.0,
    fire_default_swr_pct: 4.0,
    fire_lean_annual_usd: null,
    fire_core_annual_usd: null,
    fire_fat_annual_usd: null,
    current_age: 25,
    spouse_age: 25,
    target_retirement_age: 55,
    target_retirement_annual_spend_usd: null,
    annual_experience_budget_usd: 5000,
    primary_planning_lens: "dollar_utility",
    earners: {
      j: {
        label: "J",
        industry_sector: "tech",
        employer_401k_match_pct: 0,
        annual_401k_limit_usd: 23500,
        hsa_eligible: false,
        monthly_pretax_401k_usd: null,
        monthly_employer_match_usd: null,
        monthly_hsa_contrib_usd: null,
      },
      p: {
        label: "P",
        industry_sector: "healthcare",
        employer_401k_match_pct: 0,
        annual_401k_limit_usd: 23500,
        hsa_eligible: false,
        monthly_pretax_401k_usd: null,
        monthly_employer_match_usd: null,
        monthly_hsa_contrib_usd: null,
      },
    },
  };
}

function isEnum<T extends readonly string[]>(val: unknown, allowed: T): val is T[number] {
  return typeof val === "string" && (allowed as readonly string[]).includes(val);
}

function isNum(val: unknown): val is number {
  return typeof val === "number" && Number.isFinite(val);
}

export function validateAccountMeta(
  raw: unknown,
  entityId: string,
  entityName: string
): { meta: AccountMeta | null; issues: ValidationIssue[] } {
  const issues: ValidationIssue[] = [];
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
    issues.push({
      entity_type: "account",
      entity_id: entityId,
      entity_name: entityName,
      severity: "ERROR",
      code: "MISSING_REQUIRED_FIELD",
      message: "finance-meta block must be a YAML mapping",
    });
    return { meta: null, issues };
  }

  const obj = raw as Record<string, unknown>;
  if (obj.schema !== 1 || obj.kind !== "account") {
    issues.push({
      entity_type: "account",
      entity_id: entityId,
      entity_name: entityName,
      severity: "ERROR",
      code: "MISSING_REQUIRED_FIELD",
      message: "Expected schema: 1 and kind: account",
    });
  }

  if (!isEnum(obj.owner, OWNERS)) {
    issues.push({
      entity_type: "account",
      entity_id: entityId,
      entity_name: entityName,
      severity: "ERROR",
      code: "UNKNOWN_ENUM",
      message: `Invalid owner '${String(obj.owner)}'; expected ${OWNERS.join("|")}`,
    });
  }
  if (!isEnum(obj.side, SIDES)) {
    issues.push({
      entity_type: "account",
      entity_id: entityId,
      entity_name: entityName,
      severity: "ERROR",
      code: "UNKNOWN_ENUM",
      message: `Invalid side '${String(obj.side)}'; expected ${SIDES.join("|")}`,
    });
  }
  if (!isEnum(obj.account_type, ACCOUNT_TYPES)) {
    issues.push({
      entity_type: "account",
      entity_id: entityId,
      entity_name: entityName,
      severity: "ERROR",
      code: "UNKNOWN_ENUM",
      message: `Invalid account_type '${String(obj.account_type)}'`,
    });
  }
  if (!isEnum(obj.asset_class, ASSET_CLASSES)) {
    issues.push({
      entity_type: "account",
      entity_id: entityId,
      entity_name: entityName,
      severity: "ERROR",
      code: "UNKNOWN_ENUM",
      message: `Invalid asset_class '${String(obj.asset_class)}'`,
    });
  }
  if (!isEnum(obj.liquidity_tier, LIQUIDITY_TIERS)) {
    issues.push({
      entity_type: "account",
      entity_id: entityId,
      entity_name: entityName,
      severity: "ERROR",
      code: "UNKNOWN_ENUM",
      message: `Invalid liquidity_tier '${String(obj.liquidity_tier)}'`,
    });
  }
  if (!isEnum(obj.tax_treatment, TAX_TREATMENTS)) {
    issues.push({
      entity_type: "account",
      entity_id: entityId,
      entity_name: entityName,
      severity: "ERROR",
      code: "UNKNOWN_ENUM",
      message: `Invalid tax_treatment '${String(obj.tax_treatment)}'`,
    });
  }
  if (typeof obj.include_in_runway !== "boolean") {
    issues.push({
      entity_type: "account",
      entity_id: entityId,
      entity_name: entityName,
      severity: "ERROR",
      code: "MISSING_REQUIRED_FIELD",
      message: "include_in_runway must be boolean",
    });
  }
  if (typeof obj.include_in_fire_portfolio !== "boolean") {
    issues.push({
      entity_type: "account",
      entity_id: entityId,
      entity_name: entityName,
      severity: "ERROR",
      code: "MISSING_REQUIRED_FIELD",
      message: "include_in_fire_portfolio must be boolean",
    });
  }

  if (obj.side === "liability") {
    if (!obj.debt || typeof obj.debt !== "object" || Array.isArray(obj.debt)) {
      issues.push({
        entity_type: "account",
        entity_id: entityId,
        entity_name: entityName,
        severity: "ERROR",
        code: "DEBT_BLOCK_REQUIRED_FOR_LIABILITY",
        message: "debt block is required when side == liability",
      });
    } else {
      const d = obj.debt as Record<string, unknown>;
      if (!isNum(d.apr_pct) || d.apr_pct < 0) {
        issues.push({
          entity_type: "account",
          entity_id: entityId,
          entity_name: entityName,
          severity: "ERROR",
          code: "MISSING_REQUIRED_FIELD",
          message: "debt.apr_pct must be a number >= 0",
        });
      }
      if (!isEnum(d.rate_type, RATE_TYPES)) {
        issues.push({
          entity_type: "account",
          entity_id: entityId,
          entity_name: entityName,
          severity: "ERROR",
          code: "UNKNOWN_ENUM",
          message: `Invalid debt.rate_type '${String(d.rate_type)}'`,
        });
      }
      if (!isNum(d.min_payment_usd) || d.min_payment_usd < 0) {
        issues.push({
          entity_type: "account",
          entity_id: entityId,
          entity_name: entityName,
          severity: "ERROR",
          code: "MISSING_REQUIRED_FIELD",
          message: "debt.min_payment_usd must be a number >= 0",
        });
      }
      if (typeof d.tax_deductible !== "boolean" || typeof d.pay_in_full_monthly !== "boolean") {
        issues.push({
          entity_type: "account",
          entity_id: entityId,
          entity_name: entityName,
          severity: "ERROR",
          code: "MISSING_REQUIRED_FIELD",
          message: "debt.tax_deductible and debt.pay_in_full_monthly must be booleans",
        });
      }
    }
  } else if (obj.side === "asset" && obj.debt !== undefined && obj.debt !== null) {
    issues.push({
      entity_type: "account",
      entity_id: entityId,
      entity_name: entityName,
      severity: "ERROR",
      code: "DEBT_BLOCK_FORBIDDEN_FOR_ASSET",
      message: "debt block is forbidden when side == asset",
    });
  }

  if (obj.sector_exposure !== undefined && obj.sector_exposure !== null) {
    if (typeof obj.sector_exposure !== "object" || Array.isArray(obj.sector_exposure)) {
      issues.push({
        entity_type: "account",
        entity_id: entityId,
        entity_name: entityName,
        severity: "ERROR",
        code: "SECTOR_SUM_INVALID",
        message: "sector_exposure must be a key/weight mapping",
      });
    } else {
      let sum = 0;
      for (const [k, v] of Object.entries(obj.sector_exposure as Record<string, unknown>)) {
        if (!isEnum(k, SECTOR_KEYS)) {
          issues.push({
            entity_type: "account",
            entity_id: entityId,
            entity_name: entityName,
            severity: "ERROR",
            code: "UNKNOWN_ENUM",
            message: `Unknown sector_exposure key '${k}'`,
          });
        } else if (!isNum(v) || v < 0 || v > 1.02) {
          issues.push({
            entity_type: "account",
            entity_id: entityId,
            entity_name: entityName,
            severity: "ERROR",
            code: "SECTOR_SUM_INVALID",
            message: `Invalid weight for sector '${k}': ${String(v)}`,
          });
        } else {
          sum += v;
        }
      }
      if (sum < 0.98 || sum > 1.02) {
        issues.push({
          entity_type: "account",
          entity_id: entityId,
          entity_name: entityName,
          severity: "ERROR",
          code: "SECTOR_SUM_INVALID",
          message: `sector_exposure weights must sum to 1.0 ± 0.02 (got ${sum.toFixed(3)})`,
        });
      }
    }
  }

  const hasErrors = issues.some((i) => i.severity === "ERROR");
  return { meta: hasErrors ? null : (obj as unknown as AccountMeta), issues };
}

export function validateCategoryMeta(
  raw: unknown,
  entityType: "category" | "category_group",
  entityId: string,
  entityName: string
): { meta: CategoryMeta | null; issues: ValidationIssue[] } {
  const issues: ValidationIssue[] = [];
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
    issues.push({
      entity_type: entityType,
      entity_id: entityId,
      entity_name: entityName,
      severity: "ERROR",
      code: "MISSING_REQUIRED_FIELD",
      message: "finance-meta block must be a YAML mapping",
    });
    return { meta: null, issues };
  }

  const obj = raw as Record<string, unknown>;
  if (obj.schema !== 1 || (obj.kind !== "category" && obj.kind !== "category_group")) {
    issues.push({
      entity_type: entityType,
      entity_id: entityId,
      entity_name: entityName,
      severity: "ERROR",
      code: "MISSING_REQUIRED_FIELD",
      message: "Expected schema: 1 and kind: category|category_group",
    });
  }
  if (!isEnum(obj.spend_tier, SPEND_TIERS)) {
    issues.push({
      entity_type: entityType,
      entity_id: entityId,
      entity_name: entityName,
      severity: "ERROR",
      code: "UNKNOWN_ENUM",
      message: `Invalid spend_tier '${String(obj.spend_tier)}'`,
    });
  }
  if (!isEnum(obj.owner, OWNERS)) {
    issues.push({
      entity_type: entityType,
      entity_id: entityId,
      entity_name: entityName,
      severity: "ERROR",
      code: "UNKNOWN_ENUM",
      message: `Invalid owner '${String(obj.owner)}'`,
    });
  }
  if (!isNum(obj.austerity_keep_pct) || obj.austerity_keep_pct < 0 || obj.austerity_keep_pct > 100) {
    issues.push({
      entity_type: entityType,
      entity_id: entityId,
      entity_name: entityName,
      severity: "ERROR",
      code: "MISSING_REQUIRED_FIELD",
      message: "austerity_keep_pct must be a number in [0, 100]",
    });
  }
  if (obj.spend_tier === "capex_amortized" && (!isNum(obj.amortize_months) || obj.amortize_months <= 1)) {
    issues.push({
      entity_type: entityType,
      entity_id: entityId,
      entity_name: entityName,
      severity: "ERROR",
      code: "AMORTIZE_MONTHS_REQUIRED",
      message: "amortize_months (> 1) is required when spend_tier == capex_amortized",
    });
  }
  if (typeof obj.include_in_core_burn !== "boolean") {
    issues.push({
      entity_type: entityType,
      entity_id: entityId,
      entity_name: entityName,
      severity: "ERROR",
      code: "MISSING_REQUIRED_FIELD",
      message: "include_in_core_burn must be boolean",
    });
  }

  const hasErrors = issues.some((i) => i.severity === "ERROR");
  return { meta: hasErrors ? null : (obj as unknown as CategoryMeta), issues };
}

export function validateHouseholdProfileMeta(
  raw: unknown,
  entityId: string,
  entityName: string
): { meta: HouseholdProfileMeta | null; issues: ValidationIssue[] } {
  const issues: ValidationIssue[] = [];
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
    issues.push({
      entity_type: "household_profile",
      entity_id: entityId,
      entity_name: entityName,
      severity: "ERROR",
      code: "MISSING_REQUIRED_FIELD",
      message: "household_profile block must be a YAML mapping",
    });
    return { meta: null, issues };
  }

  const obj = raw as Record<string, unknown>;
  if (obj.schema !== 1 || obj.kind !== "household_profile") {
    issues.push({
      entity_type: "household_profile",
      entity_id: entityId,
      entity_name: entityName,
      severity: "ERROR",
      code: "MISSING_REQUIRED_FIELD",
      message: "Expected schema: 1 and kind: household_profile",
    });
  }
  if (!isEnum(obj.filing_status, FILING_STATUSES)) {
    issues.push({
      entity_type: "household_profile",
      entity_id: entityId,
      entity_name: entityName,
      severity: "ERROR",
      code: "UNKNOWN_ENUM",
      message: `Invalid filing_status '${String(obj.filing_status)}'`,
    });
  }

  const requiredNums = [
    "marginal_fed_tax_pct",
    "marginal_state_tax_pct",
    "effective_tax_pct",
    "ltcg_tax_pct",
    "pre_tax_retirement_haircut_pct",
    "emergency_fund_target_months",
    "emergency_fund_floor_usd",
    "monthly_cobra_usd",
    "high_apr_debt_hurdle_pct",
    "hsa_family_limit_usd",
    "ira_annual_limit_usd",
    "fire_default_real_return_pct",
    "fire_default_swr_pct",
  ];
  for (const field of requiredNums) {
    if (!isNum(obj[field]) || (obj[field] as number) < 0) {
      issues.push({
        entity_type: "household_profile",
        entity_id: entityId,
        entity_name: entityName,
        severity: "ERROR",
        code: "MISSING_REQUIRED_FIELD",
        message: `${field} must be a non-negative number`,
      });
    }
  }

  if (!obj.earners || typeof obj.earners !== "object" || Array.isArray(obj.earners)) {
    issues.push({
      entity_type: "household_profile",
      entity_id: entityId,
      entity_name: entityName,
      severity: "ERROR",
      code: "MISSING_REQUIRED_FIELD",
      message: "earners mapping is required",
    });
  } else {
    for (const [key, earner] of Object.entries(obj.earners as Record<string, unknown>)) {
      if (!earner || typeof earner !== "object" || Array.isArray(earner)) {
        issues.push({
          entity_type: "household_profile",
          entity_id: entityId,
          entity_name: entityName,
          severity: "ERROR",
          code: "MISSING_REQUIRED_FIELD",
          message: `earners.${key} must be an object`,
        });
        continue;
      }
      const e = earner as Record<string, unknown>;
      if (typeof e.label !== "string" || typeof e.industry_sector !== "string") {
        issues.push({
          entity_type: "household_profile",
          entity_id: entityId,
          entity_name: entityName,
          severity: "ERROR",
          code: "MISSING_REQUIRED_FIELD",
          message: `earners.${key}.label and industry_sector must be strings`,
        });
      }
      if (!isNum(e.employer_401k_match_pct) || !isNum(e.annual_401k_limit_usd) || typeof e.hsa_eligible !== "boolean") {
        issues.push({
          entity_type: "household_profile",
          entity_id: entityId,
          entity_name: entityName,
          severity: "ERROR",
          code: "MISSING_REQUIRED_FIELD",
          message: `earners.${key} requires numeric match/limit and boolean hsa_eligible`,
        });
      }
    }
  }

  // Optional age-aware & dollar-utility lens fields (backward-compatible defaults when omitted)
  if (obj.current_age !== undefined && obj.current_age !== null) {
    if (!isNum(obj.current_age) || obj.current_age < 18 || obj.current_age > 100) {
      issues.push({
        entity_type: "household_profile",
        entity_id: entityId,
        entity_name: entityName,
        severity: "ERROR",
        code: "INVALID_RANGE",
        message: "current_age must be a number in [18, 100]",
      });
    }
  }
  if (obj.spouse_age !== undefined && obj.spouse_age !== null) {
    if (!isNum(obj.spouse_age) || obj.spouse_age < 18 || obj.spouse_age > 100) {
      issues.push({
        entity_type: "household_profile",
        entity_id: entityId,
        entity_name: entityName,
        severity: "ERROR",
        code: "INVALID_RANGE",
        message: "spouse_age must be a number in [18, 100]",
      });
    }
  }
  if (obj.target_retirement_age !== undefined && obj.target_retirement_age !== null) {
    if (!isNum(obj.target_retirement_age) || obj.target_retirement_age < 30 || obj.target_retirement_age > 85) {
      issues.push({
        entity_type: "household_profile",
        entity_id: entityId,
        entity_name: entityName,
        severity: "ERROR",
        code: "INVALID_RANGE",
        message: "target_retirement_age must be a number in [30, 85]",
      });
    }
  }
  if (obj.target_retirement_annual_spend_usd !== undefined && obj.target_retirement_annual_spend_usd !== null) {
    if (!isNum(obj.target_retirement_annual_spend_usd) || obj.target_retirement_annual_spend_usd < 0) {
      issues.push({
        entity_type: "household_profile",
        entity_id: entityId,
        entity_name: entityName,
        severity: "ERROR",
        code: "INVALID_RANGE",
        message: "target_retirement_annual_spend_usd must be a non-negative number or null",
      });
    }
  }
  if (obj.annual_experience_budget_usd !== undefined && obj.annual_experience_budget_usd !== null) {
    if (!isNum(obj.annual_experience_budget_usd) || obj.annual_experience_budget_usd < 0) {
      issues.push({
        entity_type: "household_profile",
        entity_id: entityId,
        entity_name: entityName,
        severity: "ERROR",
        code: "INVALID_RANGE",
        message: "annual_experience_budget_usd must be a non-negative number",
      });
    }
  }
  if (obj.primary_planning_lens !== undefined && obj.primary_planning_lens !== null) {
    if (!isEnum(obj.primary_planning_lens, PRIMARY_PLANNING_LENSES)) {
      issues.push({
        entity_type: "household_profile",
        entity_id: entityId,
        entity_name: entityName,
        severity: "ERROR",
        code: "UNKNOWN_ENUM",
        message: `Invalid primary_planning_lens '${String(obj.primary_planning_lens)}'; expected ${PRIMARY_PLANNING_LENSES.join("|")}`,
      });
    }
  }

  const hasErrors = issues.some((i) => i.severity === "ERROR");
  if (hasErrors) {
    return { meta: null, issues };
  }

  const defaults = defaultHouseholdProfile();
  const normalized: HouseholdProfileMeta = {
    ...(obj as unknown as HouseholdProfileMeta),
    current_age: isNum(obj.current_age) ? obj.current_age : defaults.current_age,
    spouse_age: isNum(obj.spouse_age) ? obj.spouse_age : defaults.spouse_age,
    target_retirement_age: isNum(obj.target_retirement_age)
      ? obj.target_retirement_age
      : defaults.target_retirement_age,
    target_retirement_annual_spend_usd:
      obj.target_retirement_annual_spend_usd === undefined
        ? null
        : (obj.target_retirement_annual_spend_usd as number | null),
    annual_experience_budget_usd: isNum(obj.annual_experience_budget_usd)
      ? obj.annual_experience_budget_usd
      : defaults.annual_experience_budget_usd,
    primary_planning_lens: isEnum(obj.primary_planning_lens, PRIMARY_PLANNING_LENSES)
      ? obj.primary_planning_lens
      : defaults.primary_planning_lens,
  };
  return { meta: normalized, issues };
}
