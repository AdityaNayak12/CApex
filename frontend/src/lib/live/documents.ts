// Documents required after scrutiny: the request message, and the Gmail and WhatsApp links that carry it.
// The app sends nothing itself: the user reviews the draft in Gmail or WhatsApp and presses send there.

export interface RequestDoc {
  title: string;
  description: string | null;
}

export interface RequestContext {
  firmName: string;
  entityName: string;
  periodEnd?: string | null; // ISO date
  contactName?: string | null;
  evidenceUrl: string;
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
// Google rejects very long compose URLs; past this the list goes to the clipboard instead.
export const GMAIL_URL_LIMIT = 7500;
export const PASTE_HINT = "[The list of documents is on your clipboard: paste it here.]";
export const REMOVED_NOTE = "Removed from the documents required list";

function yearEnded(iso?: string | null): string {
  const m = iso ? /^(\d{4})-(\d{2})-(\d{2})/.exec(iso) : null;
  return m ? ` for the year ended ${Number(m[3])} ${MONTHS[Number(m[2]) - 1]} ${m[1]}` : "";
}

/** The "Please provide" bullets of a request description, which the checklist writes as "- item" lines. */
export function providedDocuments(description: string | null): string[] {
  return (description ?? "").split("\n").filter((line) => line.startsWith("- ")).map((line) => line.slice(2).trim()).filter(Boolean);
}

export function requestEmail(docs: RequestDoc[], ctx: RequestContext): { subject: string; body: string } {
  const list = docs
    .map((doc, i) => [`${i + 1}. ${doc.title}`, ...providedDocuments(doc.description).map((d) => `   - ${d}`)].join("\n"))
    .join("\n");
  const body = [
    `Dear ${ctx.contactName?.trim() || "Sir/Madam"},`,
    "",
    `For the audit of ${ctx.entityName}${yearEnded(ctx.periodEnd)}, please share the documents below.`,
    "",
    list,
    "",
    `You can upload them in our evidence room (${ctx.evidenceUrl}) or reply to this email with them attached.`,
    "",
    "Regards,",
    ctx.firmName,
  ].join("\n");
  return { subject: `Documents required: ${ctx.entityName}${yearEnded(ctx.periodEnd)}`, body };
}

export function requestWhatsapp(docs: RequestDoc[], ctx: RequestContext): string {
  return [
    `Dear ${ctx.contactName?.trim() || "Sir/Madam"}, for the audit of ${ctx.entityName}${yearEnded(ctx.periodEnd)}, please share:`,
    ...docs.map((doc, i) => `${i + 1}. ${doc.title}`),
    "",
    `Upload them at ${ctx.evidenceUrl} or send them here.`,
    `- ${ctx.firmName}`,
  ].join("\n");
}

/** Gmail's compose window in the firm's account (it must be signed in in this browser), filled in. */
export function gmailCompose(from: string, to: string, subject: string, body: string): { url: string; fits: boolean } {
  const build = (text: string) =>
    `https://mail.google.com/mail/u/${encodeURIComponent(from)}/?view=cm&fs=1&to=${encodeURIComponent(to)}&su=${encodeURIComponent(subject)}&body=${encodeURIComponent(text)}`;
  const url = build(body);
  return url.length <= GMAIL_URL_LIMIT ? { url, fits: true } : { url: build(PASTE_HINT), fits: false };
}

/** Click-to-chat: opens the user's own WhatsApp with the message typed in. No number lets them pick the chat. */
export function whatsappUrl(phone: string | null | undefined, text: string): string {
  const digits = (phone ?? "").replace(/\D/g, "");
  return `https://wa.me/${digits}?text=${encodeURIComponent(text)}`;
}
