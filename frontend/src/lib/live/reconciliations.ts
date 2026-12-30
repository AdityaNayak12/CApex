// Pure helpers behind the Reconciliations pages. No React / browser imports so node --test can load this file.
import { canApproveEngagement, canWriteAudit } from "../../permissions.ts";
import type { BankSummary, PlanningRole, Reconciliation, ReconciliationKind, ReconciliationStatus } from "../../types.ts";

export const RECON_KIND_OPTIONS: ReadonlyArray<{ value: ReconciliationKind; label: string }> = [
  { value: "gst_2b_purchases", label: "GSTR-2B purchases vs books" },
  { value: "gstr1_sales", label: "GSTR-1 sales vs books" },
  { value: "gstr3b_books", label: "GSTR-3B vs books" },
  { value: "tds_26as", label: "TDS · Form 26AS vs books" },
  { value: "tds_deductor_deductee", label: "TDS · deductor vs deductee" },
  { value: "pf", label: "PF challans vs books" },
  { value: "pt", label: "PT challans vs books" },
  { value: "esi", label: "ESI challans vs books" },
  { value: "bank", label: "Bank statement vs bank ledger" },
];

export function reconKindLabel(kind: string): string {
  return RECON_KIND_OPTIONS.find((o) => o.value === kind)?.label ?? kind;
}

// The statutory/payroll source file differs by kind; these are the labels the import form shows.
const SOURCE_FILE_LABELS: Record<ReconciliationKind, string> = {
  gst_2b_purchases: "GSTR-2B / 2A export (CSV, XLSX or PDF)",
  gstr1_sales: "GSTR-1 export (CSV, XLSX or PDF)",
  gstr3b_books: "GSTR-3B summary (CSV, XLSX or PDF)",
  tds_26as: "Form 26AS export (CSV, XLSX or PDF)",
  tds_deductor_deductee: "Form 26Q deductee file (CSV, XLSX or PDF)",
  pf: "PF payroll / ECR file (CSV, XLSX or PDF)",
  pt: "PT payroll file (CSV, XLSX or PDF)",
  esi: "ESI payroll file (CSV, XLSX or PDF)",
  bank: "Bank statement (CSV or XLSX)",
};

const BOOK_FILE_LABELS: Record<ReconciliationKind, string> = {
  gst_2b_purchases: "Purchase register",
  gstr1_sales: "Sales register",
  gstr3b_books: "GST ledger extract",
  tds_26as: "TDS ledger extract",
  tds_deductor_deductee: "Deductee ledger extract",
  pf: "PF challan",
  pt: "PT challan",
  esi: "ESI challan",
  bank: "Bank ledger",
};

export const sourceFileLabel = (kind: ReconciliationKind): string => SOURCE_FILE_LABELS[kind];
// Kinds whose books side the server can build from the imported Tally vouchers (books_from_tally).
export const TALLY_BOOK_KINDS: ReadonlySet<ReconciliationKind> = new Set(["gst_2b_purchases", "gstr1_sales", "gstr3b_books", "tds_26as", "tds_deductor_deductee"]);
export const bookFileLabel = (kind: ReconciliationKind): string => BOOK_FILE_LABELS[kind];

// What a CA needs for each kind: where the files come from and how lines are paired (mirrors the backend matcher).
export interface ReconGuide {
  source: string;
  books: string;
  matchedOn: string;
  note?: { text: string; to: string; link: string };
}

const PAYROLL_PAGE_NOTE = { text: "The PF and ESI audit (statutory minimum per employee, ECR and contribution files, challans, interest, damages and the tax-audit disallowance) runs on the PF & ESI page.", to: "/app/payroll", link: "Open PF & ESI audit" };
const TDS_PAGE_NOTE = { text: "TDS this entity deducts (26Q, challans, 201(1A) interest, Form 3CD Clause 34) is reconciled on the TDS page.", to: "/app/tds", link: "Open TDS reconciliation" };

