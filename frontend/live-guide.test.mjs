import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { CLIENT_GUIDE, GUIDES, MAX_STEPS, boldRuns, guideFor } from "./src/lib/live/guide.ts";

const read = (path) => readFileSync(new URL(path, import.meta.url), "utf8");
const app = read("./src/App.tsx");
const nav = read("./src/components/nav.ts");
const all = [...Object.entries(GUIDES), ["client", CLIENT_GUIDE]];

test("every sidebar page has a guide", () => {
  const routes = [...nav.matchAll(/to: "([^"]+)"/g)].map((m) => m[1]);
  assert.ok(routes.length >= 19, `only ${routes.length} sidebar routes found`);
  for (const route of routes) assert.ok(GUIDES[route], `no guide for ${route}`);
});

test("guides and their Next links point at real routes", () => {
  for (const [route, guide] of Object.entries(GUIDES)) {
    assert.ok(app.includes(`path="${route}"`), `${route} is not a route`);
    if (guide.next) assert.ok(app.includes(`path="${guide.next.to}"`), `${route} links to ${guide.next.to}`);
  }
});

test("guides stay short and their bold marks are closed", () => {
  for (const [route, guide] of all) {
    assert.ok(guide.steps.length > 0 && guide.steps.length <= MAX_STEPS, `${route} has ${guide.steps.length} steps`);
    for (const text of [guide.before ?? "", guide.done, ...guide.steps, ...guide.know]) assert.equal(boldRuns(text).length % 2, 1, `${route}: ${text}`);
    for (const row of guide.table?.rows ?? []) assert.equal(row.length, guide.table.head.length, `${route}: ${row[0]}`);
  }
});

test("detail pages share a guide and unknown pages have none", () => {
  assert.equal(guideFor("/app/findings/42", "preparer"), GUIDES["/app/findings/:id"]);
  assert.equal(guideFor("/app/reconciliations/7", "admin"), GUIDES["/app/reconciliations"]);
  assert.equal(guideFor("/app/nope", "admin"), null);
});

test("a client sees only the client guide", () => {
  assert.equal(guideFor("/app/evidence", "client"), CLIENT_GUIDE);
  assert.equal(guideFor("/app", "client"), null);
});

test("the shell shows the guide closed, above every page", () => {
  assert.match(read("./src/components/shell.tsx"), /<PageGuide path=\{loc\} role=\{role\} \/>/);
  assert.doesNotMatch(read("./src/components/PageGuide.tsx"), /<details[^>]*\sopen/);
});
