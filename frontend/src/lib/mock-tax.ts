// Direct tax + payroll mock data (Modules 3, 6, 7, 10, 12). Deterministic and static.

/* ---------------- Module 3 · TDS applicability ---------------- */

export type TdsSection = {
  code: string;
  name: string;
  single: number | null;
  annual: number;
  rate: number;
  rateNote: string;
};

export const tdsSections: TdsSection[] = [
  { code: "194C", name: "Payments to contractors", single: 30000, annual: 100000, rate: 2, rateNote: "1% individual/HUF · 2% others" },
  { code: "194J(a)", name: "Fees for technical services", single: null, annual: 50000, rate: 2, rateNote: "2% technical / call centre" },
  { code: "194J(b)", name: "Fees for professional services", single: null, annual: 50000, rate: 10, rateNote: "10% professional / royalty" },
  { code: "194I(a)", name: "Rent · plant & machinery", single: null, annual: 600000, rate: 2, rateNote: "2% (FY 25-26 threshold ₹6L p.a.)" },
  { code: "194I(b)", name: "Rent · land, building, furniture", single: null, annual: 600000, rate: 10, rateNote: "10% (FY 25-26 threshold ₹6L p.a.)" },
  { code: "194H", name: "Commission or brokerage", single: null, annual: 20000, rate: 2, rateNote: "2% w.e.f. 1 Oct 2024" },
  { code: "194A", name: "Interest other than on securities", single: null, annual: 10000, rate: 10, rateNote: "10% · banks / LIC / UTI exempt" },
  { code: "194Q", name: "Purchase of goods", single: null, annual: 5000000, rate: 0.1, rateNote: "0.1% on value above ₹50L" },
];

export type TdsRow = {
  id: string;
  party: string;
  pan: string; // "—" if none
  type: "Individual" | "Firm" | "Company" | "LLP" | "Bank";
  nature: string;
  section: string;
  expense: number;
  maxSingle: number;
  bills: number;
  deducted: number;
  ldcRate?: number;
  exempt?: string;
  ledger: string;
};

