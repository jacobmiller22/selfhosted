import { Command } from "commander";
import api from "@actual-app/api";
import dotenv from "dotenv";
import fs from "fs";
import path from "path";
import YAML from "yaml";
import {
  AccountMeta,
  CategoryMeta,
  defaultHouseholdProfile,
  HouseholdProfileMeta,
  validateAccountMeta,
  validateCategoryMeta,
  validateHouseholdProfileMeta,
  ValidationIssue,
} from "./schema.js";
import { extractFinanceMeta, upsertFinanceMetaNote } from "./parser.js";

dotenv.config();

interface DraftDocument {
  schema: 1;
  generated_at: string;
  household_profile: {
    note_id: string;
    account_name: string;
    meta: HouseholdProfileMeta;
  };
  accounts: Array<{
    id: string;
    note_id: string;
    name: string;
    closed: boolean;
    offbudget: boolean;
    balance_usd: number;
    has_existing_meta: boolean;
    todo_fields: string[];
    meta: AccountMeta;
  }>;
  category_groups: Array<{
    id: string;
    name: string;
    is_income: boolean;
    hidden: boolean;
    has_existing_meta: boolean;
    meta: CategoryMeta;
  }>;
}

function inferOwner(name: string): "j" | "p" | "joint" {
  const lower = name.toLowerCase();
  if (lower.includes("[p]") || lower.includes("paige") || lower.includes("priyanka")) return "p";
  if (lower.includes("[j]") || lower.includes("jacob")) return "j";
  return "joint";
}