export const RECON_GUIDES: Record<ReconciliationKind, ReconGuide> = {
  gst_2b_purchases: {
    source: "GSTR-2B Excel from the GST portal (Returns Dashboard → GSTR-2B → Download Excel). Pick all months together.",
    books: "Taken from the purchase vouchers imported from Tally: supplier GSTIN from the party ledger, invoice number and date from the voucher's supplier invoice reference. One or more purchase registers (Excel / CSV), e.g. one per quarter, can be uploaded instead. A SAP GST purchase register is read as exported; where it is in whole rupees, its rounding is allowed for, and an amount tolerance of 1 covers the rest.",
    matchedOn: "Supplier GSTIN + invoice number (leading zeros ignored), then the same supplier's equal amount under another number, shown with a note. An invoice that differs is one exception: the tax, else the taxable amount, else the total. Where the books have no GSTIN: party name with the number or the amount, then invoice number with the amount, then an amount left over on both sides, shown with a note.",
  },
  gstr1_sales: {
    source: "GSTR-1 Excel / CSV export from the GST portal. A filed GSTR-1 PDF is read and its table totals shown, but not matched line by line.",
    books: "Taken from the sales vouchers imported from Tally: B2B and large B2C invoices for an export; for a filed GSTR-1 PDF, the table totals (4A, 5 + 7, 8, 9B) worked out from the books and shown beside the return. A sales register can be uploaded instead; a SAP GST sales register is read as exported.",
    matchedOn: "Customer GSTIN + invoice number, then the same customer's equal amount under another number, shown with a note. An invoice that differs is one exception: the tax, else the taxable amount, else the total. Where the books have no GSTIN: party name with the number or the amount, then invoice number with the amount, then an amount left over on both sides, shown with a note.",
  },
  gstr3b_books: {
    source: "Filed GSTR-3B PDF from the GST portal (its table figures are read and shown), or a CSV / XLSX summary to match.",
    books: "Worked out from the vouchers imported from Tally: 3.1(a) outward taxable supplies, 3.1(c) sales with no GST, and 4C net ITC (after reversals, credit notes and reverse-charge credit), shown beside the return. Reverse-charge liability (3.1(d)) is not split out.",
    matchedOn: "Row reference, then total amount within the amount tolerance.",
  },
  tds_26as: {
    source: "Form 26AS from TRACES as CSV / XLSX: TDS others deducted from this entity.",
    books: "TDS receivable entries from the vouchers imported from Tally, one row per voucher with the customer as deductor.",
    matchedOn: "Certificate or deduction ID, else deductor TAN, then TDS amount within the amount tolerance.",
    note: TDS_PAGE_NOTE,
  },
  tds_deductor_deductee: {
    source: "Form 26Q deductee file (CSV / XLSX).",
    books: "TDS deducted on parties, from the vouchers imported from Tally: one row per voucher with the deductee and PAN.",
    matchedOn: "Deduction ID, else deductee name, then TDS amount within the amount tolerance.",
    note: TDS_PAGE_NOTE,
  },
  pf: { source: "PF payroll or ECR file (CSV / XLSX).", books: "PF challan file.", matchedOn: "Employee ID, else challan number, then amount within the amount tolerance.", note: PAYROLL_PAGE_NOTE },
  pt: { source: "PT payroll file (CSV / XLSX).", books: "PT challan file.", matchedOn: "Employee ID, else challan number, then amount within the amount tolerance." },
  esi: { source: "ESI payroll file (CSV / XLSX).", books: "ESI challan file.", matchedOn: "Employee ID, else challan number, then amount within the amount tolerance.", note: PAYROLL_PAGE_NOTE },
  bank: {
    source: "Bank statement as CSV / XLSX from net banking. One statement per reconciliation.",
    books: "Pick the bank ledger already imported from Tally: no extra file needed. Upload a books file only if the ledger is not imported.",
    matchedOn: "Amount within the amount tolerance, at any date in the year; same-amount ties go to the same cheque number, then the nearest date.",
  },
};

// What the server left out of a file or could not check in it.
export const fileNotes = (r: Reconciliation): Array<{ file: string; notes: string[] }> =>
  r.sources.flatMap((s) => (Array.isArray(s.evidence_reference?.notes) && s.evidence_reference.notes.length ? [{ file: s.original_filename, notes: s.evidence_reference.notes.map(String) }] : []));

// Pairs that rest on the amount alone, because a GSTIN is missing and neither the name nor the invoice number agrees.
export const matchNotes = (r: Reconciliation): string[] => r.matches.flatMap((m) => (typeof m.comparison?.note === "string" ? [m.comparison.note] : []));

// A PDF source is kept as evidence: nothing is matched, so the matched / exceptions state is the reviewer's call.
export const isEvidenceOnly = (r: Reconciliation): boolean => sourcesOf(r, "statutory").some((s) => s.validation_status === "evidence_only");

// A 26AS PDF is read and reconciled on the TDS page, not here.
export const tdsPageReconciles = (r: Reconciliation): boolean => r.kind === "tds_26as" && isEvidenceOnly(r);