export const tdsExpenses: TdsRow[] = [
  { id: "T-01", party: "Kirloskar Ferrous Industries Ltd", pan: "AAACK1234F", type: "Company", nature: "Purchase of castings", section: "194Q", expense: 84200000, maxSingle: 1845000, bills: 61, deducted: 79200, ledger: "Purchases · Raw material" },
  { id: "T-02", party: "Mahalaxmi Estates", pan: "AASPM3345H", type: "Individual", nature: "Factory rent · Chakan unit", section: "194I(b)", expense: 1440000, maxSingle: 120000, bills: 12, deducted: 0, ledger: "Rent" },
  { id: "T-03", party: "Bajaj Finance Ltd", pan: "AABCB1518L", type: "Company", nature: "Interest on term loan (NBFC)", section: "194A", expense: 2216000, maxSingle: 198400, bills: 12, deducted: 0, ledger: "Finance cost" },
  { id: "T-04", party: "Global Freight Forwarders Pvt Ltd", pan: "AAECG1290N", type: "Company", nature: "Outward freight", section: "194C", expense: 2640000, maxSingle: 312000, bills: 38, deducted: 0, ledger: "Freight outward" },
  { id: "T-05", party: "Sai Cranes & Hire", pan: "—", type: "Firm", nature: "Crane hire (plant & machinery)", section: "194I(a)", expense: 720000, maxSingle: 90000, bills: 9, deducted: 14400, ledger: "Hire charges" },
  { id: "T-06", party: "Precision Toolings Pune", pan: "AAKFP7781Q", type: "Firm", nature: "Job work · machining", section: "194C", expense: 4215000, maxSingle: 398000, bills: 27, deducted: 42150, ledger: "Job work charges" },
  { id: "T-07", party: "Deepak Enterprises", pan: "AFRPD1123K", type: "Individual", nature: "Security services", section: "194C", expense: 912000, maxSingle: 76000, bills: 12, deducted: 4560, ledger: "Security charges" },
  { id: "T-08", party: "Rathi Electricals", pan: "AAOPR3311G", type: "Individual", nature: "Repairs & maintenance (AMC)", section: "194C", expense: 115000, maxSingle: 35000, bills: 4, deducted: 0, ledger: "Repairs · plant" },
  { id: "T-09", party: "Nexgen IT Solutions Pvt Ltd", pan: "AADCN9982L", type: "Company", nature: "ERP support (technical)", section: "194J(a)", expense: 320000, maxSingle: 80000, bills: 4, deducted: 32000, ledger: "IT expenses" },
  { id: "T-10", party: "Kulkarni & Shah LLP", pan: "AAGFK2210R", type: "LLP", nature: "Legal & professional", section: "194J(b)", expense: 640000, maxSingle: 210000, bills: 5, deducted: 64000, ledger: "Legal & professional" },
  { id: "T-11", party: "Ashok Paranjape", pan: "ABMPP4432D", type: "Individual", nature: "Retainer · quality consultant", section: "194J(b)", expense: 960000, maxSingle: 80000, bills: 12, deducted: 19200, ldcRate: 2, ledger: "Consultancy" },
  { id: "T-12", party: "Ventura Marketing Associates", pan: "AKJPV6620C", type: "Firm", nature: "Sales commission", section: "194H", expense: 485000, maxSingle: 62000, bills: 8, deducted: 9700, ledger: "Commission" },
  { id: "T-13", party: "Shree Logistics (Ramesh Patil)", pan: "ABCPP4521M", type: "Individual", nature: "Inward freight", section: "194C", expense: 1860000, maxSingle: 88000, bills: 44, deducted: 18600, ledger: "Freight inward" },
  { id: "T-14", party: "HDFC Bank Ltd", pan: "AAACH2702H", type: "Bank", nature: "Interest on cash credit", section: "194A", expense: 3184000, maxSingle: 298000, bills: 12, deducted: 0, exempt: "Bank · 194A(3)(iii)", ledger: "Finance cost" },
  { id: "T-15", party: "Om Sai Caterers", pan: "BQWPS8890E", type: "Individual", nature: "Canteen contract", section: "194C", expense: 84000, maxSingle: 28000, bills: 3, deducted: 0, ledger: "Staff welfare" },
  { id: "T-16", party: "Bharat Insulations Pvt Ltd", pan: "AAHCB5567P", type: "Company", nature: "Purchase of consumables", section: "194Q", expense: 3850000, maxSingle: 410000, bills: 19, deducted: 0, ledger: "Purchases · Consumables" },
];

export type TdsResult = TdsRow & {
  applicable: boolean;
  rateApplied: number;
  required: number;
  shortfall: number;
  disallowance: number;
  flag: string;
  reason: string;
};

