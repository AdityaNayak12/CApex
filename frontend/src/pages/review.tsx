import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link } from "wouter";
import { Shell } from "../components/shell";
import { LoadingScreen } from "../components/LoadingScreen";
import { useSession } from "../components/session";
import { useToast } from "../components/toast";
import { Avatar, Card, Chip, Empty, FlowRail, PageHeader, Pill, Stat } from "../components/ui/bits";
import { approveEngagement, createReviewPoint, listReviewPoints, lockEngagement, transitionReviewPoint } from "../audit-api";
import { canApproveEngagement, canWriteAudit } from "../permissions";
import { BASE_URL, requestErrorMessage } from "../utils";
import { REVIEW_PRIORITIES, REVIEW_SOURCE_TYPES, buildReviewPointPayload, needsResolution, reviewActionsFor, reviewPointRow, reviewStats } from "../lib/live/review";
import type { ReviewPoint, ReviewPointStatus } from "../types";
import { cn } from "@/lib/utils";
import { ArrowRight, Check, CornerDownRight, Lock, Plus, RefreshCw, ShieldCheck } from "lucide-react";

const btnCls = "flex items-center gap-1 rounded-md border px-2 py-0.5 text-[11px] hover:bg-elevated disabled:opacity-50";
const inputCls = "w-full rounded-md border bg-elevated px-2 py-1.5 text-[12px] outline-none placeholder:text-muted-foreground focus:ring-2 focus:ring-teal/50";
const EMPTY_POINT = { title: "", description: "", priority: "normal", blocking: false, sourceType: "", sourceId: "" };

