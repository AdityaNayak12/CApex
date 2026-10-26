// Indirect tax mock data (Modules 4, 5, 9, 13). Deterministic and static.

/* ---------------- Module 4 · GST details ---------------- */

export const gstRegistration = {
  gstin: "27AAFCA4821K1ZP",
  legalName: "Arvind Precision Components Private Limited",
  tradeName: "Arvind Precision",
  type: "Regular taxpayer",
  constitution: "Private Limited Company",
  state: "Maharashtra (27)",
  jurisdiction: "Pune-II Commissionerate · Division IV · Range III (Centre)",
  registeredOn: "01 Jul 2017",
  status: "Active",
  einvoice: "Applicable (AATO > ₹5 Cr)",
  ewaybill: "Enabled",
  principalPlace: "Plot D-41, MIDC Chakan Phase II, Pune 410501",
  additionalPlaces: ["Gala 7, Bhosari Industrial Estate, Pune 411026 (warehouse)"],
  lastFetched: "29 Sep 2026, 10:14",
};

export type ReturnRow = { id: string; period: string; gstr1Due: string; gstr1Filed: string; gstr1Status: string; gstr3bDue: string; gstr3bFiled: string; gstr3bStatus: string; lateFee: number };

export const returnStatus: ReturnRow[] = [
  { id: "r1", period: "Apr 2025", gstr1Due: "11 May 2025", gstr1Filed: "10 May 2025", gstr1Status: "Filed", gstr3bDue: "20 May 2025", gstr3bFiled: "19 May 2025", gstr3bStatus: "Filed", lateFee: 0 },
  { id: "r2", period: "May 2025", gstr1Due: "11 Jun 2025", gstr1Filed: "11 Jun 2025", gstr1Status: "Filed", gstr3bDue: "20 Jun 2025", gstr3bFiled: "20 Jun 2025", gstr3bStatus: "Filed", lateFee: 0 },
  { id: "r3", period: "Jun 2025", gstr1Due: "11 Jul 2025", gstr1Filed: "11 Jul 2025", gstr1Status: "Filed", gstr3bDue: "20 Jul 2025", gstr3bFiled: "20 Jul 2025", gstr3bStatus: "Filed", lateFee: 0 },
  { id: "r4", period: "Jul 2025", gstr1Due: "11 Aug 2025", gstr1Filed: "11 Aug 2025", gstr1Status: "Filed", gstr3bDue: "20 Aug 2025", gstr3bFiled: "20 Aug 2025", gstr3bStatus: "Filed", lateFee: 0 },
  { id: "r5", period: "Aug 2025", gstr1Due: "11 Sep 2025", gstr1Filed: "11 Sep 2025", gstr1Status: "Filed", gstr3bDue: "20 Sep 2025", gstr3bFiled: "20 Sep 2025", gstr3bStatus: "Filed", lateFee: 0 },
  { id: "r6", period: "Sep 2025", gstr1Due: "11 Oct 2025", gstr1Filed: "11 Oct 2025", gstr1Status: "Filed", gstr3bDue: "20 Oct 2025", gstr3bFiled: "20 Oct 2025", gstr3bStatus: "Filed", lateFee: 0 },
  { id: "r7", period: "Oct 2025", gstr1Due: "11 Nov 2025", gstr1Filed: "11 Nov 2025", gstr1Status: "Filed", gstr3bDue: "20 Nov 2025", gstr3bFiled: "24 Nov 2025", gstr3bStatus: "Filed late · 4 days", lateFee: 200 },
  { id: "r8", period: "Nov 2025", gstr1Due: "11 Dec 2025", gstr1Filed: "11 Dec 2025", gstr1Status: "Filed", gstr3bDue: "20 Dec 2025", gstr3bFiled: "20 Dec 2025", gstr3bStatus: "Filed", lateFee: 0 },
  { id: "r9", period: "Dec 2025", gstr1Due: "11 Jan 2026", gstr1Filed: "11 Jan 2026", gstr1Status: "Filed", gstr3bDue: "20 Jan 2026", gstr3bFiled: "20 Jan 2026", gstr3bStatus: "Filed", lateFee: 0 },
  { id: "r10", period: "Jan 2026", gstr1Due: "11 Feb 2026", gstr1Filed: "11 Feb 2026", gstr1Status: "Filed", gstr3bDue: "20 Feb 2026", gstr3bFiled: "20 Feb 2026", gstr3bStatus: "Filed", lateFee: 0 },
  { id: "r11", period: "Feb 2026", gstr1Due: "11 Mar 2026", gstr1Filed: "11 Mar 2026", gstr1Status: "Filed", gstr3bDue: "20 Mar 2026", gstr3bFiled: "20 Mar 2026", gstr3bStatus: "Filed", lateFee: 0 },
  { id: "r12", period: "Mar 2026", gstr1Due: "11 Apr 2026", gstr1Filed: "11 Apr 2026", gstr1Status: "Filed", gstr3bDue: "20 Apr 2026", gstr3bFiled: "20 Apr 2026", gstr3bStatus: "Filed", lateFee: 0 },
];

