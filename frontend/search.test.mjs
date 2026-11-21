import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { isPaletteShortcut, matchPages, searchRoute, shortcutLabel, stepIndex } from "./src/lib/live/search.ts";

const key = (init) => ({ key: "k", metaKey: false, ctrlKey: false, altKey: false, shiftKey: false, ...init });

test("Cmd+K opens the palette on a Mac and Ctrl+K elsewhere, and neither alone on the other platform", () => {
  assert.equal(isPaletteShortcut(key({ metaKey: true }), true), true);
  assert.equal(isPaletteShortcut(key({ ctrlKey: true }), false), true);
  assert.equal(isPaletteShortcut(key({ key: "K", metaKey: true }), true), true);
  assert.equal(isPaletteShortcut(key({ ctrlKey: true }), true), false);
  assert.equal(isPaletteShortcut(key({ metaKey: true }), false), false);
  assert.equal(isPaletteShortcut(key({ metaKey: true, shiftKey: true }), true), false);
  assert.equal(isPaletteShortcut(key({ key: "j", metaKey: true }), true), false);
  assert.equal(shortcutLabel(true), "⌘K");
  assert.equal(shortcutLabel(false), "Ctrl K");
});

test("searchRoute opens detail pages where they exist and the list page otherwise", () => {
  assert.equal(searchRoute({ kind: "finding", id: 7 }), "/app/findings/7");
  assert.equal(searchRoute({ kind: "reconciliation", id: 3 }), "/app/reconciliations/3");
  assert.equal(searchRoute({ kind: "workpaper", id: 1 }), "/app/workpapers");
  assert.equal(searchRoute({ kind: "review_point", id: 1 }), "/app/review");
  assert.equal(searchRoute({ kind: "evidence_file", id: 1 }), "/app/evidence");
  assert.equal(searchRoute({ kind: "evidence_request", id: 1 }), "/app/evidence");
});

test("matchPages needs every typed word and lists all pages for an empty query", () => {
  const pages = [{ label: "Evidence room" }, { label: "Financial statements" }, { label: "Final audit pack" }];
  assert.equal(matchPages("", pages).length, 3);
  assert.deepEqual(matchPages("fin", pages).map((p) => p.label), ["Financial statements", "Final audit pack"]);
  assert.deepEqual(matchPages("fin pack", pages).map((p) => p.label), ["Final audit pack"]);
  assert.deepEqual(matchPages("zzz", pages), []);
});

test("stepIndex wraps around the list and is safe on an empty one", () => {
  assert.equal(stepIndex(2, 1, 3), 0);
  assert.equal(stepIndex(0, -1, 3), 2);
  assert.equal(stepIndex(0, 1, 0), 0);
});

test("the shell opens the palette from a button and the shortcut, not a static box", () => {
  const shell = readFileSync(new URL("./src/components/shell.tsx", import.meta.url), "utf8");
  assert.match(shell, /isPaletteShortcut\(e, mac\)/);
  assert.match(shell, /<CommandPalette open=\{paletteOpen\}/);
  assert.doesNotMatch(shell, /Search vouchers, accounts, findings/);
});
