import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { getDatasetReadiness, listEngagements, listEntities, listPeriods, type AuthFetch } from "../audit-api";
import type { AuthUser, Engagement, Entity, IngestionResult, Period } from "../types";
import { BASE_URL, requestErrorMessage, responseError } from "../utils";
import { SessionContext, type SessionCtx } from "./session";
import { REFRESH_RETRY_MS, canLoadEntities, parseStoredEngagementId, planRenewal, resolveActiveEngagementId, tokenUserId, wasRecentlyActive } from "../lib/live/session";
import { ingestionMatchesPeriod, parseStoredPeriodId, periodKey, resolveActivePeriodId, sortPeriodsRecent } from "../lib/live/dataset";

const TOKEN_KEY = "ledger_scrutiny_token";
const USER_KEY = "ledger_scrutiny_user";
const ENGAGEMENT_KEY = "capex-engagement";
const PERIOD_KEY = "capex-period";


function readStorage(key: string): string | null {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

function writeStorage(key: string, value: string | null) {
  try {
    if (value === null) localStorage.removeItem(key);
    else localStorage.setItem(key, value);
  } catch {}
}

function readUser(): AuthUser | null {
  const saved = readStorage(USER_KEY);
  if (!saved) return null;
  try {
    return JSON.parse(saved) as AuthUser;
  } catch {
    return null;
  }
}

export function SessionProvider({ children }: { children: React.ReactNode }) {
  const [token, setToken] = useState<string | null>(() => readStorage(TOKEN_KEY));
  const [user, setUser] = useState<AuthUser | null>(() => readUser());
  const [entities, setEntities] = useState<Entity[]>([]);
  const [engagements, setEngagements] = useState<Engagement[]>([]);
  const [storedEngagementId, setStoredEngagementId] = useState<number | null>(() => parseStoredEngagementId(readStorage(ENGAGEMENT_KEY)));
  const [loadedPeriods, setLoadedPeriods] = useState<{ entityId: number; rows: Period[] } | null>(null);
  const [storedPeriodId, setStoredPeriodId] = useState<number | null>(() => parseStoredPeriodId(readStorage(PERIOD_KEY)));
  const [periodsLoading, setPeriodsLoading] = useState(false);
  const [periodsError, setPeriodsError] = useState<string | null>(null);
  const [uploadedIngestion, setLastIngestion] = useState<IngestionResult | null>(null);
  const [fetchedReadiness, setFetchedReadiness] = useState<IngestionResult | null>(null);
  const [uploadTick, setUploadTick] = useState(0);
  // Authenticated sessions start in the loading state so route guards wait for the first fetch.
  const [loading, setLoading] = useState<boolean>(() => Boolean(readStorage(TOKEN_KEY)));
  const [error, setError] = useState<string | null>(null);
  const requestSeq = useRef(0);
  const periodSeq = useRef(0);
  // The token requests use. A silent renewal swaps it here without touching React state, so it does not re-run every data load.
  const tokenRef = useRef<string | null>(token);
  // 0 = no activity yet: a restored or background tab that nobody has touched must not count as in use, or it would renew once and outlive the hour.
  const lastActivity = useRef(0);

  const logout = useCallback(() => {
    requestSeq.current += 1;
    tokenRef.current = null;
    writeStorage(TOKEN_KEY, null);
    writeStorage(USER_KEY, null);
    writeStorage(ENGAGEMENT_KEY, null);
    writeStorage(PERIOD_KEY, null);
    periodSeq.current += 1;
    setLoadedPeriods(null);
    setPeriodsError(null);
    setPeriodsLoading(false);
    setStoredPeriodId(null);
    setLastIngestion(null);
    setToken(null);
    setUser(null);
    setEntities([]);
    setEngagements([]);
    setStoredEngagementId(null);
    setError(null);
    setLoading(false);
  }, []);

  const login = useCallback((newToken: string, newUser: AuthUser) => {
    tokenRef.current = newToken;
    writeStorage(TOKEN_KEY, newToken);
    writeStorage(USER_KEY, JSON.stringify(newUser));
    setLoading(true);
    setToken(newToken);
    setUser(newUser);
  }, []);

  const authFetch = useCallback<AuthFetch>(
    async (url, options = {}) => {
      const headers = new Headers(options.headers || {});
      if (tokenRef.current) headers.set("Authorization", "Bearer " + tokenRef.current);
      const res = await fetch(url, { ...options, headers });
      if (res.status === 401) {
        logout();
        throw new Error("Session expired or invalid credentials. Please log in again.");
      }
      return res;
    },
    [logout],
  );

  // Only a tab someone is using renews its token, so an abandoned one expires after the token's hour.
  useEffect(() => {
    const mark = () => {
      lastActivity.current = Date.now();
    };
    const events = ["pointerdown", "keydown", "wheel"] as const;
    events.forEach((name) => window.addEventListener(name, mark, { passive: true }));
    return () => events.forEach((name) => window.removeEventListener(name, mark));
  }, []);

  // Signing out in one tab signs out the others: they share the stored token.
  useEffect(() => {
    const onStorage = (event: StorageEvent) => {
      if (event.key === TOKEN_KEY && event.newValue === null) logout();
    };
    window.addEventListener("storage", onStorage);
    return () => window.removeEventListener("storage", onStorage);
  }, [logout]);

  useEffect(() => {
    if (!token) return;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let deadline = 0; // local time after which the token is expired and there is nothing left to renew

    const wait = (ms: number) => {
      if (!stopped && Date.now() + ms < deadline) timer = setTimeout(run, ms);
    };

    // `fresh`: the token just arrived from the server, so its lifetime counts from now whatever this machine's clock says.
    const adopt = (current: string | null, fresh: boolean) => {
      const plan = planRenewal(current, Date.now(), fresh);
      if (!plan) return;
      deadline = plan.deadlineMs;
      wait(plan.delayMs);
    };

    const run = async () => {
      const current = tokenRef.current;
      if (stopped || !current) return;
      if (!wasRecentlyActive(lastActivity.current, Date.now())) return wait(REFRESH_RETRY_MS); // idle: look again shortly
      try {
        const res = await fetch(`${BASE_URL}/auth/refresh`, { method: "POST", headers: { Authorization: "Bearer " + current } });
        // Past the session cap, revoked or deactivated: stop renewing and let the token run out. The next request then
        // signs the user out, which is soon enough, and does not throw away unsaved work while the token still works.
        if (stopped || res.status === 401) return;
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const next = ((await res.json()) as { access_token?: string }).access_token;
        if (stopped) return; // signed out while the response was in flight
        if (!next) throw new Error("No token in the refresh response");
        const stored = readStorage(TOKEN_KEY);
        if (stored === null) return; // another tab signed out: do not bring the session back
        if (stored !== current) {
          // Another tab changed the stored token while this one waited, and storage is the truth. The same account
          // renewed it: carry on with that token. A different account signed in: reload so this tab matches, rather
          // than keep acting as the previous account.
          const owner = tokenUserId(stored);
          if (owner !== null && owner === tokenUserId(current)) {
            tokenRef.current = stored;
            adopt(stored, false);
          } else {
            window.location.reload();
          }
          return;
        }
        writeStorage(TOKEN_KEY, next);
        tokenRef.current = next;
        adopt(next, true);
      } catch {
        wait(REFRESH_RETRY_MS); // a network error: the old token is still valid for a while
      }
    };

    adopt(tokenRef.current, false);
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [token]);

  const loadEntities = canLoadEntities(user?.role);
  const refresh = useCallback(async () => {
    if (!token) return;
    const seq = ++requestSeq.current;
    setLoading(true);
    try {
      const [nextEntities, nextEngagements] = await Promise.all([loadEntities ? listEntities(BASE_URL, authFetch) : Promise.resolve([]), listEngagements(BASE_URL, authFetch)]);
      if (seq !== requestSeq.current) return;
      setEntities(nextEntities);
      setEngagements(nextEngagements);
      setError(null);
    } catch (err: unknown) {
      if (seq !== requestSeq.current) return;
      setError(requestErrorMessage(err));
    } finally {
      if (seq === requestSeq.current) setLoading(false);
    }
  }, [token, authFetch, loadEntities]);

  useEffect(() => {
    if (token) void refresh();
  }, [token, refresh]);

  const activeId = resolveActiveEngagementId(engagements, storedEngagementId);
  const activeEngagement = useMemo(() => engagements.find((e) => e.id === activeId) ?? null, [engagements, activeId]);
  const activeEntity = useMemo(() => entities.find((e) => e.id === activeEngagement?.entity_id) ?? null, [entities, activeEngagement]);

  const setActiveEngagementId = useCallback((id: number | null) => {
    setStoredEngagementId(id);
    writeStorage(ENGAGEMENT_KEY, id === null ? null : String(id));
  }, []);

  const activeEntityId = activeEntity?.id ?? null;
  // Another entity's periods never count, not even for the one render after a switch: that render would ask for the
  // new entity's readiness with the old entity's period, and then ask again.
  const periods = useMemo(() => (loadedPeriods && loadedPeriods.entityId === activeEntityId ? loadedPeriods.rows : []), [loadedPeriods, activeEntityId]);

  const refreshPeriods = useCallback(async () => {
    const seq = ++periodSeq.current;
    if (!token || activeEntityId === null) {
      setLoadedPeriods(null);
      setPeriodsLoading(false);
      return;
    }
    setPeriodsLoading(true);
    try {
      const res = await listPeriods(BASE_URL, authFetch, activeEntityId);
      if (!res.ok) throw await responseError(res, "Failed to fetch periods");
      const next = (await res.json()) as Period[];
      if (seq !== periodSeq.current) return;
      setLoadedPeriods({ entityId: activeEntityId, rows: sortPeriodsRecent(next) });
      setPeriodsError(null);
    } catch (err: unknown) {
      if (seq !== periodSeq.current) return;
      setLoadedPeriods(null);
      setPeriodsError("Failed to load periods: " + requestErrorMessage(err));
    } finally {
      if (seq === periodSeq.current) setPeriodsLoading(false);
    }
  }, [token, activeEntityId, authFetch]);

  useEffect(() => {
    setLastIngestion(null);
    setLoadedPeriods(null);
    void refreshPeriods();
  }, [refreshPeriods]);

  const activePeriodId = resolveActivePeriodId(periods, storedPeriodId);
  const activePeriod = useMemo(() => periods.find((p) => periodKey(p) === activePeriodId) ?? null, [periods, activePeriodId]);

  const periodStart = activePeriod?.period_start ?? null;
  const periodEnd = activePeriod?.period_end ?? null;
  // Backend truth for the active period; stale data from another entity/period never shows.
  useEffect(() => {
    setFetchedReadiness(null);
  }, [activeEntityId, periodStart, periodEnd]);

  // Re-sync on entity/period change and after each non-null upload (uploadTick).
  useEffect(() => {
    if (!token || activeEntityId === null || !periodStart || !periodEnd) return;
    let cancelled = false;
    void (async () => {
      try {
        const res = await getDatasetReadiness(BASE_URL, authFetch, activeEntityId, periodStart, periodEnd);
        if (!res.ok) throw await responseError(res, "Failed to fetch dataset readiness");
        const next = (await res.json()) as IngestionResult;
        if (!cancelled) setFetchedReadiness(next);
      } catch {
        // Falls back to the in-session upload, else not_started; never READY.
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [token, activeEntityId, periodStart, periodEnd, authFetch, uploadTick]);

  const setIngestionResult = useCallback((r: IngestionResult | null) => {
    setLastIngestion(r);
    if (r) setUploadTick((t) => t + 1);
  }, []);

  // The gate-backed fetch wins: upload responses lack the canonical-journal override.
  const lastIngestion =
    fetchedReadiness && activePeriod && ingestionMatchesPeriod(fetchedReadiness, activePeriod)
      ? fetchedReadiness
      : activePeriod && ingestionMatchesPeriod(uploadedIngestion, activePeriod)
        ? uploadedIngestion
        : null;

  // Ids are periodKey(p) from lib/live/dataset.ts (periods have no backend id).
  const setActivePeriodId = useCallback((id: number | null) => {
    setStoredPeriodId(id);
    setLastIngestion(null);
    writeStorage(PERIOD_KEY, id === null ? null : String(id));
  }, []);

  // Memoized so a session change does not re-render every context consumer.
  const value: SessionCtx = useMemo(
    () => ({
      token,
      user,
      isAuthenticated: Boolean(token),
      authFetch,
      login,
      logout,
      entities,
      engagements,
      activeEngagement,
      activeEntity,
      setActiveEngagementId,
      refresh,
      periods,
      activePeriod,
      setActivePeriodId,
      refreshPeriods,
      periodsError,
      periodsLoading,
      lastIngestion,
      setLastIngestion: setIngestionResult,
      loading,
      error,
    }),
    [token, user, authFetch, login, logout, entities, engagements, activeEngagement, activeEntity, setActiveEngagementId, refresh, periods, activePeriod, setActivePeriodId, refreshPeriods, periodsError, periodsLoading, lastIngestion, setIngestionResult, loading, error],
  );
  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}
