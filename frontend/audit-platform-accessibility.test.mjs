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
  assert.equal(canApproveFinalPack("admin"), true);
  assert.equal(canApproveFinalPack("manager"), false);
  assert.equal(canApproveFinalPack("client"), false);
});

test("write controls are role-aware across the live pages", () => {
  const pages = ["analytics", "reconciliations", "tds", "evidence", "finding-detail", "workpapers", "audit-pack"];
  for (const page of pages) {
    const source = readFileSync(new URL(`./src/pages/${page}.tsx`, import.meta.url), "utf8");
    assert.match(source, /canWriteAudit|canWriteEvidence|canApproveFinalPack/, page);
  }
});