const TABLE_LABELS: Record<string, string> = {
  "3.1(a)": "Outward taxable supplies",
  "3.1(b)": "Outward zero-rated supplies",
  "3.1(c)": "Nil-rated and exempted supplies",
  "3.1(d)": "Inward supplies under reverse charge",
  "3.1(e)": "Non-GST outward supplies",
  "4A(1)": "ITC: import of goods",
  "4A(2)": "ITC: import of services",
  "4A(3)": "ITC: reverse charge (other)",
  "4A(4)": "ITC: inward supplies from ISD",
  "4A(5)": "ITC: all other",
  "4B(1)": "ITC reversed: rules 38, 42, 43 and s.17(5)",
  "4B(2)": "ITC reversed: others",
  "4C": "Net ITC available",
  "4A": "B2B supplies",
  "4B": "B2B supplies under reverse charge",
  "5": "B2C large invoices",
  "6A": "Exports",
  "6B": "Supplies to SEZ",
  "6C": "Deemed exports",
  "7": "B2C others",
  "8": "Nil-rated, exempted and non-GST",
  "9B-CDNR": "Credit / debit notes (registered)",
  "9B-CDNUR": "Credit / debit notes (unregistered)",
  "3.1.1(i)": "E-commerce supplies taxed on the operator, s.9(5)",
  "3.1.1(ii)": "Supplies through an e-commerce operator, s.9(5)",
  "4D(1)": "ITC reclaimed after earlier reversal",
  "4D(2)": "Ineligible ITC: s.16(4) and place of supply",
  "9A": "Amended invoices: change in value and tax",
  "9C": "Amended credit / debit notes: change in value and tax",
  "10": "Amended B2C others: change in value and tax",
  "11A": "Advances received, amended: change in value and tax",
  "11B": "Advances adjusted, amended: change in value and tax",
};
const COLUMN_ORDER = ["taxable_value", "value", "igst", "cgst", "sgst", "cess", "nil", "exempted", "non_gst"] as const;
const COLUMN_LABELS: Record<string, string> = { taxable_value: "Taxable value", value: "Value", igst: "IGST", cgst: "CGST", sgst: "SGST", cess: "Cess", nil: "Nil", exempted: "Exempted", non_gst: "Non-GST" };

export interface ReturnSummaryView {
  file: string;
  form: string | null;
  period: string | null;
  gstin: string | null;
  error: string | null;
  columns: Array<{ key: string; label: string }>;
  // books: the same table from the imported Tally vouchers, when the reconciliation took its books from Tally.
  hasBooks: boolean;
  // Where the books figures come from, and why there are none when an uploaded register does not cover the return's month.
  booksFrom: string;
  booksNote: string | null;
  // Tables the PDF has but the reader does not take figures from.
  notRead: string | null;
  rows: Array<{ code: string; label: string; values: Record<string, string | null>; books: Record<string, string | null> | null; differs: string[]; ledger: string | null }>;
}

const str = (v: unknown): string | null => (typeof v === "string" && v !== "" ? v : null);

const amount = (v: string | null | undefined): number | null => (v === null || v === undefined || v === "" ? null : Number(v));

// GSTR-1 splits B2C into tables 5 and 7; the books cannot tell large from small inter-state B2C, so they are compared together.
function withB2c(rows: ReturnSummaryView["rows"], columns: ReturnSummaryView["columns"]): ReturnSummaryView["rows"] {
  const parts = rows.filter((row) => row.code === "5" || row.code === "7");
  if (!parts.length) return rows;
  const values = Object.fromEntries(columns.map((c) => {
    const found = parts.map((row) => amount(row.values[c.key])).filter((v): v is number => v !== null);
    return [c.key, found.length ? found.reduce((a, b) => a + b, 0).toFixed(2) : null];
  }));
  return [...rows, { code: "5 + 7", label: "B2C supplies", values, books: null, differs: [], ledger: null }];
}

const MONTH_NAMES = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"];
const monthLabel = (ym: string) => `${MONTH_NAMES[Number(ym.slice(5)) - 1].replace(/^./, (c) => c.toUpperCase())} ${ym.slice(0, 4)}`;

// The return's month as YYYY-MM: period "April" in financial year "2026-27" is 2026-04; January to March fall in the later year.
function returnMonth(period: string | null, financialYear: string | null): string | null {
  const month = MONTH_NAMES.indexOf((period ?? "").trim().toLowerCase()) + 1;
  const start = Number(/^(\d{4})/.exec(financialYear ?? "")?.[1]);
  if (!month || !start) return null;
  return `${month >= 4 ? start : start + 1}-${String(month).padStart(2, "0")}`;
}

// YYYY-MM of an ISO, dd-mm-yyyy, dd/mm/yyyy or dd-Mon-yyyy date.
function dateMonth(v: unknown): string | null {
  const text = String(v ?? "");
  const iso = /^(\d{4})-(\d{2})/.exec(text);
  if (iso) return `${iso[1]}-${iso[2]}`;
  const dmy = /^\d{1,2}[-/. ](0?[1-9]|1[0-2]|[a-z]{3})[a-z]*[-/. ](\d{4}|\d{2})\b/i.exec(text);
  if (!dmy) return null;
  const month = Number(dmy[1]) || MONTH_NAMES.findIndex((name) => name.startsWith(dmy[1].toLowerCase())) + 1;
  return month ? `${dmy[2].padStart(4, "20")}-${String(month).padStart(2, "0")}` : null;
}