function inferAccountMeta(name: string, offbudget: boolean, balanceUsd: number): { meta: AccountMeta; todo: string[] } {
  const lower = name.toLowerCase();
  const owner = inferOwner(name);
  const todo: string[] = [];

  if (lower.includes("401k") || lower.includes("ret plan")) {
    const isRoth = lower.includes("roth");
    return {
      meta: {
        schema: 1,
        kind: "account",
        owner,
        side: "asset",
        account_type: isRoth ? "roth_401k" : "trad_401k",
        asset_class: "balanced_equity",
        liquidity_tier: "T4_locked_retirement",
        tax_treatment: isRoth ? "roth_tax_free" : "pre_tax_deferred",
        include_in_runway: false,
        include_in_fire_portfolio: true,
        early_withdrawal_penalty_pct: isRoth ? 0 : 10,
      },
      todo: ["sector_exposure"],
    };
  }
  if (lower.includes("ira")) {
    const isRoth = lower.includes("roth");
    return {
      meta: {
        schema: 1,
        kind: "account",
        owner,
        side: "asset",
        account_type: isRoth ? "roth_ira" : "trad_ira",
        asset_class: "us_equity",
        liquidity_tier: isRoth ? "T3_penalty_accessible" : "T4_locked_retirement",
        tax_treatment: isRoth ? "roth_tax_free" : "pre_tax_deferred",
        include_in_runway: false,
        include_in_fire_portfolio: true,
        early_withdrawal_penalty_pct: isRoth ? 0 : 10,
      },
      todo: ["sector_exposure"],
    };
  }
  if (lower.includes("hsa")) {
    return {
      meta: {
        schema: 1,
        kind: "account",
        owner,
        side: "asset",
        account_type: "hsa",
        asset_class: "balanced_equity",
        liquidity_tier: "T3_penalty_accessible",
        tax_treatment: "hsa_triple_tax_free",
        include_in_runway: false,
        include_in_fire_portfolio: true,
      },
      todo: ["sector_exposure"],
    };
  }
  if (lower.includes("brokerage") || lower.includes("stock") || lower.includes("fidelity") || lower.includes("schwab") || lower.includes("vanguard")) {
    return {
      meta: {
        schema: 1,
        kind: "account",
        owner,
        side: "asset",
        account_type: "brokerage",
        asset_class: "us_equity",
        liquidity_tier: "T2_taxable_liquid",
        tax_treatment: "taxable_cap_gains",
        include_in_runway: false,
        include_in_fire_portfolio: true,
      },
      todo: ["sector_exposure", "cost_basis_override_usd"],
    };
  }
  if (lower.includes("mortgage") || lower.includes("home loan")) {
    return {
      meta: {
        schema: 1,
        kind: "account",
        owner,
        side: "liability",
        account_type: "mortgage",
        asset_class: "debt_liability",
        liquidity_tier: "L3_long_debt",
        tax_treatment: "liability_deductible",
        include_in_runway: false,
        include_in_fire_portfolio: false,
        debt: {
          apr_pct: 0,
          rate_type: "fixed",
          min_payment_usd: 0,
          maturity_date: "2041-01-01",
          tax_deductible: true,
          pay_in_full_monthly: false,
        },
      },
      todo: ["debt.apr_pct", "debt.min_payment_usd", "debt.maturity_date", "debt.linked_asset_account"],
    };
  }
  if (lower.includes("loan") || lower.includes("auto")) {
    return {
      meta: {
        schema: 1,
        kind: "account",
        owner,
        side: "liability",
        account_type: lower.includes("student") ? "student_loan" : lower.includes("auto") ? "auto_loan" : "personal_loan",
        asset_class: "debt_liability",
        liquidity_tier: "L2_short_installment",
        tax_treatment: "liability_non_deductible",
        include_in_runway: false,
        include_in_fire_portfolio: false,
        debt: {
          apr_pct: 0,
          rate_type: "fixed",
          min_payment_usd: 0,
          tax_deductible: false,
          pay_in_full_monthly: false,
        },
      },
      todo: ["debt.apr_pct", "debt.min_payment_usd", "debt.maturity_date"],
    };
  }
  if (lower.includes("card") || lower.includes("amex") || lower.includes("chase") || lower.includes("visa") || lower.includes("mastercard") || (!offbudget && balanceUsd < 0)) {
    return {
      meta: {
        schema: 1,
        kind: "account",
        owner,
        side: "liability",
        account_type: "credit_card",
        asset_class: "debt_liability",
        liquidity_tier: "L0_revolving_float",
        tax_treatment: "liability_non_deductible",
        include_in_runway: true,
        include_in_fire_portfolio: false,
        debt: {
          apr_pct: 24.99,
          rate_type: "variable",
          min_payment_usd: 0,
          tax_deductible: false,
          pay_in_full_monthly: true,
        },
      },
      todo: ["debt.apr_pct", "debt.pay_in_full_monthly"],
    };
  }
  if (lower.includes("equity") || lower.includes("house") || lower.includes("home") || lower.includes("property")) {
    return {
      meta: {
        schema: 1,
        kind: "account",
        owner,
        side: "asset",
        account_type: "real_estate",
        asset_class: "real_estate",
        liquidity_tier: "T5_illiquid_physical",
        tax_treatment: "exempt",
        include_in_runway: false,
        include_in_fire_portfolio: false,
      },
      todo: [],
    };
  }
  if (lower.includes("car") || lower.includes("vehicle") || lower.includes("truck") || lower.includes("subaru") || lower.includes("honda") || lower.includes("toyota")) {
    return {
      meta: {
        schema: 1,
        kind: "account",
        owner,
        side: "asset",
        account_type: "vehicle",
        asset_class: "vehicle",
        liquidity_tier: "T5_illiquid_physical",
        tax_treatment: "exempt",
        include_in_runway: false,
        include_in_fire_portfolio: false,
      },
      todo: [],
    };
  }
  if (lower.includes("saving") || lower.includes("hysa")) {
    return {
      meta: {
        schema: 1,
        kind: "account",
        owner,
        side: "asset",
        account_type: "hysa",
        asset_class: "cash",
        liquidity_tier: "T1_near_cash",
        tax_treatment: "taxable_interest",
        include_in_runway: true,
        include_in_fire_portfolio: false,
      },
      todo: ["apy_pct"],
    };
  }
  return {
    meta: {
      schema: 1,
      kind: "account",
      owner,
      side: "asset",
      account_type: "checking",
      asset_class: "cash",
      liquidity_tier: "T0_instant",
      tax_treatment: "exempt",
      include_in_runway: true,
      include_in_fire_portfolio: false,
    },
    todo: ["verify_account_type"],
  };
}

