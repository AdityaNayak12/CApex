import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { WORKPAPER_TRANSITION_ROLES, canMoveWorkpaperTo, nextWorkpaperStates } from "./src/lib/live/workpapers.ts";

// Parse the backend role table so the UI gate cannot drift from the server silently.
const backendSource = readFileSync(new URL("../backend/app/audit/workpapers.py", import.meta.url), "utf8");
const ROLES = ["admin", "partner", "manager", "preparer", "client"];

function parseBackendTransitions() {
  const block = backendSource.match(/WORKPAPER_TRANSITIONS:\s*dict\[str,\s*set\[str\]\]\s*=\s*\{([\s\S]*?)\n\}/);
  assert.ok(block, "WORKPAPER_TRANSITIONS dict not found in backend/app/audit/workpapers.py");
  const transitions = {};
  for (const entry of block[1].matchAll(/"(\w+)":\s*(?:set\(\)|\{([^}]*)\})/g)) {
    transitions[entry[1]] = [...(entry[2] ?? "").matchAll(/"(\w+)"/g)].map((m) => m[1]);
  }
  return transitions;
}

function parseBackendRoles() {
  const block = backendSource.match(/WORKPAPER_TRANSITION_ROLES:\s*dict\[str,\s*tuple\[str,\s*\.\.\.\]\]\s*=\s*\{([\s\S]*?)\n\}/);
  assert.ok(block, "WORKPAPER_TRANSITION_ROLES dict not found in backend/app/audit/workpapers.py");
  const roles = {};
  for (const entry of block[1].matchAll(/"(\w+)":\s*\(([^)]*)\)/g)) {
    roles[entry[1]] = [...entry[2].matchAll(/"(\w+)"/g)].map((m) => m[1]);
  }
  return roles;
}

const backendTransitions = parseBackendTransitions();
const backendRoles = parseBackendRoles();
const backendTargets = [...new Set(Object.values(backendTransitions).flat())].sort();

test("the backend role parse is non-vacuous", () => {
  assert.equal(Object.keys(backendRoles).length, 7);
  assert.ok(Object.values(backendRoles).every((roles) => roles.length > 0));
  assert.deepEqual(Object.keys(backendRoles).sort(), backendTargets);
});

test("frontend role table equals the backend role table for every target", () => {
  assert.deepEqual(Object.keys(WORKPAPER_TRANSITION_ROLES).sort(), Object.keys(backendRoles).sort());
  for (const target of backendTargets) {
    assert.deepEqual([...WORKPAPER_TRANSITION_ROLES[target]].sort(), [...backendRoles[target]].sort(), `roles for ${target}`);
  }
});

test("canMoveWorkpaperTo matches the backend for every role and every target", () => {
  for (const target of backendTargets) {
    for (const role of ROLES) {
      assert.equal(canMoveWorkpaperTo(target, role), backendRoles[target].includes(role), `${role} -> ${target}`);
    }
    assert.equal(canMoveWorkpaperTo(target, null), false, `no session -> ${target}`);
  }
});

test("the offered moves for every state and role equal the backend edges that role may take", () => {
  for (const [from, targets] of Object.entries(backendTransitions)) {
    for (const role of ROLES) {
      const offered = nextWorkpaperStates(from).filter((target) => canMoveWorkpaperTo(target, role));
      const allowed = targets.filter((target) => backendRoles[target].includes(role));
      assert.deepEqual([...offered].sort(), [...allowed].sort(), `${role} from ${from}`);
    }
  }
});

test("role and target matching is exact and case-sensitive", () => {
  assert.equal(canMoveWorkpaperTo("prepared", "Admin"), false);
  assert.equal(canMoveWorkpaperTo("prepared", "ADMIN"), false);
  assert.equal(canMoveWorkpaperTo("prepared", ""), false);
  assert.equal(canMoveWorkpaperTo("PREPARED", "preparer"), false);
});

test("inherited Object.prototype names are not states or targets", () => {
  for (const key of ["toString", "hasOwnProperty", "valueOf", "isPrototypeOf", "__proto__"]) {
    assert.deepEqual(nextWorkpaperStates(key), [], `next states for ${key}`);
    assert.equal(canMoveWorkpaperTo(key, "admin"), false, `move to ${key}`);
  }
});