// dd/mm/yyyy for every date dateMonth can read; any other text stays as the file has it.
function dayMonthYear(v: unknown): string | null {
  const text = String(v ?? "").trim();
  const month = dateMonth(text);
  const day = (/^\d{4}-\d{2}-(\d{2})/.exec(text) ?? /^(\d{1,2})[-/. ]/.exec(text))?.[1];
  return month && day ? `${day.padStart(2, "0")}/${month.slice(5)}/${month.slice(0, 4)}` : text || null;
}

// Column lookup ignoring case, spaces and punctuation: "IGST Amount" and "igst_amount" are the same column.
const squash = (s: string) => s.toLowerCase().replace(/[^a-z0-9]/g, "");
function field(row: Record<string, unknown>, ...names: string[]): unknown {
  for (const [key, value] of Object.entries(row)) if (names.includes(squash(key)) && value !== null && value !== "") return value;
  return null;
}
const num = (v: unknown): number => (v === null || v === undefined || v === "" ? 0 : Number(String(v).replace(/,/g, "")) || 0);

// shortcut: column names are those of the SAP GSTR-1 register export (ZGST-01); add another export's names here when one is uploaded.
function registerTable(row: Record<string, unknown>): string | null {
  const type = String(field(row, "type", "gstr1type", "section") ?? "").toUpperCase();
  if (type === "B2B") {
    const invoiceType = String(field(row, "invoicetype") ?? "").toUpperCase();
    if (invoiceType === "SEWP" || invoiceType === "SEWOP") return "6B";
    if (invoiceType === "DE") return "6C";
    return String(field(row, "reversecharge") ?? "").toUpperCase().startsWith("Y") ? "4B" : "4A";
  }
  return ({ B2CL: "5 + 7", B2CS: "5 + 7", EXP: "6A", NIL: "8", CDNR: "9B-CDNR", CDNUR: "9B-CDNUR" } as Record<string, string>)[type] ?? null;
}

// An uploaded GSTR-1 register (a row per invoice or note with a GSTR-1 type column) totalled into the return's tables, by month.
// A credit note counts negative, as the return shows it; a note falls in the month of its own date, not the invoice's.
function registerTotals(rows: Array<Record<string, unknown>>): Map<string, Map<string, Record<string, string>>> | null {
  const typed = rows.filter((row) => registerTable(row) !== null);
  if (!typed.length) return null;
  const months = new Map<string, Map<string, Record<string, number>>>();
  for (const row of typed) {
    const table = registerTable(row)!;
    const note = table.startsWith("9B");
    const month = dateMonth(note ? field(row, "creditdebitnotedate", "notedate") ?? field(row, "supplierinvoicedate", "invoicedate") : field(row, "supplierinvoicedate", "invoicedate", "documentdate"));
    if (!month) continue;
    const sign = note && String(field(row, "creditdebitnotetype", "notetype") ?? "C").toUpperCase().startsWith("C") ? -1 : 1;
    const [nil, exempted, nonGst] = [num(field(row, "totalnilratedoutwardsupplies", "nilrated")), num(field(row, "totalexemptedoutwardsupplies", "exempted")), num(field(row, "totalnongstoutwardsupplies", "nongst"))];
    const add = {
      value: table === "8" ? nil + exempted + nonGst : num(field(row, "taxablevalueofgoodsorservice", "taxablevalue", "taxableamount")),
      igst: num(field(row, "igstamount", "igst")),
      cgst: num(field(row, "cgstamount", "cgst")),
      sgst: num(field(row, "sgstamount", "sgst")) + num(field(row, "utgstamount", "utgst")),
      cess: num(field(row, "cessamount", "cess")),
      ...(table === "8" ? { nil, exempted, non_gst: nonGst } : {}),
    };
    const tables = months.get(month) ?? months.set(month, new Map()).get(month)!;
    const sum = tables.get(table) ?? tables.set(table, {}).get(table)!;
    for (const [key, value] of Object.entries(add)) sum[key] = (sum[key] ?? 0) + sign * value;
  }
  return new Map([...months].map(([month, tables]) => [month, new Map([...tables].map(([code, sums]) => [code, Object.fromEntries(Object.entries(sums).map(([k, v]) => [k, v.toFixed(2)]))]))]));
}

const REGISTER_CODES = new Set(["4A", "4B", "5 + 7", "6A", "6B", "6C", "8", "9B-CDNR", "9B-CDNUR"]);