export const gstr2bSummary = [
  { id: "b1", period: "Apr 2025", invoices: 108, taxable: 28450000, igst: 1820000, cgst: 1512000, sgst: 1512000 },
  { id: "b2", period: "May 2025", invoices: 114, taxable: 30120000, igst: 1960000, cgst: 1594000, sgst: 1594000 },
  { id: "b3", period: "Jun 2025", invoices: 111, taxable: 29380000, igst: 1880000, cgst: 1568000, sgst: 1568000 },
  { id: "b4", period: "Jul 2025", invoices: 119, taxable: 31840000, igst: 2050000, cgst: 1690000, sgst: 1690000 },
  { id: "b5", period: "Aug 2025", invoices: 116, taxable: 30960000, igst: 1990000, cgst: 1650000, sgst: 1650000 },
  { id: "b6", period: "Sep 2025", invoices: 122, taxable: 33210000, igst: 2140000, cgst: 1760000, sgst: 1760000 },
  { id: "b7", period: "Oct 2025", invoices: 125, taxable: 34500000, igst: 2230000, cgst: 1820000, sgst: 1820000 },
  { id: "b8", period: "Nov 2025", invoices: 118, taxable: 31200000, igst: 2010000, cgst: 1660000, sgst: 1660000 },
  { id: "b9", period: "Dec 2025", invoices: 121, taxable: 32800000, igst: 2110000, cgst: 1740000, sgst: 1740000 },
  { id: "b10", period: "Jan 2026", invoices: 124, taxable: 33900000, igst: 2180000, cgst: 1800000, sgst: 1800000 },
  { id: "b11", period: "Feb 2026", invoices: 117, taxable: 31500000, igst: 2030000, cgst: 1670000, sgst: 1670000 },
  { id: "b12", period: "Mar 2026", invoices: 131, taxable: 36200000, igst: 2330000, cgst: 1920000, sgst: 1920000 },
];

export type Supplier = { id: string; gstin: string; name: string; status: string; type: string; freq: string; last3b: string; spend: number; risk: string };

export const suppliers: Supplier[] = [
  { id: "s1", gstin: "27AAACK1234F1Z5", name: "Kirloskar Ferrous Industries Ltd", status: "Active", type: "Regular", freq: "Monthly", last3b: "Aug 2026", spend: 84200000, risk: "OK" },
  { id: "s2", gstin: "27AAKFP7781Q1ZK", name: "Precision Toolings Pune", status: "Active", type: "Regular", freq: "Monthly", last3b: "Aug 2026", spend: 4215000, risk: "OK" },
  { id: "s3", gstin: "27AAHCB5567P1ZC", name: "Bharat Insulations Pvt Ltd", status: "Active", type: "Regular", freq: "QRMP", last3b: "Jun 2026 (Q1)", spend: 3850000, risk: "OK" },
  { id: "s4", gstin: "29AABCS1429B1ZX", name: "SKF India Ltd", status: "Active", type: "Regular", freq: "Monthly", last3b: "Aug 2026", spend: 6120000, risk: "OK" },
  { id: "s5", gstin: "27AAECG1290N1ZR", name: "Global Freight Forwarders Pvt Ltd", status: "Active", type: "Regular", freq: "Monthly", last3b: "Aug 2026", spend: 2640000, risk: "OK" },
  { id: "s6", gstin: "27AAOPR3311G1ZT", name: "Rathi Electricals", status: "Cancelled suo moto · 15 Nov 2025", type: "Regular", freq: "Monthly", last3b: "Sep 2025", spend: 115000, risk: "ITC at risk" },
  { id: "s7", gstin: "27AABCV9021L1ZM", name: "Vishwas Steel Traders", status: "Suspended · 02 Feb 2026", type: "Regular", freq: "Monthly", last3b: "Dec 2025", spend: 1890000, risk: "ITC at risk · non-filer" },
  { id: "s8", gstin: "27BQWPS8890E1ZQ", name: "Om Sai Caterers", status: "Active", type: "Composition", freq: "Annual (CMP-08 qtrly)", last3b: "—", spend: 84000, risk: "No ITC · composition" },
  { id: "s9", gstin: "27AASPM3345H1ZD", name: "Mahalaxmi Estates", status: "Active", type: "Regular", freq: "QRMP", last3b: "Jun 2026 (Q1)", spend: 1440000, risk: "OK" },
  { id: "s10", gstin: "24AADCN9982L1ZB", name: "Nexgen IT Solutions Pvt Ltd", status: "Active", type: "Regular", freq: "Monthly", last3b: "Aug 2026", spend: 320000, risk: "OK" },
  { id: "s11", gstin: "27AAFCM0912H1ZS", name: "Maharashtra State Electricity Distribution Co", status: "Active", type: "Regular", freq: "Monthly", last3b: "Aug 2026", spend: 3860000, risk: "Exempt supply" },
  { id: "s12", gstin: "27AKJPV6620C1ZN", name: "Ventura Marketing Associates", status: "Active", type: "Regular", freq: "QRMP", last3b: "Mar 2026 (Q4)", spend: 485000, risk: "Return pending · Q1 FY27" },
];