export function evaluateTds(r: TdsRow): TdsResult {
  const sec = tdsSections.find((s) => s.code === r.section)!;
  if (r.exempt) {
    return { ...r, applicable: false, rateApplied: 0, required: 0, shortfall: 0, disallowance: 0, flag: "OK · exempt payee", reason: r.exempt };
  }
  const crossesSingle = sec.single ? r.maxSingle > sec.single : false;
  const crossesAnnual = r.expense > sec.annual;
  if (!crossesSingle && !crossesAnnual) {
    return { ...r, applicable: false, rateApplied: 0, required: 0, shortfall: 0, disallowance: 0, flag: "OK · below threshold", reason: `Annual ₹${r.expense.toLocaleString("en-IN")} ≤ ₹${sec.annual.toLocaleString("en-IN")}${sec.single ? ` and single ≤ ₹${sec.single.toLocaleString("en-IN")}` : ""}` };
  }
  let rate = sec.rate;
  if (sec.code === "194C" && r.type === "Individual") rate = 1;
  let reason = `${sec.code} · ${sec.rateNote}`;
  if (r.ldcRate !== undefined) {
    rate = r.ldcRate;
    reason = `Lower deduction certificate u/s 197 at ${r.ldcRate}% · verify validity and threshold on certificate`;
  }
  if (r.pan === "—") {
    rate = sec.code === "194Q" ? 5 : 20;
    reason = `No PAN → higher rate u/s 206AA (${rate}%)`;
  }
  const base = sec.code === "194Q" ? r.expense - sec.annual : r.expense;
  const required = Math.round((base * rate) / 100);
  const shortfall = Math.max(0, required - r.deducted);
  const disallowance = shortfall > 0 ? Math.round(0.3 * r.expense * (shortfall / required)) : 0;
  let flag = "OK";
  if (r.deducted === 0) flag = "Not deducted";
  else if (shortfall > 0) flag = r.pan === "—" ? "Short · no PAN 206AA" : "Short deduction";
  else if (r.deducted > required * 1.05) flag = "Excess · wrong sub-section";
  if (r.ldcRate !== undefined && shortfall === 0) flag = "OK · LDC 197";
  if (r.pan === "—" && shortfall === 0) flag = "OK · 206AA applied";
  if (r.deducted > 0 && shortfall > 0 && r.deducted === Math.round((base * 1) / 100) && rate === 2) reason = "Deducted at 1% (individual rate) but payee is a firm → 2%";
  if (r.id === "T-07") reason = "TDS deducted only Apr to Sep; Oct to Mar bills booked without deduction";
  if (r.id === "T-03") reason = "Interest to NBFC is not exempt; 194A(3)(iii) covers banks, co-op banks, LIC, UTI only";
  if (r.id === "T-04") reason = "No transporter declaration u/s 194C(6) on file; payee owns > 10 goods carriages";
  if (r.id === "T-09") reason = "Deducted 10% under 194J(b); ERP support is technical service → 2% under 194J(a). Excess ₹25,600";
  return { ...r, applicable: true, rateApplied: rate, required, shortfall, disallowance, flag, reason };
}

/* ---------------- Module 10 · TDS challan vs books ---------------- */

export type TdsMonth = {
  month: string;
  books: number;
  challan: number;
  ret: number;
  due: string;
  paid: string | null;
  lateDays: number;
  interestMonths: number;
  form: "26Q" | "24Q" | "26Q+24Q";
};

export const tdsMonths: TdsMonth[] = [
  { month: "Apr 2025", books: 384200, challan: 384200, ret: 384200, due: "07 May 2025", paid: "06 May 2025", lateDays: 0, interestMonths: 0, form: "26Q+24Q" },
  { month: "May 2025", books: 412650, challan: 412650, ret: 412650, due: "07 Jun 2025", paid: "07 Jun 2025", lateDays: 0, interestMonths: 0, form: "26Q+24Q" },
  { month: "Jun 2025", books: 396800, challan: 396800, ret: 396800, due: "07 Jul 2025", paid: "19 Jul 2025", lateDays: 12, interestMonths: 2, form: "26Q+24Q" },
  { month: "Jul 2025", books: 445100, challan: 445100, ret: 441100, due: "07 Aug 2025", paid: "07 Aug 2025", lateDays: 0, interestMonths: 0, form: "26Q+24Q" },
  { month: "Aug 2025", books: 402300, challan: 362300, ret: 362300, due: "07 Sep 2025", paid: "06 Sep 2025", lateDays: 0, interestMonths: 0, form: "26Q+24Q" },
  { month: "Sep 2025", books: 510900, challan: 510900, ret: 510900, due: "07 Oct 2025", paid: "07 Oct 2025", lateDays: 0, interestMonths: 0, form: "26Q+24Q" },
  { month: "Oct 2025", books: 428400, challan: 428400, ret: 428400, due: "07 Nov 2025", paid: "07 Nov 2025", lateDays: 0, interestMonths: 0, form: "26Q+24Q" },
  { month: "Nov 2025", books: 466250, challan: 466250, ret: 466250, due: "07 Dec 2025", paid: "08 Dec 2025", lateDays: 1, interestMonths: 2, form: "26Q+24Q" },
  { month: "Dec 2025", books: 490100, challan: 490100, ret: 490100, due: "07 Jan 2026", paid: "07 Jan 2026", lateDays: 0, interestMonths: 0, form: "26Q+24Q" },
  { month: "Jan 2026", books: 522700, challan: 522700, ret: 522700, due: "07 Feb 2026", paid: "07 Feb 2026", lateDays: 0, interestMonths: 0, form: "26Q+24Q" },
  { month: "Feb 2026", books: 471300, challan: 471300, ret: 471300, due: "07 Mar 2026", paid: "07 Mar 2026", lateDays: 0, interestMonths: 0, form: "26Q+24Q" },
  { month: "Mar 2026", books: 618400, challan: 588400, ret: 588400, due: "30 Apr 2026", paid: "30 Apr 2026", lateDays: 0, interestMonths: 0, form: "26Q+24Q" },
];

