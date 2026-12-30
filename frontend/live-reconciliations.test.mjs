import assert from "node:assert/strict";
import test from "node:test";
import {
  fileNotes,
  matchNotes,
  RECON_KIND_OPTIONS,
  exceptionReasonCounts,
  exceptionRows,
  groupReconRows,
  matchedLines,
  nextReconStatuses,
  parseRowsJson,
  reconCode,
  reconKindLabel,
  reconRow,
  reconStats,
  reconTransitionAllowed,
  sourceFileLabel,
  bookFileLabel,
  booksFileRequired,
  needsBooksFile,
  canDiscardRecon,
  bankStatementLines,
  RECON_GUIDES,
  isEvidenceOnly,
  tdsPageReconciles,
  returnSummaries,
  TALLY_BOOK_KINDS,
} from "./src/lib/live/reconciliations.ts";

const source = (role, rows, extra = {}) => ({
  id: 1, reconciliation_id: 1, source_role: role, original_filename: `${role}.csv`, media_type: "text/csv",
  content_sha256: "ab".repeat(32), validation_status: "valid", row_count: rows.length, rows, evidence_reference: {},
  imported_by_user_id: 1, created_at: "2026-04-01T00:00:00Z", ...extra,
});
const exception = (id, extra = {}) => ({
  id, reconciliation_id: 5, code: "missing_in_source", severity: "high", source_row_ids: [], book_row_ids: [`b${id}`],
  journal_line_id: null, evidence_reference: {}, source_amount: "0.00", rule_explanation: "In books, not in source",
  explanation: null, resolution: null, reviewer_user_id: null, reviewed_at: null, status: "open", created_at: "2026-04-01T00:00:00Z", ...extra,
});
const recon = (extra = {}) => ({
  id: 5, organization_id: 1, engagement_id: 2, entity_id: 3, kind: "gst_2b_purchases", status: "exceptions", amount_basis: "total",
  source_total: "100.00", matched_total: "60.00", exception_total: "40.00", conservation_ok: true,
  tolerance_config: { amount_tolerance: "0.01" }, input_fingerprint: "f".repeat(64),
  idempotency_key: null, reviewed_by_user_id: null, reviewed_at: null, approved_by_user_id: null, approved_at: null,
  created_by_user_id: 1, created_at: "2026-04-01T00:00:00Z", updated_at: "2026-04-01T00:00:00Z",
  sources: [
    source("statutory", [{ row_id: "s1", gstin: "27AAA", invoice_number: "INV-1", total_amount: "100.00", invoice_date: "2026-01-15" }, { row_id: "s2" }, { row_id: "s3" }]),
    source("book", [{ row_id: "b1", gstin: "27AAA", invoice_number: "INV-1", total_amount: "236.00", date: "2025-11-02" }, { row_id: "b2" }]),
  ],
  matches: [{ id: 1, reconciliation_id: 5, source_row_ids: ["s2", "s3"], book_row_ids: ["b2"], journal_line_id: null, source_amount: "1", book_amount: "1", amount_difference: "0", comparison: {} }],
  exceptions: [exception(1), exception(2, { status: "resolved", code: "amount_mismatch", rule_explanation: "Tax value difference" })],
  ...extra,
});

test("kind options cover all backend kinds with labels", () => {
  assert.equal(RECON_KIND_OPTIONS.length, 9);
  assert.equal(reconKindLabel("gstr1_sales"), "GSTR-1 sales vs books");
  assert.equal(reconKindLabel("weird"), "weird");
  assert.match(sourceFileLabel("tds_26as"), /26AS/);
  assert.notEqual(sourceFileLabel("pf"), sourceFileLabel("gst_2b_purchases"));
});

test("reconCode pads backend ids", () => {
  assert.equal(reconCode(5), "RC-05");
  assert.equal(reconCode(123), "RC-123");
});

