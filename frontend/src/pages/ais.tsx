import { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "wouter";
import { Shell } from "../components/shell";
import { LoadingScreen } from "../components/LoadingScreen";
import { useSession } from "../components/session";
import { useToast } from "../components/toast";
import { Card, Chip, Empty, FlowRail, PageHeader, Pill, SegTabs, Stat, Th, Td } from "../components/ui/bits";
import {
  createAisRun,
  getAisMappings,
  getAisPartyLinks,
  getAisRun,
  listAisRuns,
  listAisSources,
  setAisMappings,
  setAisPartyLinks,
  updateAisException,
  updateEntity,
  uploadAisSource,
} from "../audit-api";
import { canWriteAudit } from "../permissions";
import { BASE_URL, requestErrorMessage } from "../utils";
import { inr } from "../lib/format";
import { money } from "../lib/live/tds";
import { CODE_LABEL, METHOD_LABEL } from "../lib/live/ais";
import type { AisExceptionState, AisMappings, AisPartyLinks, AisRun, AisSource } from "../lib/live/ais";
import { AlertTriangle, Play, Upload } from "lucide-react";
import { LedgerPicker } from "../components/LedgerPicker";

const inputCls = "rounded-md border bg-elevated px-2 py-1.5 text-[12px] outline-none placeholder:text-muted-foreground focus:ring-2 focus:ring-teal/50";
const buttonCls = "rounded-md bg-teal px-3 py-1.5 text-[12px] font-semibold text-ink-900 hover:bg-teal/90 disabled:cursor-not-allowed disabled:opacity-50";
const NONE = "none";
const STATES: AisExceptionState[] = ["open", "reviewed", "resolved", "accepted"];

const PAGE_SIZE = 25;
const pagerBtn = "flex items-center justify-center gap-1.5 rounded-md border px-2 py-0.5 text-[11px] hover:bg-elevated disabled:opacity-50";

function Pager({ page, total, set }: { page: number; total: number; set: (p: number) => void }) {
  const pages = Math.ceil(total / PAGE_SIZE);
  if (pages <= 1) return null;
  return (
    <div className="flex items-center justify-between gap-2 border-t px-3 py-2 text-[12px] text-muted-foreground">
      <span>
        {(page - 1) * PAGE_SIZE + 1}–{Math.min(page * PAGE_SIZE, total)} of {total}
      </span>
      <div className="flex items-center gap-2">
        <button type="button" className={pagerBtn} disabled={page <= 1} onClick={() => set(page - 1)}>Previous</button>
        <span>Page {page} of {pages}</span>
        <button type="button" className={pagerBtn} disabled={page >= pages} onClick={() => set(page + 1)}>Next</button>
      </div>
    </div>
  );
}

// Clamp so a reload that shrinks the list never leaves an empty page.
const pageOf = (page: number, total: number) => Math.min(page, Math.max(1, Math.ceil(total / PAGE_SIZE)));
const slice = <T,>(rows: T[], page: number) => rows.slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE);

// The two one-sided tabs: each lists only the run's exceptions with that code.
const SIDE_CODE = { not_in_books: "NOT_IN_BOOKS", not_in_ais: "NOT_IN_AIS" } as const;
type View = "findings" | keyof typeof SIDE_CODE | "parties";

const statusPill = (status: string) => (status === "confirmed" ? "pass" : status === "suggested" ? "warn" : "draft");

