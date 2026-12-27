import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

import {
  createConnectorToken,
  listConnectorTokens,
  parseServerTimestamp,
  formatServerTimestamp,
  getTallySync,
  revokeConnectorToken,
  tallyBindingLabel,
} from "./src/audit-api.ts";
import { engagementForSync, parseSyncLink, setupSteps, syncJustEnded } from "./src/lib/live/connector.ts";
import { canManageConnector } from "./src/permissions.ts";

const jsonResponse = (body, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

test("listConnectorTokens calls GET /connector/tokens", async () => {
  let request;
  const authFetch = async (url, options) => {
    request = { url, options };
    return jsonResponse([{ id: 1, name: "Office PC", token_prefix: "abcd1234", created_at: "2026-10-27T00:00:00Z", last_used_at: null, revoked_at: null, created_by_email: "a@b.c" }]);
  };
  const rows = await listConnectorTokens("https://api.example/", authFetch);
  assert.equal(request.url, "https://api.example/connector/tokens");
  assert.equal(request.options, undefined);
  assert.equal(rows[0].token_prefix, "abcd1234");
});

test("createConnectorToken POSTs the trimmed name and returns the plaintext token", async () => {
  let request;
  const authFetch = async (url, options) => {
    request = { url, options };
    return jsonResponse({ id: 2, name: "Office PC", token: "tcn_secret", token_prefix: "secret", created_at: "2026-10-27T00:00:00Z" }, 201);
  };
  const created = await createConnectorToken("https://api.example", authFetch, "  Office PC  ");
  assert.equal(request.url, "https://api.example/connector/tokens");
  assert.equal(request.options.method, "POST");
  assert.deepEqual(JSON.parse(request.options.body), { name: "Office PC" });
  assert.equal(created.token, "tcn_secret");
});

test("createConnectorToken surfaces server errors", async () => {
  const authFetch = async () => jsonResponse({ detail: "Not allowed" }, 403);
  await assert.rejects(() => createConnectorToken("https://api.example", authFetch, "x"), /Not allowed/);
});

test("revokeConnectorToken sends DELETE and accepts 204", async () => {
  let request;
  const authFetch = async (url, options) => {
    request = { url, options };
    return new Response(null, { status: 204 });
  };
  await revokeConnectorToken("https://api.example", authFetch, 7);
  assert.equal(request.url, "https://api.example/connector/tokens/7");
  assert.equal(request.options.method, "DELETE");
});

test("revokeConnectorToken surfaces server errors", async () => {
  const authFetch = async () => jsonResponse({ detail: "Token not found" }, 404);
  await assert.rejects(() => revokeConnectorToken("https://api.example", authFetch, 7), /Token not found/);
});

test("connector management is limited to admin, partner and manager", () => {
  for (const role of ["admin", "partner", "manager"]) assert.equal(canManageConnector(role), true);
  for (const role of ["preparer", "client", null]) assert.equal(canManageConnector(role), false);
});

test("tally badge label names the linked company or says not linked", () => {
  assert.equal(tallyBindingLabel({ tally_company_guid: "g", tally_company_name: "Acme Pvt Ltd" }), "Tally: Acme Pvt Ltd");
  assert.equal(tallyBindingLabel({ tally_company_guid: "g", tally_company_name: null }), "Tally: linked");
  assert.equal(tallyBindingLabel({ tally_company_guid: null, tally_company_name: null }), "Not linked to Tally");
  assert.equal(tallyBindingLabel({}), "Not linked to Tally");
});

test("ConnectorSettings never persists or logs the plaintext token", () => {
  const source = readFileSync(new URL("./src/components/ConnectorSettings.tsx", import.meta.url), "utf8");
  assert.doesNotMatch(source, /localStorage|sessionStorage|indexedDB|console\./);
  assert.match(source, /I have copied it/);
  assert.match(source, /setNewToken\(null\)/);
  assert.match(source, /window\.confirm/);
  assert.match(source, /setupSteps\.map/);
  assert.match(setupSteps.join(" "), /TallyConnector\.exe/);
  assert.match(setupSteps.join(" "), /Connectivity/);
});

test("Import shows the connector tokens only to roles that can manage them, and the badge renders in the scrutiny header", () => {
  const importPage = readFileSync(new URL("./src/pages/import.tsx", import.meta.url), "utf8");
  assert.match(importPage, /canManageConnector\(user\?\.role \?\? null\) && <ConnectorSettings/);
  const settings = readFileSync(new URL("./src/pages/settings.tsx", import.meta.url), "utf8");
  assert.doesNotMatch(settings, /ConnectorSettings/);
  const scrutiny = readFileSync(new URL("./src/pages/scrutiny.tsx", import.meta.url), "utf8");
  assert.match(scrutiny, /<EntityTallyBinding entity=\{activeEntity\}/);
});

test("naive server timestamps are read as UTC, zoned ones are left alone", () => {
  assert.equal(parseServerTimestamp("2026-10-27T10:00:00").toISOString(), "2026-10-27T10:00:00.000Z");
  assert.equal(parseServerTimestamp("2026-10-27T10:00:00.123456").toISOString(), "2026-10-27T10:00:00.123Z");
  assert.equal(parseServerTimestamp("2026-10-27 10:00:00").toISOString(), "2026-10-27T10:00:00.000Z");
  assert.equal(parseServerTimestamp("2026-10-27T10:00:00Z").toISOString(), "2026-10-27T10:00:00.000Z");
  assert.equal(parseServerTimestamp("2026-10-27T15:30:00+05:30").toISOString(), "2026-10-27T10:00:00.000Z");
  assert.equal(parseServerTimestamp("2026-10-27T05:00:00-0500").toISOString(), "2026-10-27T10:00:00.000Z");
});

test("formatServerTimestamp renders naive UTC in the requested zone and handles null", () => {
  assert.equal(formatServerTimestamp(null), "Never");
  const rendered = formatServerTimestamp("2026-10-27T10:00:00", "en-IN", "Asia/Kolkata");
  assert.match(rendered, /27\/10\/2026/);
  assert.match(rendered, /3:30:00\s*pm/i);
  assert.equal(formatServerTimestamp("not a date"), "not a date");
});

test("ConnectorSettings disables the create form while the show-once token is visible", () => {
  const source = readFileSync(new URL("./src/components/ConnectorSettings.tsx", import.meta.url), "utf8");
  assert.match(source, /disabled=\{newToken !== null\}/);
  assert.match(source, /disabled=\{creating \|\| !name\.trim\(\) \|\| newToken !== null\}/);
  assert.match(source, /creating \|\| newToken\) return/);
  assert.match(source, /formatServerTimestamp\(token\.created_at\)/);
  assert.doesNotMatch(source, /new Date\(value\)\.toLocaleString/);
});