test("reconRow derives line counts and input name from sources", () => {
  const r = reconRow(recon());
  assert.equal(r.books, 2);
  assert.equal(r.source, 3);
  assert.equal(r.matched, 2);
  assert.equal(r.exceptions, 2);
  assert.equal(r.openExceptions, 1);
  assert.equal(r.input, "statutory.csv");
  assert.equal(r.pct, Math.round((2 / 3) * 100));
  assert.equal(reconRow(recon({ sources: [], matches: [], exceptions: [] })).input, "—");
  assert.equal(matchedLines(recon()), 2);
});

test("reconRow flags recons the matcher never compared, and stats skip them", () => {
  assert.equal(reconRow(recon()).notMatched, false);
  const pdf26as = recon({
    kind: "tds_26as", status: "imported", matches: [], exceptions: [],
    sources: [source("statutory", [], { original_filename: "26as.pdf", validation_status: "evidence_only" }), source("book", [{ row_id: "b1" }, { row_id: "b2" }])],
  });
  const row = reconRow(pdf26as);
  assert.equal(row.notMatched, true);
  assert.equal(row.tdsPage, true);
  assert.equal(tdsPageReconciles(pdf26as), true);
  assert.equal(tdsPageReconciles(recon()), false);
  assert.equal(reconRow(recon({ status: "imported" })).notMatched, true);
  // An unmatched recon must not pull the match rate down with its 0 matched lines.
  assert.equal(reconStats([recon(), pdf26as]).matchRate, reconStats([recon()]).matchRate);
  assert.equal(reconStats([pdf26as]).openExceptions, null);
});

test("reconRow and needsBooksFile read every statutory file", () => {
  const jan = source("statutory", [{ row_id: "F1:a" }, { row_id: "F1:b" }], { original_filename: "2B-jan.xlsx" });
  const feb = source("statutory", [{ row_id: "F2:a", invoice_number: "FEB-9" }], { id: 2, original_filename: "2B-feb.xlsx" });
  const r = recon({ sources: [jan, feb], matches: [], exceptions: [] });
  assert.equal(reconRow(r).source, 3);
  assert.equal(reconRow(r).input, "2B-jan.xlsx +1 more");
  assert.equal(needsBooksFile(r), true);
  assert.equal(needsBooksFile(recon({ sources: [source("statutory", [], { validation_status: "evidence_only" }), feb] })), true);
});

test("groupReconRows buckets by kind and keeps empty groups", () => {
  const groups = groupReconRows([recon({ id: 1 }), recon({ id: 2, kind: "pf" }), recon({ id: 3, kind: "tds_26as" })]);
  assert.deepEqual(groups.map((g) => g.label), ["GST", "TDS & statutory", "Bank"]);
  assert.deepEqual(groups.map((g) => g.rows.length), [1, 2, 0]);
  assert.deepEqual(groupReconRows([recon({ kind: "bank" })]).map((g) => g.rows.length), [0, 0, 1]);
});

test("reconStats aggregates", () => {
  const s = reconStats([recon(), recon({ id: 6, status: "approved", exceptions: [] })]);
  assert.equal(s.count, 2);
  assert.equal(s.approved, 1);
  assert.equal(s.openExceptions, 1);
  assert.equal(s.matchRate, "66.7%");
  assert.equal(s.tolerance, "±₹0.01");
  const empty = reconStats([]);
  assert.equal(empty.matchRate, null);
  assert.equal(empty.tolerance, null);
});

test("status transitions follow backend map and roles", () => {
  assert.deepEqual(nextReconStatuses("not_started"), ["imported"]);
  assert.deepEqual(nextReconStatuses("imported"), ["matched", "exceptions"]);
  assert.deepEqual(nextReconStatuses("exceptions"), ["reviewed"]);
  assert.deepEqual(nextReconStatuses("reviewed"), ["approved"]);
  assert.deepEqual(nextReconStatuses("approved"), []);
  assert.equal(reconTransitionAllowed("preparer", "reviewed"), true);
  assert.equal(reconTransitionAllowed("preparer", "approved"), false);
  assert.equal(reconTransitionAllowed("manager", "approved"), false);
  assert.equal(reconTransitionAllowed("partner", "approved"), true);
  assert.equal(reconTransitionAllowed("admin", "approved"), true);
  assert.equal(reconTransitionAllowed("client", "reviewed"), false);
  assert.equal(reconTransitionAllowed(null, "reviewed"), false);
});