/* ---------------- Module 5 · GST reconciliation ---------------- */

export type ReconCat = "Matched" | "Mismatch · amount/tax" | "In books, not in 2B" | "In 2B, not in books" | "Invoice no. / date mismatch";

export type PurchaseRecon = {
  id: string;
  supplier: string;
  gstin: string;
  invBooks: string;
  inv2b: string;
  dateBooks: string;
  date2b: string;
  taxableBooks: number;
  taxable2b: number;
  taxBooks: number;
  tax2b: number;
  cat: ReconCat;
  note: string;
};

export const purchaseRecon: PurchaseRecon[] = [
  { id: "P-01", supplier: "Kirloskar Ferrous Industries Ltd", gstin: "27AAACK1234F1Z5", invBooks: "KFIL/25-26/08812", inv2b: "KFIL/25-26/08812", dateBooks: "04 Nov 2025", date2b: "04 Nov 2025", taxableBooks: 1845000, taxable2b: 1845000, taxBooks: 332100, tax2b: 332100, cat: "Matched", note: "" },
  { id: "P-02", supplier: "SKF India Ltd", gstin: "29AABCS1429B1ZX", invBooks: "SKF/BLR/44102", inv2b: "SKF/BLR/44102", dateBooks: "12 Nov 2025", date2b: "12 Nov 2025", taxableBooks: 612000, taxable2b: 612000, taxBooks: 110160, tax2b: 110160, cat: "Matched", note: "" },
  { id: "P-03", supplier: "Precision Toolings Pune", gstin: "27AAKFP7781Q1ZK", invBooks: "PT/1123", inv2b: "PT/1123", dateBooks: "18 Nov 2025", date2b: "18 Nov 2025", taxableBooks: 398000, taxable2b: 389000, taxBooks: 71640, tax2b: 70020, cat: "Mismatch · amount/tax", note: "Supplier reported ₹9,000 lower · debit note?" },
  { id: "P-04", supplier: "Vishwas Steel Traders", gstin: "27AABCV9021L1ZM", invBooks: "VST/2025/0912", inv2b: "—", dateBooks: "22 Jan 2026", date2b: "—", taxableBooks: 640000, taxable2b: 0, taxBooks: 115200, tax2b: 0, cat: "In books, not in 2B", note: "Supplier suspended 02 Feb 2026 · GSTR-1 for Jan not filed" },
  { id: "P-05", supplier: "Rathi Electricals", gstin: "27AAOPR3311G1ZT", invBooks: "RE/118", inv2b: "—", dateBooks: "09 Dec 2025", date2b: "—", taxableBooks: 35000, taxable2b: 0, taxBooks: 6300, tax2b: 0, cat: "In books, not in 2B", note: "Registration cancelled 15 Nov 2025 · invoice dated after cancellation" },
  { id: "P-06", supplier: "Bharat Insulations Pvt Ltd", gstin: "27AAHCB5567P1ZC", invBooks: "BI/25-26/0471", inv2b: "BI/25-26/471", dateBooks: "03 Oct 2025", date2b: "03 Oct 2025", taxableBooks: 410000, taxable2b: 410000, taxBooks: 73800, tax2b: 73800, cat: "Invoice no. / date mismatch", note: "Leading zero dropped in books · fuzzy match 98%" },
  { id: "P-07", supplier: "Global Freight Forwarders Pvt Ltd", gstin: "27AAECG1290N1ZR", invBooks: "GFF/0921", inv2b: "GFF/0921", dateBooks: "31 Mar 2026", date2b: "02 Apr 2026", taxableBooks: 312000, taxable2b: 312000, taxBooks: 15600, tax2b: 15600, cat: "Invoice no. / date mismatch", note: "Reported in 2B of Apr 2026 · timing" },
  { id: "P-08", supplier: "Nexgen IT Solutions Pvt Ltd", gstin: "24AADCN9982L1ZB", invBooks: "—", inv2b: "NGIT/2026/0088", dateBooks: "—", date2b: "14 Feb 2026", taxableBooks: 0, taxable2b: 80000, taxBooks: 0, tax2b: 14400, cat: "In 2B, not in books", note: "AMC renewal invoice not received by accounts · ITC not claimed" },
  { id: "P-09", supplier: "Mahalaxmi Estates", gstin: "27AASPM3345H1ZD", invBooks: "ME/RENT/03", inv2b: "ME/RENT/03", dateBooks: "01 Mar 2026", date2b: "01 Mar 2026", taxableBooks: 120000, taxable2b: 120000, taxBooks: 21600, tax2b: 21600, cat: "Matched", note: "" },
  { id: "P-10", supplier: "Kirloskar Ferrous Industries Ltd", gstin: "27AAACK1234F1Z5", invBooks: "KFIL/25-26/09904", inv2b: "KFIL/25-26/09904", dateBooks: "27 Mar 2026", date2b: "27 Mar 2026", taxableBooks: 1620000, taxable2b: 1620000, taxBooks: 291600, tax2b: 291600, cat: "Matched", note: "" },
  { id: "P-11", supplier: "Bosch Ltd", gstin: "29AAACM7755K1ZL", invBooks: "—", inv2b: "BOS/IN/2026/11208", dateBooks: "—", date2b: "28 Mar 2026", taxableBooks: 0, taxable2b: 245000, taxBooks: 0, tax2b: 44100, cat: "In 2B, not in books", note: "Goods in transit at year end · booked Apr 2026" },
  { id: "P-12", supplier: "SKF India Ltd", gstin: "29AABCS1429B1ZX", invBooks: "SKF/BLR/45210", inv2b: "SKF/BLR/45210", dateBooks: "20 Jan 2026", date2b: "20 Jan 2026", taxableBooks: 540000, taxable2b: 540000, taxBooks: 97200, tax2b: 64800, cat: "Mismatch · amount/tax", note: "Books 18% vs 2B 12% · HSN 8482 at 18%; supplier under-charged" },
  { id: "P-13", supplier: "Ventura Marketing Associates", gstin: "27AKJPV6620C1ZN", invBooks: "VMA/Q4/07", inv2b: "—", dateBooks: "15 Mar 2026", date2b: "—", taxableBooks: 62000, taxable2b: 0, taxBooks: 11160, tax2b: 0, cat: "In books, not in 2B", note: "QRMP supplier · IFF not used, will appear in Q4 GSTR-1" },
  { id: "P-14", supplier: "Precision Toolings Pune", gstin: "27AAKFP7781Q1ZK", invBooks: "PT/1190", inv2b: "PT/1190", dateBooks: "08 Feb 2026", date2b: "08 Feb 2026", taxableBooks: 276000, taxable2b: 276000, taxBooks: 49680, tax2b: 49680, cat: "Matched", note: "" },
];

