import YAML from "yaml";

const FENCE_RE = /```finance-meta\s*\r?\n([\s\S]*?)```/;

export interface ParsedFenceResult {
  found: boolean;
  rawYaml: string | null;
  data: unknown;
  error: string | null;
}

export function extractFinanceMeta(noteText: string | null | undefined): ParsedFenceResult {
  if (!noteText) {
    return { found: false, rawYaml: null, data: null, error: null };
  }
  const match = noteText.match(FENCE_RE);
  if (!match) {
    return { found: false, rawYaml: null, data: null, error: null };
  }
  const rawYaml = match[1];
  try {
    const data = YAML.parse(rawYaml);
    return { found: true, rawYaml, data, error: null };
  } catch (err) {
    return {
      found: true,
      rawYaml,
      data: null,
      error: (err as Error).message,
    };
  }
}

export function renderFinanceMetaBlock(data: unknown): string {
  const yamlStr = YAML.stringify(data, { lineWidth: 100 }).trimEnd();
  return `\`\`\`finance-meta\n${yamlStr}\n\`\`\``;
}

/**
 * Losslessly upserts a ```finance-meta``` fenced block into an existing Actual note.
 * Preserves all freeform prose and Actual #template / #goal / #cleanup directives.
 */
export function upsertFinanceMetaNote(
  existingNote: string | null | undefined,
  data: unknown
): string {
  const block = renderFinanceMetaBlock(data);
  const current = existingNote || "";
  if (FENCE_RE.test(current)) {
    return current.replace(FENCE_RE, block);
  }
  const trimmed = current.trimEnd();
  if (!trimmed) {
    return block;
  }
  return `${trimmed}\n\n${block}`;
}