test("exceptionRows join row amounts, month and reference from source rows", () => {
  const r = recon({ exceptions: [exception(1, { source_row_ids: ["s1"], book_row_ids: ["b1"], source_amount: "100.00" })] });
  const [row] = exceptionRows(r);
  assert.equal(row.ref, "27AAA · INV-1");
  assert.equal(row.books, 236);
  assert.equal(row.source, 100);
  assert.equal(row.delta, 136);
  assert.equal(row.month, "Nov 2025");
  assert.equal(row.reason, "In books, not in source");
  assert.equal(row.explained, false);
});

test("an exception shows the month of its return, else of its date in any usual format", () => {
  const r = recon({
    sources: [
      source("statutory", [{ row_id: "s1", invoice_date: "28/03/2026", return_period: "April" }], { evidence_reference: { financial_year: "2026-27" } }),
      source("statutory", [{ row_id: "s2", invoice_date: "15/01/2026" }, { row_id: "s3", invoice_date: "5-Feb-26" }]),
      source("book", [{ row_id: "b1", invoice_date: "2026-03-28" }]),
    ],
    exceptions: [
      exception(1, { source_row_ids: ["s1"] }),
      exception(2, { source_row_ids: ["s2"], book_row_ids: [] }),
      exception(3, { source_row_ids: ["s3"], book_row_ids: [] }),
    ],
  });
  assert.deepEqual(exceptionRows(r).map((e) => e.month), ["Apr 2026", "Jan 2026", "Feb 2026"]);
});

test("a GST exception names the books ledger holding the compared figure", () => {
  const purchase = { row_id: "b1", supplier: "Acme Traders", taxable_ledger: "Purchase @18%", tax_ledger: "Input CGST, Input SGST", voucher_number: "PUR-7", posting_date: "2026-03-28" };
  const r = recon({
    sources: [source("statutory", [{ row_id: "s1" }]), source("book", [purchase])],
    exceptions: [
      exception(1, { code: "TAX_MISMATCH", source_row_ids: ["s1"] }),
      exception(2, { code: "TAXABLE_MISMATCH", source_row_ids: ["s1"], book_row_ids: ["b1"] }),
      exception(3, { code: "AMOUNT_MISMATCH", source_row_ids: ["s1"], book_row_ids: ["b1"] }),
      exception(4, { code: "MISSING", source_row_ids: ["s1"], book_row_ids: [] }),
    ],
  });
  const rows = exceptionRows(r);
  assert.deepEqual(rows.map((e) => e.ledger), ["Input CGST, Input SGST", "Purchase @18%", "Acme Traders", null]);
  assert.deepEqual([rows[0].voucher, rows[0].posted], ["PUR-7", "28/03/2026"]);
  assert.deepEqual([rows[3].voucher, rows[3].posted], [null, null]);
  assert.deepEqual(rows.map((e) => e.inBooks), [true, true, true, false]);
});

const gstOf = (statutory, book, kind = "gst_2b_purchases") => exceptionRows(recon({
  kind,
  sources: [source("statutory", statutory ? [{ row_id: "s1", ...statutory }] : []), source("book", book ? [{ row_id: "b1", ...book }] : [])],
  exceptions: [exception(1, { source_row_ids: ["s1"], book_row_ids: ["b1"] })],
}))[0];
const filed = { gstin: "27AAA", supplier_name: "Acme Traders", invoice_number: "INV/00041", invoice_date: "08/04/2026" };
const booked = { gstin: "27AAA", supplier: "ACME TRADERS", invoice_number: "INV/00041", invoice_date: "2026-04-08", posting_date: "2026-04-11", voucher_number: "4100000007" };
const line = (from, number, date, extra = {}) => ({ from, party: null, gstin: null, number, date, ...extra });

test("a GST exception shows an invoice both files agree on once, with the posting date apart from its date", () => {
  const row = gstOf(filed, booked);
  assert.deepEqual(row.gst, { party: "Acme Traders", gstin: "27AAA", lines: [line("GSTR-2B and books", "INV/00041", "08/04/2026")] });
  assert.deepEqual([row.voucher, row.posted], ["4100000007", "11/04/2026"]);
  assert.equal(row.ref, "27AAA · INV/00041");
});