export const gstr3bVsBooks = [
  { id: "m1", period: "Apr 2025", salesBooks: 44210000, sales3b: 44210000, taxBooks: 7957800, tax3b: 7957800, itcBooks: 4844000, itc3b: 4844000 },
  { id: "m2", period: "May 2025", salesBooks: 46850000, sales3b: 46850000, taxBooks: 8433000, tax3b: 8433000, itcBooks: 5148000, itc3b: 5148000 },
  { id: "m3", period: "Jun 2025", salesBooks: 45120000, sales3b: 45120000, taxBooks: 8121600, tax3b: 8121600, itcBooks: 5016000, itc3b: 5016000 },
  { id: "m4", period: "Jul 2025", salesBooks: 48900000, sales3b: 48900000, taxBooks: 8802000, tax3b: 8802000, itcBooks: 5430000, itc3b: 5430000 },
  { id: "m5", period: "Aug 2025", salesBooks: 47300000, sales3b: 47300000, taxBooks: 8514000, tax3b: 8514000, itcBooks: 5290000, itc3b: 5290000 },
  { id: "m6", period: "Sep 2025", salesBooks: 49800000, sales3b: 49800000, taxBooks: 8964000, tax3b: 8964000, itcBooks: 5660000, itc3b: 5660000 },
  { id: "m7", period: "Oct 2025", salesBooks: 51200000, sales3b: 51200000, taxBooks: 9216000, tax3b: 9216000, itcBooks: 5870000, itc3b: 5990000 },
  { id: "m8", period: "Nov 2025", salesBooks: 46700000, sales3b: 46700000, taxBooks: 8406000, tax3b: 8406000, itcBooks: 5330000, itc3b: 5330000 },
  { id: "m9", period: "Dec 2025", salesBooks: 48100000, sales3b: 48100000, taxBooks: 8658000, tax3b: 8658000, itcBooks: 5590000, itc3b: 5590000 },
  { id: "m10", period: "Jan 2026", salesBooks: 49600000, sales3b: 49600000, taxBooks: 8928000, tax3b: 8928000, itcBooks: 5780000, itc3b: 5780000 },
  { id: "m11", period: "Feb 2026", salesBooks: 46900000, sales3b: 46900000, taxBooks: 8442000, tax3b: 8442000, itcBooks: 5370000, itc3b: 5370000 },
  { id: "m12", period: "Mar 2026", salesBooks: 38160000, sales3b: 39440000, taxBooks: 6868800, tax3b: 7099200, itcBooks: 6170000, itc3b: 6170000 },
];

