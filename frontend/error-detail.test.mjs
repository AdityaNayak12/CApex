import assert from "node:assert/strict";
import test from "node:test";
import { formatErrorDetail } from "./src/lib/error-detail.ts";

test("list-shaped FastAPI validation detail joins msg values", () => {
  const detail = [
    { type: "value_error", loc: ["body", "email"], msg: "value is not a valid email address: bad domain" },
    { loc: ["body", "password"], msg: "String should have at least 8 characters" },
  ];
  assert.equal(formatErrorDetail(detail, "Registration failed", 422), "value is not a valid email address: bad domain; String should have at least 8 characters");
});

test("list detail without usable msg falls back", () => {
  assert.equal(formatErrorDetail([{ loc: [] }], "Registration failed", 422), "Registration failed. Please check the details and try again.");
  assert.equal(formatErrorDetail([], "Registration failed", 422), "Registration failed. Please check the details and try again.");
});

test("string detail is returned as is", () => {
  assert.equal(formatErrorDetail("Email already registered", "Registration failed", 400), "Email already registered");
});

test("object detail keeps structured readiness formatting", () => {
  const msg = formatErrorDetail({ message: "Blocked.", readiness: "INVALID", errors: ["a", "b", "c"], gaps: [{ start: "2024-04-01", end: "2024-04-30" }] }, "Failed", 409);
  assert.equal(msg, "Blocked. Data status: invalid. Periods with no data: 2024-04-01 to 2024-04-30. Problems found: a; b.");
});

test("missing detail falls back", () => {
  assert.equal(formatErrorDetail(undefined, "Failed", 500), "Failed. Something went wrong on our side; please try again shortly.");
  assert.equal(formatErrorDetail({}, "Failed", 500), "Failed. Something went wrong on our side; please try again shortly.");
});