test("a GST exception shows both references where the files differ", () => {
  assert.deepEqual(gstOf(filed, { ...booked, invoice_number: "41" }).gst.lines, [line("GSTR-2B", "INV/00041", "08/04/2026"), line("Books", "41", "08/04/2026")]);
  assert.deepEqual(gstOf(filed, { ...booked, invoice_date: "2026-04-01" }).gst.lines, [line("GSTR-2B", "INV/00041", "08/04/2026"), line("Books", "INV/00041", "01/04/2026")]);
  // Paired on the amount: another party's name, or the supplier's GSTIN in another state, is shown on the books line.
  assert.deepEqual(gstOf(filed, { ...booked, supplier: "Acme Agencies", gstin: "29AAA" }).gst, {
    party: "Acme Traders", gstin: "27AAA",
    lines: [line("GSTR-2B", "INV/00041", "08/04/2026"), line("Books", "INV/00041", "08/04/2026", { party: "Acme Agencies", gstin: "29AAA" })],
  });
});

test("a GST exception in one file only shows that file's reference", () => {
  assert.deepEqual(gstOf(filed, null).gst, { party: "Acme Traders", gstin: "27AAA", lines: [line("GSTR-2B", "INV/00041", "08/04/2026")] });
  assert.deepEqual(gstOf(null, booked).gst, { party: "ACME TRADERS", gstin: "27AAA", lines: [line("Books", "INV/00041", "08/04/2026")] });
});

test("a GST reference shows what an older or uploaded file has, and nothing for the rest", () => {
  // A number typed as a number in Excel, a date SAP could not read, blank cells.
  assert.deepEqual(gstOf({ invoice_number: 41 }, { invoice_number: "41", invoice_date: "", supplier: "" }).gst, { party: null, gstin: null, lines: [line("GSTR-2B and books", "41", null)] });
  assert.deepEqual(gstOf({ gstin: "27AAA" }, { ...booked, gstin: "", invoice_date: "8.4.26" }).gst, { party: "ACME TRADERS", gstin: "27AAA", lines: [line("GSTR-2B", null, null), line("Books", "INV/00041", "08/04/2026")] });
  assert.equal(gstOf({ invoice_number: "1", invoice_date: "in April" }, null).gst.lines[0].date, "in April");
  assert.equal(gstOf({ taxable_amount: "5" }, null).gst, null);
  assert.equal(gstOf(null, null).gst, null);
});

test("a GSTR-1 exception names the customer, never the company's own GSTIN, and other kinds have no GST reference", () => {
  const sale = { supplier_gstin: "27OWN", gstin: "", customer: "Walk-in", invoice_number: "S-1", invoice_date: "2026-04-02" };
  assert.deepEqual(gstOf(null, sale, "gstr1_sales").gst, { party: "Walk-in", gstin: null, lines: [line("Books", "S-1", "02/04/2026")] });
  assert.equal(gstOf({ reference: "3.1(a)" }, { reference: "3.1(a)" }, "gstr3b_books").gst.lines[0].from, "GSTR-3B and books");
  for (const kind of ["bank", "tds_26as", "pf"]) assert.equal(gstOf(filed, booked, kind).gst, null);
});

test("exceptionRows tolerate missing rows and mark non-open as explained", () => {
  const rows = exceptionRows(recon({ exceptions: [exception(1, { book_row_ids: ["zz1"] }), exception(2, { book_row_ids: ["zz2"], status: "resolved" })] }));
  assert.equal(rows[0].books, null);
  assert.equal(rows[0].month, null);
  assert.equal(rows[0].ref, "zz1");
  assert.equal(rows[1].explained, true);
});

test("exceptionReasonCounts counts by code", () => {
  const counts = exceptionReasonCounts(recon());
  assert.deepEqual(counts.map((c) => [c.label, c.count]), [["In books, not in source", 1], ["Tax value difference", 1]]);
});