export const gstr1VsBooks = [
  { id: "g1", item: "B2B invoices (taxable value)", books: 512400000, gstr1: 512400000, diff: 0, note: "Matched · 3,918 invoices" },
  { id: "g2", item: "B2C (small) supplies", books: 1840000, gstr1: 1840000, diff: 0, note: "Matched" },
  { id: "g3", item: "Exports (with payment / LUT)", books: 48400000, gstr1: 48400000, diff: 0, note: "Matched · 41 shipping bills" },
  { id: "g4", item: "Credit notes", books: -4120000, gstr1: -2840000, diff: -1280000, note: "6 credit notes of 28 to 31 Mar 2026 booked in FY26, reported in GSTR-1 of Apr 2026" },
  { id: "g5", item: "Debit notes", books: 620000, gstr1: 620000, diff: 0, note: "Matched" },
  { id: "g6", item: "Advances received (11A)", books: 0, gstr1: 1500000, diff: 1500000, note: "Advance from Tata Motors reported in GSTR-1, booked as customer advance in books · fine" },
  { id: "g7", item: "HSN summary total", books: 562840000, gstr1: 564120000, diff: 1280000, note: "Follows credit note timing" },
];

/* ---------------- Module 9 · GST booked vs not booked ---------------- */

export type NoGstReason = "Exempt supply" | "RCM · self-invoice" | "Composition vendor" | "Unregistered vendor" | "Blocked credit · Sec 17(5)" | "Missed ITC";

export type PurchaseLine = { id: string; date: string; vendor: string; gstin: string; invoice: string; desc: string; taxable: number; gst: number; reason?: NoGstReason; note?: string; ledger: string };

