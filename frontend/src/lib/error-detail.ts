// Pure formatter for the `detail` field of backend error bodies. No browser imports so node --test can load it.
export function formatErrorDetail(detail: unknown, fallback: string, status: number): string {
  // No status code or jargon in front of the user: say what happened and what to try.
  const fallbackMessage = status >= 500 ? `${fallback}. Something went wrong on our side; please try again shortly.` : `${fallback}. Please check the details and try again.`;
  const words = (code: string) => code.replace(/_/g, " ").toLowerCase();
  if (Array.isArray(detail)) {
    // FastAPI validation errors: [{ loc, msg, type }, ...]
    const msgs = detail
      .map((item) => (item && typeof item === "object" && typeof (item as { msg?: unknown }).msg === "string" ? (item as { msg: string }).msg : ""))
      .filter(Boolean);
    return msgs.join("; ") || fallbackMessage;
  }
  if (detail && typeof detail === "object") {
    const d = detail as {
      message?: string;
      failed_batch_status?: string;
      readiness?: string;
      baseline_requirement?: { reason?: string };
      gaps?: Array<{ start?: string; end?: string }>;
      errors?: unknown[];
    };
    const parts: Array<string | undefined | false> = [
      d.message,
      d.failed_batch_status && `Import status: ${words(d.failed_batch_status)}.`,
      d.readiness && `Data status: ${words(d.readiness)}.`,
      d.baseline_requirement?.reason,
    ];
    if (Array.isArray(d.gaps) && d.gaps.length) {
      parts.push(`Periods with no data: ${d.gaps.map((gap) => `${gap.start || "?"} to ${gap.end || "?"}`).join(", ")}.`);
    }
    if (Array.isArray(d.errors) && d.errors.length) parts.push(`Problems found: ${d.errors.slice(0, 2).join("; ")}.`);
    return parts.filter(Boolean).join(" ") || fallbackMessage;
  }
  return typeof detail === "string" ? detail : fallbackMessage;
}
