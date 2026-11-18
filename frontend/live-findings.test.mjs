import assert from "node:assert/strict";
import test from "node:test";
import {
  FINDING_STATES,
  FINDING_TRANSITIONS,
  allowedTransitions,
  appendNote,
  filterFindings,
  findingCode,
  mergeFindings,
  nextProgress,
  packFor,
  parseNotes,
  scrutinyBlocked,
  severityBucket,
  stageFor,
  summarizeFindings,
  summaryFromCounts,
  toFindingView,
  voucherLabel,
} from "./src/lib/live/findings.ts";

const labels = {
  ruleLabel: (r) => ({ normal_balance_check: "Abnormal balance" })[r] ?? r.replaceAll("_", " "),
  formatSeverity: (s) => (s?.toLowerCase() === "error" ? "CRITICAL" : s?.toUpperCase() || ""),
};

const api = (over = {}) => ({
  id: 31,
  rule_name: "FOR-DUPLICATE",
  rule_id: "FOR-DUPLICATE",
  severity: "warning",
  message: "Entry duplicates another entry",
  explanation: "Journal entry duplicates another entry.",
  suggested_action: "Confirm the source document.",
  fingerprint: "a".repeat(64),
  status: "open",
  assignee_id: null,
  auditor_notes: null,
  journal_refs: [12, 40],
  evidence_refs: [{ id: 1 }],
  created_at: "2025-11-14T08:30:00",
  ...over,
});

test("FINDING_TRANSITIONS is copied verbatim from backend/app/audit/findings.py", () => {
  assert.deepEqual(FINDING_STATES, ["open", "assigned", "investigating", "client_query", "resolved", "accepted_risk", "false_positive"]);
  assert.deepEqual([...FINDING_TRANSITIONS.open].sort(), ["assigned", "client_query", "false_positive", "investigating", "open"]);
  assert.deepEqual([...FINDING_TRANSITIONS.assigned].sort(), ["assigned", "client_query", "investigating", "open"]);
  assert.deepEqual([...FINDING_TRANSITIONS.investigating].sort(), ["accepted_risk", "client_query", "false_positive", "investigating", "open", "resolved"]);
  assert.deepEqual([...FINDING_TRANSITIONS.client_query].sort(), ["client_query", "false_positive", "investigating", "open", "resolved"]);
  assert.deepEqual([...FINDING_TRANSITIONS.resolved].sort(), ["investigating", "open", "resolved"]);
  assert.deepEqual([...FINDING_TRANSITIONS.accepted_risk].sort(), ["accepted_risk", "investigating", "open"]);
  assert.deepEqual([...FINDING_TRANSITIONS.false_positive].sort(), ["false_positive", "investigating", "open"]);
});

test("allowedTransitions excludes the current state and follows the backend table", () => {
  const fromOpen = allowedTransitions("open", "finding").map((t) => t.to);
  assert.deepEqual(fromOpen, ["assigned", "investigating", "client_query", "false_positive"]);
  assert.ok(!fromOpen.includes("resolved"));
  const fromInv = allowedTransitions("investigating", "finding").map((t) => t.to);
  assert.deepEqual(fromInv, ["client_query", "resolved", "accepted_risk", "false_positive", "open"]);
  assert.deepEqual(allowedTransitions("resolved", "finding").map((t) => t.to), ["investigating", "open"]);
  assert.deepEqual(allowedTransitions("bogus", "finding"), []);
  const t = allowedTransitions("open", "finding")[0];
  assert.deepEqual(t, { to: "assigned", label: "Assign", apiStatus: "assigned" });
});

test("legacy exception rows only offer PENDING / REVIEWED / CLEARED", () => {
  const t = allowedTransitions("open", "exception");
  assert.deepEqual(t.map((x) => x.apiStatus), ["REVIEWED", "CLEARED"]);
  assert.deepEqual(t.map((x) => x.to), ["investigating", "resolved"]);
  assert.deepEqual(allowedTransitions("resolved", "exception").map((x) => x.apiStatus), ["PENDING", "REVIEWED"]);
});

test("severity buckets use formatSeverity output", () => {
  assert.equal(severityBucket("CRITICAL"), "Critical");
  assert.equal(severityBucket("WARNING"), "High");
  assert.equal(severityBucket("INFO"), "Medium");
  assert.equal(severityBucket("whatever"), "Low");
});

test("packFor derives the pack from the rule code", () => {
  assert.equal(packFor("FOR-DUPLICATE"), "Forensic");
  assert.equal(packFor("manufacturing_low_inventory_movement"), "Manufacturing");
  assert.equal(packFor("SA-570-GOING-CONCERN"), "Compliance");
  assert.equal(packFor("tds_liability_check"), "Compliance");
  assert.equal(packFor("normal_balance_check"), "Core");
  assert.equal(packFor("ANALYTICS-MAPPING"), "Core");
});

test("toFindingView maps an engagement finding", () => {
  const v = toFindingView(api({ status: "PENDING", severity: "error", assignee_id: 7, auditor_notes: "n1" }), "finding", labels);
  assert.equal(v.id, "31");
  assert.equal(v.code, "F-0031");
  assert.equal(findingCode(5), "F-0005");
  assert.equal(v.rule, "FOR-DUPLICATE");
  assert.equal(v.pack, "Forensic");
  assert.equal(v.severity, "Critical");
  assert.equal(v.status, "open");
  assert.equal(v.assignee, "User #7");
  assert.equal(v.voucher, "JE #12, JE #40");
  assert.equal(v.date, "14 Nov 2025");
  assert.equal(v.amount, null);
  assert.equal(v.evidenceCount, 1);
  assert.equal(v.account, "Entity-wide");
  assert.equal(v.source, "finding");
  assert.equal(v.action, "Confirm the source document.");
  assert.match(v.fingerprint, /^fp:aaaa…aaaa$/);
});