export const purchaseLines: PurchaseLine[] = [
  { id: "L-001", date: "03 Apr 2025", vendor: "Kirloskar Ferrous Industries Ltd", gstin: "27AAACK1234F1Z5", invoice: "KFIL/25-26/00112", desc: "SG iron castings", taxable: 1712000, gst: 308160, ledger: "Purchases · RM" },
  { id: "L-002", date: "08 Apr 2025", vendor: "MSEDCL", gstin: "27AAFCM0912H1ZS", invoice: "MSEDCL/0425/771", desc: "Electricity · Chakan HT", taxable: 318000, gst: 0, reason: "Exempt supply", note: "Electricity is exempt (Notif 12/2017 · Sl 25)", ledger: "Power & fuel" },
  { id: "L-003", date: "10 Apr 2025", vendor: "Shree Logistics", gstin: "—", invoice: "SL/0412", desc: "Inward freight (GTA)", taxable: 42000, gst: 0, reason: "RCM · self-invoice", note: "GTA under RCM @5% · self-invoice not raised, RCM not paid in 3B", ledger: "Freight inward" },
  { id: "L-004", date: "15 Apr 2025", vendor: "SKF India Ltd", gstin: "29AABCS1429B1ZX", invoice: "SKF/BLR/40911", desc: "Bearings 6205-2RS", taxable: 486000, gst: 87480, ledger: "Purchases · Components" },
  { id: "L-005", date: "22 Apr 2025", vendor: "Om Sai Caterers", gstin: "27BQWPS8890E1ZQ", invoice: "OSC/12", desc: "Canteen · April", taxable: 28000, gst: 0, reason: "Composition vendor", note: "Composition dealer cannot charge GST · bill of supply", ledger: "Staff welfare" },
  { id: "L-006", date: "30 Apr 2025", vendor: "Deepak Enterprises", gstin: "—", invoice: "DE/04", desc: "Security services", taxable: 76000, gst: 0, reason: "Unregistered vendor", note: "Security services by non-body-corporate → RCM applies @18% · not paid", ledger: "Security charges" },
  { id: "L-007", date: "06 May 2025", vendor: "Toyota Kirloskar Motor", gstin: "29AAACT2211D1ZF", invoice: "TKM/PN/2205", desc: "Innova Crysta · MD vehicle", taxable: 2240000, gst: 627200, reason: "Blocked credit · Sec 17(5)", note: "GST ₹6,27,200 booked to ITC ledger but blocked u/s 17(5)(a) · reverse", ledger: "Fixed assets · Vehicles" },
  { id: "L-008", date: "12 May 2025", vendor: "Precision Toolings Pune", gstin: "27AAKFP7781Q1ZK", invoice: "PT/0871", desc: "Job work · machining", taxable: 398000, gst: 0, reason: "Missed ITC", note: "Invoice carries GST ₹71,640 but full ₹4,69,640 expensed · ITC not booked", ledger: "Job work charges" },
  { id: "L-009", date: "18 May 2025", vendor: "Bharat Insulations Pvt Ltd", gstin: "27AAHCB5567P1ZC", invoice: "BI/25-26/0102", desc: "Insulation consumables", taxable: 210000, gst: 37800, ledger: "Purchases · Consumables" },
  { id: "L-010", date: "02 Jun 2025", vendor: "Kulkarni & Shah LLP", gstin: "27AAGFK2210R1ZH", invoice: "KS/2025/041", desc: "Legal opinion · land title", taxable: 210000, gst: 0, reason: "RCM · self-invoice", note: "Legal services by LLP of advocates → RCM · not discharged", ledger: "Legal & professional" },
  { id: "L-011", date: "14 Jun 2025", vendor: "ICICI Lombard GIC", gstin: "27AAACI7904G1ZE", invoice: "ICL/GMC/8812", desc: "Group health insurance · staff", taxable: 640000, gst: 115200, reason: "Blocked credit · Sec 17(5)", note: "Not statutorily obligatory → blocked u/s 17(5)(b) · ITC booked in error", ledger: "Staff welfare" },
  { id: "L-012", date: "21 Jun 2025", vendor: "Nexgen IT Solutions Pvt Ltd", gstin: "24AADCN9982L1ZB", invoice: "NGIT/2025/0412", desc: "ERP AMC Q1", taxable: 80000, gst: 14400, ledger: "IT expenses" },
  { id: "L-013", date: "05 Jul 2025", vendor: "Rathi Electricals", gstin: "27AAOPR3311G1ZT", invoice: "RE/091", desc: "Panel repair", taxable: 35000, gst: 6300, ledger: "Repairs · plant" },
  { id: "L-014", date: "19 Jul 2025", vendor: "Taj Blue Diamond Pune", gstin: "27AAACI1681G1ZH", invoice: "TBD/F&B/22190", desc: "Customer dinner · Tata Motors team", taxable: 48000, gst: 0, reason: "Blocked credit · Sec 17(5)", note: "Food & beverages blocked u/s 17(5)(b)(i) · correctly not booked", ledger: "Business promotion" },
  { id: "L-015", date: "02 Aug 2025", vendor: "Kirloskar Ferrous Industries Ltd", gstin: "27AAACK1234F1Z5", invoice: "KFIL/25-26/04410", desc: "SG iron castings", taxable: 1690000, gst: 304200, ledger: "Purchases · RM" },
  { id: "L-016", date: "11 Sep 2025", vendor: "Mahalaxmi Estates", gstin: "27AASPM3345H1ZD", invoice: "ME/RENT/06", desc: "Factory rent · Sep", taxable: 120000, gst: 21600, ledger: "Rent" },
  { id: "L-017", date: "27 Oct 2025", vendor: "Ramesh Traders (Bhosari)", gstin: "—", invoice: "cash memo", desc: "Hardware & fasteners", taxable: 18400, gst: 0, reason: "Unregistered vendor", note: "Unregistered · no RCM (Sec 9(4) limited to notified cases) · no ITC", ledger: "Stores & spares" },
  { id: "L-018", date: "14 Nov 2025", vendor: "Global Freight Forwarders Pvt Ltd", gstin: "27AAECG1290N1ZR", invoice: "GFF/0770", desc: "Outward freight", taxable: 312000, gst: 15600, ledger: "Freight outward" },
  { id: "L-019", date: "09 Jan 2026", vendor: "Bajaj Finance Ltd", gstin: "27AABCB1518L1ZG", invoice: "BFL/PF/2026/118", desc: "Loan processing fee", taxable: 110000, gst: 0, reason: "Missed ITC", note: "GST ₹19,800 charged on processing fee · full amount expensed", ledger: "Finance cost" },
  { id: "L-020", date: "26 Feb 2026", vendor: "Sai Cranes & Hire", gstin: "—", invoice: "SCH/31", desc: "Crane hire", taxable: 90000, gst: 0, reason: "Unregistered vendor", note: "Vendor states turnover < ₹20L · verify with PAN-linked GSTIN search", ledger: "Hire charges" },
];