// What the server read from each PDF return: the table figures, the reason it could not, or that it is not a GST return.
export function returnSummaries(r: Reconciliation): ReturnSummaryView[] {
  const bookSource = sourcesOf(r, "book")[0];
  const books = new Map<string, Record<string, unknown>>();
  // Tally figures carry their month; older reconciliations hold one row per table for the whole period.
  const tallyMonths = new Map<string, Map<string, Record<string, unknown>>>();
  const tallyCodes = new Set<string>();
  for (const row of sourcesOf(r, "book").flatMap((s) => s.rows)) {
    if (typeof row.reference !== "string") continue;
    const code = row.reference === "B2C" ? "5 + 7" : row.reference;
    if (typeof row.month !== "string") books.set(code, row);
    else {
      tallyCodes.add(code);
      (tallyMonths.get(row.month) ?? tallyMonths.set(row.month, new Map()).get(row.month)!).set(code, row);
    }
  }
  const register = r.kind === "gstr1_sales" && !books.size && !tallyCodes.size ? registerTotals(sourcesOf(r, "book").flatMap((s) => s.rows)) : null;
  const tolerance = Math.max(Number(r.tolerance_config?.amount_tolerance ?? 0.01) || 0.01, 0.01);
  return sourcesOf(r, "statutory")
    .filter((s) => s.validation_status === "evidence_only")
    .map((s) => {
      const ref = s.evidence_reference ?? {};
      const summary = (ref.return_summary ?? null) as Record<string, unknown> | null;
      const tables = (summary?.tables ?? {}) as Record<string, Record<string, unknown>>;
      const present = new Set(Object.values(tables).flatMap((t) => Object.keys(t)));
      const columns = COLUMN_ORDER.filter((c) => present.has(c)).map((key) => ({ key, label: COLUMN_LABELS[key] }));
      const read = Object.entries(tables).map(([code, values]) => ({ code, label: TABLE_LABELS[code] ?? code, values: Object.fromEntries(columns.map((c) => [c.key, str(values[c.key])])), books: null, differs: [] as string[], ledger: null }));
      const month = returnMonth(str(summary?.period), str(summary?.financial_year));
      const monthTotals = register && month ? register.get(month) : undefined;
      const rows = withB2c(read, columns).map((row) => {
        // The register covers its months in full, so a table with no rows in the month is 0 in the books.
        const registerSums = monthTotals && REGISTER_CODES.has(row.code) ? monthTotals.get(row.code) ?? {} : null;
        // The Tally vouchers cover every month too: a table Tally works out with nothing in this month is 0.
        const tallySums = month && tallyCodes.has(row.code) ? tallyMonths.get(month)?.get(row.code) ?? {} : null;
        const sums = registerSums ?? tallySums;
        const book = sums ?? books.get(row.code);
        if (!book) return row;
        const bookValues = Object.fromEntries(columns.map((c) => [c.key, sums ? (row.values[c.key] === null ? null : str(sums[c.key]) ?? "0.00") : str(book[c.key])]));
        const differs = columns.filter((c) => {
          const [ret, bk] = [amount(row.values[c.key]), amount(bookValues[c.key])];
          return bk !== null && Math.abs((ret ?? 0) - bk) > tolerance;
        }).map((c) => c.key);
        return { ...row, books: bookValues, differs, ledger: str(book.ledger) };
      });
      const error = ref.extraction === "failed" ? `Figures could not be read: ${str(ref.extraction_error) ?? "unknown layout"}` : summary ? null : "Not a GSTR-3B or GSTR-1 PDF: kept as evidence only.";
      const registerName = bookSource?.original_filename ?? "the books register";
      const booksFrom = register ? `totals of ${registerName} for ${month ? monthLabel(month) : "this month"}` : `worked out from the imported Tally vouchers${tallyCodes.size && month ? ` for ${monthLabel(month)}` : ""}`;
      const covered = register ? [...register.keys()].sort().map(monthLabel).join(", ") : "";
      const booksNote = register && summary && !monthTotals ? `${registerName} has no rows for ${month ? monthLabel(month) : str(summary.period) ?? "this period"}; its rows are dated ${covered}. Upload the register for this month to compare.` : null;
      const skipped = Array.isArray(summary?.not_read) ? summary.not_read : [];
      const notRead = skipped.length ? `Tables not read from this PDF: ${skipped.join(", ")}. Check them on the return itself.` : null;
      return { file: s.original_filename, form: summary ? String(summary.form ?? "").toUpperCase().replace("GSTR", "GSTR-") : null, period: str(summary?.period), gstin: str(summary?.gstin), error, columns, rows, hasBooks: rows.some((row) => row.books !== null), booksFrom, booksNote, notRead };
    });
}

// A CSV/XLSX source has rows to match, so the books file is required; a PDF source is kept as evidence only.
export const booksFileRequired = (sourceFileName: string | null | undefined): boolean => !!sourceFileName && !/\.pdf$/i.test(sourceFileName);

// A reconciliation imported without books reports every source row as missing until the books file is added.
export function needsBooksFile(r: Reconciliation): boolean {
  const statutory = sourcesOf(r, "statutory");
  return r.status !== "approved" && r.status !== "discarded" && !r.sources.some((s) => s.source_role === "book") && statutory.some((s) => s.row_count > 0 && s.validation_status !== "evidence_only");
}

