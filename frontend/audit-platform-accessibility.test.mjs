import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

import { canWriteAudit, canWriteEvidence, canApproveFinalPack } from "./src/permissions.ts";

test("frontend capabilities mirror the backend role matrix", () => {
  for (const role of ["admin", "partner", "manager", "preparer"]) {
    assert.equal(canWriteAudit(role), true);
    assert.equal(canWriteEvidence(role), true);
  }
  assert.equal(canWriteAudit("client"), false);
  assert.equal(canWriteEvidence("client"), true);
  assert.equal(canApproveFinalPack("partner"), true);
  assert.equal(canApproveFinalPack("admin"), false);
  assert.equal(canApproveFinalPack("client"), false);
});

test("workspace tabs expose linked tabpanels and keyboard navigation", () => {
  const source = readFileSync(new URL("./src/App.tsx", import.meta.url), "utf8");
  assert.match(source, /role="tablist"/);
  assert.match(source, /aria-controls=\{`workspace-panel-\$\{tab\.id\}`\}/);
  assert.match(source, /role="tabpanel"/);
  assert.match(source, /aria-labelledby=\{`workspace-tab-\$\{tab\.id\}`\}/);
  assert.match(source, /event\.key === "ArrowRight"/);
  assert.match(source, /event\.key === "Home"/);
  assert.match(source, /event\.key === "End"/);
});

test("write controls are role-aware across the new workspaces", () => {
  const app = readFileSync(new URL("./src/App.tsx", import.meta.url), "utf8");
  const analytics = readFileSync(new URL("./src/components/AnalyticsWorkspace.tsx", import.meta.url), "utf8");
  const reconciliation = readFileSync(new URL("./src/components/ReconciliationWorkspace.tsx", import.meta.url), "utf8");
  const evidence = readFileSync(new URL("./src/components/EvidenceWorkspace.tsx", import.meta.url), "utf8");
  const findings = readFileSync(new URL("./src/components/FindingsInbox.tsx", import.meta.url), "utf8");
  const workpapers = readFileSync(new URL("./src/components/WorkpaperWorkspace.tsx", import.meta.url), "utf8");
  const packs = readFileSync(new URL("./src/components/AuditPackWorkspace.tsx", import.meta.url), "utf8");
  assert.match(app, /role=\{user\?\.role \?\? null\}/);
  for (const source of [analytics, reconciliation, evidence, findings, workpapers, packs]) {
    assert.match(source, /canWriteAudit|canWriteEvidence|canApproveFinalPack/);
  }
});

test("exception drawer has dialog semantics and accessible close behavior", () => {
  const source = readFileSync(new URL("./src/components/ExceptionDrawer.tsx", import.meta.url), "utf8");
  assert.match(source, /role="dialog"/);
  assert.match(source, /aria-modal="true"/);
  assert.match(source, /aria-label="Close exception drawer"/);
  assert.match(source, /event\.key === "Escape"/);
});