/* ---------------- Module 13 · Customs duty ---------------- */

export type BoE = {
  id: string;
  boe: string;
  date: string;
  port: string;
  supplier: string;
  country: string;
  desc: string;
  hs: string;
  av: number;
  bcdRate: number;
  igstRate: number;
  bookedBcd: number;
  bookedIgst: number;
  in2b: boolean;
  treatment: string;
  scheme?: string;
  note?: string;
};

export const boes: BoE[] = [
  { id: "B-01", boe: "5218842", date: "14 May 2025", port: "INNSA1 · Nhava Sheva", supplier: "SKF Sverige AB", country: "Sweden", desc: "Spherical roller bearings", hs: "8482.20.00", av: 4820000, bcdRate: 7.5, igstRate: 18, bookedBcd: 397650, bookedIgst: 939177, in2b: true, treatment: "BCD+SWS → Inventory · IGST → ITC" },
  { id: "B-02", boe: "5304117", date: "02 Jul 2025", port: "INNSA1 · Nhava Sheva", supplier: "Fanuc Corporation", country: "Japan", desc: "CNC controller units", hs: "8537.10.00", av: 6210000, bcdRate: 7.5, igstRate: 18, bookedBcd: 512325, bookedIgst: 1210020, in2b: true, treatment: "BCD+SWS → Inventory · IGST → ITC" },
  { id: "B-03", boe: "5411903", date: "19 Aug 2025", port: "INBLR4 · Bengaluru Air", supplier: "Sandvik Coromant", country: "Sweden", desc: "Carbide inserts", hs: "8209.00.90", av: 1180000, bcdRate: 7.5, igstRate: 18, bookedBcd: 88500, bookedIgst: 228340, in2b: true, treatment: "BCD+SWS → Inventory · IGST → ITC", note: "SWS not booked · BCD short by ₹8,850" },
  { id: "B-04", boe: "5498271", date: "23 Sep 2025", port: "INMAA1 · Chennai Sea", supplier: "DMG MORI AG", country: "Germany", desc: "5-axis machining centre", hs: "8457.10.20", av: 28400000, bcdRate: 0, igstRate: 18, bookedBcd: 0, bookedIgst: 5112000, in2b: true, treatment: "EPCG · duty saved → EO · IGST → ITC", scheme: "EPCG 3130012345 · EO ₹1.28 Cr in 6 yrs", note: "Machine capitalised ex-duty · correct" },
  { id: "B-05", boe: "5567780", date: "11 Nov 2025", port: "INNSA1 · Nhava Sheva", supplier: "POSCO International", country: "Korea", desc: "Alloy steel bars", hs: "7228.30.29", av: 9650000, bcdRate: 0, igstRate: 18, bookedBcd: 0, bookedIgst: 0, in2b: false, treatment: "Advance authorisation · duty-free · IGST exempt", scheme: "AA 0310891234 · EO 3,20,000 kg", note: "Correct · EO tracked in Annexure 4H" },
  { id: "B-06", boe: "5633902", date: "16 Dec 2025", port: "INNSA1 · Nhava Sheva", supplier: "Bosch Rexroth GmbH", country: "Germany", desc: "Hydraulic valves", hs: "8481.20.00", av: 3120000, bcdRate: 7.5, igstRate: 18, bookedBcd: 257400, bookedIgst: 607932, in2b: false, treatment: "BCD+SWS → Inventory · IGST → ITC", note: "IGST ₹6,07,932 claimed in 3B but BoE not in GSTR-2B (ICEGATE) · verify BoE no. / port code" },
  { id: "B-07", boe: "5702215", date: "28 Jan 2026", port: "INBLR4 · Bengaluru Air", supplier: "Renishaw plc", country: "UK", desc: "CMM probe system", hs: "9031.80.00", av: 2460000, bcdRate: 7.5, igstRate: 18, bookedBcd: 202950, bookedIgst: 479331, in2b: true, treatment: "BCD+SWS → Inventory · IGST → ITC", note: "Capital item · BCD+SWS should be capitalised to PPE, booked to inventory" },
  { id: "B-08", boe: "5791004", date: "12 Mar 2026", port: "INNSA1 · Nhava Sheva", supplier: "SKF Sverige AB", country: "Sweden", desc: "Spherical roller bearings", hs: "8482.20.00", av: 5150000, bcdRate: 7.5, igstRate: 18, bookedBcd: 424875, bookedIgst: 1003468, in2b: true, treatment: "BCD+SWS → Inventory · IGST → ITC", note: "IGST expensed to P&L instead of ITC ledger · missed ITC" },
];