function inferGroupMeta(name: string, isIncome: boolean): CategoryMeta {
  const lower = name.toLowerCase();
  if (isIncome) {
    return {
      schema: 1,
      kind: "category_group",
      spend_tier: "income_primary",
      owner: inferOwner(name),
      austerity_keep_pct: 100,
      include_in_core_burn: false,
    };
  }
  if (lower.includes("investment") || lower.includes("saving")) {
    return {
      schema: 1,
      kind: "category_group",
      spend_tier: "savings_transfer",
      owner: inferOwner(name),
      austerity_keep_pct: 0,
      include_in_core_burn: false,
    };
  }
  if (lower.includes("one-time") || lower.includes("capex")) {
    return {
      schema: 1,
      kind: "category_group",
      spend_tier: "capex_amortized",
      owner: inferOwner(name),
      austerity_keep_pct: 0,
      amortize_months: 60,
      include_in_core_burn: false,
    };
  }
  if (lower.includes("bill") || lower.includes("expected") || lower.includes("housing") || lower.includes("fixed")) {
    return {
      schema: 1,
      kind: "category_group",
      spend_tier: "need_fixed",
      owner: inferOwner(name),
      austerity_keep_pct: 100,
      include_in_core_burn: true,
    };
  }
  return {
    schema: 1,
    kind: "category_group",
    spend_tier: "want_discretionary",
    owner: inferOwner(name),
    austerity_keep_pct: 25,
    include_in_core_burn: true,
  };
}

function resolveServerUrl(target: "staging" | "prod"): string {
  if (target === "staging") {
    return process.env.ACTUAL_STAGING_URL || "http://bjorn:5006";
  }
  return process.env.ACTUAL_SERVER_URL || "https://budget.cloud.jacobmiller22.com";
}

async function connectActual(target: "staging" | "prod"): Promise<void> {
  const password = process.env.ACTUAL_PASSWORD || "";
  const syncId = process.env.ACTUAL_SYNC_ID || "d87856b0-5fd1-4b3e-85bc-bf1e9244d4be";
  const serverURL = resolveServerUrl(target);
  if (!password) {
    throw new Error("ACTUAL_PASSWORD env var is required");
  }
  const cacheDir = path.resolve(process.cwd(), `.actual-cache-cli-${target}`);
  if (fs.existsSync(cacheDir)) fs.rmSync(cacheDir, { recursive: true, force: true });
  fs.mkdirSync(cacheDir, { recursive: true });

  await api.init({ dataDir: cacheDir, serverURL, password });
  const dlOpts = process.env.ACTUAL_E2E_PASSWORD ? { password: process.env.ACTUAL_E2E_PASSWORD } : undefined;
  await (api as any).downloadBudget(syncId, dlOpts);
}

async function fetchNoteText(id: string): Promise<string | null> {
  const raw = await (api as any).getNote(id);
  if (raw == null) return null;
  if (typeof raw === "string") return raw;
  if (typeof raw === "object" && "note" in raw) {
    return typeof (raw as any).note === "string" ? (raw as any).note : null;
  }
  return null;
}

const program = new Command();
program.name("meta").description("Structured finance-meta note bootstrap & validation CLI");

