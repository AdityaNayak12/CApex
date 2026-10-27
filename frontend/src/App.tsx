import React, { useState, useEffect, useRef, useCallback } from "react";
import AddEntityModal from "./components/AddEntityModal";
import AddPeriodModal from "./components/AddPeriodModal";
import AppHeader from "./components/AppHeader";
import AuthScreen from "./components/AuthScreen";
import EngagementDashboard from "./components/EngagementDashboard";
import EntitySidebar from "./components/EntitySidebar";
import ErrorNotice from "./components/ErrorNotice";
import ExceptionDrawer from "./components/ExceptionDrawer";
import FindingsInbox from "./components/FindingsInbox";
import EvidenceWorkspace from "./components/EvidenceWorkspace";
import AnalyticsWorkspace from "./components/AnalyticsWorkspace";
import ReconciliationWorkspace from "./components/ReconciliationWorkspace";
import WorkpaperWorkspace from "./components/WorkpaperWorkspace";
import PlanningWorkspace from "./components/PlanningWorkspace";
import ReviewQueue from "./components/ReviewQueue";
import PartnerApproval from "./components/PartnerApproval";
import AuditPackWorkspace from "./components/AuditPackWorkspace";
import ScrutinyWorkspace from "./components/ScrutinyWorkspace";
import XlsxUploadModal from "./components/XlsxUploadModal";
import ConnectorSettings from "./components/ConnectorSettings";
import { canManageConnector } from "./permissions";
import { listEngagements, updateFinding } from "./audit-api";
import type { AuthUser, Entity, Exception, IngestionResult, NewEntityForm, Period, PeriodDates, UploadSource } from "./types";
import { BASE_URL, requestErrorMessage, responseError } from "./utils";

type WorkspaceId = "scrutiny" | "planning" | "analytics" | "evidence" | "reconciliations" | "workpapers" | "review" | "audit-packs" | "connector";

const allWorkspaceTabs: Array<{ id: WorkspaceId; label: string }> = [
  { id: "scrutiny", label: "Scrutiny" },
  { id: "planning", label: "Engagement planning" },
  { id: "analytics", label: "Analytics" },
  { id: "evidence", label: "Evidence room" },
  { id: "reconciliations", label: "Reconciliations" },
  { id: "workpapers", label: "Workpapers" },
  { id: "review", label: "Review & sign-off" },
  { id: "audit-packs", label: "Final audit pack" },
  { id: "connector", label: "Tally connector" },
];