export function evalBoe(b: BoE) {
  const bcd = Math.round((b.av * b.bcdRate) / 100);
  const sws = Math.round(bcd * 0.1);
  const igst = b.scheme?.startsWith("AA") ? 0 : Math.round(((b.av + bcd + sws) * b.igstRate) / 100);
  const dutyDiff = b.bookedBcd - (bcd + sws);
  const igstDiff = b.bookedIgst - igst;
  const flags: string[] = [];
  if (b.scheme) flags.push(b.scheme.split(" ")[0]);
  if (dutyDiff !== 0) flags.push("Duty mismatch");
  if (!b.in2b && igst > 0) flags.push("IGST not in 2B");
  if (b.id === "B-07") flags.push("Wrong treatment");
  if (b.id === "B-08") flags.push("Missed ITC");
  if (!flags.length || (flags.length === 1 && b.scheme)) flags.push("OK");
  return { ...b, bcd, sws, igst, dutyDiff, igstDiff, flags };
}

export const licences = [
  { id: "LIC-1", type: "EPCG", no: "3130012345", issued: "12 Aug 2025", dutySaved: 2130000, eo: 12780000, eoFulfilled: 3120000, expiry: "11 Aug 2031", status: "EO 24% · on track (block 1 ends Aug 2029)" },
  { id: "LIC-2", type: "Advance authorisation", no: "0310891234", issued: "03 Oct 2025", dutySaved: 2461000, eo: 320000, eoFulfilled: 118400, expiry: "02 Apr 2027", status: "EO 37% by qty · export within 18 months" },
];

export const drawback = [
  { id: "DB-1", sb: "SB 8812041 · 14 Jun 2025", fob: 12400000, rate: 1.5, claimed: 186000, received: 186000, date: "02 Aug 2025", status: "Received" },
  { id: "DB-2", sb: "SB 9012388 · 22 Oct 2025", fob: 15800000, rate: 1.5, claimed: 237000, received: 237000, date: "09 Dec 2025", status: "Received" },
  { id: "DB-3", sb: "SB 9210771 · 18 Feb 2026", fob: 9600000, rate: 1.5, claimed: 144000, received: 0, date: "—", status: "Pending · not accrued in books" },
  { id: "DB-4", sb: "SB 9288103 · 26 Mar 2026", fob: 10600000, rate: 1.5, claimed: 0, received: 0, date: "—", status: "Not claimed · scroll pending" },
];
