import { createContext, useContext } from "react";
import type { AuthFetch } from "../audit-api";
import type { AuthUser, Engagement, Entity, IngestionResult, Period } from "../types";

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

export const SessionContext = createContext<SessionCtx>(null as unknown as SessionCtx);

export const useSession = () => useContext(SessionContext);
