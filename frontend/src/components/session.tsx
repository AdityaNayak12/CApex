import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { getDatasetReadiness, listEngagements, listEntities, listPeriods, type AuthFetch } from "../audit-api";
import type { AuthUser, Engagement, Entity, IngestionResult, Period } from "../types";
import { BASE_URL, requestErrorMessage, responseError } from "../utils";
import { parseStoredEngagementId, resolveActiveEngagementId } from "../lib/live/session";
import { ingestionMatchesPeriod, parseStoredPeriodId, periodKey, resolveActivePeriodId, sortPeriodsRecent } from "../lib/live/dataset";

const TOKEN_KEY = "ledger_scrutiny_token";
const USER_KEY = "ledger_scrutiny_user";
const ENGAGEMENT_KEY = "capex-engagement";
const PERIOD_KEY = "capex-period";

export type SessionCtx = {
  token: string | null;
  user: AuthUser | null;
  isAuthenticated: boolean;
  authFetch: AuthFetch;
  login: (token: string, user: AuthUser) => void;
  logout: () => void;
  entities: Entity[];
  engagements: Engagement[];
  activeEngagement: Engagement | null;
  activeEntity: Entity | null;
  setActiveEngagementId: (id: number | null) => void;
  refresh: () => Promise<void>;
  periods: Period[];
  activePeriod: Period | null;
  setActivePeriodId: (id: number | null) => void;
  refreshPeriods: () => Promise<void>;
  periodsError: string | null;
  periodsLoading: boolean;
  lastIngestion: IngestionResult | null;
  setLastIngestion: (r: IngestionResult | null) => void;
  loading: boolean;
  error: string | null;
};

const Ctx = createContext<SessionCtx>(null as unknown as SessionCtx);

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
  const [periods, setPeriods] = useState<Period[]>([]);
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

  const logout = useCallback(() => {
    requestSeq.current += 1;
    writeStorage(TOKEN_KEY, null);
    writeStorage(USER_KEY, null);
    writeStorage(ENGAGEMENT_KEY, null);
    writeStorage(PERIOD_KEY, null);
    periodSeq.current += 1;
    setPeriods([]);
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
    writeStorage(TOKEN_KEY, newToken);
    writeStorage(USER_KEY, JSON.stringify(newUser));
    setLoading(true);
    setToken(newToken);
    setUser(newUser);
  }, []);

  const authFetch = useCallback<AuthFetch>(
    async (url, options = {}) => {
      const headers = new Headers(options.headers || {});
      if (token) headers.set("Authorization", "Bearer " + token);
      const res = await fetch(url, { ...options, headers });
      if (res.status === 401) {
        logout();
        throw new Error("Session expired or invalid credentials. Please log in again.");
      }
      return res;
    },
    [token, logout],
  );

  const refresh = useCallback(async () => {
    if (!token) return;
    const seq = ++requestSeq.current;
    setLoading(true);
    try {
      const [nextEntities, nextEngagements] = await Promise.all([listEntities(BASE_URL, authFetch), listEngagements(BASE_URL, authFetch)]);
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
  }, [token, authFetch]);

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

  const refreshPeriods = useCallback(async () => {
    const seq = ++periodSeq.current;
    if (!token || activeEntityId === null) {
      setPeriods([]);
      setPeriodsLoading(false);
      return;
    }
    setPeriodsLoading(true);
    try {
      const res = await listPeriods(BASE_URL, authFetch, activeEntityId);
      if (!res.ok) throw await responseError(res, "Failed to fetch periods");
      const next = (await res.json()) as Period[];
      if (seq !== periodSeq.current) return;
      setPeriods(sortPeriodsRecent(next));
      setPeriodsError(null);
    } catch (err: unknown) {
      if (seq !== periodSeq.current) return;
      setPeriods([]);
      setPeriodsError("Failed to load periods: " + requestErrorMessage(err));
    } finally {
      if (seq === periodSeq.current) setPeriodsLoading(false);
    }
  }, [token, activeEntityId, authFetch]);

  useEffect(() => {
    setLastIngestion(null);
    setPeriods([]);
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

  const value: SessionCtx = {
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
  };
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export const useSession = () => useContext(Ctx);
