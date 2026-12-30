import { useEffect, useState } from "react";
import { Card, Pill, Th, Td } from "../components/ui/bits";
import { inr } from "../lib/format";
import { DISCLOSURE_LABELS, blankRow, formDraft, ratioText } from "../lib/live/financials";
import type { FsAgeing, FsRatio, FsDisclosure, FsDisclosureStatus, FsField, FsNote, FsPayload } from "../lib/live/financials";
import type { PickList } from "../lib/live/pick-list";
import { SearchPick } from "../components/SearchPick";
import { Plus, Trash2 } from "lucide-react";

const inputCls = "w-full rounded-md border bg-elevated px-2 py-1.5 text-[12px] outline-none placeholder:text-muted-foreground focus:ring-2 focus:ring-teal/50 disabled:opacity-60";
const amount = (value: number | string | null | undefined) => (value === null || value === undefined ? "—" : inr(Number(value)));
const STATUS_PILL: Record<FsDisclosureStatus, string> = { missing: "open", draft: "requested", confirmed: "approved", not_applicable: "draft" };
const SOURCE_HINT: Partial<Record<FsDisclosure["source"], string>> = {
  carried_forward: "Last year's confirmed inputs. Check them and confirm for this year.",
  pack_default: "Standard wording from the format pack. Edit it to fit the client, then confirm.",
};

export type DisclosureActions = {
  save: (code: string, payload: FsPayload) => Promise<boolean>;
  confirm: (code: string, body: { status: "confirmed" | "not_applicable"; reason?: string; payload?: FsPayload }) => Promise<boolean>;
};

function FieldInput({ field, value, onChange, ledgers, disabled, id }: { field: FsField; value: unknown; onChange: (v: unknown) => void; ledgers: PickList; disabled: boolean; id: string }) {
  const text = value === null || value === undefined ? "" : String(value);
  switch (field.type) {
    case "longtext":
      return <textarea id={id} value={text} onChange={(e) => onChange(e.target.value)} disabled={disabled} rows={3} className={inputCls} />;
    case "bool":
      return <input id={id} type="checkbox" checked={value === true} onChange={(e) => onChange(e.target.checked)} disabled={disabled} />;
    case "enum":
      return (
        <select id={id} value={text} onChange={(e) => onChange(e.target.value)} disabled={disabled} className={inputCls}>
          <option value="">Choose…</option>
          {field.options?.map((o) => <option key={o} value={o}>{o}</option>)}
        </select>
      );
    case "ledger":
      return (
        <SearchPick id={id} list={ledgers} value={text} onPick={(key) => onChange(key ? Number(key) : "")} disabled={disabled} placeholder="Type a ledger" className={inputCls} />
      );
    case "date":
      return <input id={id} type="date" value={text} onChange={(e) => onChange(e.target.value)} disabled={disabled} className={inputCls} />;
    case "money":
    case "number":
    case "percent":
      return <input id={id} inputMode="decimal" value={text} onChange={(e) => onChange(e.target.value)} disabled={disabled} className={`${inputCls} text-right`} />;
    default:
      return <input id={id} value={text} onChange={(e) => onChange(e.target.value)} disabled={disabled} className={inputCls} />;
  }
}