export type Challan = { id: string; cin: string; bsr: string; date: string; section: string; amount: number; month: string; mapped: boolean; note?: string };

export const challans: Challan[] = [
  { id: "C-01", cin: "0510308060520250041", bsr: "0510308", date: "06 May 2025", section: "192/194C/194J/194Q", amount: 384200, month: "Apr 2025", mapped: true },
  { id: "C-02", cin: "0510308070620250038", bsr: "0510308", date: "07 Jun 2025", section: "192/194C/194J/194Q", amount: 412650, month: "May 2025", mapped: true },
  { id: "C-03", cin: "0510308120620250112", bsr: "0510308", date: "12 Jun 2025", section: "194J", amount: 25000, month: "—", mapped: false, note: "No matching deduction in books · possibly paid for group company under wrong TAN" },
  { id: "C-04", cin: "0510308190720250022", bsr: "0510308", date: "19 Jul 2025", section: "192/194C/194J/194Q", amount: 396800, month: "Jun 2025", mapped: true, note: "Deposited 12 days late" },
  { id: "C-05", cin: "0510308070820250071", bsr: "0510308", date: "07 Aug 2025", section: "192/194C/194J/194Q", amount: 445100, month: "Jul 2025", mapped: true },
  { id: "C-06", cin: "0510308060920250019", bsr: "0510308", date: "06 Sep 2025", section: "192/194C/194J", amount: 362300, month: "Aug 2025", mapped: true, note: "₹40,000 of 194Q for Aug not deposited" },
  { id: "C-07", cin: "0510308071020250055", bsr: "0510308", date: "07 Oct 2025", section: "192/194C/194J/194Q", amount: 510900, month: "Sep 2025", mapped: true },
  { id: "C-08", cin: "0510308071120250063", bsr: "0510308", date: "07 Nov 2025", section: "192/194C/194J/194Q", amount: 428400, month: "Oct 2025", mapped: true },
  { id: "C-09", cin: "0510308081220250009", bsr: "0510308", date: "08 Dec 2025", section: "192/194C/194J/194Q", amount: 466250, month: "Nov 2025", mapped: true, note: "Deposited 1 day late" },
  { id: "C-10", cin: "0510308070120260044", bsr: "0510308", date: "07 Jan 2026", section: "192/194C/194J/194Q", amount: 490100, month: "Dec 2025", mapped: true },
  { id: "C-11", cin: "0510308070220260081", bsr: "0510308", date: "07 Feb 2026", section: "192/194C/194J/194Q", amount: 522700, month: "Jan 2026", mapped: true },
  { id: "C-12", cin: "0510308070320260027", bsr: "0510308", date: "07 Mar 2026", section: "192/194C/194J/194Q", amount: 471300, month: "Feb 2026", mapped: true },
  { id: "C-13", cin: "0510308300420260016", bsr: "0510308", date: "30 Apr 2026", section: "192/194C/194J/194Q", amount: 588400, month: "Mar 2026", mapped: true, note: "₹30,000 short vs books" },
  { id: "C-14", cin: "0510308300420260017", bsr: "0510308", date: "30 Apr 2026", section: "194C", amount: 18600, month: "—", mapped: false, note: "Section 194C in challan; books show deduction under 194J for same amount (Shree Logistics)" },
];

