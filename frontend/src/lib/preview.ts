export type PreviewSheet = { name: string; rows: (string | number | boolean | null)[][]; total_rows: number; truncated: boolean; has_header: boolean };

const money = new Intl.NumberFormat("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

/** Display text for one sheet cell; integers stay plain (ids, counts) and decimals get Indian grouping. */
export function formatCell(value: string | number | boolean | null): string {
  if (value === null || value === "") return "";
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (typeof value === "number") return Number.isInteger(value) ? String(value) : money.format(value);
  return value;
}

/** Phones and tablets cannot show a PDF inside an iframe, so the preview offers a download instead. */
export function canEmbedPdf(nav: Pick<Navigator, "userAgent"> & { pdfViewerEnabled?: boolean }): boolean {
  if (/Android|iPhone|iPad|iPod/i.test(nav.userAgent)) return false;
  return nav.pdfViewerEnabled !== false;
}
