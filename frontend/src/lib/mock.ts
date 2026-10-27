// Mock data for the CAPEX prototype. Everything is deterministic and static.

export const firm = {
  name: "Mehta Khetan & Associates",
  suffix: "Chartered Accountants",
  frn: "FRN 018742S",
  city: "Bengaluru",
};

export const entity = {
  name: "Arvind Precision Components Pvt Ltd",
  short: "Arvind Precision",
  cin: "U29253PN2014PTC151220",
  pan: "AAFCA4821K",
  gstin: "27AAFCA4821K1ZP",
  sector: "Manufacturing · Auto components",
  fy: "FY 2025-26",
  periodStart: "01 Apr 2025",
  periodEnd: "31 Mar 2026",
  materiality: 1250000,
  performanceMateriality: 937500,
  trivial: 62500,
  rulePacks: ["Core", "SA 550 / SA 570", "Manufacturing", "Forensic"],
  engagementId: "ENG-2026-014",
};

export const users = [
  { name: "CA Rohit Mehta", role: "Partner", initials: "RM", email: "rohit@mkassociates.in" },
  { name: "Priya Nair", role: "Manager", initials: "PN", email: "priya@mkassociates.in" },
  { name: "Aditya Nayak", role: "Preparer", initials: "AN", email: "aditya@mkassociates.in" },
  { name: "Yash Khetan", role: "Admin", initials: "YK", email: "yash@mkassociates.in" },
  { name: "Sunil Arvind", role: "Client", initials: "SA", email: "accounts@arvindprecision.in" },
];

export const currentUser = users[1];

export const datasetStatus = "READY_WITH_WARNINGS" as const;

export const importBatches = [
  {
    id: "IB-0412",
    source: "Tally XML",
    family: "TALLY",
    file: "ArvindPrecision_DayBook_FY2526.xml",
    coverage: "01 Apr 2025 → 31 Mar 2026",
    entries: 18432,
    lines: 41207,
    hash: "9f2c…b71e",
    fullHash: "9f2c4a1e0d7b5c3f8a6e2d9b4c1f7e3a5d8b2c6f0e4a9d1b7c3e5f8a2d6b9c71e",
    parser: "tally-xml v2.4.1",
    status: "VALIDATED",
    uploadedBy: "Aditya Nayak",
    at: "24 Sep 2026, 11:42",
    warnings: 3,
    errors: 0,
  },
  {
    id: "IB-0411",
    source: "Opening balance baseline",
    family: "BASELINE",
    file: "OB_Account_Level_01Apr2025.xlsx",
    coverage: "As at 01 Apr 2025",
    entries: 412,
    lines: 412,
    hash: "3e81…c04d",
    fullHash: "3e81a7c2f9d4b6e0a1c5d8f3b7e2a9c4d6f1b8e3a5c7d9f2b4e6a8c1d3f5b7c04d",
    parser: "baseline-xlsx v1.2.0",
    status: "VALIDATED",
    uploadedBy: "Aditya Nayak",
    at: "24 Sep 2026, 11:31",
    warnings: 0,
    errors: 0,
  },
  {
    id: "IB-0410",
    source: "Bank statement",
    family: "RECON_INPUT",
    file: "HDFC_50200012345678_FY2526.xlsx",
    coverage: "01 Apr 2025 → 31 Mar 2026",
    entries: 2914,
    lines: 2914,
    hash: "b04a…19f2",
    fullHash: "b04a2e8c1f6d3a9b5e7c0d2f4a8b6e1c3d5f7a9b0e2c4d6f8a1b3e5c7d9f019f2",
    parser: "bank-generic v1.0.3",
    status: "VALIDATED",
    uploadedBy: "Priya Nair",
    at: "23 Sep 2026, 17:05",
    warnings: 1,
    errors: 0,
  },
  {
    id: "IB-0409",
    source: "GSTR-2B",
    family: "RECON_INPUT",
    file: "GSTR2B_27AAFCA4821K1ZP_Apr25_Mar26.xlsx",
    coverage: "Apr 2025 → Mar 2026",
    entries: 1287,
    lines: 1287,
    hash: "7cd1…e8a3",
    fullHash: "7cd18b3e5f2a9c4d6e0b1f7a3c5d8e2b4f6a9c1d3e5b7f0a2c4d6e8b1f3a5ce8a3",
    parser: "gst-2b v1.1.0",
    status: "VALIDATED",
    uploadedBy: "Priya Nair",
    at: "23 Sep 2026, 16:48",
    warnings: 0,
    errors: 0,
  },
  {
    id: "IB-0402",
    source: "Fixed-format GL XLSX",
    family: "GL_XLSX",
    file: "GL_Export_Q1_old.xlsx",
    coverage: "01 Apr 2025 → 30 Jun 2025",
    entries: 4210,
    lines: 9731,
    hash: "1a9e…44c0",
    fullHash: "1a9e6c2d8f4b0a3e5c7d9f1b3a5e7c9d0f2b4a6c8e1d3f5a7b9c0e2d4f6a8b44c0",
    parser: "gl-xlsx v1.3.2",
    status: "SUPERSEDED",
    uploadedBy: "Aditya Nayak",
    at: "18 Sep 2026, 09:12",
    warnings: 2,
    errors: 1,
  },
];