export function reconCode(id: number): string {
  return `RC-${String(id).padStart(2, "0")}`;
}

const GROUPS: ReadonlyArray<{ label: string; kinds: readonly string[] }> = [
  { label: "GST", kinds: ["gst_2b_purchases", "gstr1_sales", "gstr3b_books"] },
  { label: "TDS & statutory", kinds: ["tds_26as", "tds_deductor_deductee", "pf", "pt", "esi"] },
  { label: "Bank", kinds: ["bank"] },
];

export function matchedLines(r: Reconciliation): number {
  return r.matches.reduce((sum, m) => sum + (m.source_row_ids.length || 1), 0);
}

// The statutory side can be several files (one per return period); the books side is one.
function sourcesOf(r: Reconciliation, role: string) {
  return r.sources.filter((s) => s.source_role === role);
}

function sourceOf(r: Reconciliation, role: string) {
  return sourcesOf(r, role)[0];
}

export interface ReconRow {
  id: number;
  code: string;
  name: string;
  books: number;
  source: number;
  matched: number;
  exceptions: number;
  openExceptions: number;
  // The matcher never compared rows (no source rows, or not run yet), so 0 exceptions would read as "agrees".
  notMatched: boolean;
  tdsPage: boolean;
  pct: number;
  status: ReconciliationStatus;
  input: string;
}

export function reconRow(r: Reconciliation): ReconRow {
  const books = sourceOf(r, "book")?.row_count ?? 0;
  const statutory = sourcesOf(r, "statutory");
  const source = statutory.reduce((sum, s) => sum + s.row_count, 0);
  const matched = matchedLines(r);
  const denom = Math.max(books, source);
  return {
    id: r.id,
    code: reconCode(r.id),
    name: reconKindLabel(r.kind),
    books,
    source,
    matched,
    exceptions: r.exceptions.length,
    openExceptions: r.exceptions.filter((e) => e.status === "open").length,
    notMatched: source === 0 || r.status === "not_started" || r.status === "imported",
    tdsPage: tdsPageReconciles(r),
    pct: denom ? Math.min(100, Math.round((matched / denom) * 100)) : 0,
    status: r.status,
    input: statutory.length === 0 ? "—" : statutory.length === 1 ? statutory[0].original_filename : `${statutory[0].original_filename} +${statutory.length - 1} more`,
  };
}

export function groupReconRows(recons: readonly Reconciliation[]): Array<{ label: string; rows: ReconRow[] }> {
  return GROUPS.map((g) => ({ label: g.label, rows: recons.filter((r) => g.kinds.includes(r.kind)).map(reconRow) }));
}

export function reconStats(all: readonly Reconciliation[]) {
  const recons = all.filter((r) => r.status !== "discarded");
  const rows = recons.map(reconRow).filter((r) => !r.notMatched);
  const denom = rows.reduce((a, r) => a + Math.max(r.books, r.source), 0);
  const matched = rows.reduce((a, r) => a + r.matched, 0);
  const tol = recons[0]?.tolerance_config?.amount_tolerance;
  return {
    count: recons.length,
    approved: recons.filter((r) => r.status === "approved").length,
    openExceptions: rows.length ? rows.reduce((a, r) => a + r.openExceptions, 0) : null,
    matchRate: denom ? `${((matched / denom) * 100).toFixed(1)}%` : null,
    tolerance: tol === undefined || tol === null || tol === "" ? null : `±₹${String(tol)}`,
  };
}

const NEXT: Record<ReconciliationStatus, ReconciliationStatus[]> = {
  not_started: ["imported"],
  imported: ["matched", "exceptions"],
  matched: ["reviewed"],
  exceptions: ["reviewed"],
  reviewed: ["approved"],
  approved: [],
  discarded: [],
};

// Mirrors the server: only a reconciliation nobody has signed off can be discarded.
export const canDiscardRecon = (status: ReconciliationStatus): boolean => ["not_started", "imported", "matched", "exceptions"].includes(status);

export const nextReconStatuses = (status: ReconciliationStatus): ReconciliationStatus[] => NEXT[status] ?? [];

// Mirrors the server: any write role may move a reconciliation, approval needs admin or partner.
export function reconTransitionAllowed(role: PlanningRole | null, target: ReconciliationStatus): boolean {
  return target === "approved" ? canApproveEngagement(role) : canWriteAudit(role);
}

const AMOUNT_KEYS = ["total_amount", "invoice_value", "tds_amount", "tax_amount", "amount"];
const DATE_KEYS = ["invoice_date", "date", "posting_date", "txn_date", "transaction_date", "deduction_date", "deposit_date", "payment_date", "period"];
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

function numeric(value: unknown): number | null {
  if (value === null || value === undefined || value === "") return null;
  const n = Number(value);
  return Number.isFinite(n) ? n : null;
}

