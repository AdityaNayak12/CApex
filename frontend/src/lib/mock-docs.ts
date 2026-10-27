// Module 11 · Documents vs Trial Balance. Deterministic and static.

export type DocStatus = "Verified" | "Pending" | "Discrepancy";

export type SupportDoc = {
  id: string;
  name: string;
  type: string;
  status: DocStatus;
  docBalance?: number;
  /** books figure this document ties to when it covers only part of the head */
  booksBalance?: number;
  file?: string;
  received?: string;
  note?: string;
};

export type TbHead = {
  id: string;
  head: string;
  group: "Assets" | "Liabilities" | "Income" | "Expenses";
  ledgerBalance: number;
  docs: SupportDoc[];
};

export const tbHeads: TbHead[] = [
  {
    id: "TB-01",
    head: "Cash & bank balances",
    group: "Assets",
    ledgerBalance: 18461200,
    docs: [
      { id: "D-01", name: "HDFC Bank CC a/c 50200012345678 · statement Mar 2026", type: "Bank statement", status: "Verified", docBalance: 14210400, booksBalance: 14210400, file: "HDFC_CC_Mar26.pdf", received: "12 Sep 2026" },
      { id: "D-02", name: "HDFC Bank balance confirmation as at 31 Mar 2026", type: "Bank confirmation", status: "Verified", docBalance: 14210400, booksBalance: 14210400, file: "HDFC_Confirmation_310326.pdf", received: "14 Sep 2026" },
      { id: "D-03", name: "ICICI Bank current a/c 002105011122 · statement", type: "Bank statement", status: "Discrepancy", docBalance: 4198600, booksBalance: 4250800, file: "ICICI_CA_Mar26.pdf", received: "12 Sep 2026", note: "Books ₹42,50,800 vs statement ₹41,98,600 · 3 cheques issued not presented (₹52,200) · BRS needed" },
      { id: "D-04", name: "Cash count certificate · 31 Mar 2026", type: "Certificate", status: "Pending", note: "Requested from client 20 Sep 2026" },
    ],
  },
  {
    id: "TB-02",
    head: "Trade receivables",
    group: "Assets",
    ledgerBalance: 96420000,
    docs: [
      { id: "D-05", name: "Debtor ageing · 31 Mar 2026", type: "Ageing", status: "Verified", docBalance: 96420000, file: "Debtors_Ageing_310326.xlsx", received: "10 Sep 2026" },
      { id: "D-06", name: "Balance confirmations · top 10 debtors (82% coverage)", type: "Debtor confirmation", status: "Discrepancy", docBalance: 78240000, booksBalance: 78980000, received: "22 Sep 2026", note: "Tata Motors confirms ₹2,41,20,000 vs books ₹2,48,60,000 · ₹7,40,000 debit note not accepted" },
      { id: "D-07", name: "Subsequent receipts · Apr to Jun 2026", type: "Bank statement", status: "Verified", file: "HDFC_CC_Apr-Jun26.pdf", received: "18 Sep 2026" },
    ],
  },
  {
    id: "TB-03",
    head: "Inventories",
    group: "Assets",
    ledgerBalance: 61850000,
    docs: [
      { id: "D-08", name: "Stock statement submitted to HDFC Bank · Mar 2026", type: "Stock statement", status: "Discrepancy", docBalance: 64120000, file: "Stock_Stmt_Mar26.pdf", received: "12 Sep 2026", note: "Bank stock statement ₹6,41,20,000 vs books ₹6,18,50,000 · ₹22,70,000 higher · obtain reconciliation" },
      { id: "D-09", name: "Physical verification report · 31 Mar 2026", type: "PV report", status: "Verified", docBalance: 61850000, file: "PV_Report_310326.pdf", received: "15 Sep 2026" },
      { id: "D-10", name: "Valuation working · FIFO / weighted average", type: "Working", status: "Pending", note: "Client to share cost sheets for WIP" },
    ],
  },
  {
    id: "TB-04",
    head: "Property, plant & equipment",
    group: "Assets",
    ledgerBalance: 142300000,
    docs: [
      { id: "D-11", name: "Fixed asset register · FY 2025-26", type: "FAR", status: "Verified", docBalance: 142300000, file: "FAR_FY26.xlsx", received: "08 Sep 2026" },
      { id: "D-12", name: "Additions invoices · > ₹5L (11 items)", type: "Invoices", status: "Verified", file: "PPE_Additions_FY26.zip", received: "08 Sep 2026" },
      { id: "D-13", name: "Title deeds · Plot D-41 MIDC Chakan", type: "Title deed", status: "Pending", note: "Original with HDFC Bank (mortgage) · obtain bank confirmation of custody" },
    ],
  },
  {
    id: "TB-05",
    head: "Borrowings · term loan & CC",
    group: "Liabilities",
    ledgerBalance: 88400000,
    docs: [
      { id: "D-14", name: "Bajaj Finance term loan statement · 31 Mar 2026", type: "Loan statement", status: "Verified", docBalance: 46200000, booksBalance: 46200000, file: "BFL_TL_Mar26.pdf", received: "11 Sep 2026" },
      { id: "D-15", name: "HDFC Bank CC outstanding · 31 Mar 2026", type: "Bank confirmation", status: "Verified", docBalance: 42200000, booksBalance: 42200000, file: "HDFC_Confirmation_310326.pdf", received: "14 Sep 2026" },
      { id: "D-16", name: "Sanction letters & covenant compliance", type: "Sanction letter", status: "Verified", file: "Sanction_Letters.pdf", received: "11 Sep 2026" },
    ],
  },
  {
    id: "TB-06",
    head: "Trade payables",
    group: "Liabilities",
    ledgerBalance: 72180000,
    docs: [
      { id: "D-17", name: "Creditor ageing · 31 Mar 2026", type: "Ageing", status: "Verified", docBalance: 72180000, file: "Creditors_Ageing_310326.xlsx", received: "10 Sep 2026" },
      { id: "D-18", name: "Balance confirmations · top 15 creditors", type: "Creditor confirmation", status: "Pending", note: "9 of 15 received · Kirloskar Ferrous, SKF outstanding" },
      { id: "D-19", name: "MSME classification · Udyam certificates", type: "Certificate", status: "Discrepancy", note: "3 vendors flagged MSME in ledger but no Udyam on file · Sec 43B(h) exposure ₹18,40,000" },
    ],
  },
  {
    id: "TB-07",
    head: "Statutory dues · GST, TDS, PF, ESIC",
    group: "Liabilities",
    ledgerBalance: 3461200,
    docs: [
      { id: "D-20", name: "GSTR-3B · Mar 2026 with payment challan", type: "GST return", status: "Verified", docBalance: 1842000, booksBalance: 1842000, file: "GSTR3B_Mar26.pdf", received: "09 Sep 2026" },
      { id: "D-21", name: "TDS challan · Mar 2026 (26Q/24Q)", type: "TDS return", status: "Discrepancy", docBalance: 588400, booksBalance: 618400, file: "TDS_Challan_Mar26.pdf", received: "09 Sep 2026", note: "Books TDS payable ₹6,18,400 vs challan ₹5,88,400 · ₹30,000 unpaid · see M10" },
      { id: "D-22", name: "PF ECR · Mar 2026", type: "PF return", status: "Verified", docBalance: 684000, booksBalance: 684000, file: "ECR_Mar26.pdf", received: "09 Sep 2026" },
      { id: "D-23", name: "ESIC challan · Mar 2026", type: "ESI return", status: "Verified", docBalance: 43520, booksBalance: 43520, file: "ESIC_Mar26.pdf", received: "09 Sep 2026" },
    ],
  },
  {
    id: "TB-08",
    head: "Revenue from operations",
    group: "Income",
    ledgerBalance: 562840000,
    docs: [
      { id: "D-24", name: "GSTR-1 annual summary FY 2025-26", type: "GST return", status: "Discrepancy", docBalance: 564120000, file: "GSTR1_FY26_Summary.pdf", received: "09 Sep 2026", note: "GSTR-1 higher by ₹12,80,000 · credit notes of Mar reported in Apr · see M5" },
      { id: "D-25", name: "E-invoice IRN register", type: "IRN register", status: "Verified", docBalance: 562840000, file: "IRN_Register_FY26.xlsx", received: "09 Sep 2026" },
      { id: "D-26", name: "Export shipping bills · 41 SBs", type: "Shipping bills", status: "Verified", docBalance: 48400000, booksBalance: 48400000, file: "SB_FY26.zip", received: "12 Sep 2026" },
    ],
  },
  {
    id: "TB-09",
    head: "Employee benefits expense",
    group: "Expenses",
    ledgerBalance: 61240000,
    docs: [
      { id: "D-27", name: "Payroll register · 12 months", type: "Payroll register", status: "Verified", docBalance: 61240000, file: "Payroll_FY26.xlsx", received: "08 Sep 2026" },
      { id: "D-28", name: "Gratuity actuarial valuation · AS 15", type: "Actuarial report", status: "Pending", note: "Actuary report expected 05 Oct 2026" },
      { id: "D-29", name: "Bonus & leave encashment workings", type: "Working", status: "Verified", file: "Bonus_LE_FY26.xlsx", received: "15 Sep 2026" },
    ],
  },
  {
    id: "TB-10",
    head: "Finance cost",
    group: "Expenses",
    ledgerBalance: 5400000,
    docs: [
      { id: "D-30", name: "Interest certificates · HDFC CC, Bajaj TL", type: "Interest certificate", status: "Verified", docBalance: 5400000, file: "Interest_Certs_FY26.pdf", received: "11 Sep 2026" },
      { id: "D-31", name: "TDS on NBFC interest · 194A working", type: "Working", status: "Discrepancy", note: "No TDS on ₹22,16,000 interest to Bajaj Finance · see M3 T-03" },
    ],
  },
];

export const docTypesChecklist = [
  "Bank statements & confirmations",
  "Debtor / creditor confirmations",
  "Fixed asset register",
  "Stock statement & PV report",
  "Loan statements & sanction letters",
  "GST returns (GSTR-1, 3B, 9)",
  "TDS returns (24Q, 26Q) & challans",
  "PF / ESI returns & challans",
  "Payroll register",
  "Title deeds & agreements",
];