export const interest201 = (m: TdsMonth) => Math.round(m.challan * 0.015 * m.interestMonths);

/* ---------------- Module 6 · Income tax details ---------------- */

export const assessee = {
  pan: "AAFCA4821K",
  name: "Arvind Precision Components Private Limited",
  status: "Company · Domestic · Resident",
  ay: "AY 2026-27",
  py: "FY 2025-26",
  itrForm: "ITR-6",
  dueDate: "31 Oct 2026 (audit case)",
  filingStatus: "Not yet filed · audit in progress",
  ao: "DCIT Circle 1(1), Pune",
  taxRegime: "Sec 115BAA · 22% + 10% surcharge + 4% cess = 25.17%",
  prior: [
    { ay: "AY 2025-26", ack: "548211360281025", filed: "28 Oct 2025", status: "Processed u/s 143(1) · 14 Jan 2026", refund: 312450 },
    { ay: "AY 2024-25", ack: "521708310301024", filed: "30 Oct 2024", status: "Processed u/s 143(1) · 22 Dec 2024", refund: 0 },
    { ay: "AY 2023-24", ack: "497033240281023", filed: "28 Oct 2023", status: "Assessed u/s 143(3) · 18 Mar 2026", refund: 0 },
  ],
};

export const form26AS = [
  { deductor: "Tata Motors Ltd", tan: "PNET04812C", section: "194Q", amountPaid: 112400000, tds: 112400 },
  { deductor: "Bajaj Auto Ltd", tan: "PNEB01254E", section: "194Q", amountPaid: 84600000, tds: 84600 },
  { deductor: "Mahindra CIE Automotive Ltd", tan: "PNEM09811F", section: "194Q", amountPaid: 76500000, tds: 76500 },
  { deductor: "Ashok Leyland Ltd", tan: "CHEA02271B", section: "194Q", amountPaid: 61200000, tds: 61200 },
  { deductor: "Sundram Fasteners Ltd", tan: "CHES01188D", section: "194Q", amountPaid: 49300000, tds: 49300 },
  { deductor: "Endurance Technologies Ltd", tan: "NSKE00412G", section: "194Q", amountPaid: 42100000, tds: 42100 },
  { deductor: "HDFC Bank Ltd", tan: "MUMH03189E", section: "194A", amountPaid: 845000, tds: 84500 },
  { deductor: "Bharat Forge Ltd", tan: "PNEB00312A", section: "194Q", amountPaid: 36200000, tds: 36230 },
];

export const advanceTax = [
  { inst: "1st · 15 Jun 2025", due: 1200000, paid: 1200000, date: "14 Jun 2025", cin: "0510308140620250091" },
  { inst: "2nd · 15 Sep 2025", due: 2800000, paid: 2800000, date: "15 Sep 2025", cin: "0510308150920250033" },
  { inst: "3rd · 15 Dec 2025", due: 3000000, paid: 3000000, date: "15 Dec 2025", cin: "0510308151220250067" },
  { inst: "4th · 15 Mar 2026", due: 3800000, paid: 3800000, date: "13 Mar 2026", cin: "0510308130320260012" },
];

export const aisItems = [
  { code: "SFT-005", desc: "Time deposits placed with HDFC Bank", amount: 12000000, source: "HDFC Bank Ltd", type: "High value" },
  { code: "SFT-003", desc: "Cash deposits in current account", amount: 1420000, source: "HDFC Bank Ltd", type: "High value" },
  { code: "GST", desc: "Outward supplies as per GSTR-3B (turnover)", amount: 564120000, source: "GSTN", type: "Turnover" },
  { code: "TDS-194Q", desc: "Sale of goods on which TDS deducted by buyers", amount: 462300000, source: "TRACES", type: "Turnover" },
  { code: "Interest", desc: "Interest on fixed deposits", amount: 861200, source: "HDFC Bank Ltd", type: "Income" },
  { code: "Refund", desc: "Income tax refund AY 2025-26 incl. 244A interest ₹18,240", amount: 330690, source: "CPC", type: "Refund" },
  { code: "SFT-013", desc: "Foreign remittance · import payments (Form 15CA)", amount: 48200000, source: "HDFC Bank Ltd (AD)", type: "High value" },
];