export const readinessChecks = [
  { id: "FY_COVERAGE", label: "Financial-year coverage", detail: "12 of 12 months covered by TALLY family", state: "pass" },
  { id: "GAPS", label: "Missing periods or gaps", detail: "No gaps detected between 01 Apr 2025 and 31 Mar 2026", state: "pass" },
  { id: "OVERLAP", label: "Overlapping uploads", detail: "IB-0402 (GL XLSX, Q1) overlaps IB-0412 and is marked SUPERSEDED", state: "warn" },
  { id: "SOURCE_FAMILY", label: "Source-family conflicts", detail: "Effective family: TALLY. GL_XLSX excluded from scrutiny", state: "warn" },
  { id: "OB_BASELINE", label: "Account-level opening baseline", detail: "412 of 412 ledger accounts have opening checkpoints", state: "pass" },
  { id: "BALANCED_DOCS", label: "Balanced accounting documents", detail: "18,432 of 18,432 documents balance to zero", state: "pass" },
  { id: "DR_CR_SIGNS", label: "Debit / credit signs", detail: "All 41,207 lines carry valid Dr/Cr signs", state: "pass" },
  { id: "FOREIGN_RECORDS", label: "Foreign or inconsistent canonical records", detail: "0 lines reference unknown accounts", state: "pass" },
  { id: "DUPLICATE_UPLOADS", label: "Duplicate uploads", detail: "3 vouchers appear in both IB-0402 and IB-0412 (identical hash, ignored)", state: "warn" },
];

export type Finding = {
  id: string;
  rule: string;
  pack: "Core" | "Compliance" | "Manufacturing" | "Forensic";
  title: string;
  severity: "Critical" | "High" | "Medium" | "Low";
  amount: number;
  account: string;
  voucher: string;
  date: string;
  status: "open" | "assigned" | "investigating" | "client_query" | "resolved" | "accepted_risk" | "false_positive";
  assignee?: string;
  explanation: string;
  action: string;
  fingerprint: string;
};

