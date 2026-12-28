// Types and pure helpers for the PF & ESI page (backend: app/routers/payroll.py).

export type PayrollScheme = "pf" | "esi";

export type PayrollRulePack = {
  pack: string;
  version: string;
  law: string;
  effective_from: string;
  effective_to: string;
  approved_by: string | null;
  signed_off: boolean;
  sha256: string;
};

export type PayrollSource = {
  id: number;
  scheme: PayrollScheme | "payroll";
  kind: "register" | "return" | "challan";
  original_filename: string;
  content_sha256: string;
  row_count: number;
  rows: Array<Record<string, unknown>>;
  meta: { wage_month?: string };
  created_at: string;
};

export type PayrollLedger = {
  ledger_account_id: number;
  name: string;
  group_name: string | null;
  role: "pf_payable" | "esi_payable" | "pf_expense" | "esi_expense" | "salary" | "none";
  mapping_source: "user" | "name" | null; // null: found by a search, not a payroll ledger yet
  mapping_rationale: string | null;
};

export type PayrollExceptionState = "open" | "reviewed" | "resolved" | "accepted";

export type PayrollException = {
  id: number;
  code: string;
  owner: string;
  employee_id: string | null;
  employee_name: string | null;
  uan: string | null; // PF UAN or ESI IP number
  period: string | null;
  amount: string;
  interest: string;
  damages: string;
  explanation: string;
  state: PayrollExceptionState;
  rationale: string | null;
};

export type PayrollGate = { key: string; label: string; passed: boolean; status: "passed" | "waived" | "failed"; detail: string };

export type PayrollLiability = {
  month: string;
  employees: number;
  ceiling: string;
  employee_share: string;
  employer_share: string;
  due_total: string;
  deposited: string; // contributions only: for PF, A/c 1 and A/c 10
  // PF challan accounts; `deposited` is null when a challan listing gives only totals. Missing on runs stored before the split.
  accounts?: Array<{ accounts: string[]; due: string; deposited: string | null; short?: boolean }>;
  due_date: string;
  paid_on: string | null;
  has_return: boolean;
  source?: "return" | "register" | "books" | "challan"; // where the dues come from; missing on older runs
  employee_share_estimated?: boolean;
};

/** One month (or the year, "Total") of the payroll as the imported books show it. */
export type PayrollBooksRow = {
  month: string;
  salary: string;
  credited: string;
  employee_share: string;
  employer_share: string;
  estimated: boolean;
  paid: string;
  challans: string;
};

export type PayrollBooks = {
  ledgers: string[];
  closing_payable: string | null;
  expected_payable: string | null;
  // Missing on runs stored before the payroll was built from the books.
  basis?: "vouchers" | "trial_balance";
  challans_checked?: boolean;
  months?: PayrollBooksRow[];
  total?: PayrollBooksRow | null;
};

export type PayrollRun = {
  id: number;
  scheme: PayrollScheme;
  pack: { id: string; version: string; sha256: string; signed_off: boolean };
  config: { as_of: string; period_start: string; period_end: string };
  summary: {
    months: number;
    employees: number;
    employee_share: string;
    employer_share: string;
    deposited: string;
    interest: string;
    damages_estimate: string;
    disallowed_employee_share: string;
    exception_counts: Record<string, number>;
    books?: PayrollBooks | null;
    has_register?: boolean;
  };
  gates: PayrollGate[];
  reconciled: boolean;
  created_at: string;
  liabilities?: PayrollLiability[];
  exceptions?: PayrollException[];
};

export type PayrollTaxSchedule = {
  law: string;
  employee_form: string;
  employee_section: string;
  employer_form: string;
  employer_section: string;
  employee: Array<{ fund: string; scheme: PayrollScheme; month: string; sum_received: string; due_date: string; amount_paid: string; date_of_payment: string | null; disallowed: string }>;
  employer: Array<{ fund: string; scheme: PayrollScheme; month: string; employer_share: string; test_date: string; date_of_payment: string | null; disallowed: string }>;
  totals: Array<{ fund: string; employee_disallowed: string; employer_disallowed: string }>;
  notes: string[];
  runs: Partial<Record<PayrollScheme, number>>;
};