export default function App() {
  const [token, setToken] = useState<string | null>(() => {
    return localStorage.getItem("ledger_scrutiny_token");
  });

  const [user, setUser] = useState<AuthUser | null>(() => {
    const saved = localStorage.getItem("ledger_scrutiny_user");
    return saved ? JSON.parse(saved) : null;
  });

  const isAuthenticated = Boolean(token);

  const handleLogout = useCallback(() => {
    localStorage.removeItem("ledger_scrutiny_token");
    localStorage.removeItem("ledger_scrutiny_user");
    setToken(null);
    setUser(null);
    setSelectedEntityId(null);
    setEntities([]);
    setPeriods([]);
    setSelectedPeriod(null);
    setExceptions([]);
    setSelectedException(null);
    setIngestionResult(null);
    setSelectedEngagementId(null);
  }, []);

  const handleAuthSuccess = (newToken: string, userInfo: AuthUser) => {
    localStorage.setItem("ledger_scrutiny_token", newToken);
    localStorage.setItem("ledger_scrutiny_user", JSON.stringify(userInfo));
    setToken(newToken);
    setUser(userInfo);
  };

  const authFetch = useCallback(async (url: string, options: RequestInit = {}) => {
    const headers = new Headers(options.headers || {});
    if (token) {
      headers.set("Authorization", "Bearer " + token);
    }

    const res = await fetch(url, {
      ...options,
      headers,
    });

    if (res.status === 401) {
      handleLogout();
      throw new Error("Session expired or invalid credentials. Please log in again.");
    }

    return res;
  }, [token, handleLogout]);

  const [entities, setEntities] = useState<Entity[]>([]);
  const [selectedEntityId, setSelectedEntityId] = useState<number | null>(null);
  const [selectedEngagementId, setSelectedEngagementId] = useState<number | null>(null);
  const [activeWorkspace, setActiveWorkspace] = useState<WorkspaceId>("scrutiny");
  const workspaceTabRefs = useRef<Partial<Record<WorkspaceId, HTMLButtonElement | null>>>({});
  const showConnectorTab = canManageConnector(user?.role ?? null);
  const workspaceTabs = allWorkspaceTabs.filter((tab) => tab.id !== "connector" || showConnectorTab);
  useEffect(() => {
    if (activeWorkspace === "connector" && !showConnectorTab) setActiveWorkspace("scrutiny");
  }, [activeWorkspace, showConnectorTab]);
  const [exceptions, setExceptions] = useState<Exception[]>([]);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  // Loading States
  const [isLoadingEntities, setIsLoadingEntities] = useState<boolean>(false);
  const [isUploading, setIsUploading] = useState<boolean>(false);
  const [isScrutinizing, setIsScrutinizing] = useState<boolean>(false);
  const [isLoadingExceptions, setIsLoadingExceptions] = useState<boolean>(false);

  // Filters & Sorting
  const [severityFilter, setSeverityFilter] = useState<string>("all");
  const [statusFilter, setStatusFilter] = useState<string>("all");
  const [sortBy, setSortBy] = useState<string>("severity");

  // Review Drawer State
  const [selectedException, setSelectedException] = useState<Exception | null>(null);
  const [noteText, setNoteText] = useState<string>("");
  const [updatingExcId, setUpdatingExcId] = useState<number | null>(null);

  // Modals & Forms
  const [showAddModal, setShowAddModal] = useState<boolean>(false);
  const [newEntity, setNewEntity] = useState<NewEntityForm>({
    name: "",
    materiality_threshold: "15000",
    gstin: "",
    sector: "",
    rule_pack: "",
  });
  // Period management states
  const [periods, setPeriods] = useState<Period[]>([]);
  const [selectedPeriod, setSelectedPeriod] = useState<Period | null>(null);
  const [showAddPeriodModal, setShowAddPeriodModal] = useState<boolean>(false);
  const [uploadSource, setUploadSource] = useState<UploadSource>(null);
  const [showXlsxModal, setShowXlsxModal] = useState<boolean>(false);
  const [xlsxOpener, setXlsxOpener] = useState<HTMLElement | null>(null);
  const [xlsxInitialPeriod, setXlsxInitialPeriod] = useState<{start: string, end: string} | null>(null);
  const [ingestionResult, setIngestionResult] = useState<IngestionResult | null>(null);
  const [newPeriodDates, setNewPeriodDates] = useState<PeriodDates>({
    start: "2026-04-01",
    end: "2027-03-31"
  });
  const [hasRunScrutiny, setHasRunScrutiny] = useState<boolean>(false);

  useEffect(() => {
    setHasRunScrutiny(false);
  }, [selectedPeriod]);

  const fileInputRef = useRef<HTMLInputElement>(null);

  const fetchEntities = useCallback(async () => {
    setIsLoadingEntities(true);
    try {
      const res = await authFetch(BASE_URL + "/entities");
      if (!res.ok) throw await responseError(res, "Failed to fetch entities");
      const data = await res.json();
      const enriched = data.map((e: any) => ({
        ...e,
        has_uploaded: true,
        scrutinized: true,
      }));
      setEntities(enriched);
      setSelectedEntityId((current) => current && enriched.some((entity: Entity) => entity.id === current) ? current : enriched[0]?.id ?? null);
    } catch (err: unknown) {
      setErrorMsg(requestErrorMessage(err));
      setEntities([]);
    } finally {
      setIsLoadingEntities(false);
    }
  }, [authFetch]);

  const resetNewEntityForm = () => {
    setNewEntity({ name: "", materiality_threshold: "15000", gstin: "", sector: "", rule_pack: "" });
  };

  const handleCreateEntity = async (e: React.FormEvent) => {
    e.preventDefault();

    const payload = {
      name: newEntity.name.trim(),
      materiality_threshold: parseFloat(newEntity.materiality_threshold) || 0,
      gstin: newEntity.gstin.trim() || null,
      sector: newEntity.sector.trim() || null,
      rule_pack: newEntity.rule_pack || null,
    };

    if (!payload.name) {
      setErrorMsg("Entity name is required");
      return;
    }
    try {
      const res = await authFetch(BASE_URL + "/entities", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (!res.ok) throw await responseError(res, "Failed to create entity");
      const created = await res.json();
      await fetchEntities();
      setSelectedEntityId(created.id);
      setShowAddModal(false);
      resetNewEntityForm();
    } catch (err: unknown) {
      setErrorMsg(requestErrorMessage(err));
    }
  };

  const fetchPeriods = useCallback(async (entityId: number) => {
    try {
      const res = await authFetch(BASE_URL + "/entities/" + entityId + "/periods");
      if (!res.ok) throw await responseError(res, "Failed to fetch periods");
      const data = await res.json();
      setPeriods(data);
      if (data.length > 0) {
        setSelectedPeriod(data[0]);
      } else {
        setSelectedPeriod(null);
      }
      return data;
    } catch (err: unknown) {
      setErrorMsg("Failed to load periods: " + requestErrorMessage(err));
      setPeriods([]);
      setSelectedPeriod(null);
      return [];
    }
  }, [authFetch]);

  const handleReuploadFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file || selectedEntityId === null || !selectedPeriod) return;
    setIsUploading(true);

    const formData = new FormData();
    formData.append("file", file);
    try {
      const res = await authFetch(
        BASE_URL + "/entities/" + selectedEntityId + "/upload?clear_only_period=true&target_period_start=" + selectedPeriod.period_start + "&target_period_end=" + selectedPeriod.period_end,
        {
          method: "POST",
          body: formData,
        }
      );
      if (!res.ok) {
        throw await responseError(res, "Failed to upload XML file");
      }
      const body = await res.json() as IngestionResult;
      setIngestionResult(body);
      await fetchPeriods(selectedEntityId);
      if (fileInputRef.current) fileInputRef.current.value = "";
    } catch (err: unknown) {
      setErrorMsg("Re-upload failed: " + requestErrorMessage(err));
    } finally {
      setIsUploading(false);
    }
  };

  const handleAddPeriodSubmit = async (file: File) => {
    if (selectedEntityId === null) return;
    setIsUploading(true);

    const formData = new FormData();
    formData.append("file", file);
    try {
      const res = await authFetch(
        BASE_URL + "/entities/" + selectedEntityId + "/upload?clear_only_period=true&target_period_start=" + newPeriodDates.start + "&target_period_end=" + newPeriodDates.end,
        {
          method: "POST",
          body: formData,
        }
      );
      if (!res.ok) {
        throw await responseError(res, "Failed to upload XML file");
      }
      const body = await res.json() as IngestionResult;
      setIngestionResult(body);
      setShowAddPeriodModal(false);
      setUploadSource(null);
      await fetchPeriods(selectedEntityId);
    } catch (err: unknown) {
      setErrorMsg("Failed to add period: " + requestErrorMessage(err));
      setShowAddPeriodModal(false);
      setUploadSource(null);
    } finally {
      setIsUploading(false);
    }
  };

  const handleXlsxSuccess = async (periodStart: string, periodEnd: string, result: IngestionResult) => {
    if (selectedEntityId === null) return;
    setIngestionResult(result);
    const refreshedPeriods = await fetchPeriods(selectedEntityId);
    const refreshedPeriod = refreshedPeriods.find((period: Period) => period.period_start === periodStart && period.period_end === periodEnd);
    setSelectedPeriod(refreshedPeriod || { period_start: periodStart, period_end: periodEnd, source: "xlsx_gl" });
    if (result.readiness === "READY" || result.readiness === "READY_WITH_WARNINGS") {
      fetchExceptions(selectedEntityId, periodStart, periodEnd);
    } else {
      setExceptions([]);
    }
  };

  const handleTriggerScrutiny = async () => {
    if (selectedEntityId === null || !selectedPeriod) return;
    setIsScrutinizing(true);

    try {
      const res = await authFetch(
        BASE_URL + "/entities/" + selectedEntityId + "/scrutiny-run?period_start=" + selectedPeriod.period_start + "&period_end=" + selectedPeriod.period_end,
        {
          method: "POST",
        }
      );
      if (!res.ok) throw await responseError(res, "Scrutiny run failed");

      await fetchExceptions(selectedEntityId, selectedPeriod.period_start, selectedPeriod.period_end);
      setHasRunScrutiny(true);
    } catch (err: unknown) {
      setErrorMsg("Scrutiny run failed: " + requestErrorMessage(err));
    } finally {
      setIsScrutinizing(false);
    }
  };

  const handleDeleteEntity = async () => {
    if (selectedEntityId === null) return;
    const entity = entities.find((e) => e.id === selectedEntityId);
    if (!entity) return;

    if (
      !window.confirm(
        'Are you sure you want to permanently delete the client workspace "' + entity.name + '"? This will delete all financial periods, XML snapshots, transactions, and audit exceptions. This action cannot be undone.'
      )
    ) {
      return;
    }

    try {
      const res = await authFetch(BASE_URL + "/entities/" + selectedEntityId, {
        method: "DELETE",
      });
      if (!res.ok) throw await responseError(res, "Failed to delete client");
      setEntities((prev) => prev.filter((e) => e.id !== selectedEntityId));
      setSelectedEntityId(null);
      setPeriods([]);
      setSelectedPeriod(null);
      setExceptions([]);
      setSelectedException(null);
    } catch (err: unknown) {
      setErrorMsg("Failed to delete client: " + requestErrorMessage(err));
    }
  };

  const fetchExceptions = useCallback(async (entityId: number, start?: string, end?: string) => {
    setIsLoadingExceptions(true);
    try {
      let url = BASE_URL + "/entities/" + entityId + "/exceptions";
      if (start && end) {
        url += "?period_start=" + start + "&period_end=" + end;
      }
      const res = await authFetch(url);
      if (!res.ok) throw await responseError(res, "Failed to load exceptions");
      const data = await res.json();
      setExceptions(data);
      if (data.length > 0) {
        setHasRunScrutiny(true);
      }
    } catch (err: unknown) {
      setErrorMsg("Failed to load exceptions: " + requestErrorMessage(err));
    } finally {
      setIsLoadingExceptions(false);
    }
  }, [authFetch]);

  // Fetch entities list
  useEffect(() => {
    if (token) {
      fetchEntities();
    }
  }, [token, fetchEntities]);

  // Fetch periods when selected entity changes
  useEffect(() => {
    if (selectedEntityId !== null) {
      fetchPeriods(selectedEntityId);
    } else {
      setPeriods([]);
      setSelectedPeriod(null);
      setExceptions([]);
    }
  }, [selectedEntityId, fetchPeriods]);

  // Fetch exceptions when selected period changes
  useEffect(() => {
    if (selectedEntityId !== null && selectedPeriod !== null) {
      const samePeriod = ingestionResult && selectedPeriod.period_start === ingestionResult.validation_report?.coverage_start && selectedPeriod.period_end === ingestionResult.validation_report?.coverage_end;
      const notReady = samePeriod && ingestionResult.readiness && !["READY", "READY_WITH_WARNINGS"].includes(ingestionResult.readiness);
      if (notReady) setExceptions([]);
      else fetchExceptions(selectedEntityId, selectedPeriod.period_start, selectedPeriod.period_end);
    } else {
      setExceptions([]);
    }
  }, [selectedEntityId, selectedPeriod, fetchExceptions, ingestionResult]);

  const updateExceptionStatus = async (exceptionId: number, status: string, notes: string | null) => {
    if (selectedEntityId === null) return;
    setUpdatingExcId(exceptionId);
    try {
      const updated = selectedException?.rule_name.startsWith("FOR-")
        ? await (async () => {
          const engagements = await listEngagements(BASE_URL, authFetch);
          const matchingEngagement = engagements.find((engagement) => (
            engagement.entity_id === selectedEntityId
            && (!selectedPeriod
              || (engagement.period_start === selectedPeriod.period_start && engagement.period_end === selectedPeriod.period_end))
          ));
          if (!matchingEngagement) throw new Error("No engagement matches this forensic finding.");
          setSelectedEngagementId(matchingEngagement.id);
          return updateFinding(BASE_URL, authFetch, matchingEngagement.id, exceptionId, {
            status,
            auditor_notes: notes,
          });
        })()
        : await (async () => {
          const res = await authFetch(BASE_URL + "/entities/" + selectedEntityId + "/exceptions/" + exceptionId, {
            method: "PATCH",
            headers: {
              "Content-Type": "application/json",
            },
            body: JSON.stringify({
              status: status,
              auditor_notes: notes,
            }),
          });
          if (!res.ok) throw await responseError(res, "Failed to update exception review state");
          return res.json();
        })();
      setExceptions((prev) =>
        prev.map((exc) => (exc.id === exceptionId ? { ...exc, ...updated } : exc))
      );
      setSelectedException((prev) =>
        prev && prev.id === exceptionId ? { ...prev, ...updated } : prev
      );
    } catch (err: unknown) {
      setErrorMsg("Failed to save review: " + requestErrorMessage(err));
    } finally {
      setUpdatingExcId(null);
    }
  };

  const selectedEntity = entities.find((e) => e.id === selectedEntityId);

  const moveWorkspaceTab = (index: number) => {
    const tab = workspaceTabs[(index + workspaceTabs.length) % workspaceTabs.length];
    setActiveWorkspace(tab.id);
    requestAnimationFrame(() => workspaceTabRefs.current[tab.id]?.focus());
  };

  const handleWorkspaceKeyDown = (event: React.KeyboardEvent<HTMLButtonElement>, tabId: WorkspaceId) => {
    const index = workspaceTabs.findIndex((tab) => tab.id === tabId);
    if (event.key === "ArrowRight" || event.key === "ArrowDown") {
      event.preventDefault();
      moveWorkspaceTab(index + 1);
    } else if (event.key === "ArrowLeft" || event.key === "ArrowUp") {
      event.preventDefault();
      moveWorkspaceTab(index - 1);
    } else if (event.key === "Home") {
      event.preventDefault();
      moveWorkspaceTab(0);
    } else if (event.key === "End") {
      event.preventDefault();
      moveWorkspaceTab(workspaceTabs.length - 1);
    }
  };

  const severityWeight: Record<string, number> = { critical: 3, error: 3, warning: 2, info: 1 };

  const processedExceptions = exceptions
    .filter((exc) => {
      if (severityFilter === "all") return true;
      const s = exc.severity.toLowerCase();
      const f = severityFilter.toLowerCase();
      if (f === "error" || f === "critical") {
        return s === "error" || s === "critical";
      }
      return s === f;
    })
    .filter((exc) => {
      if (statusFilter === "all") return true;
      return exc.status === statusFilter;
    })
    .sort((a, b) => {
      if (sortBy === "severity") {
        const weightA = severityWeight[a.severity] || 0;
        const weightB = severityWeight[b.severity] || 0;
        return weightB - weightA;
      }
      if (sortBy === "account") {
        const nameA = a.ledger_account_name || "";
        const nameB = b.ledger_account_name || "";
        return nameA.localeCompare(nameB);
      }
      if (sortBy === "rule") {
        return a.rule_name.localeCompare(b.rule_name);
      }
      return 0;
    });

  const criticalFindings = exceptions.filter((finding) => ["critical", "error"].includes(finding.severity.toLowerCase())).length;
  const reviewedFindings = exceptions.filter((finding) => finding.status !== "PENDING").length;
  const reviewProgress = exceptions.length ? Math.round((reviewedFindings / exceptions.length) * 100) : 0;

  if (!isAuthenticated) {
    return (
      <div className="app-shell min-h-screen bg-slate-900 text-slate-100 flex flex-col font-sans">
        <AppHeader isAuthenticated={false} user={user} onLogout={handleLogout} />
        <AuthScreen baseUrl={BASE_URL} onSuccess={handleAuthSuccess} />
      </div>
    );
  }

  return (
    <div className="app-shell min-h-screen bg-slate-900 text-slate-100 flex flex-col font-sans">
      <AppHeader isAuthenticated={isAuthenticated} user={user} onLogout={handleLogout} />

      <ErrorNotice message={errorMsg} onDismiss={() => setErrorMsg(null)} />

      {/* MAIN CONTAINER WORKSPACE */}
      <main className="flex min-h-0 flex-1 flex-col overflow-hidden">
        <nav aria-label="Workspace views" role="tablist" className="flex shrink-0 gap-1 border-b border-slate-800 bg-slate-950/40 px-4 py-2 md:px-6">
          {workspaceTabs.map((tab) => (
            <button
              key={tab.id}
              id={`workspace-tab-${tab.id}`}
              type="button"
              role="tab"
              aria-selected={activeWorkspace === tab.id}
              aria-controls={`workspace-panel-${tab.id}`}
              tabIndex={activeWorkspace === tab.id ? 0 : -1}
              onClick={() => setActiveWorkspace(tab.id)}
              onKeyDown={(event) => handleWorkspaceKeyDown(event, tab.id)}
              ref={(element) => { workspaceTabRefs.current[tab.id] = element; }}
              className={`min-h-11 rounded-md px-4 py-2 text-sm font-bold transition-colors ${activeWorkspace === tab.id ? "bg-indigo-600 text-white" : "text-slate-400 hover:bg-slate-800 hover:text-slate-100"}`}
            >
              {tab.label}
            </button>
          ))}
        </nav>

        {workspaceTabs.map((tab) => <div
          key={tab.id}
          role="tabpanel"
          id={`workspace-panel-${tab.id}`}
          aria-labelledby={`workspace-tab-${tab.id}`}
          hidden={activeWorkspace !== tab.id}
          tabIndex={activeWorkspace === tab.id ? 0 : -1}
          className="min-h-0 flex-1"
        >
        {activeWorkspace === tab.id && (activeWorkspace === "scrutiny" ? (
          <div className="flex min-h-0 flex-1 overflow-hidden">
            <EntitySidebar
              entities={entities}
              selectedEntityId={selectedEntityId}
              isLoadingEntities={isLoadingEntities}
              onAddClient={() => {
                resetNewEntityForm();
                setShowAddModal(true);
              }}
              onSelectEntity={setSelectedEntityId}
            />

            <ScrutinyWorkspace
              selectedEntity={selectedEntity}
              periods={periods}
              selectedPeriod={selectedPeriod}
              ingestionResult={ingestionResult}
              isUploading={isUploading}
              isScrutinizing={isScrutinizing}
              isLoadingExceptions={isLoadingExceptions}
              processedExceptions={processedExceptions}
              exceptionCount={exceptions.length}
              criticalFindings={criticalFindings}
              reviewedFindings={reviewedFindings}
              reviewProgress={reviewProgress}
              hasRunScrutiny={hasRunScrutiny}
              severityFilter={severityFilter}
              statusFilter={statusFilter}
              sortBy={sortBy}
              fileInputRef={fileInputRef}
              onDeleteEntity={handleDeleteEntity}
              onSelectPeriod={(period) => {
                setSelectedPeriod(period);
                setIngestionResult(null);
              }}
              onAddPeriod={(event) => {
                setXlsxOpener(event.currentTarget);
                setShowAddPeriodModal(true);
              }}
              onReuploadXlsx={(event) => {
                if (!selectedPeriod) return;
                setXlsxOpener(event.currentTarget);
                setXlsxInitialPeriod({ start: selectedPeriod.period_start, end: selectedPeriod.period_end });
                setShowXlsxModal(true);
              }}
              onReuploadXml={handleReuploadFile}
              onTriggerScrutiny={handleTriggerScrutiny}
              onSeverityFilterChange={setSeverityFilter}
              onStatusFilterChange={setStatusFilter}
              onSortByChange={setSortBy}
              onReviewException={(exception) => {
                setSelectedException(exception);
                setNoteText(exception.auditor_notes || "");
              }}
            />
          </div>
        ) : activeWorkspace === "connector" ? (
          <div className="min-h-0 flex-1 overflow-y-auto p-4 md:p-6">
            <div className="mx-auto flex max-w-[1600px] flex-col gap-6">
              <ConnectorSettings baseUrl={BASE_URL} authFetch={authFetch} role={user?.role ?? null} />
            </div>
          </div>
        ) : (
          <div className="min-h-0 flex-1 overflow-y-auto p-4 md:p-6">
            <div className="mx-auto flex max-w-[1600px] flex-col gap-6">
              <EngagementDashboard
                baseUrl={BASE_URL}
                authFetch={authFetch}
                entities={entities}
                selectedEngagementId={selectedEngagementId}
                onSelectEngagement={setSelectedEngagementId}
                role={user?.role ?? null}
              />
              {activeWorkspace === "planning" ? <>
                <FindingsInbox baseUrl={BASE_URL} authFetch={authFetch} engagementId={selectedEngagementId} role={user?.role ?? null} />
                <PlanningWorkspace
                  baseUrl={BASE_URL}
                  authFetch={authFetch}
                  engagementId={selectedEngagementId}
                  role={user?.role ?? null}
                />
              </> : activeWorkspace === "analytics" ? <AnalyticsWorkspace baseUrl={BASE_URL} authFetch={authFetch} engagementId={selectedEngagementId} role={user?.role ?? null} /> : activeWorkspace === "reconciliations" ? <ReconciliationWorkspace baseUrl={BASE_URL} authFetch={authFetch} engagementId={selectedEngagementId} role={user?.role ?? null} /> : activeWorkspace === "workpapers" ? <WorkpaperWorkspace baseUrl={BASE_URL} authFetch={authFetch} engagementId={selectedEngagementId} role={user?.role ?? null} /> : activeWorkspace === "review" ? <><ReviewQueue baseUrl={BASE_URL} authFetch={authFetch} engagementId={selectedEngagementId} role={user?.role ?? null} /><PartnerApproval baseUrl={BASE_URL} authFetch={authFetch} engagementId={selectedEngagementId} role={user?.role ?? null} /></> : activeWorkspace === "audit-packs" ? <AuditPackWorkspace baseUrl={BASE_URL} authFetch={authFetch} engagementId={selectedEngagementId} role={user?.role ?? null} /> : <EvidenceWorkspace baseUrl={BASE_URL} authFetch={authFetch} engagementId={selectedEngagementId} role={user?.role ?? null} />}
            </div>
          </div>
        ))}
        </div>)}
      </main>

      <AddEntityModal
        isOpen={showAddModal}
        newEntity={newEntity}
        onChange={(field, value) => setNewEntity((current) => ({ ...current, [field]: value }))}
        onClose={() => setShowAddModal(false)}
        onSubmit={handleCreateEntity}
      />

      <AddPeriodModal
        isOpen={showAddPeriodModal && Boolean(selectedEntity)}
        entityName={selectedEntity?.name || ""}
        uploadSource={uploadSource}
        newPeriodDates={newPeriodDates}
        onClose={() => {
          setShowAddPeriodModal(false);
          setUploadSource(null);
        }}
        onSelectSource={setUploadSource}
        onPeriodDatesChange={setNewPeriodDates}
        onSubmitFile={handleAddPeriodSubmit}
        onChooseXlsx={() => {
          setShowAddPeriodModal(false);
          setUploadSource(null);
          setXlsxInitialPeriod(null);
          setShowXlsxModal(true);
        }}
      />

      <ExceptionDrawer
        selectedException={selectedException}
        noteText={noteText}
        updatingExcId={updatingExcId}
        onClose={() => setSelectedException(null)}
        onNoteChange={setNoteText}
        onUpdateStatus={updateExceptionStatus}
        role={user?.role ?? null}
      />

      {/* XLSX UPLOAD MODAL */}
      <XlsxUploadModal
        isOpen={showXlsxModal}
        onClose={() => { setShowXlsxModal(false); setXlsxOpener(null); }}
        entityId={selectedEntityId}
        entityName={selectedEntity?.name || ""}
        baseUrl={BASE_URL}
        authFetch={authFetch}
        onSuccess={handleXlsxSuccess}
        opener={xlsxOpener}
        initialPeriodStart={xlsxInitialPeriod?.start}
        initialPeriodEnd={xlsxInitialPeriod?.end}
      />
    </div>
  );
}