test("parseRowsJson validates an array of objects", () => {
  assert.deepEqual(parseRowsJson("[]"), { ok: true, rows: [] });
  assert.deepEqual(parseRowsJson(""), { ok: true, rows: [] });
  assert.equal(parseRowsJson("{").ok, false);
  assert.equal(parseRowsJson('{"a":1}').ok, false);
  assert.equal(parseRowsJson("[1]").ok, false);
  assert.equal(parseRowsJson('[{"amount":1}]').ok, true);
});

test("books file is required for a CSV or XLSX source and optional only for a PDF source", () => {
  assert.equal(bookFileLabel("gst_2b_purchases"), "Purchase register");
  assert.equal(booksFileRequired("GSTR2B_012026.xlsx"), true);
  assert.equal(booksFileRequired("2b.csv"), true);
  assert.equal(booksFileRequired("GSTR3B.PDF"), false);
  assert.equal(booksFileRequired(null), false);
});

test("needsBooksFile flags a matchable reconciliation that has no books source", () => {
  const statutory = source("statutory", [{ row_id: "s1" }]);
  assert.equal(needsBooksFile(recon({ sources: [statutory] })), true);
  assert.equal(needsBooksFile(recon({ sources: [statutory, source("book", [{ row_id: "b1" }])] })), false);
  assert.equal(needsBooksFile(recon({ sources: [source("statutory", [], { validation_status: "evidence_only" })] })), false);
  assert.equal(needsBooksFile(recon({ status: "approved", sources: [statutory] })), false);
});

test("discarded reconciliations drop out of stats and actions", () => {
  const s = reconStats([recon(), recon({ id: 6, status: "discarded" })]);
  assert.equal(s.count, 1);
  assert.equal(s.openExceptions, 1);
  assert.deepEqual(nextReconStatuses("discarded"), []);
  assert.equal(needsBooksFile(recon({ status: "discarded", sources: recon().sources.filter((x) => x.source_role !== "book") })), false);
  assert.deepEqual(["not_started", "imported", "matched", "exceptions", "reviewed", "approved", "discarded"].filter(canDiscardRecon), ["not_started", "imported", "matched", "exceptions"]);
});

test("bank exceptions put books-only items in the books column and the statement in the right order", () => {
  const r = recon({
    kind: "bank",
    sources: [source("book", [{ row_id: "ledger:7", voucher: "PMT-9", date: "2026-03-30", credit: "40000.00" }])],
    exceptions: [
      exception(1, { code: "BOOKS_ONLY", book_row_ids: ["ledger:7"], source_amount: "-40000.00" }),
      exception(2, { code: "BANK_ONLY", book_row_ids: [], source_row_ids: ["bank:2"], source_amount: "-118.00" }),
    ],
  });
  const [booksOnly, bankOnly] = exceptionRows(r);
  assert.deepEqual([booksOnly.ref, booksOnly.books, booksOnly.source], ["PMT-9", -40000, null]);
  assert.deepEqual([bankOnly.books, bankOnly.source], [null, -118]);
  assert.equal(sourceFileLabel("bank"), "Bank statement (CSV or XLSX)");

  const lines = bankStatementLines({ ledger_account_id: 1, ledger_name: "HDFC", book_closing_balance: "1000.00", cheques_not_presented: "0.00", deposits_not_credited: "0.00", bank_credits_not_in_books: "0.00", bank_debits_not_in_books: "50.00", expected_bank_balance: "950.00", statement_closing_balance: "950.00", difference: "0.00" });
  assert.equal(lines[0].label, "Balance as per books (HDFC)");
  assert.deepEqual(lines.at(-1), { label: "Unexplained difference", value: "0.00", total: true });
});

test("every kind has a guide; TDS kinds point to the TDS page; only bank gets a day window", () => {
  for (const { value } of RECON_KIND_OPTIONS) {
    const g = RECON_GUIDES[value];
    assert.ok(g.source && g.books && g.matchedOn, value);
  }
  assert.equal(RECON_GUIDES.tds_26as.note.to, "/app/tds");
  assert.equal(RECON_GUIDES.pf.note.to, "/app/payroll");
  assert.equal(RECON_GUIDES.esi.note.to, "/app/payroll");
  assert.equal(RECON_GUIDES.gst_2b_purchases.note, undefined);
  assert.match(RECON_GUIDES.bank.books, /no extra file/);
});

