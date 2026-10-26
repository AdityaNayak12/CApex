import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { listEngagements, listEntities, type AuthFetch } from "../audit-api";
import type { AuthUser, Engagement, Entity } from "../types";
import { BASE_URL, requestErrorMessage } from "../utils";
import { parseStoredEngagementId, resolveActiveEngagementId } from "../lib/live/session";

const TOKEN_KEY = "ledger_scrutiny_token";
const USER_KEY = "ledger_scrutiny_user";
const ENGAGEMENT_KEY = "capex-engagement";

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
  // Authenticated sessions start in the loading state so route guards wait for the first fetch.
  const [loading, setLoading] = useState<boolean>(() => Boolean(readStorage(TOKEN_KEY)));
  const [error, setError] = useState<string | null>(null);
  const requestSeq = useRef(0);

  const logout = useCallback(() => {
    requestSeq.current += 1;
    writeStorage(TOKEN_KEY, null);
    writeStorage(USER_KEY, null);
    writeStorage(ENGAGEMENT_KEY, null);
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
    loading,
    error,
  };
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export const useSession = () => useContext(Ctx);
