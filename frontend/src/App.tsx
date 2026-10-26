import { Redirect, Route, Switch, useLocation } from "wouter";
import { Provider } from "./components/provider";
import { useSession } from "./components/session";
import { resolveLandingRoute } from "./lib/live/session";
import { Empty } from "./components/ui/bits";
import LoginPage from "./pages/login";
import SetupPage from "./pages/setup";
import FlowPage from "./pages/flow";
import OverviewPage from "./pages/overview";
import PlanningPage from "./pages/planning";
import ImportPage from "./pages/import";
import DatasetPage from "./pages/dataset";
import ScrutinyPage from "./pages/scrutiny";
import FindingsPage from "./pages/findings";
import FindingDetailPage from "./pages/finding-detail";
import EvidencePage from "./pages/evidence";
import ReconciliationsPage, { ReconDetailPage } from "./pages/reconciliations";
import AnalyticsPage from "./pages/analytics";
import WorkpapersPage from "./pages/workpapers";
import ReviewPage from "./pages/review";
import AuditPackPage from "./pages/audit-pack";
import SettingsPage from "./pages/settings";
import ModulesPage from "./pages/modules";
import TdsApplicabilityPage from "./pages/tds-applicability";
import GstDetailsPage from "./pages/gst-details";
import GstReconPage from "./pages/gst-recon";
import IncomeTaxPage from "./pages/income-tax";
import IncomeTaxFetchPage from "./pages/income-tax-fetch";
import ConfidentialityPage from "./pages/confidentiality";
import GstBookedPage from "./pages/gst-booked";
import TdsChallansPage from "./pages/tds-challans";
import TbDocumentsPage from "./pages/tb-documents";
import PfEsicPage from "./pages/pf-esic";
import CustomsPage from "./pages/customs";

// Guest-only: "/" and "/login". Public: also "/flow". Everything else needs a session.
function Routes() {
  const [loc] = useLocation();
  const { isAuthenticated, loading, error, engagements, refresh } = useSession();
  const isGuestOnly = loc === "/" || loc === "/login";
  const isPublic = isGuestOnly || loc === "/flow";

  if (!isAuthenticated && !isPublic) return <Redirect to="/" />;
  if (isAuthenticated && isGuestOnly) {
    const landing = resolveLandingRoute({ loading, error, engagements });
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
    return <Redirect to={landing} />;
  }

  return (
    <Switch>
      <Route path="/" component={LoginPage} />
      <Route path="/login" component={LoginPage} />
      <Route path="/setup" component={SetupPage} />
      <Route path="/flow" component={FlowPage} />
      <Route path="/app" component={OverviewPage} />
      <Route path="/app/planning" component={PlanningPage} />
      <Route path="/app/import" component={ImportPage} />
      <Route path="/app/dataset" component={DatasetPage} />
      <Route path="/app/scrutiny" component={ScrutinyPage} />
      <Route path="/app/findings" component={FindingsPage} />
      <Route path="/app/findings/:id" component={FindingDetailPage} />
      <Route path="/app/evidence" component={EvidencePage} />
      <Route path="/app/reconciliations" component={ReconciliationsPage} />
      <Route path="/app/reconciliations/:id" component={ReconDetailPage} />
      <Route path="/app/analytics" component={AnalyticsPage} />
      <Route path="/app/workpapers" component={WorkpapersPage} />
      <Route path="/app/review" component={ReviewPage} />
      <Route path="/app/audit-pack" component={AuditPackPage} />
      <Route path="/app/settings" component={SettingsPage} />
      <Route path="/app/modules" component={ModulesPage} />
      <Route path="/app/modules/tds" component={TdsApplicabilityPage} />
      <Route path="/app/modules/gst-details" component={GstDetailsPage} />
      <Route path="/app/modules/gst-recon" component={GstReconPage} />
      <Route path="/app/modules/income-tax" component={IncomeTaxPage} />
      <Route path="/app/modules/income-tax-fetch" component={IncomeTaxFetchPage} />
      <Route path="/app/confidentiality" component={ConfidentialityPage} />
      <Route path="/app/modules/gst-booked" component={GstBookedPage} />
      <Route path="/app/modules/tds-challans" component={TdsChallansPage} />
      <Route path="/app/modules/tb-documents" component={TbDocumentsPage} />
      <Route path="/app/modules/pf-esic" component={PfEsicPage} />
      <Route path="/app/modules/customs" component={CustomsPage} />
      <Route>
        <Redirect to="/" />
      </Route>
    </Switch>
  );
}

function App() {
  return (
    <Provider>
      <Routes />
    </Provider>
  );
}

export default App;