export const demands = [
  { ay: "AY 2022-23", section: "143(1)(a)", amount: 124300, status: "Disputed · rectification u/s 154 filed 02 Feb 2026", din: "CPC/2223/A6/2410058712" },
  { ay: "AY 2023-24", section: "143(3)", amount: 0, status: "Assessment completed · nil demand", din: "ITBA/AST/S/143(3)/2025-26/1074281" },
];

/* ---------------- Module 7 · Income tax data fetch & recon ---------------- */

export const tdsReceivableRecon = form26AS.map((d) => {
  const booksMap: Record<string, number> = {
    "Tata Motors Ltd": 112400,
    "Bajaj Auto Ltd": 98200,
    "Mahindra CIE Automotive Ltd": 76500,
    "Ashok Leyland Ltd": 61200,
    "Sundram Fasteners Ltd": 54800,
    "Endurance Technologies Ltd": 0,
    "HDFC Bank Ltd": 84500,
    "Bharat Forge Ltd": 36200,
  };
  const books = booksMap[d.deductor] ?? 0;
  const diff = books - d.tds;
  let flag = "Matched";
  let reason = "Books and 26AS agree";
  if (books === 0) {
    flag = "Not in books";
    reason = "Credit in 26AS but no TDS receivable booked · income may also be unbooked";
  } else if (diff > 0) {
    flag = "Books > 26AS";
    reason = "Deductor has not filed Q4 return or reported lower · follow up for Form 16A";
  } else if (diff < 0) {
    flag = "26AS > books";
    reason = "Rounding / deductor reported higher · book the difference";
  }
  return { id: d.tan, ...d, books, diff, flag, reason };
});

export const turnoverRecon = [
  { id: "tr1", item: "Sales as per books (net of GST)", books: 562840000, source: 562840000, src: "Books", diff: 0, note: "Base" },
  { id: "tr2", item: "Outward supplies per GSTR-3B (AIS)", books: 562840000, source: 564120000, src: "AIS · GSTN", diff: 1280000, note: "Credit notes of Mar 2026 booked in books, reported in GSTR-1 of Apr 2026" },
  { id: "tr3", item: "Sale of goods per 194Q (AIS)", books: 562840000, source: 462300000, src: "AIS · TRACES", diff: -100540000, note: "Buyers below ₹10 Cr turnover and exports do not deduct 194Q · expected gap" },
  { id: "tr4", item: "Interest income", books: 845000, source: 861200, src: "AIS · bank", diff: 16200, note: "Accrued interest on FD maturing Apr 2026 not booked" },
  { id: "tr5", item: "Export turnover (shipping bills)", books: 48400000, source: 48400000, src: "ICEGATE", diff: 0, note: "Matched" },
];

export const clauses3CD = [
  { clause: "21(b)", title: "Amounts inadmissible u/s 40(a)(ia) · TDS defaults", source: "Module 3", value: 2040000, status: "Auto-filled" },
  { clause: "20(b)", title: "Employee contributions u/s 36(1)(va) · late deposit", source: "Module 12", value: 679305, status: "Auto-filled" },
  { clause: "26", title: "Sec 43B · statutory dues paid after year end", source: "Module 10 / 12", value: 70000, status: "Needs review" },
  { clause: "27(a)", title: "CENVAT / ITC availed and utilised", source: "Module 5 / 9", value: 0, status: "Needs review" },
  { clause: "34(a)", title: "TDS compliance · deductions and deposits", source: "Module 3 / 10", value: 0, status: "Auto-filled" },
  { clause: "34(c)", title: "Interest u/s 201(1A) payable", source: "Module 10", value: 25891, status: "Auto-filled" },
];

