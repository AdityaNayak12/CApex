// Pure helpers that turn the CAPEX setup form text into backend payloads.
// Fields the backend has no column for (CIN, PAN, rule packs, ...) are intentionally not sent.

const MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"];

export function parseMateriality(text: string): number | null {
  const cleaned = text.replace(/[₹,\s]/g, "");
  if (!/^\d+(\.\d+)?$/.test(cleaned)) return null;
  return Number(cleaned);
}

function isoIfReal(year: number, month: number, day: number): string | null {
  const d = new Date(Date.UTC(year, month - 1, day));
  if (d.getUTCFullYear() !== year || d.getUTCMonth() !== month - 1 || d.getUTCDate() !== day) return null;
  return `${String(year).padStart(4, "0")}-${String(month).padStart(2, "0")}-${String(day).padStart(2, "0")}`;
}

// "01 Apr 2025" or "2025-04-01" -> "2025-04-01"; anything else -> null.
export function parseDisplayDate(text: string): string | null {
  const t = text.trim();
  const iso = /^(\d{4})-(\d{2})-(\d{2})$/.exec(t);
  if (iso) return isoIfReal(Number(iso[1]), Number(iso[2]), Number(iso[3]));
  const disp = /^(\d{1,2})\s+([A-Za-z]{3})[A-Za-z]*\s+(\d{4})$/.exec(t);
  if (!disp) return null;
  const month = MONTHS.indexOf(disp[2].toLowerCase()) + 1;
  if (month === 0) return null;
  return isoIfReal(Number(disp[3]), month, Number(disp[1]));
}

export interface SetupEntityInput {
  name: string;
  materiality: string;
  gstin: string;
  sector: string;
}

export interface EntityPayload {
  name: string;
  materiality_threshold: number;
  gstin?: string;
  sector?: string;
}

export function buildEntityPayload(input: SetupEntityInput): EntityPayload | null {
  const name = input.name.trim();
  const materiality = parseMateriality(input.materiality);
  if (!name || materiality === null) return null;
  const gstin = input.gstin.trim().toUpperCase();
  const sector = input.sector.trim().toLowerCase();
  return {
    name,
    materiality_threshold: materiality,
    ...(gstin ? { gstin } : {}),
    ...(sector ? { sector } : {}),
  };
}

export interface SetupEngagementInput {
  name: string;
  periodStart: string;
  periodEnd: string;
}

export function buildEngagementPayload(entityId: number, input: SetupEngagementInput) {
  const start = parseDisplayDate(input.periodStart);
  const end = parseDisplayDate(input.periodEnd);
  // A non-blank date that does not parse must stop the submit, not be silently dropped.
  if ((input.periodStart.trim() && !start) || (input.periodEnd.trim() && !end)) return null;
  return {
    entity_id: entityId,
    name: input.name.trim() || "Audit engagement",
    ...(start ? { period_start: start } : {}),
    ...(end ? { period_end: end } : {}),
  };
}