test("PDF returns show the figures read, the read error, or that the PDF is not a return", () => {
  const pdf = (name, ref) => source("statutory", [], { original_filename: name, validation_status: "evidence_only", evidence_reference: ref });
  const r = recon({
    kind: "gstr3b_books",
    status: "imported",
    sources: [
      pdf("3b-apr.pdf", { extraction: "gstr3b", return_summary: { form: "gstr3b", gstin: "27AAA", period: "April", not_read: ["3.2", "5"], tables: { "3.1(a)": { taxable_value: "1000.00", igst: "180.00", cgst: null, sgst: null, cess: "0.00" }, "4C": { igst: "50.00", cgst: "0.00", sgst: "0.00", cess: "0.00" } } } }),
      pdf("bad.pdf", { extraction: "failed", extraction_error: "table 3.1(a) not found" }),
      pdf("letter.pdf", { extraction: "not_performed" }),
    ],
  });
  assert.equal(isEvidenceOnly(r), true);
  assert.equal(isEvidenceOnly(recon()), false);
  const [threeB, bad, letter] = returnSummaries(r);
  assert.equal(threeB.form, "GSTR-3B");
  assert.equal(threeB.error, null);
  assert.equal(threeB.notRead, "Tables not read from this PDF: 3.2, 5. Check them on the return itself.");
  assert.equal(bad.notRead, null);
  assert.deepEqual(threeB.columns.map((c) => c.key), ["taxable_value", "igst", "cgst", "sgst", "cess"]);
  assert.equal(threeB.rows[0].label, "Outward taxable supplies");
  assert.equal(threeB.rows[0].values.igst, "180.00");
  assert.equal(threeB.rows[0].values.cgst, null);
  assert.equal(threeB.rows[1].values.taxable_value, null);
  assert.match(bad.error, /table 3\.1\(a\) not found/);
  assert.match(letter.error, /Not a GSTR-3B or GSTR-1/);
  assert.deepEqual(returnSummaries(recon()), []);
});

test("PDF returns show the Tally books figures beside each table, flagging differences", () => {
  const pdf = (tables) => source("statutory", [], { original_filename: "r.pdf", validation_status: "evidence_only", evidence_reference: { extraction: "gstr1", return_summary: { form: "gstr1", tables } } });
  const r = recon({
    kind: "gstr1_sales",
    status: "imported",
    sources: [
      pdf({ "4A": { value: "200.00", igst: "36.00" }, "5": { value: "0.00", igst: "0.00" }, "7": { value: "450.00", igst: "27.00" } }),
      source("book", [{ row_id: "tally:4A", reference: "4A", value: "200.00", igst: "36.00" }, { row_id: "tally:B2C", reference: "B2C", value: "460.00", igst: "27.00" }]),
    ],
  });
  const [view] = returnSummaries(r);
  assert.equal(view.hasBooks, true);
  const byCode = Object.fromEntries(view.rows.map((row) => [row.code, row]));
  assert.deepEqual(byCode["4A"].differs, []);
  assert.equal(byCode["5"].books, null);
  assert.deepEqual(byCode["5 + 7"].values, { value: "450.00", igst: "27.00" });
  assert.deepEqual(byCode["5 + 7"].differs, ["value"]);
  assert.equal(TALLY_BOOK_KINDS.has("pf"), false);
  assert.equal(TALLY_BOOK_KINDS.has("gstr3b_books"), true);
});