export default function ReviewPage() {
  const { authFetch, user, activeEngagement, refresh, loading: sessionLoading } = useSession();
  const { toast } = useToast();
  const engagementId = activeEngagement?.id ?? null;
  const role = user?.role ?? null;
  const canSignOff = canApproveEngagement(role);
  const canRaise = canWriteAudit(role);

  const [points, setPoints] = useState<ReviewPoint[]>([]);
  const [loading, setLoading] = useState(false);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [resolution, setResolution] = useState<Record<number, string>>({});
  const [signing, setSigning] = useState(false);
  const [showRaise, setShowRaise] = useState(false);
  const [draft, setDraft] = useState(EMPTY_POINT);
  const [raising, setRaising] = useState(false);
  const currentEngagement = useRef<number | null>(engagementId);
  currentEngagement.current = engagementId;

  const load = useCallback(async (id: number) => {
    setLoading(true);
    try {
      const rows = await listReviewPoints(BASE_URL, authFetch, id);
      if (currentEngagement.current !== id) return;
      setPoints(rows);
    } catch (err) {
      if (currentEngagement.current === id) toast("Could not load review points", requestErrorMessage(err), "info");
    } finally {
      if (currentEngagement.current === id) setLoading(false);
    }
  }, [authFetch, toast]);

  useEffect(() => {
    setPoints([]);
    setResolution({});
    setShowRaise(false);
    setDraft(EMPTY_POINT);
    if (engagementId !== null) void load(engagementId);
    else setLoading(false);
  }, [engagementId, load]);

  const rows = useMemo(() => points.map(reviewPointRow), [points]);
  const stats = reviewStats(points);

  const move = async (id: number, target: ReviewPointStatus) => {
    if (engagementId === null) return;
    const note = resolution[id]?.trim() ?? "";
    if (needsResolution(target) && !note) {
      toast("Resolution required", "Add a resolution before closing or waiving a review point.", "info");
      return;
    }
    const startedFor = engagementId;
    setBusyId(id);
    try {
      const updated = await transitionReviewPoint(BASE_URL, authFetch, startedFor, id, target, note || undefined);
      if (currentEngagement.current !== startedFor) return;
      setPoints((cur) => cur.map((p) => (p.id === updated.id ? updated : p)));
      toast("Review point updated", `${updated.title} → ${updated.status.replace(/_/g, " ")}`);
    } catch (err) {
      if (currentEngagement.current === startedFor) toast("Review point update failed", requestErrorMessage(err), "info");
    } finally {
      setBusyId(null);
    }
  };

  const raise = async () => {
    if (engagementId === null || raising) return;
    const payload = buildReviewPointPayload(draft);
    if (!payload) {
      toast("Check the review point", "A title is required; a link needs both a type and a positive id.", "info");
      return;
    }
    const startedFor = engagementId;
    setRaising(true);
    try {
      const created = await createReviewPoint(BASE_URL, authFetch, startedFor, payload);
      if (currentEngagement.current !== startedFor) return;
      toast("Review point raised", created.title);
      setDraft(EMPTY_POINT);
      setShowRaise(false);
      await load(startedFor);
    } catch (err) {
      if (currentEngagement.current === startedFor) toast("Could not raise review point", requestErrorMessage(err), "info");
    } finally {
      setRaising(false);
    }
  };

  const signOff = async (kind: "approve" | "lock") => {
    if (engagementId === null || !canSignOff || signing) return;
    const startedFor = engagementId;
    setSigning(true);
    try {
      const result = await (kind === "approve" ? approveEngagement : lockEngagement)(BASE_URL, authFetch, startedFor);
      toast(kind === "approve" ? "Engagement approved" : "Audit file locked", `Status: ${result.status}`);
      await refresh();
      if (currentEngagement.current === startedFor) await load(startedFor);
    } catch (err) {
      toast(kind === "approve" ? "Approval failed" : "Lock failed", requestErrorMessage(err), "info");
    } finally {
      setSigning(false);
    }
  };

  if (engagementId === null) {
    return (
      <Shell>
        <FlowRail active="workpapers" />
        <PageHeader eyebrow="Manager & partner workspace" title="Review & controls" />
        {sessionLoading ? (
          <div className="text-sm text-muted-foreground">Loading engagement…</div>
        ) : (
          <>
            <Empty text="No engagement yet. Create one in Setup to open its review queue." />
            <Link to="/setup" className="mt-3 inline-block text-[12px] text-teal hover:underline">
              Go to setup →
            </Link>
          </>
        )}
      </Shell>
    );
  }

  const engagementStatus = activeEngagement?.status ?? "—";

  return (
    <Shell>
      <LoadingScreen title={busyId !== null ? "Working…" : null} />
      <FlowRail active="workpapers" />
      <PageHeader
        eyebrow="Manager & partner workspace"
        title="Review & controls"
        desc="Review points raised by managers and partners on findings, workpapers and recons."
        actions={
          <button
            disabled={!canRaise}
            title={canRaise ? undefined : "Read-only for this role"}
            aria-expanded={showRaise}
            onClick={() => setShowRaise((v) => !v)}
            className="flex items-center gap-1.5 rounded-md bg-teal px-3 py-2 text-sm font-semibold text-ink-900 hover:bg-teal/90 disabled:opacity-50"
          >
            <Plus className="size-4" /> Raise review point
          </button>
        }
      />

      {showRaise && canRaise && (
        <Card title="Raise review point" className="mb-4">
          <form
            onSubmit={(e) => {
              e.preventDefault();
              void raise();
            }}
            className="grid gap-3 @lg:grid-cols-2"
          >
            <label className="@lg:col-span-2 text-[12px]">
              <span className="caps">Title</span>
              <input required value={draft.title} onChange={(e) => setDraft((d) => ({ ...d, title: e.target.value }))} maxLength={255} className={cn(inputCls, "mt-1")} />
            </label>
            <label className="@lg:col-span-2 text-[12px]">
              <span className="caps">Description</span>
              <textarea rows={2} value={draft.description} onChange={(e) => setDraft((d) => ({ ...d, description: e.target.value }))} className={cn(inputCls, "mt-1 resize-none")} />
            </label>
            <label className="text-[12px]">
              <span className="caps">Priority</span>
              <select value={draft.priority} onChange={(e) => setDraft((d) => ({ ...d, priority: e.target.value }))} className={cn(inputCls, "mt-1")}>
                {REVIEW_PRIORITIES.map((p) => <option key={p} value={p}>{p}</option>)}
              </select>
            </label>
            <label className="flex items-center gap-2 self-end text-[12px]">
              <input type="checkbox" checked={draft.blocking} onChange={(e) => setDraft((d) => ({ ...d, blocking: e.target.checked }))} />
              Blocking (must be cleared before approval)
            </label>
            <label className="text-[12px]">
              <span className="caps">Linked to (optional)</span>
              <select value={draft.sourceType} onChange={(e) => setDraft((d) => ({ ...d, sourceType: e.target.value, sourceId: e.target.value ? d.sourceId : "" }))} className={cn(inputCls, "mt-1")}>
                <option value="">Nothing (manual)</option>
                {REVIEW_SOURCE_TYPES.map((t) => <option key={t} value={t}>{t.replace(/_/g, " ")}</option>)}
              </select>
            </label>
            <label className="text-[12px]">
              <span className="caps">Linked id</span>
              <input inputMode="numeric" disabled={!draft.sourceType} value={draft.sourceId} onChange={(e) => setDraft((d) => ({ ...d, sourceId: e.target.value }))} className={cn(inputCls, "mt-1 mono disabled:opacity-50")} />
            </label>
            <div className="flex items-center gap-2 @lg:col-span-2">
              <button type="submit" disabled={raising} className="rounded-md bg-teal px-3 py-1.5 text-[12px] font-semibold text-ink-900 hover:bg-teal/90 disabled:opacity-50">
                {raising ? "Raising…" : "Raise"}
              </button>
              <button type="button" onClick={() => setShowRaise(false)} className={btnCls}>
                Cancel
              </button>
            </div>
          </form>
        </Card>
      )}

      <div className="grid gap-4 @lg:grid-cols-2 @5xl:grid-cols-4">
        <Stat label="Open review points" value={stats.open} tone={stats.open ? "high" : "success"} sub="Block pack assembly until cleared" />
        <Stat label="Blocking" value={stats.blockingOpen} tone={stats.blockingOpen ? "critical" : "success"} sub="Must be resolved before approval" />
        <Stat label="Closed" value={stats.closed} sub="Resolved or waived" />
        <Stat label="Total" value={stats.total} sub="On this engagement" />
      </div>

      <div className="mt-4 grid gap-4 @5xl:grid-cols-[1fr_1fr]">
        <Card
          title="Review points"
          pad={false}
          action={
            <button onClick={() => void load(engagementId)} disabled={loading} className="flex items-center gap-1 rounded-md border px-2 py-0.5 text-[11px] hover:bg-elevated disabled:opacity-50">
              <RefreshCw className="size-3" /> Refresh
            </button>
          }
        >
          {loading ? (
            <div className="p-4 text-sm text-muted-foreground">Loading review points…</div>
          ) : rows.length === 0 ? (
            <div className="p-4">
              <Empty text="No review points." />
            </div>
          ) : (
            <ul>
              {rows.map((rp) => {
                const closed = rp.status === "resolved" || rp.status === "waived";
                const actions = reviewActionsFor(rp.status, role);
                return (
                  <li key={rp.id} className={cn("border-b px-4 py-3 last:border-0", closed && "opacity-60")}>
                    <div className="flex items-start gap-3">
                      <Avatar initials="RP" size={7} />
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-center gap-2 text-[12px]">
                          <span className="mono text-muted-foreground">{rp.ref}</span>
                          {rp.blocking && <Chip>Blocking</Chip>}
                          {!rp.blocking && <span className="text-muted-foreground">{rp.priority}</span>}
                          <span className="ml-auto text-muted-foreground">{rp.at}</span>
                        </div>
                        <p className="mt-1 text-[13px]">{rp.text}</p>
                        {rp.resolution && <p className="mt-1 text-[12px] text-muted-foreground">Resolution: {rp.resolution}</p>}
                        <div className="mt-2 flex flex-wrap items-center gap-2">
                          {rp.link ? (
                            <Link to={rp.link} className="flex items-center gap-1 text-[12px] text-teal hover:underline">
                              <CornerDownRight className="size-3" /> {rp.on}
                            </Link>
                          ) : (
                            <span className="flex items-center gap-1 text-[12px] text-muted-foreground">
                              <CornerDownRight className="size-3" /> {rp.on}
                            </span>
                          )}
                          <Pill state={rp.status} />
                        </div>
                        {actions.length > 0 && (
                          <div className="mt-2 flex flex-wrap items-end gap-2">
                            <textarea
                              aria-label={`Resolution for ${rp.title}`}
                              placeholder="Resolution (required to resolve or waive)"
                              rows={2}
                              value={resolution[rp.id] ?? ""}
                              onChange={(e) => setResolution((cur) => ({ ...cur, [rp.id]: e.target.value }))}
                              className="min-w-[14rem] flex-1 resize-none rounded-md border bg-elevated p-2 text-[12px] outline-none placeholder:text-muted-foreground focus:ring-2 focus:ring-teal/50"
                            />
                            {actions.map((target) => (
                              <button key={target} disabled={busyId === rp.id} onClick={() => void move(rp.id, target)} className={btnCls}>
                                {target === "resolved" && <Check className="size-3" />}
                                {target === "resolved" ? "Clear" : target.replace(/_/g, " ")}
                              </button>
                            ))}
                          </div>
                        )}
                        {actions.length === 0 && !closed && <p className="mt-2 text-[11px] text-muted-foreground">Read-only for this role.</p>}
                      </div>
                    </div>
                  </li>
                );
              })}
            </ul>
          )}
        </Card>

        <div className="space-y-4">
          <Card title="Engagement approval" action={<Pill state={engagementStatus} />}>
            <p className="text-[12px] text-muted-foreground">Partners and administrators can approve and lock the audit file. Blocking review points must be resolved before approval.</p>
            <div className="mt-3 flex flex-wrap items-center gap-2">
              <button
                disabled={!canSignOff || signing}
                title={canSignOff ? undefined : "Partner or admin only"}
                onClick={() => void signOff("approve")}
                className="flex items-center gap-1.5 rounded-md bg-teal px-3 py-1.5 text-[12px] font-semibold text-ink-900 hover:bg-teal/90 disabled:cursor-not-allowed disabled:opacity-50"
              >
                <ShieldCheck className="size-3.5" /> {signing ? "Saving…" : "Approve engagement"}
              </button>
              <button
                disabled={!canSignOff || signing}
                title={canSignOff ? undefined : "Partner or admin only"}
                onClick={() => void signOff("lock")}
                className="flex items-center gap-1.5 rounded-md border border-critical/50 px-3 py-1.5 text-[12px] font-medium text-critical hover:bg-elevated disabled:cursor-not-allowed disabled:opacity-50"
              >
                <Lock className="size-3.5" /> Lock audit file
              </button>
            </div>
          </Card>

          <Link to="/app/audit-pack" className="card rise flex items-center justify-between p-4 text-[13px] hover:border-teal/50">
            <span className="flex items-center gap-2">
              <ShieldCheck className="size-5 text-teal" />
              <span>
                <div className="font-semibold">Partner sign-off</div>
                <div className="text-[12px] text-muted-foreground">Open review points appear as blocking items on the pack</div>
              </span>
            </span>
            <ArrowRight className="size-4 text-teal" />
          </Link>
        </div>
      </div>
    </Shell>
  );
}
