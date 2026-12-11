import { useEffect, useMemo, useRef, useState } from "react";
import { getFindingsSummary, listFindings } from "../audit-api";
import type { FindingsSummary } from "../types";
import { BASE_URL, formatSeverity, requestErrorMessage, ruleLabel } from "../utils";
import { toFindingView, type FindingView } from "../lib/live/findings";
import { useSession } from "./session";
import { useToast } from "./toast";

const labels = { ruleLabel, formatSeverity };

export interface QueueFilters {
  sev: string;
  st: string;
  pack: string;
  q: string;
  /** On a group engagement, one branch's entity id; null reads every branch. */
  branch?: number | null;
}

const unlessAll = (value: string) => (value === "All" || value === "" ? undefined : value);

// One page of the engagement's findings, filtered and sorted by the server, plus the totals over every finding.
export function useFindingsPage(filters: QueueFilters, page: number, pageSize: number) {
  const { authFetch, activeEngagement } = useSession();
  const { toast } = useToast();
  const engagementId = activeEngagement?.id ?? null;
  const [rows, setRows] = useState<FindingView[]>([]);
  const [total, setTotal] = useState(0);
  const [summary, setSummary] = useState<FindingsSummary | null>(null);
  const [loading, setLoading] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const seq = useRef(0);
  const { sev, st, pack, q } = filters;
  const branch = filters.branch ?? undefined;

  useEffect(() => {
    const mine = ++seq.current;
    if (engagementId === null) {
      setRows([]);
      setTotal(0);
      setLoaded(false);
      setLoading(false);
      return;
    }
    setLoading(true);
    listFindings(BASE_URL, authFetch, engagementId, {
      status: unlessAll(st),
      severityBucket: unlessAll(sev),
      pack: unlessAll(pack),
      q: q.trim() || undefined,
      sort: "severity",
      limit: pageSize,
      offset: page * pageSize,
      branchEntityId: branch,
    })
      .then((res) => {
        if (mine !== seq.current) return;
        setRows(res.rows.map((f) => toFindingView(f, "finding", labels)));
        setTotal(res.total);
      })
      .catch((err: unknown) => {
        if (mine !== seq.current) return;
        setRows([]);
        setTotal(0);
        toast("Could not load findings", requestErrorMessage(err), "info");
      })
      .finally(() => {
        if (mine !== seq.current) return;
        setLoading(false);
        setLoaded(true);
      });
  }, [authFetch, engagementId, sev, st, pack, q, branch, page, pageSize, toast]);

  // Totals do not depend on the other filters, so they load once per engagement and branch.
  useEffect(() => {
    setSummary(null);
    if (engagementId === null) return;
    let live = true;
    getFindingsSummary(BASE_URL, authFetch, engagementId, branch)
      .then((res) => live && setSummary(res))
      .catch(() => {}); // the stat cards just stay blank
    return () => {
      live = false;
    };
  }, [authFetch, engagementId, branch]);

  return useMemo(() => ({ rows, total, summary, loading, loaded }), [rows, total, summary, loading, loaded]);
}
