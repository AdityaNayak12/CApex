import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link } from "wouter";
import { Shell } from "../components/shell";
import { LoadingScreen } from "../components/LoadingScreen";
import { useLeaveSignal } from "../components/use-leave-signal";
import { useSession } from "../components/session";
import { useToast } from "../components/toast";
import { Card, Chip, Empty, PageHeader, Pill, SegTabs, Stat, Th, Td } from "../components/ui/bits";
import {
  acceptFsSuggestions,
  confirmFsDisclosure,
  createFsAdjustment,
  createFsReclassOverride,
  deleteFsAdjustment,
  deleteFsReclassOverride,
  exportFsStatements,
  followFsSuggestions,
  getFsMapping,
  getFsStatements,
  getFsSuggester,
  listFsAdjustments,
  listFsDisclosures,
  listFsReclassOverrides,
  listFsDrafts,
  getConstitutionSuggestion,
  listFsFormatPacks,
  recordFsDraftApproval,
  releaseFsDraft,
  saveFsDisclosure,
  setFsMapping,
  setFsMappings,
  startFsSuggestions,
  type FsSuggester,
  updateEntityConstitution,
  updateFsAdjustment,
  withdrawFsDraftApproval,
} from "../audit-api";
import { canWriteAudit } from "../permissions";
import { BASE_URL, requestErrorMessage } from "../utils";
import { inr } from "../lib/format";
import { saveBlob } from "../lib/download";
import { BULK_MAPPING_LIMIT, CONSTITUTION_LABELS, DISCLOSURE_LABELS, KIND_LABELS, SOURCE_LABELS, adjustmentLines, applyMappings, applySuggestions, bulkMappings, hasOpenSuggestions, headNeedsReason, priorCashFlowAmount, ledgerIdFromKey, mappingCounts, openChecklist, packForConstitution, statementRows, withComparativeMark } from "../lib/live/financials";
import { pickList } from "../lib/live/pick-list";
import { PickOptions, SearchPick } from "../components/SearchPick";
import type { FsAdjustment, FsAdjustmentKind, FsComparativeDifference, FsDisclosure, FsReclassOverride, FsDraft, FsFormatPack, FsMappingRow, FsNode, FsStatements } from "../lib/live/financials";
import { ApprovalCell } from "./financials-approval";
import { DraftComparison } from "./financials-compare";
import { PriorYearFigures } from "./financials-prior-year";
import { DisclosureEditor, NotesTab } from "./financials-notes";
import type { DisclosureActions } from "./financials-notes";
import { AlertTriangle, Download, Loader2, Plus, Send, Sparkles } from "lucide-react";

const inputCls = "rounded-md border bg-elevated px-2 py-1.5 text-[12px] outline-none placeholder:text-muted-foreground focus:ring-2 focus:ring-teal/50";
const btnCls = "flex items-center justify-center gap-1.5 rounded-md border px-2 py-0.5 text-[11px] hover:bg-elevated disabled:opacity-50";
const MAPPING_PAGE_SIZE = 25;
const KINDS: FsAdjustmentKind[] = ["proposed", "agreed", "reclassification", "passed"];
const APPROVER_ROLES = ["admin", "partner", "manager"];
type Tab = "mapping" | "adjustments" | "statements" | "notes" | "release";
type Entry = { target: string; debit: string; credit: string };
const blankEntries = (): Entry[] => [{ target: "", debit: "", credit: "" }, { target: "", debit: "", credit: "" }];
const amount = (value: number | string | null | undefined) => (value === null || value === undefined ? "—" : inr(Number(value)));
const inUnits = (value: number | string | null | undefined) => (value === null || value === undefined ? "—" : Number(value).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 }));

