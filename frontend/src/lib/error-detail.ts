// Pure formatter for the `detail` field of backend error bodies. No browser imports so node --test can load it.
export function formatErrorDetail(detail: unknown, fallback: string, status: number): string {
  const fallbackMessage = `${fallback} (HTTP ${status})`;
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
      source_batch_ids?: unknown[];
      dataset_fingerprint?: string;
    };
    const parts: Array<string | undefined | false> = [
      d.message,
      d.failed_batch_status && `Batch: ${d.failed_batch_status}`,
      d.readiness && `Readiness: ${d.readiness}`,
      d.baseline_requirement?.reason,
    ];
    if (Array.isArray(d.gaps) && d.gaps.length) {
      parts.push(`Coverage gaps: ${d.gaps.map((gap) => `${gap.start || "?"}–${gap.end || "?"}`).join(", ")}`);
    }
    if (Array.isArray(d.errors) && d.errors.length) parts.push(`Validation errors: ${d.errors.slice(0, 2).join("; ")}`);
    if (Array.isArray(d.source_batch_ids) && d.source_batch_ids.length) {
      parts.push(`Source batches: ${d.source_batch_ids.join(", ")}`);
    }
    if (d.dataset_fingerprint) parts.push(`Dataset fingerprint: ${d.dataset_fingerprint}`);
    return parts.filter(Boolean).join(" ") || fallbackMessage;
  }
  return typeof detail === "string" ? detail : fallbackMessage;
}