/* ---------------- Module 12 · PF & ESIC ---------------- */

export type PayrollMonth = {
  month: string;
  headcount: number;
  esicCovered: number;
  pfWages: number;
  esicWages: number;
  pfEE: number;
  pfER: number;
  ecrEE: number;
  ecrER: number;
  pfPaid: string | null;
  esicEE: number;
  esicER: number;
  esicChallan: number;
  esicPaid: string | null;
  due: string;
};

export const payroll: PayrollMonth[] = [
  { month: "Apr 2025", headcount: 182, esicCovered: 61, pfWages: 2730000, esicWages: 1037000, pfEE: 327600, pfER: 327600, ecrEE: 327600, ecrER: 327600, pfPaid: "14 May 2025", esicEE: 7778, esicER: 33703, esicChallan: 41481, esicPaid: "14 May 2025", due: "15 May 2025" },
  { month: "May 2025", headcount: 184, esicCovered: 62, pfWages: 2760000, esicWages: 1054000, pfEE: 331200, pfER: 331200, ecrEE: 331200, ecrER: 331200, pfPaid: "22 Jun 2025", esicEE: 7905, esicER: 34255, esicChallan: 42160, esicPaid: "13 Jun 2025", due: "15 Jun 2025" },
  { month: "Jun 2025", headcount: 184, esicCovered: 62, pfWages: 2760000, esicWages: 1054000, pfEE: 331200, pfER: 331200, ecrEE: 331200, ecrER: 331200, pfPaid: "15 Jul 2025", esicEE: 7905, esicER: 34255, esicChallan: 42160, esicPaid: "15 Jul 2025", due: "15 Jul 2025" },
  { month: "Jul 2025", headcount: 186, esicCovered: 62, pfWages: 2790000, esicWages: 1054000, pfEE: 334800, pfER: 334800, ecrEE: 334800, ecrER: 334800, pfPaid: "14 Aug 2025", esicEE: 7905, esicER: 34255, esicChallan: 42160, esicPaid: "14 Aug 2025", due: "15 Aug 2025" },
  { month: "Aug 2025", headcount: 187, esicCovered: 63, pfWages: 2800000, esicWages: 1071000, pfEE: 336000, pfER: 336000, ecrEE: 334800, ecrER: 334800, pfPaid: "13 Sep 2025", esicEE: 8033, esicER: 34808, esicChallan: 42841, esicPaid: "13 Sep 2025", due: "15 Sep 2025" },
  { month: "Sep 2025", headcount: 187, esicCovered: 63, pfWages: 2800000, esicWages: 1071000, pfEE: 336000, pfER: 336000, ecrEE: 336000, ecrER: 336000, pfPaid: "15 Oct 2025", esicEE: 8033, esicER: 34808, esicChallan: 42841, esicPaid: "19 Oct 2025", due: "15 Oct 2025" },
  { month: "Oct 2025", headcount: 188, esicCovered: 63, pfWages: 2820000, esicWages: 1071000, pfEE: 338400, pfER: 338400, ecrEE: 338400, ecrER: 338400, pfPaid: "14 Nov 2025", esicEE: 8033, esicER: 34808, esicChallan: 42841, esicPaid: "14 Nov 2025", due: "15 Nov 2025" },
  { month: "Nov 2025", headcount: 188, esicCovered: 63, pfWages: 2820000, esicWages: 1071000, pfEE: 338400, pfER: 338400, ecrEE: 338400, ecrER: 338400, pfPaid: "15 Dec 2025", esicEE: 8033, esicER: 34808, esicChallan: 42841, esicPaid: "15 Dec 2025", due: "15 Dec 2025" },
  { month: "Dec 2025", headcount: 189, esicCovered: 64, pfWages: 2835000, esicWages: 1088000, pfEE: 340200, pfER: 340200, ecrEE: 340200, ecrER: 340200, pfPaid: "18 Jan 2026", esicEE: 8160, esicER: 35360, esicChallan: 43520, esicPaid: "15 Jan 2026", due: "15 Jan 2026" },
  { month: "Jan 2026", headcount: 189, esicCovered: 64, pfWages: 2835000, esicWages: 1088000, pfEE: 340200, pfER: 340200, ecrEE: 340200, ecrER: 340200, pfPaid: "14 Feb 2026", esicEE: 8160, esicER: 35360, esicChallan: 43520, esicPaid: "14 Feb 2026", due: "15 Feb 2026" },
  { month: "Feb 2026", headcount: 190, esicCovered: 64, pfWages: 2850000, esicWages: 1088000, pfEE: 342000, pfER: 342000, ecrEE: 342000, ecrER: 342000, pfPaid: "13 Mar 2026", esicEE: 8160, esicER: 35360, esicChallan: 43520, esicPaid: "13 Mar 2026", due: "15 Mar 2026" },
  { month: "Mar 2026", headcount: 190, esicCovered: 64, pfWages: 2850000, esicWages: 1088000, pfEE: 342000, pfER: 342000, ecrEE: 342000, ecrER: 342000, pfPaid: "15 Apr 2026", esicEE: 8160, esicER: 35360, esicChallan: 43520, esicPaid: "15 Apr 2026", due: "15 Apr 2026" },
];

