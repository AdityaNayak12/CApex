import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { SHORTCUT_GROUPS, globalKeyAction, isGoToShortcut } from "./src/lib/live/shortcuts.ts";

const ev = (init) => ({ key: "", code: "", metaKey: false, ctrlKey: false, altKey: false, shiftKey: false, ...init });
const free = { editing: false, overlayOpen: false, canGoBack: true };

test("Alt+G and Ctrl+G open Go To; AltGr, Shift and Cmd do not", () => {
  assert.equal(isGoToShortcut(ev({ code: "KeyG", altKey: true, key: "©" })), true);
  assert.equal(isGoToShortcut(ev({ code: "KeyG", ctrlKey: true })), true);
  assert.equal(isGoToShortcut(ev({ code: "KeyG", ctrlKey: true, altKey: true })), false);
  assert.equal(isGoToShortcut(ev({ code: "KeyG", ctrlKey: true, shiftKey: true })), false);
  assert.equal(isGoToShortcut(ev({ code: "KeyG", metaKey: true })), false);
  assert.equal(isGoToShortcut(ev({ code: "KeyG" })), false);
  assert.equal(isGoToShortcut(ev({ code: "KeyH", altKey: true })), false);
});

test("F2 and F3 switch engagement, even from a text field", () => {
  assert.equal(globalKeyAction(ev({ key: "F2" }), free), "switch-engagement");
  assert.equal(globalKeyAction(ev({ key: "F3" }), { ...free, editing: true }), "switch-engagement");
  assert.equal(globalKeyAction(ev({ key: "F3", ctrlKey: true }), free), null);
});

test("Esc goes back only when nothing else owns it", () => {
  assert.equal(globalKeyAction(ev({ key: "Escape" }), free), "back");
  assert.equal(globalKeyAction(ev({ key: "Escape" }), { ...free, editing: true }), null);
  assert.equal(globalKeyAction(ev({ key: "Escape" }), { ...free, overlayOpen: true }), null);
  assert.equal(globalKeyAction(ev({ key: "Escape" }), { ...free, canGoBack: false }), null);
});

test("? opens help outside text fields and overlays only", () => {
  assert.equal(globalKeyAction(ev({ key: "?", shiftKey: true }), free), "help");
  assert.equal(globalKeyAction(ev({ key: "?", shiftKey: true }), { ...free, editing: true }), null);
  assert.equal(globalKeyAction(ev({ key: "?", shiftKey: true }), { ...free, overlayOpen: true }), null);
});

test("the shell wires Go To, the global keys and the cheat sheet", () => {
  const shell = readFileSync(new URL("./src/components/shell.tsx", import.meta.url), "utf8");
  assert.match(shell, /isGoToShortcut\(e\)/);
  assert.match(shell, /globalKeyAction\(e,/);
  assert.match(shell, /<ShortcutsDialog/);
  assert.ok(SHORTCUT_GROUPS.every((g) => g.rows.length > 0));
});
