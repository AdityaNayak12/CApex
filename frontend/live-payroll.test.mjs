import assert from "node:assert/strict";
import test from "node:test";
import { accountLines, booksRows, exceptionTotals, monthsWithoutReturn, packFor, payrollCodeLabel, splitSources } from "./src/lib/live/payroll.ts";

const source = (id, kind, extra = {}) => ({ id, scheme: kind === "register" ? "payroll" : "pf", kind, original_filename: `${kind}-${id}.csv`, content_sha256: "x", row_count: 0, rows: [], meta: {}, created_at: "", ...extra });

test("packFor picks the scheme's pack whose year holds the period start", () => {
  const pack = (name, from, to) => ({ pack: name, version: "1", law: "", effective_from: from, effective_to: to, approved_by: null, signed_off: false, sha256: "" });
  const packs = [pack("pf", "2025-04-01", "2026-03-31"), pack("pf", "2026-04-01", "2027-03-31"), pack("esi", "2026-04-01", "2027-03-31")];
  assert.equal(packFor(packs, "pf", "2026-04-01"), packs[1]);
  assert.equal(packFor(packs, "esi", "2026-04-01"), packs[2]);
  assert.equal(packFor(packs, "esi", "2025-04-01"), null);
});

test("returns are listed by wage month and months without one are flagged", () => {
  const sources = [
    source(1, "register", { rows: [{ month: "2026-04" }, { month: "2026-05" }, { month: "2026-06" }, { month: "2026-05" }] }),
    source(3, "return", { meta: { wage_month: "2026-06" } }),
    source(2, "return", { meta: { wage_month: "2026-04" } }),
    source(4, "challan"),
  ];
  const { register, returns, challans } = splitSources(sources);
  assert.deepEqual([register.length, returns.map((s) => s.id), challans.length], [1, [2, 3], 1]);
  assert.deepEqual(monthsWithoutReturn(sources), ["2026-05"]);
});

test("exception totals count open items and sum interest and damages over all", () => {
  const e = (state, amount, interest, damages) => ({ state, amount, interest, damages });
  assert.deepEqual(exceptionTotals([e("open", "100.00", "1.20", "0.25"), e("accepted", "50", "2", "1"), e("open", "10", "0", "0")]), { open: 2, openAmount: 110, interest: 3.2, damages: 1.25 });
  assert.equal(payrollCodeLabel("LATE_DEPOSIT"), "Late deposit");
  assert.equal(payrollCodeLabel("NEW_CODE"), "NEW_CODE");
});

test("account lines show paid against due, or only what was due when the listing has no split", () => {
  const accounts = [{ accounts: ["1"], due: "2350", deposited: "1950", short: true }, { accounts: ["2"], due: "500", deposited: "493", short: false }];
  assert.deepEqual(accountLines({ accounts }, String), [{ label: "A/c 1", text: "1950 of 2350", short: true }, { label: "A/c 2", text: "493 of 500", short: false }]);
  assert.deepEqual(accountLines({ accounts: [{ accounts: ["1", "10"], due: "3600", deposited: null }] }, String), [{ label: "A/c 1 and 10", text: "3600 due", short: false }]);
  assert.deepEqual(accountLines({}, String), []);
});

test("books rows are the months then the total, and older runs have none", () => {
  const row = (month) => ({ month, salary: "0", credited: "0", employee_share: "0", employer_share: "0", estimated: false, paid: "0", challans: "0" });
  const books = { ledgers: ["PF Payable"], closing_payable: null, expected_payable: null };
  assert.deepEqual(booksRows({ ...books, months: [row("2026-04")], total: row("Total") }).map((r) => r.month), ["2026-04", "Total"]);
  assert.deepEqual(booksRows({ ...books, months: [], total: row("Total") }).map((r) => r.month), ["Total"]);
  assert.deepEqual(booksRows(books), []);
  assert.deepEqual(booksRows(null), []);
});