function findRow(r: Reconciliation, role: string, ids: readonly string[]): Record<string, unknown> | null {
  const rows = sourcesOf(r, role).flatMap((s) => s.rows ?? []);
  for (const id of ids) {
    const hit = rows.find((row) => row.row_id === id);
    if (hit) return hit;
  }
  return null;
}

function rowAmount(row: Record<string, unknown> | null): number | null {
  if (!row) return null;
  for (const key of AMOUNT_KEYS) {
    const n = numeric(row[key]);
    if (n !== null) return n;
  }
  return null;
}

const shortMonth = (ym: string | null): string | null => (ym && MONTHS[Number(ym.slice(5)) - 1] ? `${MONTHS[Number(ym.slice(5)) - 1]} ${ym.slice(0, 4)}` : null);

function rowMonth(row: Record<string, unknown> | null): string | null {
  if (!row) return null;
  for (const key of DATE_KEYS) {
    const month = shortMonth(dateMonth(row[key]));
    if (month) return month;
  }
  return null;
}

// The return the row was filed in: a GSTR-2B row names its period, and the financial year is on the file it came from.
function filingMonth(r: Reconciliation, row: Record<string, unknown> | null): string | null {
  if (!row?.return_period) return null;
  const file = sourcesOf(r, "statutory").find((s) => s.rows.includes(row));
  return shortMonth(returnMonth(str(row.return_period), str(file?.evidence_reference?.financial_year)));
}

function rowRef(row: Record<string, unknown> | null): string | null {
  if (!row) return null;
  const gstin = row.gstin ?? row.supplier_gstin ?? row.tan ?? row.pan;
  const doc = row.invoice_number ?? row.invoice_no ?? row.challan_number ?? row.reference ?? row.voucher;
  const parts = [gstin, doc].filter((v) => typeof v === "string" && v !== "") as string[];
  return parts.length ? parts.join(" · ") : null;
}

// The party, then the document as each file has it, so it can be found in both.
export interface GstReference {
  party: string | null;
  gstin: string | null;
  // One line for both files where they agree. party and gstin are set only where the books differ from those above.
  lines: Array<{ from: string; party: string | null; gstin: string | null; number: string | null; date: string | null }>;
}

export interface ExceptionRow {
  id: number;
  ref: string;
  // Null for the other kinds, and where neither file names a party or a document: ref is all there is.
  gst: GstReference | null;
  month: string | null;
  // The books ledger holding the compared figure, and the voucher in it with its posting date. Null when the row is not in the books.
  ledger: string | null;
  voucher: string | null;
  posted: string | null;
  inBooks: boolean;
  books: number | null;
  source: number | null;
  delta: number | null;
  reason: string;
  code: string;
  status: string;
  explained: boolean;
  explanation: string | null;
}

// The field each rule compares, where it is not the row's total: showing the total there reads as a zero difference.
const COMPARED_FIELDS: Record<string, string> = { TAXABLE_MISMATCH: "taxable_amount", TAX_MISMATCH: "tax_amount", BASE_MISMATCH: "base" };

// The invoice value sits in the party's ledger; taxable value and tax sit in their own.
const COMPARED_LEDGERS: Record<string, string> = { TAXABLE_MISMATCH: "taxable_ledger", TAX_MISMATCH: "tax_ledger" };

function gstReference(kind: string, srcRow: Record<string, unknown> | null, bookRow: Record<string, unknown> | null): GstReference | null {
  if (!kind.startsWith("gst")) return null;
  const side = (from: string, row: Record<string, unknown>) => {
    const text = (...names: string[]) => String(field(row, ...names) ?? "").trim() || null;
    return {
      from,
      party: text("suppliername", "supplier", "customername", "customer", "vendor"),
      // On a sales row the supplier is the company itself.
      gstin: text("gstin") ?? text(kind === "gstr1_sales" ? "customergstin" : "suppliergstin"),
      number: text("invoicenumber", "invoiceno") ?? text("reference"),
      date: dayMonthYear(field(row, "invoicedate")),
    };
  };
  const form = reconKindLabel(kind).split(" ")[0]; // "GSTR-2B purchases vs books"
  const sides = [srcRow && side(form, srcRow), bookRow && side("Books", bookRow)].filter((s) => s !== null);
  const party = sides.find((s) => s.party)?.party ?? null;
  const gstin = sides.find((s) => s.gstin)?.gstin ?? null;
  if (!party && !gstin && !sides.some((s) => s.number)) return null;
  const lines = sides.map((s) => ({ ...s, party: s.party && squash(s.party) !== squash(party ?? "") ? s.party : null, gstin: s.gstin !== gstin ? s.gstin : null }));
  const [first, books] = lines;
  const agree = books && !books.party && !books.gstin && first.number === books.number && first.date === books.date;
  return { party, gstin, lines: agree ? [{ ...first, from: `${form} and books` }] : lines };
}