export const findings: Finding[] = [
  {
    id: "F-0031",
    rule: "FOR-DUP-001",
    pack: "Forensic",
    title: "Exact duplicate vendor payment",
    severity: "Critical",
    amount: 1845000,
    account: "Sundry Creditors · Kirloskar Ferrous Ind.",
    voucher: "PMT/2025-26/1187, PMT/2025-26/1191",
    date: "14 Nov 2025",
    status: "investigating",
    assignee: "Aditya Nayak",
    explanation:
      "Two payment vouchers to the same party carry identical amount, narration and bank reference within 3 days. Both remain posted; no reversal found in the ledger.",
    action: "Obtain bank advice for both UTRs. If duplicate, confirm recovery or provision as at 31 Mar 2026.",
    fingerprint: "fp:4a1c…9e02",
  },
  {
    id: "F-0028",
    rule: "CORE-TB-003",
    pack: "Core",
    title: "Opening balance differs from prior-period closing",
    severity: "Critical",
    amount: 312450,
    account: "HDFC Bank CA · 50200012345678",
    voucher: "—",
    date: "01 Apr 2025",
    status: "client_query",
    assignee: "Priya Nair",
    explanation:
      "Baseline opening balance ₹48,12,450 Dr does not match FY 2024-25 audited closing ₹44,99,999.55 Dr. Difference ₹3,12,450.",
    action: "Request client to reconcile with signed FY25 financials. Post adjustment via opening JV or document the reason.",
    fingerprint: "fp:c72e…1b8d",
  },
  {
    id: "F-0027",
    rule: "CORE-NB-002",
    pack: "Core",
    title: "Debtor account with credit balance",
    severity: "High",
    amount: 486200,
    account: "Sundry Debtors · Tata AutoComp Systems",
    voucher: "RCP/2025-26/0921",
    date: "28 Feb 2026",
    status: "assigned",
    assignee: "Aditya Nayak",
    explanation: "Receipt of ₹4,86,200 recorded without a matching sales invoice; balance sits Cr at year end.",
    action: "Check if advance from customer. Reclassify to Advances from Customers if unadjusted at 31 Mar.",
    fingerprint: "fp:9d0f…6a41",
  },
  {
    id: "F-0026",
    rule: "FOR-PE-004",
    pack: "Forensic",
    title: "Period-end manual journal above materiality",
    severity: "High",
    amount: 2200000,
    account: "Consumption of Raw Material",
    voucher: "JV/2025-26/0388",
    date: "31 Mar 2026",
    status: "open",
    explanation:
      "Manual journal posted on the last day of the year reduces consumption by ₹22,00,000 with narration 'adjustment'. No supporting stock statement linked.",
    action: "Obtain physical stock verification report and reconcile to closing WIP.",
    fingerprint: "fp:e11a…7c55",
  },
  {
    id: "F-0025",
    rule: "SA570-WC-001",
    pack: "Compliance",
    title: "Negative working capital indicator (SA 570)",
    severity: "High",
    amount: 6120000,
    account: "Current assets vs current liabilities",
    voucher: "—",
    date: "31 Mar 2026",
    status: "open",
    explanation: "Current liabilities exceed current assets by ₹61.2L at year end. Indicator for going-concern assessment.",
    action: "Obtain management's cash-flow forecast and bank sanction letters for the next 12 months.",
    fingerprint: "fp:2b6d…0e93",
  },
  {
    id: "F-0024",
    rule: "SA550-RP-002",
    pack: "Compliance",
    title: "Related-party transaction not in disclosed list",
    severity: "Medium",
    amount: 940000,
    account: "Rent Paid · Arvind Estates LLP",
    voucher: "12 vouchers",
    date: "Monthly",
    status: "resolved",
    assignee: "Priya Nair",
    explanation: "Arvind Estates LLP shares a director with the entity but is absent from the AS 18 / Ind AS 24 list provided.",
    action: "Add to related-party schedule; obtain arm's-length justification.",
    fingerprint: "fp:77ac…d3f0",
  },
  {
    id: "F-0022",
    rule: "FOR-RV-003",
    pack: "Forensic",
    title: "Round-value cash payments cluster",
    severity: "Medium",
    amount: 780000,
    account: "Cash in Hand",
    voucher: "39 vouchers",
    date: "Jul → Sep 2025",
    status: "accepted_risk",
    assignee: "CA Rohit Mehta",
    explanation: "39 cash payments of exactly ₹20,000 each to 'Site Expenses' within one quarter.",
    action: "Partner accepted: documented site imprest policy on file (EV-0107).",
    fingerprint: "fp:5f38…a2c7",
  },
  {
    id: "F-0021",
    rule: "CORE-SUS-001",
    pack: "Core",
    title: "Suspense account carries year-end balance",
    severity: "Medium",
    amount: 58300,
    account: "Suspense A/c",
    voucher: "—",
    date: "31 Mar 2026",
    status: "open",
    explanation: "Suspense balance ₹58,300 Dr at year end. Below materiality but above trivial threshold.",
    action: "Obtain breakup and clear to correct heads before finalisation.",
    fingerprint: "fp:8e90…44b1",
  },
  {
    id: "F-0019",
    rule: "MFG-YLD-002",
    pack: "Manufacturing",
    title: "Yield variance beyond tolerance",
    severity: "Medium",
    amount: 1130000,
    account: "Raw material vs finished goods",
    voucher: "—",
    date: "Q3 FY26",
    status: "assigned",
    assignee: "Aditya Nayak",
    explanation: "Input-output ratio dropped to 81.2% in Q3 against 12-month mean of 88.6% (tolerance ±4%).",
    action: "Obtain production reports and scrap sale records for Oct–Dec 2025.",
    fingerprint: "fp:1c4b…e6d8",
  },
  {
    id: "F-0017",
    rule: "FOR-WKD-006",
    pack: "Forensic",
    title: "Weekend / holiday postings",
    severity: "Low",
    amount: 214000,
    account: "Various",
    voucher: "17 vouchers",
    date: "Various",
    status: "false_positive",
    assignee: "Priya Nair",
    explanation: "17 vouchers dated on Sundays. Client factory runs 7 days; entries are system-generated from GRN.",
    action: "Marked false positive; rationale stored.",
    fingerprint: "fp:b3d7…f019",
  },
  {
    id: "F-0016",
    rule: "CORE-TDS-001",
    pack: "Core",
    title: "TDS liability indicator on professional fees",
    severity: "Low",
    amount: 42000,
    account: "Professional Fees · Deshpande & Co.",
    voucher: "PMT/2025-26/0644",
    date: "09 Aug 2025",
    status: "open",
    explanation: "Payment ₹4,20,000 to a professional without a corresponding TDS 194J entry in the same month.",
    action: "Verify Form 26Q for Q2; check if deducted in a later voucher.",
    fingerprint: "fp:d2a5…71c3",
  },
  {
    id: "F-0014",
    rule: "FOR-NAR-009",
    pack: "Forensic",
    title: "Missing narration on high-value journals",
    severity: "Low",
    amount: 3960000,
    account: "Various",
    voucher: "23 vouchers",
    date: "Various",
    status: "open",
    explanation: "23 journal vouchers above ₹1,00,000 have empty narration fields.",
    action: "Request narration backfill or supporting documents from client.",
    fingerprint: "fp:6e2f…c8a0",
  },
];