test("each monthly PDF return is set beside the Tally figures of its own month", () => {
  const pdf = (name, period, tables) => source("statutory", [], { original_filename: name, validation_status: "evidence_only", evidence_reference: { extraction: "gstr1", return_summary: { form: "gstr1", financial_year: "2025-26", period, tables } } });
  const r = recon({
    kind: "gstr1_sales",
    status: "imported",
    sources: [
      pdf("sep.pdf", "September", { "4A": { value: "556053.20", igst: "100089.58" } }),
      pdf("may.pdf", "May", { "4A": { value: "0.00", igst: "0.00" }, "6A": { value: "0.00", igst: "0.00" } }),
      source("book", [
        { row_id: "tally:2025-09:4A", reference: "4A", month: "2025-09", value: "556053.00", igst: "100088.64", ledger: "Sales, Output IGST" },
        { row_id: "tally:2026-03:4A", reference: "4A", month: "2026-03", value: "2941404.84", igst: "245679.72" },
      ]),
    ],
  });
  const [sep, may] = returnSummaries(r);
  assert.deepEqual(sep.rows[0].books, { value: "556053.00", igst: "100088.64" });
  assert.deepEqual(sep.rows[0].differs, ["value", "igst"]);
  assert.match(sep.booksFrom, /Tally vouchers for September 2025/);
  assert.deepEqual([sep.rows[0].ledger, may.rows[0].ledger], ["Sales, Output IGST", null]);
  // no Tally sales in May: 0 for a table Tally works out, nothing for one it does not
  assert.deepEqual(may.rows[0].books, { value: "0.00", igst: "0.00" });
  assert.equal(may.rows[1].books, null);
});

test("an uploaded GSTR-1 register is totalled into the return's tables for the PDF's month", () => {
  const pdf = (name, period, tables) => source("statutory", [], { original_filename: name, validation_status: "evidence_only", evidence_reference: { extraction: "gstr1", return_summary: { form: "gstr1", financial_year: "2026-27", period, tables } } });
  const line = (type, date, extra = {}) => ({ type, "supplier invoice date": date, "taxable value of goods or service": 0, "igst amount": 0, "cgst amount": 0, "sgst amount": 0, "cess amount": 0, ...extra });
  const register = [
    line("B2B", "2026-10-01T00:00:00", { "taxable value of goods or service": "1,000", "igst amount": 180 }),
    line("B2B", "2026-10-05T00:00:00", { "taxable value of goods or service": 500, "cgst amount": 45, "sgst amount": 45 }),
    line("B2CS", "2026-10-02T00:00:00", { "taxable value of goods or service": 100, "cgst amount": 9, "sgst amount": 9 }),
    line("NIL", "2026-10-03T00:00:00", { "total nil rated outward supplies": 70, "total non gst outward supplies": 30 }),
    // a credit note falls in its own month and counts negative; a debit note counts positive
    line("CDNR", "2026-09-28T00:00:00", { "credit/debit note type": "C", "credit/debit note date": "2026-10-08T00:00:00", "taxable value of goods or service": 200, "igst amount": 36 }),
    line("CDNR", "2026-10-01T00:00:00", { "credit/debit note type": "D", "credit/debit note date": "2026-10-09T00:00:00", "taxable value of goods or service": 50, "igst amount": 9 }),
    { type: "B2B", invoice_date: "2027-01-15", taxable_amount: "7.00" }, // as the server stores a SAP sales register
  ];
  const r = recon({
    kind: "gstr1_sales",
    status: "imported",
    sources: [
      pdf("oct.pdf", "October", {
        "4A": { value: "1500.00", igst: "180.00", cgst: "45.00", sgst: "45.00", cess: "0.00" },
        "6A": { value: "0.00", igst: "0.00", cess: "0.00" },
        "7": { value: "100.00", igst: "0.00", cgst: "9.00", sgst: "9.00", cess: "0.00" },
        "8": { value: "100.00", nil: "70.00", exempted: "0.00", non_gst: "30.00" },
        "9B-CDNR": { value: "-150.00", igst: "-20.00", cgst: "0.00", sgst: "0.00", cess: "0.00" },
      }),
      pdf("apr.pdf", "April", { "4A": { value: "9.00", igst: "0.00", cgst: "0.00", sgst: "0.00", cess: "0.00" } }),
      pdf("jan.pdf", "January", { "4A": { value: "7.00", igst: "0.00", cgst: "0.00", sgst: "0.00", cess: "0.00" } }),
      source("book", register, { original_filename: "ZGST-01.xlsx" }),
    ],
  });
  const [oct, apr, jan] = returnSummaries(r);
  const byCode = Object.fromEntries(oct.rows.map((row) => [row.code, row]));
  assert.equal(oct.hasBooks, true);
  assert.match(oct.booksFrom, /ZGST-01\.xlsx for October 2026/);
  assert.equal(oct.booksNote, null);
  assert.equal(byCode["4A"].books.value, "1500.00");
  assert.deepEqual(byCode["4A"].differs, []);
  assert.equal(byCode["6A"].books.value, "0.00");
  assert.equal(byCode["6A"].books.cgst, null);
  assert.equal(byCode["5 + 7"].books.cgst, "9.00");
  assert.deepEqual([byCode["8"].books.value, byCode["8"].books.nil, byCode["8"].books.non_gst], ["100.00", "70.00", "30.00"]);
  assert.deepEqual([byCode["9B-CDNR"].books.value, byCode["9B-CDNR"].books.igst], ["-150.00", "-27.00"]);
  assert.deepEqual(byCode["9B-CDNR"].differs, ["igst"]);
  assert.equal(apr.hasBooks, false);
  assert.match(apr.booksNote, /no rows for April 2026; its rows are dated October 2026, January 2027/);
  assert.equal(jan.rows[0].books.value, "7.00");
});

