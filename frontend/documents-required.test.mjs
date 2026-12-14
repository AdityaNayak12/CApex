import test from "node:test";
import assert from "node:assert/strict";

import { GMAIL_URL_LIMIT, PASTE_HINT, gmailCompose, providedDocuments, requestEmail, requestWhatsapp, whatsappUrl } from "./src/lib/live/documents.ts";

const ctx = { firmName: "Shah & Co", entityName: "Acme Pvt Ltd", periodEnd: "2026-03-31", contactName: "Ravi", evidenceUrl: "https://app.example/app/evidence" };
const docs = [
  { title: "Working of unbilled revenue: Unbilled Revenue", description: "Ledger \"Unbilled Revenue\".\n\nPlease provide:\n- Working of unbilled revenue as at the year end\n- Contracts" },
  { title: "Insurance policy", description: null },
];

test("the email lists each document with what to provide", () => {
  const { subject, body } = requestEmail(docs, ctx);
  assert.equal(subject, "Documents required: Acme Pvt Ltd for the year ended 31 Mar 2026");
  assert.match(body, /^Dear Ravi,/);
  assert.match(body, /1\. Working of unbilled revenue: Unbilled Revenue\n {3}- Working of unbilled revenue as at the year end\n {3}- Contracts\n2\. Insurance policy\n/);
  assert.match(body, /Regards,\nShah & Co$/);
  assert.match(requestEmail(docs, { ...ctx, contactName: " ", periodEnd: null }).body, /^Dear Sir\/Madam,\n\nFor the audit of Acme Pvt Ltd, please/);
});

test("the WhatsApp message carries titles only", () => {
  const text = requestWhatsapp(docs, ctx);
  assert.match(text, /please share:\n1\. Working of unbilled revenue: Unbilled Revenue\n2\. Insurance policy\n/);
  assert.doesNotMatch(text, /Contracts/);
});

test("Gmail opens in the firm's account and falls back to the clipboard when too long", () => {
  const short = gmailCompose("audit@firm.example", "ravi@client.example", "Docs & more", "Line 1\nLine 2");
  assert.ok(short.fits);
  assert.ok(short.url.startsWith("https://mail.google.com/mail/u/audit%40firm.example/?view=cm&fs=1&to=ravi%40client.example&su=Docs%20%26%20more&body=Line%201%0ALine%202"));
  const long = gmailCompose("audit@firm.example", "", "s", "x".repeat(GMAIL_URL_LIMIT));
  assert.equal(long.fits, false);
  assert.ok(long.url.endsWith(encodeURIComponent(PASTE_HINT)) && long.url.length < GMAIL_URL_LIMIT);
});

test("WhatsApp links use the bare international number", () => {
  assert.equal(whatsappUrl("+91 98200-12345", "Hi there"), "https://wa.me/919820012345?text=Hi%20there");
  assert.equal(whatsappUrl(null, "Hi"), "https://wa.me/?text=Hi");
  assert.deepEqual(providedDocuments(null), []);
});