export const journalLines = [
  { ledger: "Kirloskar Ferrous Industries Ltd", dr: 1845000, cr: 0 },
  { ledger: "HDFC Bank CA · 50200012345678", dr: 0, cr: 1845000 },
];
export const journalLines2 = [
  { ledger: "Kirloskar Ferrous Industries Ltd", dr: 1845000, cr: 0 },
  { ledger: "HDFC Bank CA · 50200012345678", dr: 0, cr: 1845000 },
];

export type Evidence = {
  id: string;
  title: string;
  type: string;
  linked: string;
  status: "requested" | "uploaded" | "under_review" | "accepted" | "rejected" | "resubmitted";
  version: number;
  hash: string;
  by: string;
  at: string;
  size?: string;
};

export const evidence: Evidence[] = [
  { id: "EV-0121", title: "Bank advice UTR HDFCR52025111412345", type: "PDF", linked: "F-0031", status: "under_review", version: 1, hash: "a8f1…3c9e", by: "Sunil Arvind", at: "26 Sep 2026", size: "184 KB" },
  { id: "EV-0120", title: "Bank advice UTR HDFCR52025111798211", type: "PDF", linked: "F-0031", status: "requested", version: 0, hash: "—", by: "Aditya Nayak", at: "25 Sep 2026" },
  { id: "EV-0119", title: "Signed FY 2024-25 financial statements", type: "PDF", linked: "F-0028", status: "rejected", version: 1, hash: "5c02…e7a4", by: "Sunil Arvind", at: "24 Sep 2026", size: "2.1 MB" },
  { id: "EV-0118", title: "Physical stock verification report · 31 Mar 2026", type: "XLSX", linked: "F-0026", status: "requested", version: 0, hash: "—", by: "Priya Nair", at: "24 Sep 2026" },
  { id: "EV-0117", title: "Management cash-flow forecast FY 2026-27", type: "XLSX", linked: "F-0025", status: "uploaded", version: 1, hash: "d94b…10f7", by: "Sunil Arvind", at: "26 Sep 2026", size: "96 KB" },
  { id: "EV-0116", title: "Rent agreement · Arvind Estates LLP", type: "PDF", linked: "F-0024", status: "accepted", version: 2, hash: "e3c8…b52a", by: "Sunil Arvind", at: "22 Sep 2026", size: "1.4 MB" },
  { id: "EV-0107", title: "Site imprest policy (board approved)", type: "PDF", linked: "F-0022", status: "accepted", version: 1, hash: "0b7e…9d13", by: "Sunil Arvind", at: "19 Sep 2026", size: "412 KB" },
  { id: "EV-0104", title: "Production and scrap reports Oct–Dec 2025", type: "XLSX", linked: "F-0019", status: "resubmitted", version: 2, hash: "f61a…c0e8", by: "Sunil Arvind", at: "25 Sep 2026", size: "730 KB" },
];

