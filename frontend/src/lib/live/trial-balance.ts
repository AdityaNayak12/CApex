// Column mapping for a trial balance upload: the form's draft and the mapping the backend takes.

export type BalanceColumns = { net?: number; dr?: number; cr?: number };

export type TrialBalanceMapping = {
  header_row: number; // 1-based, as the sheet shows it; columns are 0-based
  name: number;
  code: number | null;
  groups: number[];
  opening: BalanceColumns;
  closing: BalanceColumns;
  movement: BalanceColumns; // debits and credits during the year
};

export type TrialBalancePreview = {
  sheets: { name: string; hidden: boolean }[]; // empty for a .csv
  sheet: string | null; // the one read; null for a .csv, or while a workbook with several waits for a choice
  rows: string[][];
  labels: string[][];
  mapping: TrialBalanceMapping | null;
  origin: "chosen" | "saved" | "detected" | "none";
  check: { ledgers: number; new_ledgers: number; debit: string; credit: string; skipped: { row: number; name: string }[] } | null;
  warning: string | null; // debits and credits differ; the file can still be imported
  error: string | null;
};

export type BalanceDraft = { layout: "none" | "net" | "split"; net: number | null; dr: number | null; cr: number | null };
export type MappingDraft = { header_row: number; name: number | null; code: number | null; groups: number[]; opening: BalanceDraft; closing: BalanceDraft; movement: BalanceDraft };

const balanceDraft = (columns: BalanceColumns | undefined, empty: "none" | "net"): BalanceDraft => ({
  layout: columns?.net !== undefined ? "net" : columns?.dr !== undefined ? "split" : empty,
  net: columns?.net ?? null,
  dr: columns?.dr ?? null,
  cr: columns?.cr ?? null,
});

export function toDraft(mapping: TrialBalanceMapping | null): MappingDraft {
  return {
    header_row: mapping?.header_row ?? 1,
    name: mapping?.name ?? null,
    code: mapping?.code ?? null,
    groups: mapping?.groups ?? [],
    opening: balanceDraft(mapping?.opening, "none"),
    closing: balanceDraft(mapping?.closing, "net"),
    movement: balanceDraft(mapping?.movement, "none"),
  };
}

function balanceColumns(draft: BalanceDraft): BalanceColumns | null {
  if (draft.layout === "none") return {};
  if (draft.layout === "net") return draft.net === null ? null : { net: draft.net };
  return draft.dr === null || draft.cr === null ? null : { dr: draft.dr, cr: draft.cr };
}

/** The mapping to send, or null while a needed column is still unchosen. */
export function toMapping(draft: MappingDraft): TrialBalanceMapping | null {
  const opening = balanceColumns(draft.opening);
  const closing = balanceColumns(draft.closing);
  const movement = balanceColumns(draft.movement);
  if (draft.name === null || opening === null || closing === null || movement === null) return null;
  return { header_row: draft.header_row, name: draft.name, code: draft.code, groups: draft.groups, opening, closing, movement };
}

/** 0 is A, 26 is AA, as in Excel. */
export function columnLetter(index: number): string {
  return index < 26 ? String.fromCharCode(65 + index) : columnLetter(Math.floor(index / 26) - 1) + columnLetter(index % 26);
}

/** What each mapped column is read as, for the preview table's header. */
export function columnRoles(draft: MappingDraft): Map<number, string> {
  const roles = new Map<number, string>();
  const add = (index: number | null, role: string) => {
    if (index !== null) roles.set(index, roles.has(index) ? `${roles.get(index)}, ${role}` : role);
  };
  add(draft.name, "Ledger");
  add(draft.code, "Code");
  draft.groups.forEach((index) => add(index, "Group"));
  for (const [label, balance] of [["Opening", draft.opening], ["Closing", draft.closing], ["During the year", draft.movement]] as const) {
    if (balance.layout === "net") add(balance.net, label);
    if (balance.layout === "split") {
      add(balance.dr, `${label} Dr`);
      add(balance.cr, `${label} Cr`);
    }
  }
  return roles;
}