program
  .command("draft")
  .description("Connect read-only to Actual and generate a reviewable YAML draft")
  .option("--out <path>", "Output YAML path", ".artifacts/meta-draft.yml")
  .option("--target <env>", "Target server: prod|staging", "prod")
  .action(async (opts: { out: string; target: "prod" | "staging" }) => {
    await connectActual(opts.target);
    try {
      const accounts = (await api.getAccounts()) || [];
      const groups = (await (api as any).getCategoryGroups()) || [];

      let hpAccount = accounts.find((a: any) => a.name.toLowerCase().includes("household profile"));
      let hpMeta: HouseholdProfileMeta = defaultHouseholdProfile();
      for (const a of accounts) {
        const note = await fetchNoteText(`account-${a.id}`);
        const parsed = extractFinanceMeta(note);
        if (parsed.found && parsed.data && (parsed.data as any).kind === "household_profile") {
          hpAccount = a;
          const res = validateHouseholdProfileMeta(parsed.data, a.id, a.name);
          if (res.meta) hpMeta = res.meta;
          break;
        }
      }

      const draftAccounts: DraftDocument["accounts"] = [];
      for (const a of accounts) {
        if (a.closed) continue;
        if (hpAccount && a.id === hpAccount.id) continue;

        const noteId = `account-${a.id}`;
        const existingNote = await fetchNoteText(noteId);
        const parsed = extractFinanceMeta(existingNote);
        const rawBalCents = (await api.getAccountBalance(a.id)) || 0;
        const balUsd = Math.round((rawBalCents / 100) * 100) / 100;

        let meta: AccountMeta;
        let todo: string[] = [];
        let hasExisting = false;

        if (parsed.found && parsed.data && (parsed.data as any).kind === "account") {
          hasExisting = true;
          meta = parsed.data as AccountMeta;
        } else {
          const inferred = inferAccountMeta(a.name, !!a.offbudget, balUsd);
          meta = inferred.meta;
          todo = inferred.todo;
        }

        draftAccounts.push({
          id: a.id,
          note_id: noteId,
          name: a.name,
          closed: !!a.closed,
          offbudget: !!a.offbudget,
          balance_usd: balUsd,
          has_existing_meta: hasExisting,
          todo_fields: todo,
          meta,
        });
      }

      const draftGroups: DraftDocument["category_groups"] = [];
      for (const g of groups) {
        if (g.hidden || g.is_hidden) continue;
        const existingNote = await fetchNoteText(g.id);
        const parsed = extractFinanceMeta(existingNote);
        let meta: CategoryMeta;
        let hasExisting = false;
        if (parsed.found && parsed.data && (parsed.data as any).kind === "category_group") {
          hasExisting = true;
          meta = parsed.data as CategoryMeta;
        } else {
          meta = inferGroupMeta(g.name, !!g.is_income);
        }
        draftGroups.push({
          id: g.id,
          name: g.name,
          is_income: !!g.is_income,
          hidden: !!(g.hidden || g.is_hidden),
          has_existing_meta: hasExisting,
          meta,
        });
      }

      const doc: DraftDocument = {
        schema: 1,
        generated_at: new Date().toISOString(),
        household_profile: {
          note_id: hpAccount ? `account-${hpAccount.id}` : "household-profile",
          account_name: hpAccount ? hpAccount.name : "Household Profile (synthetic note)",
          meta: hpMeta,
        },
        accounts: draftAccounts,
        category_groups: draftGroups,
      };

      const outPath = path.resolve(opts.out);
      fs.mkdirSync(path.dirname(outPath), { recursive: true });
      fs.writeFileSync(outPath, YAML.stringify(doc, { lineWidth: 100 }), "utf-8");
      console.log(`✓ Wrote draft for ${draftAccounts.length} open accounts and ${draftGroups.length} category groups to ${outPath}`);
    } finally {
      await api.shutdown();
    }
  });

program
  .command("validate")
  .description("Validate a draft YAML file against strict finance-meta schema")
  .requiredOption("--file <path>", "Draft YAML path")
  .action((opts: { file: string }) => {
    const raw = fs.readFileSync(path.resolve(opts.file), "utf-8");
    const doc = YAML.parse(raw) as DraftDocument;
    const issues: ValidationIssue[] = [];

    const hpRes = validateHouseholdProfileMeta(
      doc.household_profile.meta,
      doc.household_profile.note_id,
      doc.household_profile.account_name
    );
    issues.push(...hpRes.issues);

    for (const a of doc.accounts || []) {
      const res = validateAccountMeta(a.meta, a.id, a.name);
      issues.push(...res.issues);
    }
    for (const g of doc.category_groups || []) {
      const res = validateCategoryMeta(g.meta, "category_group", g.id, g.name);
      issues.push(...res.issues);
    }

    const errors = issues.filter((i) => i.severity === "ERROR");
    for (const iss of issues) {
      console.log(`[${iss.severity}] ${iss.entity_type}:${iss.entity_name} (${iss.code}): ${iss.message}`);
    }
    console.log(`Summary: ${doc.accounts?.length || 0} accounts, ${doc.category_groups?.length || 0} groups, ${errors.length} error(s)`);
    if (errors.length > 0) process.exit(1);
  });

