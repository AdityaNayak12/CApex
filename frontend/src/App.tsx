import { Redirect, Route, Switch, useLocation, useSearch } from "wouter";
import { ErrorBoundary } from "./components/ErrorBoundary";
import { Provider } from "./components/provider";
import { useSession } from "./components/session";
import { parseSyncLink } from "./lib/live/connector";
import { CLIENT_HOME, resolveLandingRoute } from "./lib/live/session";
import { Empty } from "./components/ui/bits";
import LoginPage from "./pages/login";
import SetupPage from "./pages/setup";
import OverviewPage from "./pages/overview";
import PlanningPage from "./pages/planning";
import ImportPage from "./pages/import";
import DatasetPage from "./pages/dataset";
import ScrutinyPage from "./pages/scrutiny";
import FindingsPage from "./pages/findings";
import FindingDetailPage from "./pages/finding-detail";
import DocumentsPage from "./pages/documents";
import EvidencePage from "./pages/evidence";
import ReconciliationsPage, { ReconDetailPage } from "./pages/reconciliations";
import AnalyticsPage from "./pages/analytics";
import TdsPage from "./pages/tds";
import PayrollPage from "./pages/payroll";
import AisPage from "./pages/ais";
import FinancialsPage from "./pages/financials";
import WorkpapersPage from "./pages/workpapers";
import ReviewPage from "./pages/review";
import ControlsPage from "./pages/controls";
import AuditPackPage from "./pages/audit-pack";
import SettingsPage from "./pages/settings";
import InvitePage from "./pages/invite";

// Guest-only: "/" and "/login". Public: also "/invite". Everything else needs a session.
function Routes() {
  const [loc] = useLocation();
  const { isAuthenticated, user, loading, error, engagements, refresh } = useSession();
  const isGuestOnly = loc === "/" || loc === "/login";
  const isPublic = isGuestOnly || loc === "/invite";
  // The connector opens the import page on a PC that may be signed out: carry its link through sign-in.
  const search = useSearch();
  const syncQuery = parseSyncLink(search) ? `?${search}` : "";

  if (!isAuthenticated && !isPublic) return <Redirect to={`/${syncQuery}`} />;
  if (isAuthenticated && isGuestOnly) {
    const landing = resolveLandingRoute({ loading, error, engagements, role: user?.role });
    if (landing === "loading") return <div className="flex min-h-screen items-center justify-center text-sm text-muted-foreground">Loading workspace…</div>;
    if (landing === "error")
      return (
        <div className="flex min-h-screen flex-col items-center justify-center gap-3 p-8">
          <Empty text={`Could not load your workspace. ${error}`} />
          <button onClick={() => void refresh()} className="rounded-md bg-teal px-4 py-2 text-sm font-semibold text-ink-900 hover:bg-teal/90">
            Retry
          </button>
        </div>
      );
    return <Redirect to={syncQuery && landing !== CLIENT_HOME ? `/app/import${syncQuery}` : landing} />;
  }
  // Old links and typed addresses: a client would only meet refused requests on any other page.
  if (isAuthenticated && !isPublic && user?.role === "client" && loc !== CLIENT_HOME) return <Redirect to={CLIENT_HOME} />;

  return (
    <Switch>
      <Route path="/" component={LoginPage} />
      <Route path="/login" component={LoginPage} />
      <Route path="/setup" component={SetupPage} />
      <Route path="/invite" component={InvitePage} />
      <Route path="/app" component={OverviewPage} />
      <Route path="/app/planning" component={PlanningPage} />
      <Route path="/app/import" component={ImportPage} />
      <Route path="/app/dataset" component={DatasetPage} />
      <Route path="/app/scrutiny" component={ScrutinyPage} />
      <Route path="/app/findings" component={FindingsPage} />
      <Route path="/app/findings/:id" component={FindingDetailPage} />
      <Route path="/app/documents" component={DocumentsPage} />
      <Route path="/app/evidence" component={EvidencePage} />
      <Route path="/app/reconciliations" component={ReconciliationsPage} />
      <Route path="/app/reconciliations/:id" component={ReconDetailPage} />
      <Route path="/app/analytics" component={AnalyticsPage} />
      <Route path="/app/tds" component={TdsPage} />
      <Route path="/app/payroll" component={PayrollPage} />
      <Route path="/app/ais" component={AisPage} />
      <Route path="/app/financials" component={FinancialsPage} />
      <Route path="/app/workpapers" component={WorkpapersPage} />
      <Route path="/app/review" component={ReviewPage} />
      <Route path="/app/controls" component={ControlsPage} />
      <Route path="/app/audit-pack" component={AuditPackPage} />
      <Route path="/app/settings" component={SettingsPage} />
      <Route>
        <Redirect to="/" />
      </Route>
    </Switch>
  );
}

function App() {
  const [loc] = useLocation();
  // Outside Provider, so a crash in session or theme setup is caught too.
  return (
    <ErrorBoundary resetKey={loc}>
      <Provider>
        <Routes />
      </Provider>
    </ErrorBoundary>
  );
}

export default App;