export const SCHEME_LABELS: Record<PayrollScheme, { name: string; returnName: string; member: string; challanHint: string }> = {
  pf: { name: "PF", returnName: "ECR", member: "UAN", challanHint: "EPFO payment receipts and challans (PDF), or a listing (CSV, XLSX) with wage month, TRRN, payment date, total, and the A/c 1, 2, 10, 21 and 22 amounts." },
  esi: { name: "ESI", returnName: "ESI contribution file", member: "IP number", challanHint: "ESIC challans (PDF), or a listing (CSV, XLSX) with wage month, challan number, challan date and amount." },
};

/** What each PF challan account received against what was due; empty for ESI and for runs stored before the split. */
export function accountLines(row: Pick<PayrollLiability, "accounts">, format: (value: number) => string): Array<{ label: string; text: string; short: boolean }> {
  return (row.accounts ?? []).map(({ accounts, due, deposited, short }) => ({
    label: `A/c ${accounts.join(" and ")}`,
    text: deposited === null ? `${format(Number(due))} due` : `${format(Number(deposited))} of ${format(Number(due))}`,
    short: short ?? false,
  }));
}

export const PAYROLL_CODE_LABELS: Record<string, string> = {
  NOT_ENROLLED: "Not enrolled",
  UNDER_DEDUCTED: "Under-deducted",
  WAGE_50PCT_ADDBACK: "50% wage rule",
  NO_RETURN: "No return loaded",
  NOT_IN_RETURN: "Missing from return",
  RETURN_VS_REGISTER: "Return ≠ register",
  NOT_DEPOSITED: "Not deposited",
  LATE_DEPOSIT: "Late deposit",
  BOOKS_VS_RETURN: "Books ≠ return",
  BOOKS_VS_CHALLANS: "Books ≠ challans",
  EXCESS_DEPOSIT: "Challan above dues",
  BOOKS_EMPLOYER_COST: "Employer cost ≠ return",
  NO_PAYABLE_LEDGER: "No payable ledger",
  YEAR_END_PAYABLE: "Year-end payable",
};

export const payrollCodeLabel = (code: string) => PAYROLL_CODE_LABELS[code] ?? code;

// Money arrives as decimal strings so it never passes through float on the server.
export const money = (value: string | null | undefined) => Number(value ?? 0);

export function exceptionTotals(exceptions: PayrollException[]) {
  const open = exceptions.filter((e) => e.state === "open");
  return {
    open: open.length,
    openAmount: open.reduce((sum, e) => sum + money(e.amount), 0),
    interest: exceptions.reduce((sum, e) => sum + money(e.interest), 0),
    damages: exceptions.reduce((sum, e) => sum + money(e.damages), 0),
  };
}

// The pack whose year holds the engagement's period start, for this scheme.
export const packFor = (packs: PayrollRulePack[], scheme: PayrollScheme, periodStart: string) =>
  packs.find((p) => p.pack === scheme && p.effective_from <= periodStart && periodStart <= p.effective_to) ?? null;

// The register is shared by both schemes; a scheme's sources list carries it plus its own returns and challans.
export function splitSources(sources: PayrollSource[]) {
  return {
    register: sources.filter((s) => s.kind === "register"),
    returns: sources.filter((s) => s.kind === "return").sort((a, b) => (a.meta.wage_month ?? "").localeCompare(b.meta.wage_month ?? "")),
    challans: sources.filter((s) => s.kind === "challan"),
  };
}

// Wage months in the register that have no return loaded yet.
export function monthsWithoutReturn(sources: PayrollSource[]) {
  const { register, returns } = splitSources(sources);
  const months = new Set(register.flatMap((s) => s.rows.map((r) => String(r.month ?? ""))).filter(Boolean));
  for (const s of returns) if (s.meta.wage_month) months.delete(s.meta.wage_month);
  return [...months].sort();
}

/** The books' rows for the page: each month, then the total. A trial balance has only the total. */
export const booksRows = (books: PayrollBooks | null | undefined): PayrollBooksRow[] => [...(books?.months ?? []), ...(books?.total ? [books.total] : [])];

export const gatePill = (status: PayrollGate["status"]) => ({ passed: "pass", waived: "warn", failed: "fail" })[status];