test("every exception on a row shows that row's amount, not the 0 kept for totals", () => {
  const r = recon({
    exceptions: [
      exception(1, { code: "GSTIN_MISMATCH", source_row_ids: ["s1"], book_row_ids: ["b1"], source_amount: "100.00" }),
      exception(2, { code: "AMOUNT_MISMATCH", source_row_ids: ["s1"], book_row_ids: ["b1"], source_amount: "0" }),
    ],
  });
  assert.deepEqual(exceptionRows(r).map((e) => [e.books, e.source, e.delta]), [[236, 100, 136], [236, 100, 136]]);
});

test("an exception on taxable value or tax shows those figures, not equal invoice totals", () => {
  const r = recon({
    sources: [
      { source_role: "statutory", rows: [{ row_id: "s1", invoice_value: "147.00", taxable_amount: "124.50", tax_amount: "22.50" }] },
      { source_role: "book", rows: [{ row_id: "b1", invoice_value: "147.00", taxable_amount: "147.00", tax_amount: "0" }] },
    ],
    exceptions: [
      exception(1, { code: "TAXABLE_MISMATCH", source_row_ids: ["s1"], book_row_ids: ["b1"] }),
      exception(2, { code: "TAX_MISMATCH", source_row_ids: ["s1"], book_row_ids: ["b1"] }),
    ],
  });
  assert.deepEqual(exceptionRows(r).map((e) => [e.books, e.source, e.delta]), [[147, 124.5, 22.5], [0, 22.5, -22.5]]);
});

test("fileNotes lists only the files the server left a note on", () => {
  const source = (id, evidence_reference) => ({ id, original_filename: `f${id}.xlsx`, evidence_reference });
  assert.deepEqual(fileNotes({ sources: [source(1, { notes: ["Totals not checked."] }), source(2, { notes: [] }), source(3, {})] }), [{ file: "f1.xlsx", notes: ["Totals not checked."] }]);
});

test("matchNotes lists only the matches that carry a note", () => {
  const match = (id, comparison) => ({ id, source_row_ids: [`s${id}`], book_row_ids: [`b${id}`], comparison });
  assert.deepEqual(matchNotes({ matches: [match(1, { identity: "12", note: "Matched on the amount only." }), match(2, { identity: "13" }), match(3, undefined)] }), ["Matched on the amount only."]);
});

test("the purchases a GSTR-2B never lists are one row with their total", () => {
  const r = recon({
    sources: [source("book", [{ row_id: "b1", supplier: "Grower 1", invoice_value: "100" }, { row_id: "b2", supplier: "Grower 2", invoice_value: "250.5" }])],
    exceptions: [exception(1, { code: "NOT_IN_GSTR2B", source_row_ids: [], book_row_ids: ["b1", "b2"] })],
  });
  const [row] = exceptionRows(r);
  assert.deepEqual([row.ref, row.books, row.source, row.delta, row.ledger, row.inBooks], ["2 purchases", 350.5, null, null, null, true]);
});