export type Recon = {
  id: string;
  name: string;
  books: number;
  source: number;
  matched: number;
  exceptions: number;
  status: "not_started" | "imported" | "matched" | "exceptions" | "reviewed" | "approved";
  input: string;
};

export const recons: Recon[] = [
  { id: "RC-01", name: "GSTR-2B purchases vs books", books: 1312, source: 1287, matched: 1241, exceptions: 71, status: "exceptions", input: "IB-0409" },
  { id: "RC-02", name: "GSTR-1 sales vs books", books: 2044, source: 2044, matched: 2039, exceptions: 5, status: "reviewed", input: "IB-0408" },
  { id: "RC-03", name: "GSTR-3B vs books", books: 12, source: 12, matched: 11, exceptions: 1, status: "exceptions", input: "IB-0407" },
  { id: "RC-04", name: "TDS · Form 26Q vs books", books: 486, source: 479, matched: 471, exceptions: 15, status: "matched", input: "IB-0406" },
  { id: "RC-05", name: "PF challans vs books", books: 12, source: 12, matched: 12, exceptions: 0, status: "approved", input: "IB-0405" },
  { id: "RC-06", name: "PT challans vs books", books: 12, source: 12, matched: 12, exceptions: 0, status: "approved", input: "IB-0404" },
  { id: "RC-07", name: "ESI challans vs books", books: 12, source: 11, matched: 11, exceptions: 1, status: "exceptions", input: "IB-0403" },
  { id: "RC-08", name: "Bank · HDFC CA 5678", books: 2891, source: 2914, matched: 2872, exceptions: 42, status: "exceptions", input: "IB-0410" },
  { id: "RC-09", name: "Bank · SBI CC 0912", books: 0, source: 0, matched: 0, exceptions: 0, status: "not_started", input: "—" },
];

export const reconExceptions = [
  { ref: "27AABCK1234F1Z5 · INV-8821", books: 236000, source: 0, reason: "In books, not in 2B", month: "Jan 2026", tolerance: "—" },
  { ref: "27AACCT5678G1Z2 · TI/1194", books: 118000, source: 118000, reason: "GSTIN mismatch", month: "Nov 2025", tolerance: "—" },
  { ref: "27AAECR9012H1Z9 · 2025/443", books: 0, source: 54200, reason: "In 2B, not in books", month: "Dec 2025", tolerance: "—" },
  { ref: "24AAACS3344K1ZL · S/0711", books: 91500, source: 91520, reason: "Tax value diff ₹20", month: "Aug 2025", tolerance: "±₹10" },
  { ref: "27AAFCB7788M1Z0 · KF/2251", books: 1845000, source: 1845000, reason: "Duplicate in books (F-0031)", month: "Nov 2025", tolerance: "—" },
  { ref: "27AABCM4455N1Z3 · MX-0093", books: 67000, source: 67000, reason: "Date outside period (Apr 2026)", month: "Mar 2026", tolerance: "—" },
];

export type Workpaper = {
  id: string;
  code: string;
  category: string;
  title: string;
  status: "draft" | "prepared" | "manager_review" | "partner_review" | "approved" | "issued" | "locked";
  owner: string;
  version: number;
  updated: string;
};

