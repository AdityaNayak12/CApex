import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { WORKPAPER_FLOW, WORKPAPER_RETURN_STATE, WORKPAPER_TRANSITIONS, nextWorkpaperStates } from "./src/lib/live/workpapers.ts";

// The frontend map must equal the backend dict in backend/app/audit/workpapers.py. Parse that file so drift fails here.
const backendSource = readFileSync(new URL("../backend/app/audit/workpapers.py", import.meta.url), "utf8");

function parseBackendStates() {
  const block = backendSource.match(/WORKPAPER_STATES\s*=\s*\(([^)]*)\)/);
  assert.ok(block, "WORKPAPER_STATES tuple not found in backend/app/audit/workpapers.py");
  return [...block[1].matchAll(/"(\w+)"/g)].map((m) => m[1]);
}

function parseBackendTransitions() {
  const block = backendSource.match(/WORKPAPER_TRANSITIONS:\s*dict\[str,\s*set\[str\]\]\s*=\s*\{([\s\S]*?)\n\}/);
  assert.ok(block, "WORKPAPER_TRANSITIONS dict not found in backend/app/audit/workpapers.py");
  const transitions = {};
  for (const entry of block[1].matchAll(/"(\w+)":\s*(?:set\(\)|\{([^}]*)\})/g)) {
    transitions[entry[1]] = [...(entry[2] ?? "").matchAll(/"(\w+)"/g)].map((m) => m[1]);
  }
  return transitions;
}

const backendStates = parseBackendStates();
const backendTransitions = parseBackendTransitions();

test("the backend source parse is non-vacuous", () => {
  assert.equal(backendStates.length, 7);
  assert.deepEqual(Object.keys(backendTransitions), backendStates);
  assert.ok(Object.values(backendTransitions).some((targets) => targets.length > 0));
  assert.deepEqual(backendTransitions.locked, []);
});

test("frontend flow equals the backend state tuple, in order", () => {
  assert.deepEqual([...WORKPAPER_FLOW], backendStates);
});

test("frontend transition map equals the backend transition dict for every state", () => {
  assert.deepEqual(Object.keys(WORKPAPER_TRANSITIONS).sort(), Object.keys(backendTransitions).sort());
  for (const state of backendStates) {
    assert.deepEqual([...WORKPAPER_TRANSITIONS[state]].sort(), [...backendTransitions[state]].sort(), `transitions from ${state}`);
    assert.deepEqual([...nextWorkpaperStates(state)].sort(), [...backendTransitions[state]].sort(), `nextWorkpaperStates(${state})`);
  }
});

test("every backend transition target is a known state", () => {
  for (const [from, targets] of Object.entries(backendTransitions)) {
    for (const to of targets) assert.ok(backendStates.includes(to), `${from} -> ${to}`);
  }
});

test("the only backward edge in the backend is the return to draft", () => {
  const index = (state) => backendStates.indexOf(state);
  for (const [from, targets] of Object.entries(backendTransitions)) {
    for (const to of targets) {
      if (index(to) <= index(from)) assert.equal(to, "draft", `backward edge ${from} -> ${to}`);
    }
  }
  assert.equal(WORKPAPER_RETURN_STATE, "draft");
  for (const state of ["prepared", "manager_review", "partner_review", "approved"]) {
    assert.ok(backendTransitions[state].includes(WORKPAPER_RETURN_STATE), `${state} can return to draft`);
  }
  assert.ok(!backendTransitions.draft.includes("draft"));
  assert.ok(!backendTransitions.issued.includes(WORKPAPER_RETURN_STATE));
});

test("terminal and unknown states offer no next step", () => {
  assert.deepEqual(nextWorkpaperStates("locked"), []);
  assert.deepEqual(nextWorkpaperStates("not-a-state"), []);
  assert.deepEqual(nextWorkpaperStates("constructor"), []);
  assert.deepEqual(nextWorkpaperStates("__proto__"), []);
});
