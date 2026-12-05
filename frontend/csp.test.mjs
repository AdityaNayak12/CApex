import assert from "node:assert/strict";
import test from "node:test";
import { readFileSync } from "node:fs";
import { contentSecurityPolicy } from "./src/lib/csp.ts";

const directives = (policy) => Object.fromEntries(policy.split("; ").map((d) => [d.split(" ")[0], d.split(" ").slice(1)]));

test("CSP allows only self, the API origin and Google Sign-In for scripts and requests", () => {
  const csp = directives(contentSecurityPolicy("https://api.example.com/v1/"));
  assert.deepEqual(csp["script-src"], ["'self'", "https://accounts.google.com/gsi/client"]);
  assert.ok(csp["connect-src"].includes("https://api.example.com"));
  assert.ok(!csp["script-src"].includes("'unsafe-inline'"));
  assert.deepEqual(csp["object-src"], ["blob:"]);
  assert.deepEqual(csp["frame-src"], ["https://accounts.google.com/gsi/", "blob:"]);
});

test("index.html has no inline script the CSP would block", () => {
  const html = readFileSync(new URL("./index.html", import.meta.url), "utf8");
  for (const tag of html.match(/<script\b[^>]*>/g)) assert.match(tag, /\bsrc=/);
});