export const workpapers: Workpaper[] = [
  { id: "WP-01", code: "A-1", category: "Planning", title: "Engagement planning memorandum", status: "locked", owner: "Priya Nair", version: 2, updated: "12 Sep 2026" },
  { id: "WP-02", code: "A-2", category: "Risk assessment", title: "Risk assessment and response matrix", status: "approved", owner: "Priya Nair", version: 1, updated: "14 Sep 2026" },
  { id: "WP-03", code: "A-3", category: "Materiality", title: "Materiality computation", status: "approved", owner: "Priya Nair", version: 1, updated: "14 Sep 2026" },
  { id: "WP-04", code: "A-4", category: "Sampling", title: "Sampling plan and selections", status: "partner_review", owner: "Aditya Nayak", version: 1, updated: "25 Sep 2026" },
  { id: "WP-05", code: "B-1", category: "Schedule III", title: "Schedule III balance-sheet mapping", status: "manager_review", owner: "Aditya Nayak", version: 3, updated: "27 Sep 2026" },
  { id: "WP-06", code: "B-2", category: "Lead schedules", title: "Lead schedules · all heads", status: "prepared", owner: "Aditya Nayak", version: 1, updated: "27 Sep 2026" },
  { id: "WP-07", code: "B-3", category: "Roll-forwards", title: "Fixed asset roll-forward", status: "prepared", owner: "Aditya Nayak", version: 1, updated: "26 Sep 2026" },
  { id: "WP-08", code: "B-4", category: "Ageing", title: "Receivables and payables ageing", status: "manager_review", owner: "Aditya Nayak", version: 2, updated: "27 Sep 2026" },
  { id: "WP-09", code: "C-1", category: "Bank reconciliation", title: "Bank reconciliation · HDFC CA", status: "draft", owner: "Aditya Nayak", version: 1, updated: "28 Sep 2026" },
  { id: "WP-10", code: "C-2", category: "Related parties", title: "Related-party schedule (SA 550)", status: "partner_review", owner: "Priya Nair", version: 2, updated: "26 Sep 2026" },
  { id: "WP-11", code: "C-3", category: "Loans and advances", title: "Loans and advances verification", status: "draft", owner: "Aditya Nayak", version: 1, updated: "28 Sep 2026" },
  { id: "WP-12", code: "D-1", category: "Findings summary", title: "Findings summary for partner", status: "manager_review", owner: "Priya Nair", version: 4, updated: "28 Sep 2026" },
  { id: "WP-13", code: "D-2", category: "Exception register", title: "Exception register (all packs)", status: "prepared", owner: "System", version: 6, updated: "28 Sep 2026" },
  { id: "WP-14", code: "E-1", category: "GST / TDS", title: "GST 2B / 3B reconciliation workpaper", status: "draft", owner: "Priya Nair", version: 1, updated: "27 Sep 2026" },
  { id: "WP-15", code: "F-1", category: "Evidence index", title: "Evidence index", status: "prepared", owner: "System", version: 9, updated: "28 Sep 2026" },
  { id: "WP-16", code: "F-2", category: "Audit trail", title: "Audit activity trail", status: "prepared", owner: "System", version: 12, updated: "28 Sep 2026" },
];

export const scheduleIII = [
  { head: "Property, plant and equipment", cy: 184200000, py: 172400000, mapped: 100 },
  { head: "Inventories", cy: 96300000, py: 88100000, mapped: 100 },
  { head: "Trade receivables", cy: 71800000, py: 64200000, mapped: 100 },
  { head: "Cash and cash equivalents", cy: 4812450, py: 4499999, mapped: 100 },
  { head: "Other current assets", cy: 12400000, py: 9900000, mapped: 92 },
  { head: "Equity share capital", cy: 50000000, py: 50000000, mapped: 100 },
  { head: "Other equity", cy: 88600000, py: 79300000, mapped: 100 },
  { head: "Long-term borrowings", cy: 62000000, py: 71000000, mapped: 100 },
  { head: "Trade payables", cy: 84900000, py: 62800000, mapped: 100 },
  { head: "Short-term borrowings", cy: 61300000, py: 48000000, mapped: 100 },
  { head: "Other current liabilities", cy: 22700000, py: 18500000, mapped: 88 },
];

export const ageingReceivables = [
  { bucket: "0–30", amount: 38200000 },
  { bucket: "31–60", amount: 16400000 },
  { bucket: "61–90", amount: 8100000 },
  { bucket: "91–180", amount: 5600000 },
  { bucket: "181–365", amount: 2300000 },
  { bucket: "> 365", amount: 1200000 },
];