function StatementTable({ tree, hasPrior, refs, footer, fmt = amount }: { tree: FsNode[]; hasPrior: boolean; refs: Record<string, number>; footer?: Array<[string, string, string | null]>; fmt?: typeof amount }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full">
        <thead>
          <tr className="border-b">
            <Th>Particulars</Th>
            <Th right>Note</Th>
            <Th right>Current year</Th>
            {hasPrior && <Th right>Previous year</Th>}
          </tr>
        </thead>
        <tbody>
          {statementRows(tree).map((row, i) => (
            <tr key={`${row.kind}-${row.code}-${i}`} className={row.kind === "total" ? "border-b font-semibold" : "border-b last:border-0"}>
              <Td className={row.kind === "section" ? "font-semibold" : row.kind === "group" ? "pl-6 font-medium" : row.kind === "line" ? "pl-10" : ""}>{row.label}</Td>
              <Td right mono>{row.kind === "line" ? refs[row.code] ?? "" : ""}</Td>
              <Td right mono>{row.kind === "line" || row.kind === "total" ? fmt(row.current) : ""}</Td>
              {hasPrior && <Td right mono>{row.kind === "line" || row.kind === "total" ? fmt(row.prior) : ""}</Td>}
            </tr>
          ))}
          {footer?.map(([label, current, prior]) => (
            <tr key={label} className="border-b font-semibold last:border-0">
              <Td>{label}</Td>
              <Td />
              <Td right mono>{fmt(current)}</Td>
              {hasPrior && <Td right mono>{fmt(prior)}</Td>}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export default function FinancialsPage() {
  const { authFetch, user, activeEngagement, activeEntity, refresh: refreshSession, loading: sessionLoading } = useSession();
  const { toast } = useToast();
  const engagementId = activeEngagement?.id ?? null;
  const role = user?.role ?? null;
  const canWrite = canWriteAudit(role);
  const canMap = canWrite && activeEngagement?.status !== "locked";
  const canApprove = role !== null && APPROVER_ROLES.includes(role);

  const [tab, setTab] = useState<Tab>("mapping");
  const [pack, setPack] = useState<FsFormatPack | null>(null);
  const [rows, setRows] = useState<FsMappingRow[]>([]);
  const [adjustments, setAdjustments] = useState<FsAdjustment[]>([]);
  const [statements, setStatements] = useState<FsStatements | null>(null);
  const [drafts, setDrafts] = useState<FsDraft[]>([]);
  const [disclosures, setDisclosures] = useState<FsDisclosure[]>([]);
  const [overrides, setOverrides] = useState<FsReclassOverride[]>([]);
  const [switchReason, setSwitchReason] = useState<Record<string, string>>({});
  const [markDraft, setMarkDraft] = useState<Record<string, { kind: string; reason: string }>>({});
  const [includeProposed, setIncludeProposed] = useState(false);
  const [choice, setChoice] = useState<Record<number, { code: string; reason: string }>>({});
  const [form, setForm] = useState<{ kind: FsAdjustmentKind; narration: string; entries: Entry[] }>({ kind: "proposed", narration: "", entries: blankEntries() });
  const [working, setWorking] = useState<string | null>(null); // what is running, for the loading screen
  const busy = working !== null;
  const [packs, setPacks] = useState<FsFormatPack[]>([]);
  const [mappingQuery, setMappingQuery] = useState("");
  const [mappingPage, setMappingPage] = useState(1);
  const [picked, setPicked] = useState<Set<number>>(new Set());
  const [bulk, setBulk] = useState({ code: "", reason: "" });
  const [suggester, setSuggester] = useState<FsSuggester>({ available: false, status_url: null });
  const sequence = useRef(0);
  const constitution = activeEntity?.constitution ?? null;

  // Bumped by every change to what the statements are built from, so the next look at them reads new ones.
  const [statementsVersion, setStatementsVersion] = useState(0);
  const [statementsLoading, setStatementsLoading] = useState(false);
  const statementsRequest = useRef<string | null>(null);
  // For heads mapped without an action of the user: statements on screen were built from the old ones.
  const dropStatements = useCallback(() => {
    statementsRequest.current = null;
    setStatementsLoading(false);
    setStatements(null);
    setStatementsVersion((v) => v + 1);
  }, []);

  const leaveSignal = useLeaveSignal(engagementId);

  const load = useCallback(async () => {
    const requestId = ++sequence.current;
    const signal = leaveSignal();
    if (engagementId === null) return;
    try {
      const packList = await listFsFormatPacks(BASE_URL, authFetch);
      if (requestId !== sequence.current) return;
      setPacks(packList);
      // No format until the entity's constitution is set; the picker below asks for it.
      if (!packForConstitution(packList, constitution)) return;
      const [mapping, adjustmentRows, draftRows, disclosureRows, overrideRows] = await Promise.all([
        getFsMapping(BASE_URL, authFetch, engagementId, signal),
        listFsAdjustments(BASE_URL, authFetch, engagementId),
        listFsDrafts(BASE_URL, authFetch, engagementId),
        listFsDisclosures(BASE_URL, authFetch, engagementId),
        listFsReclassOverrides(BASE_URL, authFetch, engagementId),
      ]);
      if (requestId !== sequence.current) return;
      setPack(packList.find((p) => p.pack === mapping.pack) ?? null);
      setRows(mapping.rows);
      setAdjustments(adjustmentRows);
      setDrafts(draftRows);
      setDisclosures(disclosureRows);
      setOverrides(overrideRows);
      if (canMap && hasOpenSuggestions(mapping.rows)) {
        setWorking("Mapping the suggested heads…");
        try {
          const { accepted } = await acceptFsSuggestions(BASE_URL, authFetch, engagementId);
          if (requestId !== sequence.current) return;
          setRows((current) => applyMappings(current, accepted));
          dropStatements();
        } catch (err: unknown) {
          if (requestId === sequence.current && !signal.aborted) toast("Could not map the suggested heads", requestErrorMessage(err), "info");
        } finally {
          setWorking(null);
        }
      }
    } catch (err: unknown) {
      if (requestId === sequence.current && !signal.aborted) toast("Could not load financial statements", requestErrorMessage(err), "info");
    }
  }, [authFetch, engagementId, constitution, canMap, dropStatements, leaveSignal, toast]);

  // One client's figures must not show under another, or in another format, while the new ones load.
  useEffect(() => {
    setRows([]);
    setStatements(null);
    setStatementsLoading(false);
    statementsRequest.current = null;
  }, [engagementId, constitution]);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    setSuggester({ available: false, status_url: null });
    if (engagementId === null || !canWrite) return;
    let left = false;
    getFsSuggester(BASE_URL, authFetch, engagementId).then((s) => !left && setSuggester(s), () => {}); // the page works without it
    return () => {
      left = true;
    };
  }, [authFetch, engagementId, canWrite]);

  // Follows the model's run: its heads are mapped as it works.
  const suggestRun = suggester.status_url;
  useEffect(() => {
    if (!suggestRun || engagementId === null) return;
    const leave = new AbortController();
    const refresh = async () => {
      const fresh = await getFsMapping(BASE_URL, authFetch, engagementId, leave.signal);
      if (!leave.signal.aborted) setRows((current) => applySuggestions(current, fresh.rows));
    };
    const timer = setInterval(() => void refresh().catch(() => {}), 10_000);
    void followFsSuggestions(BASE_URL, authFetch, suggestRun, leave.signal)
      .then(
        ({ mapped, unsure, left }) => !leave.signal.aborted && toast(`${mapped} ledger${mapped === 1 ? "" : "s"} mapped by the model`, `${unsure ? `Not sure about ${unsure}: map those yourself. ` : ""}${left ? `${left} not looked at yet: start it again. ` : ""}${mapped ? "Some can be wrong: search “model” to check them." : ""}`),
        (err: unknown) => !leave.signal.aborted && toast("Mapping stopped", requestErrorMessage(err), "info"),
      )
      .then(refresh)
      .then(() => {
        if (!leave.signal.aborted) dropStatements();
      })
      .catch(() => {})
      .finally(() => {
        clearInterval(timer);
        if (!leave.signal.aborted) setSuggester((s) => ({ ...s, status_url: null }));
      });
    return () => {
      leave.abort();
      clearInterval(timer);
    };
  }, [suggestRun, authFetch, engagementId, dropStatements, toast]);

  // The statements build reads the whole year's journal, so it runs only for the tabs that show it.
  const showsStatements = tab === "statements" || tab === "notes" || tab === "release";
  const hasFormat = packForConstitution(packs, constitution) !== null;
  useEffect(() => {
    if (!showsStatements || engagementId === null || !hasFormat) return;
    const request = `${engagementId}|${constitution}|${includeProposed}|${statementsVersion}`;
    if (statementsRequest.current === request) return;
    statementsRequest.current = request;
    const signal = leaveSignal();
    const current = () => statementsRequest.current === request && !signal.aborted;
    setStatementsLoading(true);
    getFsStatements(BASE_URL, authFetch, engagementId, includeProposed, signal).then(
      (set) => {
        if (!current()) return;
        setStatements(set);
        setStatementsLoading(false);
      },
      (err: unknown) => {
        if (!current()) return;
        statementsRequest.current = null; // opening a statements tab again retries
        setStatements(null);
        setStatementsLoading(false);
        toast("Could not load the statements", requestErrorMessage(err), "info");
      },
    );
  }, [authFetch, engagementId, constitution, includeProposed, statementsVersion, showsStatements, hasFormat, leaveSignal, toast]);

  // Two years of one client share ledger ids, so ticks must not follow the user to another engagement.
  useEffect(() => {
    setPicked(new Set());
    setBulk({ code: "", reason: "" });
  }, [engagementId]);

  // Offered only while the constitution is unset; the GSTIN and name rarely settle it, so null is normal.
  const [suggestion, setSuggestion] = useState<{ constitution: string; reason: string } | null>(null);
  const entityId = activeEntity?.id ?? null;
  useEffect(() => {
    setSuggestion(null);
    if (entityId === null || constitution) return;
    let current = true;
    getConstitutionSuggestion(BASE_URL, authFetch, entityId).then((s) => current && setSuggestion(s), () => undefined);
    return () => {
      current = false;
    };
  }, [authFetch, entityId, constitution]);

  // What the action changed. "inputs": re-read the lists, and the statements are out of date. "mapping": the same, but fn
  // has already updated the rows. "none": nothing on this page (a download).
  const act = async (label: string, fn: () => Promise<unknown>, changed: "inputs" | "mapping" | "none" = "inputs", title = "Working…") => {
    setWorking(title);
    try {
      await fn();
      toast(label);
      if (changed !== "none") {
        statementsRequest.current = null; // a build already under way read the old inputs
        setStatementsLoading(false);
        setStatementsVersion((v) => v + 1);
        if (!showsStatements) setStatements(null);
      }
      if (changed === "inputs") await load();
      return true;
    } catch (err: unknown) {
      toast(`${label} failed`, requestErrorMessage(err), "info");
      return false;
    } finally {
      setWorking(null);
    }
  };

  // Shows saved heads without re-reading every ledger. `save` resolves to what the server stored.
  const saveMappings = (label: string, save: () => Promise<Array<{ ledger_account_id: number; line_code: string; reason?: string }>>) => {
    const page = sequence.current;
    return act(label, async () => {
      const saved = await save();
      if (page === sequence.current) setRows((current) => applyMappings(current, saved)); // still the same engagement
    }, "mapping");
  };

  const lineLabel = useMemo(() => Object.fromEntries((pack?.line_items ?? []).map((l) => [l.code, l.label])), [pack]);
  const ledgerList = useMemo(() => pickList("fs-ledgers", rows.map((r) => ({ key: String(r.ledger_account_id), label: r.name }))), [rows]);
  const targetList = useMemo(() => pickList("fs-targets", [
    ...rows.map((r) => ({ key: `ledger:${r.ledger_account_id}`, label: r.name })),
    ...(pack?.line_items ?? []).map((l) => ({ key: `code:${l.code}`, label: `Head: ${l.label}` })),
  ]), [rows, pack]);
  // Rows needing a decision first: unmapped, then changed or new this year.
  const sortedRows = useMemo(() => [...rows].sort((a, b) => Number(!!a.line_code) - Number(!!b.line_code) || Number(b.new_this_year || b.changed_from_prior) - Number(a.new_this_year || a.changed_from_prior) || a.name.localeCompare(b.name)), [rows]);
  const filteredRows = useMemo(() => {
    const q = mappingQuery.trim().toLowerCase();
    if (!q) return sortedRows;
    return sortedRows.filter((r) =>
      [r.name, r.group_name, r.line_code && lineLabel[r.line_code], r.suggested_code && lineLabel[r.suggested_code], r.suggestion_source === "model" && SOURCE_LABELS.model, r.line_code ? null : "unmapped"].some((v) => typeof v === "string" && v.toLowerCase().includes(q)),
    );
  }, [sortedRows, mappingQuery, lineLabel]);
  const mappingPages = Math.max(1, Math.ceil(filteredRows.length / MAPPING_PAGE_SIZE));
  const mappingPageSafe = Math.min(mappingPage, mappingPages);
  const mappingSlice = filteredRows.slice((mappingPageSafe - 1) * MAPPING_PAGE_SIZE, mappingPageSafe * MAPPING_PAGE_SIZE);

  if (!activeEngagement || engagementId === null) {
    return (
      <Shell>
        <PageHeader eyebrow="Reporting" title="Financial statements" />
        {sessionLoading ? (
          <div className="text-sm text-muted-foreground">Loading engagement…</div>
        ) : (
          <>
            <Empty text="No engagement yet. Create one in Setup to draft financial statements." />
            <Link to="/setup" className="mt-3 inline-block text-[12px] text-teal hover:underline">Go to setup →</Link>
          </>
        )}
      </Shell>
    );
  }

  const counts = mappingCounts(rows);
  const statementsHint = statementsLoading ? "Building the statements…" : "Open the Statements tab to work it out";
  const hasPrior = statements?.prior_profit != null;
  const failing = statements?.checks.filter((c) => c.status === "fail") ?? [];
  const openItems = openChecklist(statements?.checklist ?? []);
  const disclosureActions: DisclosureActions = {
    save: (code, payload) => act("Inputs saved as draft", () => saveFsDisclosure(BASE_URL, authFetch, engagementId, code, payload)),
    confirm: (code, body) => act(body.status === "confirmed" ? "Inputs confirmed" : "Marked not applicable", () => confirmFsDisclosure(BASE_URL, authFetch, engagementId, code, body)),
  };
  const totalDebit = form.entries.reduce((s, e) => s + (Number(e.debit) || 0), 0);
  const totalCredit = form.entries.reduce((s, e) => s + (Number(e.credit) || 0), 0);

  // Saving skips lines without a target, so an amount on one must not go unnoticed.
  const untargeted = form.entries.some((e) => !e.target && (Number(e.debit) > 0 || Number(e.credit) > 0));

  const saveRow = (row: FsMappingRow) => {
    const pick = choice[row.ledger_account_id];
    if (!pick?.code) return;
    const mapping = { ledger_account_id: row.ledger_account_id, line_code: pick.code, reason: pick.reason.trim() || undefined };
    void saveMappings("Mapping saved", () => setFsMapping(BASE_URL, authFetch, engagementId, mapping).then(() => [mapping]))
      .then((ok) => ok && setChoice(({ [row.ledger_account_id]: _done, ...rest }) => rest));
  };

  // Only ledgers still unmapped can be ticked, so a bulk save never overwrites a reviewed head.
  const pickable = filteredRows.filter((r) => !r.line_code).slice(0, BULK_MAPPING_LIMIT);
  const pickedRows = rows.filter((r) => !r.line_code && picked.has(r.ledger_account_id));
  const bulkNeedsReason = bulk.code !== "" && pickedRows.some((r) => headNeedsReason(r, bulk.code));
  const saveBulk = (mappings: ReturnType<typeof bulkMappings>) =>
    void saveMappings(`${mappings.length} ledger${mappings.length === 1 ? "" : "s"} mapped`, () => setFsMappings(BASE_URL, authFetch, engagementId, mappings).then(() => mappings)).then((ok) => {
      if (!ok) return;
      setPicked(new Set());
      setBulk({ code: "", reason: "" });
    });

  const startSuggestions = () =>
    void act("Mapping ledgers in the background", async () => {
      const { status_url } = await startFsSuggestions(BASE_URL, authFetch, engagementId);
      setSuggester((s) => ({ ...s, status_url }));
    }, "none");

  const saveAdjustment = () => {
    const lines = adjustmentLines(form.entries);
    void act("Adjustment saved", () => createFsAdjustment(BASE_URL, authFetch, engagementId, { kind: form.kind, narration: form.narration.trim(), lines }))
      .then((ok) => ok && setForm({ kind: "proposed", narration: "", entries: blankEntries() }));
  };

  const download = (format: "xlsx" | "pdf", draft?: FsDraft) =>
    void act(`${format === "pdf" ? "PDF" : "Excel"} downloaded`, async () => saveBlob(await exportFsStatements(BASE_URL, authFetch, engagementId, draft?.id, format), `financial-statements-${draft ? `v${draft.version}` : "draft"}.${format}`), "none", `Preparing the ${format === "pdf" ? "PDF" : "Excel file"}…`);

  const headOptions = (["balance_sheet", "profit_loss"] as const).map((statement) => (
    <optgroup key={statement} label={statement === "balance_sheet" ? "Balance sheet" : "Profit and loss"}>
      {(pack?.line_items ?? []).filter((l) => l.statement === statement).map((l) => <option key={l.code} value={l.code}>{l.label}</option>)}
    </optgroup>
  ));

  const supported = packForConstitution(packs, constitution);
  const general = disclosures.find((d) => d.code === "general");
  // The general form's own screen holds signatures; rounding and comparative marks have their own controls.
  const signatureForm = general && { ...general, fields: general.fields.filter((f) => f.name !== "rounding_unit" && f.name !== "comparative_marks") };
  const cashFlowForm = disclosures.find((d) => d.code === "cash_flow_inputs");
  const signatureActions: DisclosureActions = {
    save: (code, payload) => act("Signatures saved", () => saveFsDisclosure(BASE_URL, authFetch, engagementId, code, { ...(general?.payload ?? {}), ...payload })),
    confirm: disclosureActions.confirm,
  };
  const roundingUnit = (general?.payload?.rounding_unit as string | undefined) ?? "rupees";
  const rounded = statements?.rounding ?? null;
  const comparatives = (statements?.checks.find((c) => c.code === "COMPARATIVES")?.detail?.differences ?? []) as FsComparativeDifference[];
  const saveMark = (code: string) => {
    const pick = markDraft[code];
    void act("Comparative marked", () => saveFsDisclosure(BASE_URL, authFetch, engagementId, "general", withComparativeMark(general?.payload ?? null, { line_code: code, kind: pick.kind, reason: pick.reason.trim() })))
      .then((ok) => ok && setMarkDraft(({ [code]: _done, ...rest }) => rest));
  };
  const setConstitution = (value: string) =>
    activeEntity && void act("Constitution saved", async () => {
      await updateEntityConstitution(BASE_URL, authFetch, activeEntity.id, value);
      await refreshSession(); // the new constitution reloads the page's data
    }, "none");
  const constitutionPicker = (
    <div className="flex items-center gap-2 text-[12px]">
      <label htmlFor="fs-constitution" className="text-muted-foreground">Entity is a</label>
      <select id="fs-constitution" value={constitution ?? ""} onChange={(ev) => setConstitution(ev.target.value)} disabled={!canWrite || busy || !activeEntity} className={inputCls}>
        <option value="" disabled>Choose…</option>
        {Object.entries(CONSTITUTION_LABELS).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
      </select>
    </div>
  );

  if (!supported) {
    return (
      <Shell>
        <PageHeader eyebrow="Reporting" title="Financial statements" actions={constitutionPicker} />
        <Card title="Choose the statement format">
          <p className="text-[12px] text-muted-foreground">
            Set the entity's constitution. Companies use Schedule III Division I; firms, proprietorships, trusts and AOPs use the ICAI format for non-corporate entities; LLPs use the LLP format.
          </p>
          {suggestion && !constitution && (
            <p className="mt-3 flex flex-wrap items-center gap-2 text-[12px]">
              <span>Suggested: <span className="font-medium">{CONSTITUTION_LABELS[suggestion.constitution] ?? suggestion.constitution}</span>. <span className="text-muted-foreground">{suggestion.reason}</span></span>
              {canWrite && (
                <button onClick={() => setConstitution(suggestion.constitution)} disabled={busy} className="rounded-md border px-2 py-0.5 text-[11px] hover:bg-elevated disabled:opacity-50">
                  Use {CONSTITUTION_LABELS[suggestion.constitution] ?? suggestion.constitution}
                </button>
              )}
            </p>
          )}
        </Card>
      </Shell>
    );
  }

  return (
    <Shell>
      <LoadingScreen title={working} />
      <PageHeader
        eyebrow="Reporting"
        title="Financial statements"
        desc="Drafts the balance sheet, statement of profit and loss and notes from the trial balance, audit adjustments and a reviewed mapping, with last year's figures alongside. A draft is released only when every check passes. The output is a draft for management to approve."
        actions={
          <div className="flex flex-wrap items-center gap-3">
          {constitutionPicker}
          <button onClick={() => download("xlsx")} disabled={busy || !pack} className="flex items-center gap-1.5 rounded-md border px-3 py-2 text-sm font-semibold disabled:cursor-not-allowed disabled:opacity-50">
            <Download className="size-4" /> Excel
          </button>
          <button onClick={() => download("pdf")} disabled={busy || !pack} className="flex items-center gap-1.5 rounded-md bg-teal px-3 py-2 text-sm font-semibold text-ink-900 hover:bg-teal/90 disabled:cursor-not-allowed disabled:opacity-50">
            <Download className="size-4" /> PDF
          </button>
          </div>
        }
      />

      {pack && !pack.signed_off && (
        <div role="status" className="mb-4 flex items-start gap-2 rounded-md border border-high/40 bg-high/10 p-3 text-[12px]">
          <AlertTriangle className="mt-0.5 size-4 shrink-0 text-high" />
          <span>Format pack <span className="mono">{pack.pack} {pack.version}</span> is not signed off by a CA. Check line items and suggestions before a draft goes to a client.</span>
        </div>
      )}

      <div className="grid gap-4 @lg:grid-cols-2 @5xl:grid-cols-4">
        <Stat label="Ledgers to map" value={counts.unmapped} tone={counts.unmapped ? "high" : "success"} sub={canWrite && counts.unmapped ? "Tick ledgers to map several at once" : undefined} />
        <Stat label="Profit for the year" value={statements ? amount(statements.profit.profit_for_the_year) : "—"} sub={!statements ? statementsHint : statements.prior_profit ? `last year ${amount(statements.prior_profit.profit_for_the_year)}` : undefined} />
        <Stat label="Adjustments" value={adjustments.length} sub={`${adjustments.filter((a) => a.kind === "proposed").length} proposed`} />
        <Stat label="Release checks" value={statements ? (statements.ready ? "All pass" : `${failing.length} failing`) : "—"} tone={statements?.ready ? "success" : "high"} sub={!statements ? statementsHint : drafts.length ? `latest draft v${drafts[drafts.length - 1].version}` : "No draft released"} />
      </div>

      <div className="mt-4">
        <SegTabs<Tab>
          tabs={[
            { key: "mapping", label: "Mapping", count: counts.unmapped },
            { key: "adjustments", label: "Adjustments", count: adjustments.length },
            { key: "statements", label: "Statements" },
            { key: "notes", label: "Notes", count: statements ? openItems.length : undefined },
            { key: "release", label: "Checks & release", count: statements ? failing.length : undefined },
          ]}
          cur={tab}
          set={setTab}
        />
      </div>

      {showsStatements && <PickOptions list={ledgerList} />}
      {showsStatements && (statementsLoading || !statements) && (
        <div role="status" className="mt-4 flex items-center gap-2 text-[12px] text-muted-foreground">
          {statementsLoading && <Loader2 aria-hidden className="size-4 text-teal motion-safe:animate-spin" />}
          {statementsLoading ? (statements ? "Updating the statements…" : "Building the statements…") : "The statements are not loaded."}
        </div>
      )}

      {tab === "mapping" && (
        <Card
          className="mt-4"
          title="Ledger to statement head"
          pad={false}
          action={canWrite && (
            <div className="flex flex-wrap items-center justify-end gap-x-4 gap-y-1">
            {suggestRun ? (
              <span role="status" className="text-[12px] text-muted-foreground">Mapping ledgers… {counts.unasked} to go</span>
            ) : suggester.available && counts.unasked > 0 && (
              <button onClick={startSuggestions} disabled={busy} className="flex items-center gap-1.5 text-[12px] font-semibold text-teal disabled:opacity-50">
                <Sparkles className="size-4" /> Map {counts.unasked} unmatched ledger{counts.unasked === 1 ? "" : "s"} with the model
              </button>
            )}
            </div>
          )}
        >
          {rows.length === 0 ? (
            <div className="p-4 text-[12px] text-muted-foreground">No trial balance for this period. Import or sync the books first.</div>
          ) : (
            <>
            {rows.some((r) => r.suggestion_source === "model") && (
              <div className="border-b px-3 py-2 text-[12px] text-muted-foreground">Heads marked “{SOURCE_LABELS.model}” come from a small language model on our own server and are mapped automatically. Some can be wrong: search “model” to see them, and change any that are.</div>
            )}
            <div className="border-b p-3">
              <input
                type="search"
                aria-label="Search ledgers"
                value={mappingQuery}
                onChange={(ev) => {
                  setMappingQuery(ev.target.value);
                  setMappingPage(1);
                }}
                placeholder="Search by ledger, group or head"
                className={`${inputCls} w-full`}
              />
            </div>
            {canWrite && pickedRows.length > 0 && (
              <div className="flex flex-wrap items-center gap-2 border-b bg-teal/5 px-3 py-2 text-[12px]">
                <span className="font-semibold">{pickedRows.length} selected</span>
                <select aria-label="Head for the selected ledgers" value={bulk.code} onChange={(ev) => setBulk({ ...bulk, code: ev.target.value })} className={inputCls}>
                  <option value="">Map all to head…</option>
                  {headOptions}
                </select>
                {bulkNeedsReason && (
                  <input aria-label="Reason for the selected ledgers" value={bulk.reason} onChange={(ev) => setBulk({ ...bulk, reason: ev.target.value })} placeholder="Why this head (required)" className={inputCls} />
                )}
                {bulk.code && (
                  <button onClick={() => saveBulk(bulkMappings(pickedRows, bulk.code, bulk.reason))} disabled={busy || (bulkNeedsReason && bulk.reason.trim().length < 3)} className={btnCls}>
                    Map {pickedRows.length}
                  </button>
                )}
                <button onClick={() => setPicked(new Set())} className="ml-auto text-muted-foreground hover:underline">
                  Clear
                </button>
              </div>
            )}
            {filteredRows.length === 0 ? (
              <div className="p-4 text-[12px] text-muted-foreground">No ledgers match “{mappingQuery.trim()}”.</div>
            ) : (
            <div className="overflow-x-auto">
              <table className="w-full">
                <thead>
                  <tr className="border-b">
                    {canWrite && (
                      <Th>
                        <input
                          type="checkbox"
                          aria-label="Select every unmapped ledger in this list"
                          disabled={pickable.length === 0}
                          checked={pickable.length > 0 && pickable.every((r) => picked.has(r.ledger_account_id))}
                          onChange={(ev) => setPicked(ev.target.checked ? new Set([...picked, ...pickable.map((r) => r.ledger_account_id)]) : new Set())}
                        />
                      </Th>
                    )}
                    <Th>Ledger</Th>
                    <Th right>Closing (Dr +)</Th>
                    <Th>Suggestion</Th>
                    <Th>Head</Th>
                  </tr>
                </thead>
                <tbody>
                  {mappingSlice.map((r) => {
                    const pick = choice[r.ledger_account_id];
                    const needsReason = pick && headNeedsReason(r, pick.code);
                    return (
                      <tr key={r.ledger_account_id} className="border-b align-top last:border-0">
                        {canWrite && (
                          <Td>
                            {!r.line_code && (
                              <input
                                type="checkbox"
                                aria-label={`Select ${r.name}`}
                                checked={picked.has(r.ledger_account_id)}
                                onChange={(ev) => {
                                  const next = new Set(picked);
                                  if (ev.target.checked) next.add(r.ledger_account_id);
                                  else next.delete(r.ledger_account_id);
                                  setPicked(next);
                                }}
                              />
                            )}
                          </Td>
                        )}
                        <Td>
                          <div className="font-medium">{r.name}</div>
                          <div className="text-[11px] text-muted-foreground">
                            {r.group_name}
                            {r.new_this_year && " · new this year"}
                            {r.changed_from_prior && " · changed from last year"}
                          </div>
                        </Td>
                        <Td right mono>{amount(r.closing_balance)}</Td>
                        <Td>
                          <div>{r.suggested_code ? lineLabel[r.suggested_code] ?? r.suggested_code : "—"}</div>
                          <Chip>{SOURCE_LABELS[r.suggestion_source]}</Chip>
                        </Td>
                        <Td>
                          {pick ? (
                            <div className="flex min-w-64 flex-col gap-1">
                              <label className="sr-only" htmlFor={`head-${r.ledger_account_id}`}>Head</label>
                              <select id={`head-${r.ledger_account_id}`} value={pick.code} onChange={(ev) => setChoice({ ...choice, [r.ledger_account_id]: { ...pick, code: ev.target.value } })} className={inputCls}>
                                <option value="">Choose head…</option>
                                {headOptions}
                              </select>
                              {needsReason && (
                                <>
                                  <label className="sr-only" htmlFor={`reason-${r.ledger_account_id}`}>Reason</label>
                                  <input id={`reason-${r.ledger_account_id}`} value={pick.reason} onChange={(ev) => setChoice({ ...choice, [r.ledger_account_id]: { ...pick, reason: ev.target.value } })} placeholder="Why this head (required)" className={inputCls} />
                                </>
                              )}
                              <div className="flex gap-2">
                                <button onClick={() => saveRow(r)} disabled={busy || !pick.code || (!!needsReason && pick.reason.trim().length < 3)} className="text-[12px] font-semibold text-teal disabled:opacity-50">Save</button>
                                <button onClick={() => setChoice(({ [r.ledger_account_id]: _done, ...rest }) => rest)} className="text-[12px] text-muted-foreground">Cancel</button>
                              </div>
                            </div>
                          ) : (
                            <div className="flex flex-col items-start gap-1">
                              <span className={r.line_code ? "" : "text-high"}>{r.line_code ? lineLabel[r.line_code] ?? r.line_code : "Unmapped"}</span>
                              {r.reason && <span className="text-[11px] text-muted-foreground">Reason: {r.reason}</span>}
                              {canWrite && (
                                <button onClick={() => setChoice({ ...choice, [r.ledger_account_id]: { code: r.line_code ?? r.suggested_code ?? "", reason: "" } })} className="text-[12px] text-teal hover:underline">
                                  {r.line_code ? "Change" : "Choose head"}
                                </button>
                              )}
                            </div>
                          )}
                        </Td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
            )}
            <div className="flex items-center justify-between gap-2 border-t px-3 py-2 text-[12px] text-muted-foreground">
              <span>
                {filteredRows.length === 0 ? "0" : `${(mappingPageSafe - 1) * MAPPING_PAGE_SIZE + 1}–${Math.min(mappingPageSafe * MAPPING_PAGE_SIZE, filteredRows.length)}`} of {filteredRows.length}
                {filteredRows.length !== rows.length && ` (filtered from ${rows.length})`}
              </span>
              {mappingPages > 1 && (
                <div className="flex items-center gap-2">
                  <button type="button" className={btnCls} disabled={mappingPageSafe <= 1} onClick={() => setMappingPage(mappingPageSafe - 1)}>
                    Previous
                  </button>
                  <span>
                    Page {mappingPageSafe} of {mappingPages}
                  </span>
                  <button type="button" className={btnCls} disabled={mappingPageSafe >= mappingPages} onClick={() => setMappingPage(mappingPageSafe + 1)}>
                    Next
                  </button>
                </div>
              )}
            </div>
            </>
          )}
        </Card>
      )}

      {tab === "adjustments" && (
        <>
          {canWrite && (
            <Card className="mt-4" title="New adjustment">
              <div className="flex flex-wrap gap-2">
                <label className="sr-only" htmlFor="adj-kind">Kind</label>
                <select id="adj-kind" value={form.kind} onChange={(ev) => setForm({ ...form, kind: ev.target.value as FsAdjustmentKind })} className={inputCls}>
                  {KINDS.filter((k) => k !== "agreed" || canApprove).map((k) => <option key={k} value={k}>{KIND_LABELS[k]}</option>)}
                </select>
                <label className="sr-only" htmlFor="adj-narration">Narration</label>
                <input id="adj-narration" value={form.narration} onChange={(ev) => setForm({ ...form, narration: ev.target.value })} placeholder="Narration, e.g. Provision for audit fee" className={`${inputCls} min-w-72 flex-1`} />
              </div>
              <PickOptions list={targetList} />
              <div className="mt-3 space-y-2">
                {form.entries.map((entry, i) => (
                  <div key={i} className="flex flex-wrap gap-2">
                    <label className="sr-only" htmlFor={`adj-target-${i}`}>Ledger or head</label>
                    <SearchPick id={`adj-target-${i}`} list={targetList} value={entry.target} onPick={(target) => setForm({ ...form, entries: form.entries.map((e, j) => (j === i ? { ...e, target } : e)) })} placeholder="Type a ledger, or Head: …" className={`${inputCls} min-w-72`} />
                    <label className="sr-only" htmlFor={`adj-dr-${i}`}>Debit</label>
                    <input id={`adj-dr-${i}`} inputMode="decimal" value={entry.debit} onChange={(ev) => setForm({ ...form, entries: form.entries.map((e, j) => (j === i ? { ...e, debit: ev.target.value } : e)) })} placeholder="Debit" className={`${inputCls} w-32`} />
                    <label className="sr-only" htmlFor={`adj-cr-${i}`}>Credit</label>
                    <input id={`adj-cr-${i}`} inputMode="decimal" value={entry.credit} onChange={(ev) => setForm({ ...form, entries: form.entries.map((e, j) => (j === i ? { ...e, credit: ev.target.value } : e)) })} placeholder="Credit" className={`${inputCls} w-32`} />
                  </div>
                ))}
              </div>
              <div className="mt-3 flex flex-wrap items-center gap-3 text-[12px]">
                <button onClick={() => setForm({ ...form, entries: [...form.entries, { target: "", debit: "", credit: "" }] })} className="flex items-center gap-1 text-teal"><Plus className="size-3.5" /> Add line</button>
                <span className={totalDebit === totalCredit ? "text-muted-foreground" : "text-high"}>Dr {inr(totalDebit)} · Cr {inr(totalCredit)}</span>
                {untargeted && <span className="text-high">A line has an amount but no ledger or head.</span>}
                <button onClick={saveAdjustment} disabled={busy || untargeted || !form.narration.trim() || totalDebit === 0 || totalDebit !== totalCredit} className="rounded-md bg-teal px-3 py-1.5 font-semibold text-ink-900 disabled:opacity-50">Save adjustment</button>
              </div>
            </Card>
          )}
          <Card className="mt-4" title="Adjustments" pad={false}>
            {adjustments.length === 0 ? (
              <div className="p-4 text-[12px] text-muted-foreground">No adjustments. The statements show the books as they are.</div>
            ) : (
              <table className="w-full">
                <thead>
                  <tr className="border-b"><Th>#</Th><Th>Kind</Th><Th>Narration and lines</Th><Th /></tr>
                </thead>
                <tbody>
                  {adjustments.map((a) => (
                    <tr key={a.id} className="border-b align-top last:border-0">
                      <Td mono>{a.id}</Td>
                      <Td><Pill state={a.kind === "agreed" ? "approved" : a.kind === "passed" ? "draft" : "reviewed"}>{KIND_LABELS[a.kind]}</Pill></Td>
                      <Td>
                        <div className="font-medium">{a.narration}</div>
                        {a.lines.map((l, i) => (
                          <div key={i} className="mono text-[11px] text-muted-foreground">
                            {Number(l.debit) ? "Dr" : "Cr"} {l.line_code ? lineLabel[l.line_code] ?? l.line_code : ledgerList.labels.get(String(l.ledger_account_id)) ?? `Ledger ${l.ledger_account_id}`} {inr(Number(l.debit) || Number(l.credit))}
                          </div>
                        ))}
                      </Td>
                      <Td>
                        <div className="flex flex-col items-end gap-1">
                          {a.kind === "proposed" && canApprove && (
                            <button onClick={() => void act("Adjustment agreed", () => updateFsAdjustment(BASE_URL, authFetch, engagementId, a.id, { kind: "agreed" }))} disabled={busy} className="text-[12px] font-semibold text-teal">Mark agreed</button>
                          )}
                          {canWrite && (a.kind !== "agreed" || canApprove) && (
                            <button onClick={() => void act("Adjustment deleted", () => deleteFsAdjustment(BASE_URL, authFetch, engagementId, a.id))} disabled={busy} className="text-[12px] text-muted-foreground hover:text-critical">Delete</button>
                          )}
                        </div>
                      </Td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </Card>
        </>
      )}

      {tab === "statements" && statements && (
        <>
          <div className="mt-4 flex flex-wrap items-center gap-4 text-[12px]">
            <label className="flex items-center gap-2">
              <input type="checkbox" checked={includeProposed} onChange={(ev) => setIncludeProposed(ev.target.checked)} />
              Preview with proposed adjustments
            </label>
            <label htmlFor="fs-rounding" className="text-muted-foreground">Round figures to</label>
            <select id="fs-rounding" value={roundingUnit} onChange={(ev) => void act("Rounding saved", () => saveFsDisclosure(BASE_URL, authFetch, engagementId, "general", { ...(general?.payload ?? {}), rounding_unit: ev.target.value }))} disabled={!canWrite || busy} className={inputCls}>
              {(pack?.rounding_units ?? []).map((u) => <option key={u} value={u}>{u === "rupees" ? "Rupees (no rounding)" : `₹ ${u}`}</option>)}
            </select>
            {rounded && <span className="text-muted-foreground">Figures in ₹ {rounded.unit}. Rounding difference of {inUnits(rounded.plug.current)} taken to {lineLabel[rounded.plug.line] ?? rounded.plug.line}.</span>}
          </div>
          <div className="mt-3 grid gap-4 @5xl:grid-cols-2">
            <Card title="Balance sheet" pad={false}>
              <StatementTable tree={rounded?.balance_sheet ?? statements.balance_sheet} hasPrior={hasPrior} refs={statements.note_refs} fmt={rounded ? inUnits : amount} />
            </Card>
            <Card title="Statement of profit and loss" pad={false}>
              <StatementTable
                tree={rounded?.profit_and_loss ?? statements.profit_and_loss}
                hasPrior={hasPrior}
                refs={statements.note_refs}
                fmt={rounded ? inUnits : amount}
                footer={[
                  ["Profit before exceptional and extraordinary items and tax", (rounded ?? statements).profit.profit_before_exceptional_and_tax, (rounded ?? statements).prior_profit?.profit_before_exceptional_and_tax ?? null],
                  ["Profit (loss) for the year", (rounded ?? statements).profit.profit_for_the_year, (rounded ?? statements).prior_profit?.profit_for_the_year ?? null],
                ]}
              />
              {statements.eps && (
                <p className="border-t px-4 py-2 text-[12px] text-muted-foreground">
                  {statements.eps.basic === null
                    ? "Earnings per share: enter the weighted average number of equity shares in the share capital inputs."
                    : `Earnings per equity share (₹): basic ${Number(statements.eps.basic).toFixed(2)}, diluted ${Number(statements.eps.diluted).toFixed(2)}`}
                </p>
              )}
            </Card>
          </div>
          {hasPrior && <p className="mt-2 text-[11px] text-muted-foreground">Previous-year figures are last year's books under this year's mapping.</p>}
          {statements.cash_flow && (
            <Card className="mt-4" title="Cash flow statement (indirect method)" pad={false} action={<Pill state={statements.cash_flow.required ? "approved" : "draft"}>{statements.cash_flow.required ? "Included" : "Not presented"}</Pill>}>
              <div className="overflow-x-auto">
                <table className="w-full">
                  <thead><tr className="border-b"><Th>Particulars</Th><Th right>Current year</Th>{statements.cash_flow.prior && <Th right>Previous year</Th>}</tr></thead>
                  <tbody>
                    {statements.cash_flow.sections.map((section) => [
                      <tr key={section.code} className="border-b"><Td className="font-semibold">{section.label}</Td><Td />{statements.cash_flow!.prior && <Td />}</tr>,
                      ...section.rows.map((row) => (
                        <tr key={`${section.code}-${row.label}`} className="border-b">
                          <Td className="pl-8">{row.label}</Td>
                          <Td right mono>{amount(row.amount)}</Td>
                          {statements.cash_flow!.prior && <Td right mono>{amount(priorCashFlowAmount(statements.cash_flow!, section.code, row.label))}</Td>}
                        </tr>
                      )),
                      <tr key={`${section.code}-total`} className="border-b font-semibold">
                        <Td>Net cash from {section.code} activities</Td>
                        <Td right mono>{amount(section.total)}</Td>
                        {statements.cash_flow!.prior && <Td right mono>{amount(statements.cash_flow!.prior.sections.find((s) => s.code === section.code)?.total)}</Td>}
                      </tr>,
                    ])}
                    {([["Net increase / (decrease) in cash and cash equivalents", "net_change"], ["Cash and cash equivalents at the beginning of the year", "opening_cash"], ["Cash and cash equivalents at the end of the year", "closing_cash"]] as const).map(([label, key]) => (
                      <tr key={key} className="border-b font-semibold last:border-0">
                        <Td>{label}</Td>
                        <Td right mono>{amount(statements.cash_flow![key])}</Td>
                        {statements.cash_flow!.prior && <Td right mono>{amount(statements.cash_flow!.prior[key])}</Td>}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <p className="border-t px-4 py-2 text-[11px] text-muted-foreground">
                {statements.cash_flow.basis === "opening_balances" ? "No previous-year trial balance: changes are measured from this year's opening balances. " : ""}
                {statements.cash_flow.prior ? "" : "Previous-year figures appear once last year's draft with a cash flow is released. "}
                Income tax paid is taken as the tax expense.
                {Number(statements.cash_flow.difference) !== 0 && <span className="text-critical"> Does not agree with cash by {amount(statements.cash_flow.difference)}.</span>}
              </p>
              {cashFlowForm && (
                <div className="border-t px-4 py-3">
                  <DisclosureEditor disclosure={cashFlowForm} ledgers={ledgerList} balances={{}} canWrite={canWrite} busy={busy} actions={disclosureActions} saveOnly />
                </div>
              )}
            </Card>
          )}
          {signatureForm && (
            <Card className="mt-4" title="Signatures for the PDF">
              <DisclosureEditor disclosure={signatureForm} ledgers={ledgerList} balances={{}} canWrite={canWrite} busy={busy} actions={signatureActions} saveOnly />
            </Card>
          )}
          <Card className="mt-4" title="Presentation reclassifications" pad={false}>
            {statements.reclassifications.length === 0 ? (
              <div className="p-4 text-[12px] text-muted-foreground">None needed.</div>
            ) : (
              <table className="w-full">
                <thead><tr className="border-b"><Th>Ledger</Th><Th>Rule</Th><Th>Moved to</Th><Th right>Amount</Th><Th /></tr></thead>
                <tbody>
                  {statements.reclassifications.map((r) => {
                    const rowKey = `${r.rule}-${r.key}`;
                    const ledgerId = ledgerIdFromKey(r.key);
                    const override = overrides.find((o) => o.rule === r.rule && o.ledger_account_id === ledgerId);
                    const reason = switchReason[rowKey] ?? "";
                    return (
                      <tr key={rowKey} className={`border-b align-top last:border-0 ${r.switched_off ? "text-muted-foreground" : ""}`}>
                        <Td>{r.name}</Td>
                        <Td className="text-[12px] text-muted-foreground">
                          {r.label}
                          {r.switched_off && <div>Switched off: {r.reason}</div>}
                          {r.error && <div className="text-critical">{r.error}</div>}
                        </Td>
                        <Td>{r.switched_off || r.error ? "Not moved" : lineLabel[r.to] ?? r.to}</Td>
                        <Td right mono>{amount(r.amount)}</Td>
                        <Td>
                          {canWrite && override && (
                            <button onClick={() => void act("Reclassification switched on", () => deleteFsReclassOverride(BASE_URL, authFetch, engagementId, override.id))} disabled={busy} className="text-[12px] font-semibold text-teal">Switch on</button>
                          )}
                          {canWrite && !override && ledgerId !== null && (
                            <div className="flex min-w-56 flex-col items-end gap-1">
                              <label htmlFor={`switch-${rowKey}`} className="sr-only">Reason to switch off</label>
                              <input id={`switch-${rowKey}`} value={reason} onChange={(ev) => setSwitchReason({ ...switchReason, [rowKey]: ev.target.value })} placeholder="Reason to switch off" className={`${inputCls} w-full`} />
                              <button onClick={() => void act("Reclassification switched off", () => createFsReclassOverride(BASE_URL, authFetch, engagementId, { rule: r.rule, ledger_account_id: ledgerId, reason: reason.trim() }))} disabled={busy || reason.trim().length < 3} className="text-[12px] font-semibold text-muted-foreground disabled:opacity-50">Switch off</button>
                            </div>
                          )}
                        </Td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            )}
          </Card>
        </>
      )}

      {tab === "notes" && statements && (
        <NotesTab notes={statements.notes} disclosures={disclosures} ledgers={ledgerList} hasPrior={hasPrior} canWrite={canWrite} busy={busy} actions={disclosureActions} />
      )}

      {tab === "release" && statements && (
        <>
          <Card
            className="mt-4"
            title="Release checks"
            action={
              <button onClick={() => void act("Draft released", () => releaseFsDraft(BASE_URL, authFetch, engagementId), "inputs", "Releasing the draft…")} disabled={!canApprove || busy || statementsLoading || !statements.ready} title={canApprove ? undefined : "Only a manager, partner or admin can release a draft"} className="flex items-center gap-1.5 rounded-md bg-teal px-3 py-1.5 text-[12px] font-semibold text-ink-900 disabled:cursor-not-allowed disabled:opacity-50">
                <Send className="size-3.5" /> Release draft
              </button>
            }
          >
            <ul className="space-y-2 text-[12px]">
              {statements.checks.map((c) => (
                <li key={c.code} className="flex flex-wrap items-center gap-2">
                  <Pill state={c.status === "not_applicable" ? "draft" : c.status}>{c.status.replace("_", " ")}</Pill>
                  <span className="font-medium">{c.label}</span>
                  {c.code === "BS_BALANCED" && c.status === "fail" && <span className="text-muted-foreground">difference {amount(String(c.detail?.difference ?? ""))}</span>}
                  {c.code === "OPENING_CONTINUITY" && c.status === "not_applicable" && <span className="text-muted-foreground">no prior-year trial balance loaded</span>}
                  {c.code === "NOTES_TIE" && c.status === "fail" && <span className="text-muted-foreground">see the notes marked with a difference</span>}
                </li>
              ))}
            </ul>
            {statements.unmapped.length > 0 && (
              <p className="mt-3 text-[12px] text-high">Unmapped: {statements.unmapped.map((u) => u.name).join(", ")}</p>
            )}
          </Card>
          {comparatives.length > 0 && (
            <Card className="mt-4" title="Previous-year figures changed from last year's released draft" pad={false}>
              <table className="w-full">
                <thead><tr className="border-b"><Th>Line</Th><Th right>Released</Th><Th right>Shown now</Th><Th>Explanation</Th></tr></thead>
                <tbody>
                  {comparatives.map((d) => {
                    const pick = markDraft[d.code] ?? { kind: "regrouping", reason: "" };
                    return (
                      <tr key={d.code} className="border-b align-top last:border-0">
                        <Td>{d.label}</Td>
                        <Td right mono>{amount(d.released)}</Td>
                        <Td right mono>{amount(d.shown)}</Td>
                        <Td>
                          {d.mark && !markDraft[d.code] ? (
                            <div className="text-[12px]">
                              <Pill state="pass">{d.mark.kind}</Pill> <span className="text-muted-foreground">{d.mark.reason}</span>
                              {canWrite && <button onClick={() => setMarkDraft({ ...markDraft, [d.code]: { kind: d.mark!.kind, reason: d.mark!.reason } })} className="ml-2 text-teal">Edit</button>}
                            </div>
                          ) : canWrite ? (
                            <div className="flex flex-wrap gap-2">
                              <label htmlFor={`mark-kind-${d.code}`} className="sr-only">Change</label>
                              <select id={`mark-kind-${d.code}`} value={pick.kind} onChange={(ev) => setMarkDraft({ ...markDraft, [d.code]: { ...pick, kind: ev.target.value } })} className={inputCls}>
                                <option value="regrouping">Regrouping</option>
                                <option value="restatement">Restatement</option>
                              </select>
                              <label htmlFor={`mark-reason-${d.code}`} className="sr-only">Reason</label>
                              <input id={`mark-reason-${d.code}`} value={pick.reason} onChange={(ev) => setMarkDraft({ ...markDraft, [d.code]: { ...pick, reason: ev.target.value } })} placeholder="Reason" className={`${inputCls} min-w-56`} />
                              <button onClick={() => saveMark(d.code)} disabled={busy || pick.reason.trim().length < 3} className="text-[12px] font-semibold text-teal disabled:opacity-50">Save</button>
                            </div>
                          ) : (
                            <span className="text-[12px] text-high">Not explained</span>
                          )}
                        </Td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </Card>
          )}
          <PriorYearFigures engagementId={engagementId} authFetch={authFetch} canWrite={canWrite} busy={busy} act={act} />
          <Card className="mt-4" title="Disclosure checklist" pad={false}>
            <table className="w-full">
              <thead><tr className="border-b"><Th>Disclosure</Th><Th>Status</Th></tr></thead>
              <tbody>
                {statements.checklist.map((item) => (
                  <tr key={item.form} className="border-b last:border-0">
                    <Td>{item.title}</Td>
                    <Td>
                      <Pill state={item.status === "filled" ? "pass" : item.status === "not_applicable" ? "draft" : "fail"}>
                        {item.status === "filled" ? DISCLOSURE_LABELS.confirmed : item.status === "missing" ? DISCLOSURE_LABELS.missing : DISCLOSURE_LABELS[item.status]}
                      </Pill>
                      {item.reason && <span className="ml-2 text-[11px] text-muted-foreground">{item.reason}</span>}
                    </Td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Card>
          <Card className="mt-4" title="Released drafts" pad={false}>
            {drafts.length === 0 ? (
              <div className="p-4 text-[12px] text-muted-foreground">No draft released yet.</div>
            ) : (
              <table className="w-full">
                <thead><tr className="border-b"><Th>Version</Th><Th>Format pack</Th><Th>Released</Th><Th>Management approval</Th><Th /></tr></thead>
                <tbody>
                  {[...drafts].reverse().map((d) => (
                    <tr key={d.id} className="border-b last:border-0">
                      <Td mono>v{d.version}</Td>
                      <Td>{d.pack}</Td>
                      <Td>{d.created_at ? new Date(d.created_at).toLocaleString() : "—"}</Td>
                      <Td>
                        <ApprovalCell
                          draft={d}
                          canApprove={canApprove}
                          busy={busy}
                          onRecord={(body) => act("Approval recorded", () => recordFsDraftApproval(BASE_URL, authFetch, engagementId, d.id, body))}
                          onWithdraw={() => void act("Approval withdrawn", () => withdrawFsDraftApproval(BASE_URL, authFetch, engagementId, d.id))}
                        />
                      </Td>
                      <Td right>
                        <button onClick={() => download("xlsx", d)} className="text-[12px] text-teal hover:underline">Excel</button>
                        <button onClick={() => download("pdf", d)} className="ml-3 text-[12px] text-teal hover:underline">PDF</button>
                      </Td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </Card>
          <DraftComparison drafts={drafts} engagementId={engagementId} authFetch={authFetch} />
        </>
      )}
    </Shell>
  );
}