const dayDiff = (a: string, b: string) => Math.round((new Date(a).getTime() - new Date(b).getTime()) / 86400000);

export function evalPayroll(m: PayrollMonth) {
  const pfLate = m.pfPaid ? Math.max(0, dayDiff(m.pfPaid, m.due)) : 999;
  const esicLate = m.esicPaid ? Math.max(0, dayDiff(m.esicPaid, m.due)) : 999;
  const pfTotal = m.ecrEE + m.ecrER;
  const int7Q = pfLate ? Math.round((pfTotal * 0.12 * pfLate) / 365) : 0;
  const dmg14B = pfLate ? Math.round((pfTotal * 0.05 * pfLate) / 365) : 0; // 5% p.a. for delay < 2 months
  const esicInt = esicLate ? Math.round((m.esicChallan * 0.12 * esicLate) / 365) : 0;
  const mismatch = m.pfEE - m.ecrEE;
  const disallow = (pfLate ? m.ecrEE : 0) + (esicLate ? m.esicEE : 0);
  const flags: string[] = [];
  if (pfLate) flags.push(`PF late · ${pfLate}d`);
  if (esicLate) flags.push(`ESIC late · ${esicLate}d`);
  if (mismatch) flags.push("Payroll ≠ ECR");
  if (!flags.length) flags.push("OK · paid on time");
  return { ...m, id: m.month, pfLate, esicLate, int7Q, dmg14B, esicInt, mismatch, disallow, flags };
}

export const pfRules = [
  { k: "Applicability", v: "EPF: 20+ employees · ESIC: 10+ employees (factory) · Entity has 190, both apply" },
  { k: "PF wage ceiling", v: "₹15,000 p.m. (contribution on actual for opted employees)" },
  { k: "PF rates", v: "Employee 12% · Employer 12% (EPS 8.33% capped ₹1,250 + EPF 3.67%) · Admin 0.50%" },
  { k: "ESIC wage ceiling", v: "₹21,000 p.m. (₹25,000 for persons with disability)" },
  { k: "ESIC rates", v: "Employee 0.75% · Employer 3.25%" },
  { k: "Due date", v: "15th of the following month for both PF (ECR) and ESIC" },
  { k: "Late payment", v: "PF: interest 12% p.a. u/s 7Q + damages 5% to 25% p.a. u/s 14B · ESIC: 12% p.a. u/s 39(5)" },
  { k: "Income tax", v: "Employee share late → disallowed u/s 36(1)(va) r.w. 2(24)(x) (Checkmate Services, SC 2022) · Employer share → 43B, allowed if paid before ITR due date" },
];
