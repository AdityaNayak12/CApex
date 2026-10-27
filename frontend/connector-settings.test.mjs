import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

import {
  createConnectorToken,
  listConnectorTokens,
  revokeConnectorToken,
  tallyBindingLabel,
} from "./src/audit-api.ts";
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
  assert.match(source, /TallyConnector\.exe/);
  assert.match(source, /Connectivity/);
});

test("App exposes the connector tab only to roles that can manage it, and the badge renders in the scrutiny header", () => {
  const app = readFileSync(new URL("./src/App.tsx", import.meta.url), "utf8");
  assert.match(app, /canManageConnector\(user\?\.role \?\? null\)/);
  assert.match(app, /<ConnectorSettings/);
  const scrutiny = readFileSync(new URL("./src/components/ScrutinyWorkspace.tsx", import.meta.url), "utf8");
  assert.match(scrutiny, /<EntityTallyBinding entity=\{selectedEntity\}/);
});