test("Import offers the connector download to staff roles through the authenticated API", () => {
  const importPage = readFileSync(new URL("./src/pages/import.tsx", import.meta.url), "utf8");
  assert.match(importPage, /canWriteAudit\(user\?\.role \?\? null\) && \(\s*<button[\s\S]*?downloadConnector\(\)/);
  assert.match(importPage, /saveBlob\(await downloadTallyConnector\(BASE_URL, authFetch\), "TallyConnector\.exe"\)/);
  const api = readFileSync(new URL("./src/audit-api.ts", import.meta.url), "utf8");
  assert.match(api, /endpoint\(baseUrl, "\/connector\/download"\)/);
  assert.match(setupSteps[0], /Download TallyConnector\.exe/);
});

test("getTallySync reads the client's latest sync and passes null through", async () => {
  let url;
  const authFetch = async (u) => {
    url = u;
    return jsonResponse(null);
  };
  assert.equal(await getTallySync("https://api.example/", authFetch, 12), null);
  assert.equal(url, "https://api.example/connector/entities/12/sync");
});

test("parseSyncLink reads only the connector's link", () => {
  assert.deepEqual(parseSyncLink("sync=12&from=2025-04-01&to=2026-03-31"), { entityId: 12, from: "2025-04-01", to: "2026-03-31" });
  for (const search of ["", "token=abc", "sync=", "sync=0", "sync=-4", "sync=1.5", "sync=//evil.example"]) assert.equal(parseSyncLink(search), null, search);
});

test("engagementForSync prefers the synced year, then any engagement of the client", () => {
  const eng = (id, entity_id, year) => ({ id, entity_id, period_start: `${year}-04-01`, period_end: `${year + 1}-03-31` });
  const list = [eng(1, 7, 2025), eng(2, 12, 2024), eng(3, 12, 2025)];
  assert.equal(engagementForSync(list, { entityId: 12, from: "2025-04-01", to: "2026-03-31" }), 3);
  assert.equal(engagementForSync(list, { entityId: 12, from: "2020-04-01", to: "2021-03-31" }), 2);
  assert.equal(engagementForSync(list, { entityId: 99, from: "2025-04-01", to: "2026-03-31" }), null);
});

test("syncJustEnded fires once, and never for a sync that ended before the page opened", () => {
  const running = { id: "a", status: "running" };
  const failed = { id: "a", status: "failed" };
  assert.equal(syncJustEnded(undefined, failed), false);
  assert.equal(syncJustEnded(running, failed), true);
  assert.equal(syncJustEnded(failed, failed), false);
  assert.equal(syncJustEnded(running, running), false);
  assert.equal(syncJustEnded(null, null), false);
  // A whole sync can start and end between two looks.
  assert.equal(syncJustEnded(failed, { id: "b", status: "succeeded" }), true);
  assert.equal(syncJustEnded(null, failed), true);
});

test("a signed-out browser keeps the connector's link through sign-in", () => {
  const app = readFileSync(new URL("./src/App.tsx", import.meta.url), "utf8");
  assert.match(app, /<Redirect to=\{`\/\$\{syncQuery\}`\} \/>/);
  assert.match(app, /`\/app\/import\$\{syncQuery\}`/);
});
