import assert from "node:assert/strict";
import test from "node:test";

import { previewWorkpaperSheets } from "./src/audit-api.ts";
import { canEmbedPdf, formatCell } from "./src/lib/preview.ts";

test("formatCell keeps integers plain, groups decimals in Indian format and blanks empties", () => {
  assert.equal(formatCell(41), "41");
  assert.equal(formatCell(1381572.5), "13,81,572.50");
  assert.equal(formatCell(-589.99), "-589.99");
  assert.equal(formatCell(null), "");
  assert.equal(formatCell(true), "Yes");
  assert.equal(formatCell("Cash"), "Cash");
});

test("canEmbedPdf is false on phones and when the browser reports no PDF viewer", () => {
  assert.equal(canEmbedPdf({ userAgent: "Mozilla/5.0 (Macintosh) Chrome/130", pdfViewerEnabled: true }), true);
  assert.equal(canEmbedPdf({ userAgent: "Mozilla/5.0 (iPhone; CPU iPhone OS 17)" }), false);
  assert.equal(canEmbedPdf({ userAgent: "Mozilla/5.0 (X11; Linux) Firefox", pdfViewerEnabled: false }), false);
});

test("previewWorkpaperSheets requests the sheets endpoint and unwraps the sheets", async () => {
  const sheets = [{ name: "Summary", rows: [["Workpaper", "x"]], total_rows: 1, truncated: false, has_header: false }];
  let url = "";
  const authFetch = async (u) => {
    url = u;
    return new Response(JSON.stringify({ sheets }), { status: 200, headers: { "Content-Type": "application/json" } });
  };
  assert.deepEqual(await previewWorkpaperSheets("https://api.example/", authFetch, 5, 9), sheets);
  assert.equal(url, "https://api.example/engagements/5/workpapers/9/preview/sheets");
});
