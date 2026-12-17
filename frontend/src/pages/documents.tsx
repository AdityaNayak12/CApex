import { Link } from "wouter";
import { Shell } from "../components/shell";
import { useSession } from "../components/session";
import { DocumentsRequired } from "../components/DocumentsRequired";
import { Empty, PageHeader } from "../components/ui/bits";
import { canWriteAudit } from "../permissions";

/** Every document still to be received for the engagement, at any time, not only right after a scrutiny run. */
export default function DocumentsPage() {
  const { user, activeEngagement, activePeriod, loading } = useSession();
  return (
    <Shell>
      <PageHeader
        title="Documents required"
        desc="What the client still owes: request each document by email or WhatsApp, remove what does not apply, or add your own. Scrutiny runs add to this list."
      />
      {loading ? (
        <div className="text-sm text-muted-foreground">Loading engagement…</div>
      ) : !canWriteAudit(user?.role ?? null) ? (
        <>
          <Empty text="Your firm asks for documents here. Upload what they asked for in the evidence room." />
          <Link to="/app/evidence" className="mt-3 inline-block text-[12px] text-teal hover:underline">Go to the evidence room →</Link>
        </>
      ) : !activeEngagement ? (
        <>
          <Empty text="No engagement yet. Create one in Setup to list the documents required." />
          <Link to="/setup" className="mt-3 inline-block text-[12px] text-teal hover:underline">Go to setup →</Link>
        </>
      ) : (
        <DocumentsRequired engagementId={activeEngagement.id} periodEnd={activePeriod?.period_end ?? activeEngagement.period_end} />
      )}
    </Shell>
  );
}