export const monthlyTrend = [
  { m: "Apr", rev: 41.2, exp: 36.8 },
  { m: "May", rev: 43.5, exp: 38.1 },
  { m: "Jun", rev: 39.8, exp: 36.2 },
  { m: "Jul", rev: 46.1, exp: 40.4 },
  { m: "Aug", rev: 47.9, exp: 41.0 },
  { m: "Sep", rev: 44.3, exp: 39.7 },
  { m: "Oct", rev: 52.6, exp: 45.2 },
  { m: "Nov", rev: 49.0, exp: 47.8 },
  { m: "Dec", rev: 50.2, exp: 44.9 },
  { m: "Jan", rev: 45.7, exp: 40.3 },
  { m: "Feb", rev: 44.1, exp: 39.5 },
  { m: "Mar", rev: 58.4, exp: 43.1 },
];

export const reviewPoints = [
  { id: "RP-14", raised: "CA Rohit Mehta", to: "Priya Nair", text: "F-0028 opening difference must be cleared or disclosed before pack. Not accepting as warning.", on: "WP-12 · Findings summary", status: "open", at: "27 Sep" },
  { id: "RP-13", raised: "Priya Nair", to: "Aditya Nayak", text: "Sampling plan: add 5 more items from Nov 2025 payments given F-0031.", on: "WP-04 · Sampling", status: "open", at: "26 Sep" },
  { id: "RP-12", raised: "CA Rohit Mehta", to: "Priya Nair", text: "SA 570 memo needed; forecast uploaded but not reviewed.", on: "F-0025", status: "open", at: "26 Sep" },
  { id: "RP-11", raised: "Priya Nair", to: "Aditya Nayak", text: "Schedule III: 'Other current assets' 8% unmapped. Map or explain.", on: "WP-05 · Schedule III", status: "cleared", at: "25 Sep" },
  { id: "RP-10", raised: "Priya Nair", to: "Aditya Nayak", text: "Round-value cash: link EV-0107 to the finding.", on: "F-0022", status: "cleared", at: "22 Sep" },
];

export const controls = [
  { area: "Revenue", control: "Sales invoice sequence and cut-off", tested: 40, exceptions: 0, conclusion: "Operating effectively" },
  { area: "Purchases", control: "3-way match (PO · GRN · invoice)", tested: 40, exceptions: 3, conclusion: "Deficiency noted" },
  { area: "Payments", control: "Dual authorisation above ₹5L", tested: 25, exceptions: 2, conclusion: "Deficiency noted (F-0031)" },
  { area: "Payroll", control: "Monthly headcount reconciliation", tested: 12, exceptions: 0, conclusion: "Operating effectively" },
  { area: "Inventory", control: "Quarterly physical count", tested: 4, exceptions: 1, conclusion: "Q4 count report pending (EV-0118)" },
];

export const activity = [
  { who: "Priya Nair", what: "moved F-0028 to client_query", at: "28 Sep, 10:12" },
  { who: "System", what: "scrutiny run #7 completed · 12 findings · 9 retained status via fingerprint", at: "28 Sep, 09:58" },
  { who: "Sunil Arvind", what: "uploaded EV-0121 (v1) · sha256 a8f1…3c9e", at: "26 Sep, 18:40" },
  { who: "CA Rohit Mehta", what: "raised review point RP-14 on WP-12", at: "27 Sep, 21:35" },
  { who: "Aditya Nayak", what: "prepared WP-05 (v3) Schedule III mapping", at: "27 Sep, 16:02" },
  { who: "CA Rohit Mehta", what: "accepted risk on F-0022 with EV-0107", at: "22 Sep, 22:14" },
];

export const inr = (n: number) => {
  const neg = n < 0;
  const s = Math.abs(n).toFixed(0);
  const last3 = s.slice(-3);
  const rest = s.slice(0, -3);
  const grouped = rest.replace(/\B(?=(\d{2})+(?!\d))/g, ",");
  return (neg ? "-" : "") + "₹" + (rest ? grouped + "," : "") + last3;
};

export const lakh = (n: number) => `₹${(n / 100000).toFixed(n >= 10000000 ? 0 : 1)}L`;
export const crore = (n: number) => `₹${(n / 10000000).toFixed(2)} Cr`;