// One exception for all the reverse charge purchases a GSTR-2B can never list; the Excel export names each.
function neverListedRow(r: Reconciliation, e: Reconciliation["exceptions"][number]): ExceptionRow {
  return {
    id: e.id,
    ref: `${e.book_row_ids.length} purchase${e.book_row_ids.length === 1 ? "" : "s"}`,
    gst: null,
    month: null,
    ledger: null,
    voucher: null,
    posted: null,
    inBooks: true,
    books: e.book_row_ids.reduce((sum, id) => sum + (rowAmount(findRow(r, "book", [id])) ?? 0), 0),
    source: null,
    delta: null,
    reason: e.rule_explanation || e.code,
    code: e.code,
    status: e.status,
    explained: e.status !== "open",
    explanation: e.explanation,
  };
}

export function exceptionRows(r: Reconciliation): ExceptionRow[] {
  return r.exceptions.map((e) => {
    const srcRow = findRow(r, "statutory", e.source_row_ids);
    const bookRow = findRow(r, "book", e.book_row_ids);
    // A bank BOOKS_ONLY item carries its signed books amount in source_amount; there is no bank side.
    const booksOnly = e.code === "BOOKS_ONLY";
    if (e.code === "NOT_IN_GSTR2B") return neverListedRow(r, e);
    const field = COMPARED_FIELDS[e.code];
    const books = booksOnly ? numeric(e.source_amount) : field ? numeric(bookRow?.[field]) : rowAmount(bookRow);
    // source_amount is the row's amount on its first exception only (0 on the rest, so totals add up): prefer the row itself.
    const source = booksOnly ? null : field ? numeric(srcRow?.[field]) : rowAmount(srcRow) ?? numeric(e.source_amount);
    return {
      id: e.id,
      ref: rowRef(bookRow) ?? rowRef(srcRow) ?? e.book_row_ids[0] ?? e.source_row_ids[0] ?? e.code,
      gst: gstReference(r.kind, srcRow, bookRow),
      month: filingMonth(r, srcRow) ?? rowMonth(bookRow) ?? rowMonth(srcRow),
      ledger: str(bookRow?.[COMPARED_LEDGERS[e.code]]) ?? str(bookRow?.supplier) ?? str(bookRow?.customer) ?? str(bookRow?.vendor),
      voucher: str(bookRow?.voucher_number),
      posted: dayMonthYear(bookRow?.posting_date),
      inBooks: bookRow !== null,
      books,
      source,
      delta: books !== null && source !== null ? books - source : null,
      reason: e.rule_explanation || e.code,
      code: e.code,
      status: e.status,
      explained: e.status !== "open",
      explanation: e.explanation,
    };
  });
}

export function exceptionReasonCounts(r: Reconciliation): Array<{ code: string; label: string; count: number }> {
  const map = new Map<string, { code: string; label: string; count: number }>();
  for (const e of r.exceptions) {
    const hit = map.get(e.code);
    if (hit) hit.count += 1;
    else map.set(e.code, { code: e.code, label: e.rule_explanation || e.code, count: 1 });
  }
  return [...map.values()];
}

// Bank reconciliation statement lines, from balance per books to the unexplained difference.
export function bankStatementLines(s: BankSummary): Array<{ label: string; value: string | null; total?: boolean }> {
  return [
    { label: `Balance as per books${s.ledger_name ? ` (${s.ledger_name})` : ""}`, value: s.book_closing_balance },
    { label: "Add: cheques issued, not yet presented", value: s.cheques_not_presented },
    { label: "Less: deposits not yet credited", value: s.deposits_not_credited },
    { label: "Add: credits in bank, not in books", value: s.bank_credits_not_in_books },
    { label: "Less: debits in bank, not in books", value: s.bank_debits_not_in_books },
    { label: "Expected balance as per bank", value: s.expected_bank_balance, total: true },
    { label: "Balance as per bank statement", value: s.statement_closing_balance },
    { label: "Unexplained difference", value: s.difference, total: true },
  ];
}

export function parseRowsJson(text: string): { ok: true; rows: Array<Record<string, unknown>> } | { ok: false; error: string } {
  if (!text.trim()) return { ok: true, rows: [] };
  let parsed: unknown;
  try {
    parsed = JSON.parse(text);
  } catch {
    return { ok: false, error: "Rows must be valid JSON." };
  }
  if (!Array.isArray(parsed)) return { ok: false, error: "Rows must be a JSON array of objects." };
  if (parsed.some((item) => item === null || typeof item !== "object" || Array.isArray(item))) return { ok: false, error: "Every row must be a JSON object." };
  return { ok: true, rows: parsed as Array<Record<string, unknown>> };
}

export function shortFingerprint(value: string | null): string {
  return value ? `${value.slice(0, 8)}…${value.slice(-4)}` : "—";
}