program
  .command("apply")
  .description("Apply validated finance-meta blocks to Actual notes (staging-first, dry-run by default)")
  .requiredOption("--file <path>", "Draft YAML path")
  .option("--target <env>", "Target server: staging|prod", "staging")
  .option("--apply", "Actually write notes (otherwise dry-run)", false)
  .option("--confirm-prod", "Required confirmation flag when --target prod --apply", false)
  .option("--backup-notes <path>", "Save pre-edit notes backup JSON for rollback")
  .action(async (opts: { file: string; target: "staging" | "prod"; apply: boolean; confirmProd: boolean; backupNotes?: string }) => {
    if (opts.target === "prod" && opts.apply && !opts.confirmProd) {
      console.error("❌ Refusing live write to prod without --confirm-prod. Test on --target staging first.");
      process.exit(1);
    }

    const doc = YAML.parse(fs.readFileSync(path.resolve(opts.file), "utf-8")) as DraftDocument;
    const issues: ValidationIssue[] = [];
    issues.push(...validateHouseholdProfileMeta(doc.household_profile.meta, doc.household_profile.note_id, doc.household_profile.account_name).issues);
    for (const a of doc.accounts || []) issues.push(...validateAccountMeta(a.meta, a.id, a.name).issues);
    for (const g of doc.category_groups || []) issues.push(...validateCategoryMeta(g.meta, "category_group", g.id, g.name).issues);

    const errors = issues.filter((i) => i.severity === "ERROR");
    if (errors.length > 0) {
      for (const e of errors) console.error(`[ERROR] ${e.entity_name}: ${e.message}`);
      process.exit(1);
    }

    await connectActual(opts.target);
    try {
      const targets: Array<{ noteId: string; label: string; payload: unknown }> = [
        { noteId: doc.household_profile.note_id, label: doc.household_profile.account_name, payload: doc.household_profile.meta },
        ...(doc.accounts || []).map((a) => ({ noteId: a.note_id, label: a.name, payload: a.meta })),
        ...(doc.category_groups || []).map((g) => ({ noteId: g.id, label: g.name, payload: g.meta })),
      ];

      const backup: Record<string, string | null> = {};
      const updates: Array<{ noteId: string; label: string; merged: string }> = [];

      for (const t of targets) {
        const existing = await fetchNoteText(t.noteId);
        backup[t.noteId] = existing;
        const merged = upsertFinanceMetaNote(existing, t.payload);
        if (merged !== (existing || "")) {
          updates.push({ noteId: t.noteId, label: t.label, merged });
        }
      }

      if (opts.backupNotes) {
        const bPath = path.resolve(opts.backupNotes);
        fs.mkdirSync(path.dirname(bPath), { recursive: true });
        fs.writeFileSync(bPath, JSON.stringify(backup, null, 2), "utf-8");
        console.log(`✓ Saved pre-edit notes backup (${Object.keys(backup).length} notes) to ${bPath}`);
      }

      console.log(`${opts.apply ? "⚡ APPLYING" : "🧪 DRY-RUN"}: ${updates.length} note(s) to update on ${opts.target}`);
      for (const u of updates) {
        console.log(`  - ${u.label} (${u.noteId})`);
      }

      if (opts.apply && updates.length > 0) {
        await (api as any).batchBudgetUpdates(async () => {
          for (const u of updates) {
            await (api as any).updateNote(u.noteId, u.merged);
          }
        });
        await (api as any).sync();
        console.log("✓ Notes updated and synced cleanly.");
      }
    } finally {
      await api.shutdown();
    }
  });

program
  .command("restore")
  .description("Restore notes from a --backup-notes JSON file")
  .requiredOption("--file <path>", "Backup JSON path")
  .option("--target <env>", "Target server: staging|prod", "staging")
  .option("--apply", "Actually restore notes", false)
  .option("--confirm-prod", "Required when --target prod --apply", false)
  .action(async (opts: { file: string; target: "staging" | "prod"; apply: boolean; confirmProd: boolean }) => {
    if (opts.target === "prod" && opts.apply && !opts.confirmProd) {
      console.error("❌ Refusing prod restore without --confirm-prod");
      process.exit(1);
    }
    const backup = JSON.parse(fs.readFileSync(path.resolve(opts.file), "utf-8")) as Record<string, string | null>;
    await connectActual(opts.target);
    try {
      const entries = Object.entries(backup);
      console.log(`${opts.apply ? "⚡ RESTORING" : "🧪 DRY-RUN RESTORE"}: ${entries.length} note(s) on ${opts.target}`);
      if (opts.apply) {
        await (api as any).batchBudgetUpdates(async () => {
          for (const [noteId, noteText] of entries) {
            await (api as any).updateNote(noteId, noteText || "");
          }
        });
        await (api as any).sync();
        console.log("✓ Restore complete.");
      }
    } finally {
      await api.shutdown();
    }
  });

program.parseAsync(process.argv).catch((err) => {
  console.error("❌ CLI error:", err);
  process.exit(1);
});
