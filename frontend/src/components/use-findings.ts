import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { getFindingsSummary, listExceptions, listFindings } from "../audit-api";
import type { Exception, Finding, FindingsSummary } from "../types";
import { BASE_URL, formatSeverity, requestErrorMessage, ruleLabel } from "../utils";
import { datasetPillState, ingestionMatchesPeriod, periodKey } from "../lib/live/dataset";
import { mergeFindings, scrutinyBlocked, truncationNotice, type FindingSource } from "../lib/live/findings";
import { useSession } from "./session";
import { useToast } from "./toast";

const labels = { ruleLabel, formatSeverity };

// Engagement findings (primary) + entity exceptions for the active period, merged into the CAPEX finding shape.
export function useFindingsData() {
  const { authFetch, activeEngagement, activeEntity, activePeriod, lastIngestion } = useSession();
  const { toast } = useToast();
  const [findings, setFindings] = useState<Finding[]>([]);
  const [exceptions, setExceptions] = useState<Exception[]>([]);
  const [notice, setNotice] = useState<string | null>(null);
  const [summary, setSummary] = useState<FindingsSummary | null>(null);
  const [loading, setLoading] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const seq = useRef(0);

  const engagementId = activeEngagement?.id ?? null;
  const entityId = activeEntity?.id ?? null;
  const pStart = activePeriod?.period_start ?? null;
  const pEnd = activePeriod?.period_end ?? null;
  const activeKey = activePeriod ? periodKey(activePeriod) : null;
  const blocked = activePeriod && ingestionMatchesPeriod(lastIngestion, activePeriod) ? scrutinyBlocked(datasetPillState(activePeriod, lastIngestion)) : false;

  const reload = useCallback(async () => {
    const mine = ++seq.current;
    if (engagementId === null) {
      setFindings([]);
      setExceptions([]);
      setNotice(null);
      setSummary(null);
      setLoading(false);
      setLoaded(false);
      return;
    }
    setLoading(true);
    const [fRes, eRes] = await Promise.allSettled([
      listFindings(BASE_URL, authFetch, engagementId),
      entityId !== null && pStart && pEnd && !blocked ? listExceptions(BASE_URL, authFetch, entityId, pStart, pEnd) : Promise.resolve({ rows: [] as Exception[], total: 0 }),
    ]);
    if (mine !== seq.current) return;
    if (fRes.status === "fulfilled") setFindings(fRes.value.rows);
    else {
      setFindings([]);
      toast("Could not load findings", requestErrorMessage(fRes.reason), "info");
    }
    if (eRes.status === "fulfilled") setExceptions(eRes.value.rows);
    else {
      setExceptions([]);
      toast("Could not load exceptions", requestErrorMessage(eRes.reason), "info");
    }
    const truncated = truncationNotice([fRes, eRes].flatMap((r) => (r.status === "fulfilled" ? [r.value] : [])));
    setNotice(truncated);
    // Only a capped list needs the server's totals; otherwise the rows themselves are complete.
    const totals = truncated ? await getFindingsSummary(BASE_URL, authFetch, engagementId).catch(() => null) : null;
    if (mine !== seq.current) return;
    setSummary(totals);
    setLoading(false);
    setLoaded(true);
    // activeKey keys the period; pStart / pEnd are derived from it.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [authFetch, engagementId, entityId, activeKey, blocked, toast]);

  useEffect(() => {
    void reload();
  }, [reload]);

  const views = useMemo(() => mergeFindings(findings, exceptions, labels), [findings, exceptions]);

  // Swap in the row returned by a PATCH without refetching.
  const applyUpdate = useCallback((updated: Finding | Exception, source: FindingSource) => {
    if (source === "finding") setFindings((cur) => cur.map((f) => (f.id === updated.id ? { ...f, ...updated } : f)));
    else setExceptions((cur) => cur.map((e) => (e.id === updated.id ? { ...e, ...updated } : e)));
  }, []);

  return { views, loading, loaded, reload, applyUpdate, notice, summary };
}