export default function AisPage() {
  const { authFetch, user, activeEngagement, activeEntity, refresh, loading: sessionLoading } = useSession();
  const { toast } = useToast();
  const engagementId = activeEngagement?.id ?? null;
  const canWrite = canWriteAudit(user?.role ?? null);

  const [sources, setSources] = useState<AisSource[]>([]);
  const [mappings, setMappings] = useState<AisMappings | null>(null);
  const [links, setLinks] = useState<AisPartyLinks | null>(null);
  const [run, setRun] = useState<AisRun | null>(null);
  const [disposition, setDisposition] = useState<{ id: number; value: string; rationale: string } | null>(null);
  const [working, setWorking] = useState<string | null>(null); // what is running, for the loading screen
  const busy = working !== null;
  const [pan, setPan] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [password, setPassword] = useState("");
  const [fileKey, setFileKey] = useState(0);
  // Draft ledgers per category, and per counterparty ("" = not chosen, NONE = no ledger in the books).
  const [categoryDraft, setCategoryDraft] = useState<Record<string, number[]>>({});
  const [partyDraft, setPartyDraft] = useState<Record<string, string>>({});
  const [mappingRationale, setMappingRationale] = useState("");
  const [linkRationale, setLinkRationale] = useState("");
  const [view, setView] = useState<View>("findings");
  const [excPage, setExcPage] = useState(1);
  const [partyPage, setPartyPage] = useState(1);
  const sequence = useRef(0);

  const load = useCallback(async () => {
    const requestId = ++sequence.current;
    if (engagementId === null) return;
    try {
      const sourceRows = await listAisSources(BASE_URL, authFetch, engagementId);
      const [mappingData, linkData, runs] = sourceRows.length
        ? await Promise.all([getAisMappings(BASE_URL, authFetch, engagementId), getAisPartyLinks(BASE_URL, authFetch, engagementId), listAisRuns(BASE_URL, authFetch, engagementId)])
        : [null, null, []];
      const latest = runs[0] ? await getAisRun(BASE_URL, authFetch, engagementId, runs[0].id) : null;
      if (requestId !== sequence.current) return;
      setSources(sourceRows);
      setMappings(mappingData);
      setLinks(linkData);
      setRun(latest);
      setCategoryDraft(Object.fromEntries((mappingData?.categories ?? []).map((c) => [c.category, c.ledger_account_ids])));
      setPartyDraft(Object.fromEntries((linkData?.counterparties ?? []).filter((c) => !c.confirmed).map((c) => [c.counterparty_id, c.ledger_id ? String(c.ledger_id) : ""])));
    } catch (err: unknown) {
      if (requestId === sequence.current) toast("Could not load AIS data", requestErrorMessage(err), "info");
    }
  }, [authFetch, engagementId, toast]);

  useEffect(() => {
    void load();
  }, [load]);

  const act = async (label: string, fn: () => Promise<unknown>, title = "Working…") => {
    setWorking(title);
    try {
      await fn();
      toast(label);
      await load();
      return true;
    } catch (err: unknown) {
      toast(`${label} failed`, requestErrorMessage(err), "info");
      return false;
    } finally {
      setWorking(null);
    }
  };

  if (!activeEngagement || engagementId === null) {
    return (
      <Shell>
        <FlowRail active="analytics" />
        <PageHeader eyebrow="Direct tax" title="AIS reconciliation" />
        {sessionLoading ? (
          <div className="text-sm text-muted-foreground">Loading engagement…</div>
        ) : (
          <>
            <Empty text="No engagement yet. Create one in Setup to reconcile the AIS." />
            <Link to="/setup" className="mt-3 inline-block text-[12px] text-teal hover:underline">Go to setup →</Link>
          </>
        )}
      </Shell>
    );
  }

  const latest = sources[0] ?? null;
  const ledgerName = new Map((mappings?.ledgers ?? []).map((l) => [l.id, l.name]));
  const reconcilable = (mappings?.categories ?? []).filter((c) => c.reconcile);
  const pending = (links?.counterparties ?? []).filter((c) => !c.confirmed);
  const chosen = pending.filter((c) => partyDraft[c.counterparty_id]);
  const allExceptions = run?.exceptions ?? [];
  const sideOf = (code: string) => allExceptions.filter((e) => e.code === code);
  const exceptions = view === "not_in_books" || view === "not_in_ais" ? sideOf(SIDE_CODE[view]) : allExceptions;
  const openCount = (code: string) => (run ? sideOf(code).filter((e) => e.state === "open").length : undefined);
  const excPageSafe = pageOf(excPage, exceptions.length);
  const parties = links?.counterparties ?? [];
  const partyPageSafe = pageOf(partyPage, parties.length);

  const savePan = () =>
    activeEntity && void act("PAN saved", async () => {
      await updateEntity(BASE_URL, authFetch, activeEntity.id, { pan: pan.trim().toUpperCase() });
      await refresh();
    });

  const upload = () =>
    file && void act("AIS uploaded", () => uploadAisSource(BASE_URL, authFetch, engagementId, file, password), "Reading the AIS…").then((ok) => {
      // The password is only ever held for the upload.
      setPassword("");
      if (ok) {
        setFile(null);
        setFileKey((k) => k + 1);
      }
    });

  const confirmMappings = () =>
    void act("Category mapping confirmed", () =>
      setAisMappings(BASE_URL, authFetch, engagementId, {
        rationale: mappingRationale.trim(),
        mappings: reconcilable.map((c) => ({ category: c.category, ledger_account_ids: categoryDraft[c.category] ?? [] })),
      }),
    ).then((ok) => ok && setMappingRationale(""));

  const saveDisposition = () => {
    if (!disposition || disposition.rationale.trim().length < 3) return;
    void act("Exception updated", () =>
      updateAisException(BASE_URL, authFetch, engagementId, disposition.id, { state: disposition.value as AisExceptionState, rationale: disposition.rationale.trim() }),
    ).then((ok) => ok && setDisposition(null));
  };

  const confirmLinks = () =>
    void act("Party links confirmed", () =>
      setAisPartyLinks(BASE_URL, authFetch, engagementId, {
        rationale: linkRationale.trim(),
        links: chosen.map((c) => ({ counterparty_id: c.counterparty_id, ledger_account_id: partyDraft[c.counterparty_id] === NONE ? null : Number(partyDraft[c.counterparty_id]) })),
      }),
    ).then((ok) => ok && setLinkRationale(""));

  return (
    <Shell>
      <LoadingScreen title={working} />
      <FlowRail active="analytics" />
      <PageHeader
        eyebrow="Direct tax"
        title="AIS reconciliation"
        desc="Upload the client's Annual Information Statement (PDF from the Compliance Portal), map each AIS category to the books ledgers once, and link every reporting party to its ledger. Mappings and links carry to the next year. The run checks every amount the AIS reports against the books, party by party at taxable value. Only an exact match passes; every other difference is listed for you to decide, with the books entries near year-end shown alongside."
        actions={
          <button
            onClick={() => void act("AIS run complete", () => createAisRun(BASE_URL, authFetch, engagementId), "Matching the AIS with the books…")}
            disabled={!canWrite || busy || !latest}
            title={canWrite ? undefined : "This role has read-only access to the AIS"}
            className="flex items-center gap-1.5 rounded-md bg-teal px-3 py-2 text-sm font-semibold text-ink-900 hover:bg-teal/90 disabled:cursor-not-allowed disabled:opacity-50"
          >
            <Play className="size-4" /> Run AIS reconciliation
          </button>
        }
      />

      {activeEntity && !activeEntity.pan && (
        <Card className="mb-4" title="Client PAN">
          <div className="flex flex-wrap items-center gap-2 text-[12px]">
            <AlertTriangle className="size-4 text-high" />
            <span>The AIS is checked against the client's PAN. Set it first.</span>
            <label className="sr-only" htmlFor="ais-pan">PAN</label>
            <input id="ais-pan" value={pan} onChange={(ev) => setPan(ev.target.value)} placeholder="ABCDE1234F" maxLength={10} className={`${inputCls} mono w-32 uppercase`} />
            <button onClick={savePan} disabled={!canWrite || busy || pan.trim().length !== 10} className={buttonCls}>Save PAN</button>
          </div>
        </Card>
      )}

      <div className="grid gap-4 @lg:grid-cols-2 @5xl:grid-cols-4">
        <Stat label="AIS rows" value={latest ? latest.row_count : "—"} sub={latest ? `FY ${latest.fy} · as of ${latest.as_of.slice(0, 10)}` : "Upload to start"} />
        <Stat label="Categories to confirm" value={mappings ? reconcilable.filter((c) => c.status !== "confirmed").length : "—"} tone="high" />
        <Stat label="Parties to confirm" value={links ? pending.length : "—"} tone="high" sub={links ? `${links.counterparties.length} reporting parties` : undefined} />
        <Stat label="Open exceptions" value={run ? run.open_exceptions : "—"} tone="high" sub={run ? `run #${run.id} · ${run.rule_version}` : "Run to match"} />
      </div>

      <Card className="mt-4" title="AIS file">
        {canWrite && (
          <div className="mb-3 flex flex-wrap items-center gap-2 text-[12px]">
            <label className="flex cursor-pointer items-center gap-1.5 text-teal hover:underline">
              <Upload className="size-3.5" /> {file ? file.name : "Choose AIS PDF"}
              <input key={fileKey} type="file" accept=".pdf,application/pdf" className="sr-only" disabled={busy} onChange={(ev) => setFile(ev.target.files?.[0] ?? null)} />
            </label>
            <label className="sr-only" htmlFor="ais-password">PDF password</label>
            <input
              id="ais-password"
              type="password"
              autoComplete="off"
              value={password}
              onChange={(ev) => setPassword(ev.target.value)}
              placeholder="PDF password (PAN + date of birth)"
              className={`${inputCls} w-64`}
            />
            <button onClick={upload} disabled={busy || !file || !password || !activeEntity?.pan} className={buttonCls}>Upload</button>
            <span className="text-muted-foreground">The password opens the file once and is not stored.</span>
          </div>
        )}
        {sources.length === 0 ? (
          <div className="text-[12px] text-muted-foreground">No AIS yet. Download the PDF from the Compliance Portal (AIS → Download → PDF). The JSON download is encrypted for the department's utility and cannot be read.</div>
        ) : (
          <ul className="space-y-1 text-[12px]">
            {sources.map((s, i) => (
              <li key={s.id} className="flex flex-wrap items-center gap-2">
                <span className="font-medium">{s.original_filename}</span>
                <Chip>FY {s.fy}</Chip>
                <Chip>as of {s.as_of.slice(0, 10)}</Chip>
                <Chip>{s.row_count} rows</Chip>
                <Chip>PAN {s.meta.pan}</Chip>
                {i === 0 && <Pill state="pass">in use</Pill>}
                {(s.meta.warnings ?? []).map((w) => (
                  <span key={`${w.page}-${w.block}`} className="text-high">
                    {w.code} block {w.block} (page {w.page}): header {inr(money(w.header_amount))}, rows {inr(money(w.rows_total))}
                  </span>
                ))}
              </li>
            ))}
          </ul>
        )}
      </Card>

      {mappings && (
        <Card className="mt-4" title="Categories and books ledgers" pad={false}>
          <div className="overflow-x-auto">
            <table className="w-full">
              <thead>
                <tr className="border-b">
                  <Th>Category</Th>
                  <Th right>AIS amount</Th>
                  <Th>Books ledgers</Th>
                  <Th>Status</Th>
                </tr>
              </thead>
              <tbody>
                {mappings.categories.map((c) => (
                  <tr key={c.category} className="border-b align-top last:border-0">
                    <Td>
                      <div className="font-medium">{c.label}</div>
                      <div className="mono text-[11px] text-muted-foreground">{c.codes.join(", ")} · {c.ais_rows} rows · {c.grain === "party" ? "per party" : "total"}</div>
                    </Td>
                    <Td right mono>{inr(money(c.ais_amount))}</Td>
                    <Td>
                      {!c.reconcile ? (
                        <span className="text-[12px] text-muted-foreground">Shown for information; not reconciled in this version.</span>
                      ) : (
                        <>
                          <LedgerPicker
                            label={c.label}
                            ledgers={mappings.ledgers}
                            picked={categoryDraft[c.category] ?? []}
                            disabled={!canWrite}
                            onChange={(ids) => setCategoryDraft({ ...categoryDraft, [c.category]: ids })}
                          />
                          {(categoryDraft[c.category] ?? []).length === 0 && <div className="mt-1 text-[11px] text-muted-foreground">None selected: confirms "not in the books".</div>}
                        </>
                      )}
                    </Td>
                    <Td>
                      <Pill state={statusPill(c.status)}>{c.status.replace("_", " ")}</Pill>
                      {c.rationale && <div className="mt-1 max-w-56 text-[11px] text-muted-foreground">{c.rationale}</div>}
                    </Td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {canWrite && reconcilable.length > 0 && (
            <div className="flex flex-wrap items-center gap-2 border-t p-3 text-[12px]">
              <label className="sr-only" htmlFor="map-rationale">Rationale</label>
              <input id="map-rationale" value={mappingRationale} onChange={(ev) => setMappingRationale(ev.target.value)} placeholder="Rationale (required)" className={`${inputCls} w-80`} />
              <button onClick={confirmMappings} disabled={busy || mappingRationale.trim().length < 3} className={buttonCls}>Confirm all {reconcilable.length} categories as shown</button>
            </div>
          )}
        </Card>
      )}

      <div className="mt-4">
        <SegTabs
          tabs={[
            { key: "findings", label: "Findings", count: run ? run.open_exceptions : undefined },
            { key: "not_in_books", label: "In AIS, not in books", count: openCount(SIDE_CODE.not_in_books) },
            { key: "not_in_ais", label: "In books, not in AIS", count: openCount(SIDE_CODE.not_in_ais) },
            { key: "parties", label: "Reporting parties", count: pending.length || undefined },
          ]}
          cur={view}
          set={(v) => {
            setView(v);
            setExcPage(1);
          }}
        />
      </div>

      {view !== "parties" && !run && <div className="mt-4"><Empty text="No run yet. Confirm the categories and reporting parties, then run the AIS reconciliation." /></div>}

      {view === "parties" && !links && <div className="mt-4"><Empty text="Upload the AIS to list its reporting parties." /></div>}

      {view === "parties" && links && (
        <Card className="mt-4" title="Reporting parties" pad={false}>
          {links.counterparties.length === 0 ? (
            <div className="p-4 text-[12px] text-muted-foreground">No party-level rows in this AIS.</div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full">
                <thead>
                  <tr className="border-b">
                    <Th>Party</Th>
                    <Th right>AIS amount</Th>
                    <Th>Ledger</Th>
                    <Th>How</Th>
                  </tr>
                </thead>
                <tbody>
                  {slice(parties, partyPageSafe).map((c) => (
                    <tr key={c.counterparty_id} className="border-b align-top last:border-0">
                      <Td>
                        <div className="font-medium">{c.name || "—"}</div>
                        <div className="mono text-[11px] text-muted-foreground">{c.id_type} {c.id_masked} · {c.categories.join(", ")} · {c.rows} rows</div>
                      </Td>
                      <Td right mono>{inr(money(c.amount))}</Td>
                      <Td>
                        {c.confirmed ? (
                          <span className="text-[12px]">{c.ledger_name ?? "No ledger in the books"}</span>
                        ) : (
                          <>
                            <label className="sr-only" htmlFor={`link-${c.counterparty_id}`}>Ledger for {c.name}</label>
                            <select
                              id={`link-${c.counterparty_id}`}
                              disabled={!canWrite}
                              value={partyDraft[c.counterparty_id] ?? ""}
                              onChange={(ev) => setPartyDraft({ ...partyDraft, [c.counterparty_id]: ev.target.value })}
                              className={`${inputCls} min-w-64`}
                            >
                              <option value="">Choose…</option>
                              <option value={NONE}>No ledger in the books</option>
                              {c.candidates.length > 0 && (
                                <optgroup label="Closest names">
                                  {c.candidates.map((k) => (
                                    <option key={k.ledger_id} value={k.ledger_id}>{k.name}{k.score !== null ? ` (${Math.round(k.score * 100)}%)` : ""}</option>
                                  ))}
                                </optgroup>
                              )}
                              <optgroup label="All ledgers">
                                {links.ledgers.map((l) => (
                                  <option key={l.id} value={l.id}>{l.name}</option>
                                ))}
                              </optgroup>
                            </select>
                          </>
                        )}
                      </Td>
                      <Td>
                        {c.confirmed ? <Pill state="pass">{METHOD_LABEL[c.method ?? ""] ?? c.method}</Pill> : <Pill state="warn">{c.method ? METHOD_LABEL[c.method] : "unresolved"}</Pill>}
                        {!c.confirmed && c.ledger_id !== null && <div className="mt-1 text-[11px] text-muted-foreground">Proposed: {ledgerName.get(c.ledger_id)}</div>}
                      </Td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <Pager page={partyPageSafe} total={parties.length} set={setPartyPage} />
          {canWrite && pending.length > 0 && (
            <div className="flex flex-wrap items-center gap-2 border-t p-3 text-[12px]">
              <label className="sr-only" htmlFor="link-rationale">Rationale</label>
              <input id="link-rationale" value={linkRationale} onChange={(ev) => setLinkRationale(ev.target.value)} placeholder="Rationale (required)" className={`${inputCls} w-80`} />
              <button onClick={confirmLinks} disabled={busy || chosen.length === 0 || linkRationale.trim().length < 3} className={buttonCls}>Confirm {chosen.length} chosen</button>
              <span className="text-muted-foreground">A PAN match on the ledger or its GSTIN needs no confirmation.</span>
            </div>
          )}
        </Card>
      )}
      {view !== "parties" && run && (
        <>
          {view === "findings" && (
            <Card className="mt-4" title="Results by category" action={<Chip>run #{run.id} · {run.created_at.slice(0, 10)}</Chip>} pad={false}>
              <div className="overflow-x-auto">
                <table className="w-full">
                  <thead>
                    <tr className="border-b">
                      <Th>Category</Th>
                      <Th right>AIS</Th>
                      <Th right>Books</Th>
                      <Th right>Matched AIS value</Th>
                      <Th right>Open</Th>
                    </tr>
                  </thead>
                  <tbody>
                    {Object.entries(run.summary).map(([category, s]) => (
                      <tr key={category} className="border-b last:border-0">
                        <Td>{s.label}</Td>
                        <Td right mono>{inr(money(s.ais_total))}</Td>
                        <Td right mono>{inr(money(s.books_total))}</Td>
                        <Td right mono>{inr(money(s.matched_ais_value))}</Td>
                        <Td right mono>{s.exceptions}</Td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <p className="border-t p-3 text-[11px] text-muted-foreground">
                {run.config.rounding_tolerance !== undefined ? `Rounding tolerance ${inr(money(run.config.rounding_tolerance))}` : "Exact match only, no tolerance"}, cut-off window {run.config.cutoff_days} days ({run.config.version}). Fingerprint <span className="mono">{run.result_fingerprint.slice(0, 12)}</span>.
              </p>
            </Card>
          )}

          <Card className="mt-4" title={view === "not_in_books" ? "In AIS, not in books" : view === "not_in_ais" ? "In books, not in AIS" : "Exceptions"} pad={false}>
            {exceptions.length === 0 ? (
              <div className="p-4 text-[12px] text-muted-foreground">
                {view === "not_in_books"
                  ? "Nothing the AIS reports is missing from the books."
                  : view === "not_in_ais"
                    ? "No books amount is missing from the AIS."
                    : "No exceptions: every mapped category and party agrees with the books."}
              </div>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full">
                  <thead>
                    <tr className="border-b">
                      <Th>Code</Th>
                      <Th>Category / party</Th>
                      <Th right>AIS</Th>
                      <Th right>Books</Th>
                      <Th right>Amount</Th>
                      <Th>Explanation</Th>
                      <Th>State</Th>
                    </tr>
                  </thead>
                  <tbody>
                    {slice(exceptions, excPageSafe).map((e) => (
                      <tr key={e.id} className="border-b align-top last:border-0">
                        <Td>
                          <div className="font-medium">{CODE_LABEL[e.code] ?? e.code}</div>
                          <div className="mono text-[11px] text-muted-foreground">{e.rule_id} · owner: {e.owner}</div>
                        </Td>
                        <Td>
                          <div>{e.party}</div>
                          <div className="text-[11px] text-muted-foreground">{e.category_label}</div>
                        </Td>
                        <Td right mono>{inr(money(e.ais_total))}</Td>
                        <Td right mono>{inr(money(e.books_total))}</Td>
                        <Td right mono>{inr(money(e.amount))}</Td>
                        <Td className="max-w-md text-[12px] text-muted-foreground">
                          {e.explanation}
                          <div className="mono mt-1 text-[11px]">{e.lineage.ais_row_ids.length} AIS rows · {e.lineage.journal_line_ids.length} journal lines</div>
                          {e.rationale && <div className="mt-1 text-foreground">Disposition: {e.rationale}</div>}
                        </Td>
                        <Td>
                          {disposition?.id === e.id ? (
                            <div className="flex min-w-56 flex-col gap-1">
                              <label className="sr-only" htmlFor={`ais-state-${e.id}`}>State</label>
                              <select id={`ais-state-${e.id}`} value={disposition.value} onChange={(ev) => setDisposition({ ...disposition, value: ev.target.value })} className={inputCls}>
                                {STATES.map((state) => (
                                  <option key={state} value={state}>{state}</option>
                                ))}
                              </select>
                              <label className="sr-only" htmlFor={`ais-rationale-${e.id}`}>Rationale</label>
                              <input id={`ais-rationale-${e.id}`} value={disposition.rationale} onChange={(ev) => setDisposition({ ...disposition, rationale: ev.target.value })} placeholder="Rationale (required)" className={inputCls} />
                              <div className="flex gap-2">
                                <button onClick={saveDisposition} disabled={busy || disposition.rationale.trim().length < 3} className="text-[12px] font-semibold text-teal disabled:opacity-50">Save</button>
                                <button onClick={() => setDisposition(null)} className="text-[12px] text-muted-foreground">Cancel</button>
                              </div>
                            </div>
                          ) : (
                            <div className="flex flex-col items-start gap-1">
                              <Pill state={e.state} />
                              {canWrite && (
                                <button onClick={() => setDisposition({ id: e.id, value: e.state, rationale: "" })} className="text-[12px] text-teal hover:underline">
                                  Disposition
                                </button>
                              )}
                            </div>
                          )}
                        </Td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            <Pager page={excPageSafe} total={exceptions.length} set={setExcPage} />
          </Card>
        </>
      )}
    </Shell>
  );
}