export function DisclosureEditor({ disclosure, ledgers, balances, canWrite, busy, actions, saveOnly = false }: { disclosure: FsDisclosure; ledgers: PickList; balances: Record<string, string>; canWrite: boolean; busy: boolean; actions: DisclosureActions; saveOnly?: boolean }) {
  const [value, setValue] = useState<FsPayload>(() => formDraft(disclosure.fields, disclosure.payload));
  const [reason, setReason] = useState(disclosure.reason ?? "");
  useEffect(() => {
    setValue(formDraft(disclosure.fields, disclosure.payload));
    setReason(disclosure.reason ?? "");
  }, [disclosure]);
  const disabled = !canWrite || busy;
  const set = (name: string, v: unknown) => setValue((cur) => ({ ...cur, [name]: v }));
  const prefix = `fs-${disclosure.code}`;

  return (
    <div className="space-y-3 text-[12px]">
      {SOURCE_HINT[disclosure.source] && disclosure.status === "missing" && <p className="rounded-md bg-teal/10 p-2">{SOURCE_HINT[disclosure.source]}</p>}
      {disclosure.fields.map((field) => {
        if (field.type !== "table") {
          return (
            <div key={field.name} className="grid gap-1 @lg:grid-cols-[16rem_1fr] @lg:items-center">
              <label htmlFor={`${prefix}-${field.name}`} className="text-muted-foreground">{field.label}{field.required && " *"}</label>
              <FieldInput id={`${prefix}-${field.name}`} field={field} value={value[field.name]} onChange={(v) => set(field.name, v)} ledgers={ledgers} disabled={disabled} />
            </div>
          );
        }
        const rows = (value[field.name] as FsPayload[]) ?? [];
        const columns = field.columns ?? [];
        const setCell = (i: number, name: string, v: unknown) => set(field.name, rows.map((r, j) => (j === i ? { ...r, [name]: v } : r)));
        return (
          <div key={field.name}>
            <div className="mb-1 font-medium">{field.label}{field.required && " *"}</div>
            <div className="overflow-x-auto rounded-md border">
              <table className="w-full">
                <thead>
                  <tr className="border-b">
                    {columns.map((c) => <Th key={c.name}>{c.label}</Th>)}
                    <Th />
                  </tr>
                </thead>
                <tbody>
                  {rows.length === 0 && (
                    <tr><Td className="text-muted-foreground">No rows.</Td></tr>
                  )}
                  {rows.map((row, i) => (
                    <tr key={i} className="border-b align-top last:border-0">
                      {columns.map((c) => (
                        <Td key={c.name} className={c.type === "longtext" ? "min-w-64" : "min-w-28"}>
                          <label htmlFor={`${prefix}-${field.name}-${i}-${c.name}`} className="sr-only">{c.label}</label>
                          <FieldInput id={`${prefix}-${field.name}-${i}-${c.name}`} field={c} value={row[c.name]} onChange={(v) => setCell(i, c.name, v)} ledgers={ledgers} disabled={disabled} />
                          {c.type === "ledger" && row[c.name] !== "" && balances[String(row[c.name])] !== undefined && (
                            <div className="mt-0.5 text-[11px] text-muted-foreground">Closing (Dr +) {amount(balances[String(row[c.name])])}</div>
                          )}
                        </Td>
                      ))}
                      <Td>
                        {canWrite && (
                          <button onClick={() => set(field.name, rows.filter((_, j) => j !== i))} disabled={busy} aria-label="Remove row" className="text-muted-foreground hover:text-critical">
                            <Trash2 className="size-3.5" />
                          </button>
                        )}
                      </Td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {canWrite && (
              <button onClick={() => set(field.name, [...rows, blankRow(columns)])} disabled={busy} className="mt-1 flex items-center gap-1 text-teal"><Plus className="size-3.5" /> Add row</button>
            )}
          </div>
        );
      })}
      {canWrite && (
        <div className="flex flex-wrap items-center gap-2 border-t pt-3">
          <button onClick={() => void actions.save(disclosure.code, value)} disabled={busy} className="rounded-md border px-3 py-1.5 font-semibold disabled:opacity-50">{saveOnly ? "Save" : "Save draft"}</button>
          {!saveOnly && (
          <>
          <button onClick={() => void actions.confirm(disclosure.code, { status: "confirmed", payload: value })} disabled={busy} className="rounded-md bg-teal px-3 py-1.5 font-semibold text-ink-900 disabled:opacity-50">Confirm for this year</button>
          <span className="mx-1 text-muted-foreground">or</span>
          <label htmlFor={`${prefix}-na`} className="sr-only">Reason it does not apply</label>
          <input id={`${prefix}-na`} value={reason} onChange={(e) => setReason(e.target.value)} placeholder="Reason it does not apply" className={`${inputCls} max-w-64`} />
          <button onClick={() => void actions.confirm(disclosure.code, { status: "not_applicable", reason: reason.trim() })} disabled={busy || reason.trim().length < 3} className="text-[12px] font-semibold text-muted-foreground disabled:opacity-50">Mark not applicable</button>
          </>
          )}
        </div>
      )}
    </div>
  );
}

function NoteLines({ note, hasPrior }: { note: FsNote; hasPrior: boolean }) {
  return (
    <table className="w-full">
      <thead>
        <tr className="border-b">
          <Th>Particulars</Th>
          <Th right>Current year</Th>
          {hasPrior && <Th right>Previous year</Th>}
        </tr>
      </thead>
      <tbody>
        {note.lines.map((line) => [
          <tr key={line.code} className="border-b font-medium">
            <Td>{line.label}</Td>
            <Td right mono>{amount(line.current)}</Td>
            {hasPrior && <Td right mono>{amount(line.prior)}</Td>}
          </tr>,
          ...(line.sub_heads ?? [null]).flatMap((head) => [
            head && (
              <tr key={`${line.code}-${head.code}`} className="border-b">
                <Td className="pl-6">{head.label}</Td>
                <Td right mono>{amount(head.amount)}</Td>
                {hasPrior && <Td right mono>{amount(head.prior)}</Td>}
              </tr>
            ),
            ...line.ledgers.filter((l) => !head || l.sub_head === head.code).map((l) => (
            <tr key={`${line.code}-${l.key}`} className="border-b text-muted-foreground">
              <Td className={head ? "pl-10" : "pl-6"}>
                {l.name}
                {l.split === "in" && note.split && <span className="ml-2 text-[11px] text-teal">{note.split.tag}</span>}
              </Td>
              <Td right mono>{amount(l.amount)}</Td>
              {hasPrior && <Td right mono>{amount(l.prior)}</Td>}
            </tr>
            )),
          ]),
        ])}
        {note.split && (
          <>
            <tr className="border-b"><Td>{note.split.in_label}</Td><Td right mono>{amount(note.split.in_total)}</Td>{hasPrior && <Td right mono>{amount(note.split.in_prior)}</Td>}</tr>
            <tr className="border-b"><Td>{note.split.out_label}</Td><Td right mono>{amount(note.split.out_total)}</Td>{hasPrior && <Td right mono>{amount(note.split.out_prior)}</Td>}</tr>
          </>
        )}
        <tr className="font-semibold">
          <Td>Total</Td>
          <Td right mono>{amount(note.total)}</Td>
          {hasPrior && <Td right mono>{amount(note.prior_total)}</Td>}
        </tr>
      </tbody>
    </table>
  );
}

function MovementTable({ rows }: { rows: NonNullable<FsNote["movement"]> }) {
  return (
    <div className="overflow-x-auto border-t">
      <div className="px-4 pt-3 text-[12px] font-semibold">Movement during the year</div>
      <table className="w-full">
        <thead>
          <tr className="border-b"><Th>Particulars</Th><Th right>Opening balance</Th><Th right>Profit for the year</Th><Th right>Other movements</Th><Th right>Closing balance</Th></tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.label} className="border-b last:border-0">
              <Td>{r.label}</Td>
              <Td right mono>{amount(r.opening)}</Td>
              <Td right mono>{amount(r.profit)}</Td>
              <Td right mono>{amount(r.other)}</Td>
              <Td right mono>{amount(r.closing)}</Td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function RatiosTable({ ratios }: { ratios: FsRatio[] }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full">
        <thead>
          <tr className="border-b"><Th>Ratio</Th><Th right>Current year</Th><Th right>Previous year</Th><Th right>Change</Th><Th>Reason for a change over 25%</Th></tr>
        </thead>
        <tbody>
          {ratios.map((r) => (
            <tr key={r.code} className="border-b align-top last:border-0">
              <Td className="min-w-44">{r.label}</Td>
              <Td right mono className={r.current === null ? "text-muted-foreground" : ""}><span title={r.note ?? undefined}>{ratioText(r.current, r.unit, r.note)}</span></Td>
              <Td right mono className={r.prior === null ? "text-muted-foreground" : ""}><span title={r.prior_note ?? undefined}>{ratioText(r.prior, r.unit, r.prior_note)}</span></Td>
              <Td right mono>{r.change_percent === null ? "—" : `${Number(r.change_percent).toFixed(2)}%`}</Td>
              <Td className={`min-w-64 ${r.needs_reason && !r.reason ? "text-critical" : "text-muted-foreground"}`}>{r.reason ?? (r.needs_reason ? "Reason required: add it in the inputs below" : "")}</Td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function AgeingTable({ ageing }: { ageing: FsAgeing }) {
  return (
    <div className="overflow-x-auto border-t">
      <div className="px-4 pt-3 text-[12px] font-semibold">Ageing as at {ageing.as_of}, from the {ageing.dated_from ?? "voucher date"} (first in, first out)</div>
      <table className="w-full">
        <thead>
          <tr className="border-b">
            <Th>Particulars</Th>
            {ageing.buckets.map((b) => <Th key={b} right>{b}</Th>)}
            <Th right>Total</Th>
          </tr>
        </thead>
        <tbody>
          {ageing.rows.map((row) => (
            <tr key={row.category} className="border-b">
              <Td>{row.category}</Td>
              {row.amounts.map((a, i) => <Td key={i} right mono>{amount(a)}</Td>)}
              <Td right mono>{amount(row.total)}</Td>
            </tr>
          ))}
          {Number(ageing.credit_balances) !== 0 && (
            <tr className="border-b"><Td>Credit balances (not aged)</Td>{ageing.buckets.map((b) => <Td key={b} />)}<Td right mono>{amount(ageing.credit_balances)}</Td></tr>
          )}
          <tr className="font-semibold"><Td>Total</Td>{ageing.buckets.map((b) => <Td key={b} />)}<Td right mono>{amount(ageing.total)}</Td></tr>
        </tbody>
      </table>
      {ageing.unaged.length > 0 && (
        <p className="px-4 py-2 text-[12px] text-critical">
          Not aged, no vouchers imported: {ageing.unaged.map((u) => `${u.name} ${amount(u.amount)}`).join(", ")}. Give the oldest unpaid bill date in the ageing inputs below.
        </p>
      )}
      {Number(ageing.unidentified ?? 0) !== 0 && (
        <p className="px-4 py-2 text-[12px] text-high">
          {amount(ageing.unidentified ?? "0")} is not linked to a party in the books (opening balance or entries with no name). It is aged by ledger, so its age is an estimate.
        </p>
      )}
      {ageing.brought_forward_note && <p className="px-4 py-2 text-[11px] text-muted-foreground">{ageing.brought_forward_note}</p>}
    </div>
  );
}

export function NotesTab({ notes, disclosures, ledgers, hasPrior, canWrite, busy, actions }: { notes: FsNote[]; disclosures: FsDisclosure[]; ledgers: PickList; hasPrior: boolean; canWrite: boolean; busy: boolean; actions: DisclosureActions }) {
  const byCode = Object.fromEntries(disclosures.map((d) => [d.code, d]));
  return (
    <div className="mt-4 space-y-4">
      {notes.map((note) => {
        const disclosure = note.form ? byCode[note.form] : undefined;
        return (
          <Card
            key={note.code}
            title={`Note ${note.number} · ${note.title}`}
            pad={false}
            action={disclosure && <Pill state={STATUS_PILL[disclosure.status]}>{DISCLOSURE_LABELS[disclosure.status]}</Pill>}
          >
            {note.lines.length > 0 && <div className="overflow-x-auto"><NoteLines note={note} hasPrior={hasPrior} /></div>}
            {note.allocation && (
              <div className="overflow-x-auto border-t">
                <table className="w-full">
                  <thead>
                    <tr className="border-b"><Th>Owner</Th><Th right>Share</Th><Th right>Capital (books)</Th><Th right>Current (books)</Th><Th right>Share of profit</Th><Th right>Closing</Th></tr>
                  </thead>
                  <tbody>
                    {note.allocation.map((row) => (
                      <tr key={row.name} className="border-b last:border-0">
                        <Td>{row.name}</Td>
                        <Td right mono>{Number(row.share_percent)}%</Td>
                        <Td right mono>{amount(row.capital)}</Td>
                        <Td right mono>{amount(row.current)}</Td>
                        <Td right mono>{amount(row.profit_share)}</Td>
                        <Td right mono>{amount(row.closing)}</Td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            {note.tie && (
              <p className={`border-t px-4 py-2 text-[12px] ${note.tie.status === "pass" ? "text-muted-foreground" : "text-critical"}`}>
                Inputs total {amount(note.tie.value)} against {amount(note.tie.face)} on the face
                {note.tie.status === "fail" && ` — difference ${amount(note.tie.difference)}`}
              </p>
            )}
            {note.movement && <MovementTable rows={note.movement} />}
            {note.ageing && <AgeingTable ageing={note.ageing} />}
            {note.ratios && <RatiosTable ratios={note.ratios} />}
            {[disclosure, ...note.extra_forms.map((code) => byCode[code])].map((d, i) => d && (
              <details key={d.code} className="border-t px-4 py-3" open={i === 0 && (d.status === "missing" || d.status === "draft")}>
                <summary className="cursor-pointer text-[12px] font-semibold">
                  {d.title}
                  {i > 0 && <span className="ml-2 font-normal text-muted-foreground">optional</span>}
                  {d.status === "not_applicable" && d.reason && <span className="ml-2 font-normal text-muted-foreground">Not applicable: {d.reason}</span>}
                </summary>
                <div className="mt-3">
                  <DisclosureEditor disclosure={d} ledgers={ledgers} balances={note.ledger_balances} canWrite={canWrite} busy={busy} actions={actions} />
                </div>
              </details>
            ))}
          </Card>
        );
      })}
    </div>
  );
}