test("mergeFindings enriches account names and appends exception-only rows", () => {
  const fs = [api({ id: 2, severity: "warning" }), api({ id: 1, severity: "error" })];
  const ex = [
    { id: 1, rule_name: "normal_balance_check", severity: "error", message: "m1", ledger_account_name: "HDFC Bank", status: "PENDING", auditor_notes: null, created_at: "2025-10-01T00:00:00" },
    { id: 9, rule_name: "normal_balance_check", severity: "error", message: "m9", ledger_account_name: "Cash", status: "REVIEWED", auditor_notes: null, created_at: "2025-10-02T00:00:00" },
  ];
  const out = mergeFindings(fs, ex, labels);
  assert.deepEqual(out.map((v) => v.id), ["1", "9", "2"]);
  assert.equal(out[0].account, "HDFC Bank");
  assert.equal(out[1].source, "exception");
  assert.equal(out[1].status, "investigating");
  assert.equal(out[1].rule, "Abnormal balance");
  assert.equal(out[2].severity, "High");
});

test("filterFindings applies severity, status, pack and search", () => {
  const vs = mergeFindings([api({ id: 1, severity: "error" }), api({ id: 2, rule_id: "x_rule", rule_name: "x_rule", status: "resolved" })], [], labels);
  assert.equal(filterFindings(vs, { sev: "Critical", st: "All", pack: "All", q: "" }).length, 1);
  assert.equal(filterFindings(vs, { sev: "All", st: "resolved", pack: "All", q: "" }).length, 1);
  assert.equal(filterFindings(vs, { sev: "All", st: "All", pack: "Forensic", q: "" }).length, 1);
  assert.equal(filterFindings(vs, { sev: "All", st: "All", pack: "All", q: "x_rule" }).length, 1);
});

test("summarizeFindings counts open / closed / client_query / unassigned", () => {
  const vs = mergeFindings(
    [api({ id: 1, status: "open" }), api({ id: 2, status: "client_query" }), api({ id: 3, status: "resolved" }), api({ id: 4, status: "investigating" })],
    [],
    labels,
  );
  assert.deepEqual(summarizeFindings(vs), { open: 3, closed: 1, awaitingClient: 1, unassigned: 1 });
});

test("notes parse and append", () => {
  assert.deepEqual(parseNotes(null), []);
  assert.deepEqual(parseNotes("a\n\n b \n\n\nc"), ["a", "b", "c"]);
  assert.equal(appendNote(null, " hi "), "hi");
  assert.equal(appendNote("one", "two"), "one\n\ntwo");
  assert.equal(appendNote("one", "   "), "one");
});

test("progress animates toward but never reaches 100 on its own", () => {
  let p = 0;
  for (let i = 0; i < 500; i += 1) p = nextProgress(p);
  assert.ok(p > 85 && p < 100);
  assert.ok(nextProgress(0) > 0);
  assert.equal(stageFor(0), 0);
  assert.equal(stageFor(30), 1);
  assert.equal(stageFor(80), 3);
  assert.equal(stageFor(100), 3);
});

test("scrutinyBlocked only for unusable readiness", () => {
  assert.equal(scrutinyBlocked("PARTIAL"), true);
  assert.equal(scrutinyBlocked("INVALID"), true);
  assert.equal(scrutinyBlocked("READY"), false);
  assert.equal(scrutinyBlocked("READY_WITH_WARNINGS"), false);
  assert.equal(scrutinyBlocked("not_started"), false);
});

test("truncationNotice speaks only when the server cut a list", async () => {
  const { truncationNotice } = await import("./src/lib/live/findings.ts");
  assert.equal(truncationNotice([{ rows: [1, 2], total: 2 }, { rows: [], total: 0 }]), null);
  assert.equal(truncationNotice([{ rows: new Array(5000), total: 7342 }, { rows: [1], total: 1 }]), "Showing 5,001 of 7,343 findings. Filters and search cover only the rows shown.");
});

test("summaryFromCounts matches summarizeFindings on the same counts", () => {
  assert.deepEqual(summaryFromCounts({ open: 3, assigned: 1, client_query: 2, resolved: 4, false_positive: 1 }), { open: 6, closed: 5, awaitingClient: 2, unassigned: 3 });
  assert.deepEqual(summaryFromCounts({}), { open: 0, closed: 0, awaitingClient: 0, unassigned: 0 });
});

test("voucherLabel says how many refs the slim list left out", () => {
  assert.equal(voucherLabel([1, 2]), "JE #1, JE #2");
  assert.equal(voucherLabel([1, 2], 2), "JE #1, JE #2");
  assert.equal(voucherLabel([1, 2], 9), "JE #1, JE #2 +7 more");
  assert.equal(voucherLabel([], 0), "—");
});

test("listFindings sends only the filters that are set", async () => {
  const { listFindings } = await import("./src/audit-api.ts");
  const urls = [];
  const authFetch = async (url) => {
    urls.push(url);
    return new Response("[]", { headers: { "X-Total-Count": "0" } });
  };
  await listFindings("http://api", authFetch, 7);
  await listFindings("http://api", authFetch, 7, { severityBucket: "High", pack: "Forensic", q: "100%", sort: "severity", limit: 100, offset: 200 });
  assert.equal(urls[0], "http://api/engagements/7/findings");
  assert.equal(urls[1], "http://api/engagements/7/findings?severity_bucket=High&pack=Forensic&q=100%25&sort=severity&limit=100&offset=200");
});
