// The "Set up your first audit" card: which steps are done, worked out from loaded data and never from clicks.
// No React / browser imports so node --test can load this file.
import { inr } from "../format.ts";
import { fiscalYearLabel } from "./session.ts";

type Range = { period_start: string; period_end: string };

/** null means the figure could not be loaded (or has not arrived), so the step is neither done nor open. */
export interface SetupData {
  isAdmin: boolean;
  engagement: { period_start: string | null; period_end: string | null } | null;
  team: ReadonlyArray<{ role: string; is_active: boolean }> | null;
  /** undefined: not loaded. null: loaded, and nothing is planned. */
  materiality: { overall_materiality: string | null } | null | undefined;
  /** Periods with imported data, for any year of this client. */
  periods: ReadonlyArray<Range> | null;
  activePeriod: Range | null;
  readiness: string | null;
  findings: ReadonlyArray<unknown> | null;
  requests: ReadonlyArray<{ source?: string; status: string; published_at?: string | null }> | null;
}

export interface SetupStep {
  id: "client" | "team" | "materiality" | "import" | "ready" | "scrutiny" | "documents";
  title: string;
  why: string;
  need: string;
  button: string;
  to: string;
  done: boolean | null;
  fact: string;
  /** Why the step cannot be started yet. */
  lock: string | null;
}

const overlaps = (a: Range, e: NonNullable<SetupData["engagement"]>) => !e.period_start || !e.period_end || (a.period_start <= e.period_end && a.period_end >= e.period_start);

export function setupSteps(data: SetupData): SetupStep[] {
  const { engagement } = data;
  const hasClient = engagement !== null;
  const staff = data.team?.filter((u) => u.is_active && u.role !== "client").length ?? null;
  const overall = data.materiality?.overall_materiality ?? null;
  const imported = !hasClient ? false : (data.periods?.some((p) => overlaps(p, engagement)) ?? null);
  // Readiness is known only for the period on screen, which can belong to another year of the same client.
  const ready = !imported ? imported : data.activePeriod && overlaps(data.activePeriod, engagement!) && data.readiness !== null ? ["READY", "READY_WITH_WARNINGS"].includes(data.readiness) : null;
  // Every run raises the standard document list, so a clean set of books with no findings still counts as run.
  const scrutinised = !hasClient ? false : data.findings?.length || data.requests?.some((r) => r.source === "Standard") ? true : data.findings && data.requests ? false : null;
  // A file filed by the firm counts too: that document has been obtained without a request.
  const asked = !hasClient ? false : (data.requests?.some((r) => r.published_at != null || !["requested", "not_applicable"].includes(r.status)) ?? null);

  const steps: SetupStep[] = [
    {
      id: "client",
      title: "Add the client and year",
      why: "Everything you do is stored against one client and one financial year.",
      need: "Have ready: the client's legal name and an overall materiality amount.",
      button: hasClient ? "Add another client" : "Add client",
      to: "/setup",
      done: hasClient,
      fact: fiscalYearLabel(engagement?.period_start, engagement?.period_end) ?? "",
      lock: null,
    },
    {
      id: "team",
      title: "Invite your team",
      why: "Whoever prepares a workpaper cannot also review it, so you need at least two people.",
      need: "Create an invite link in Settings and send it to each person yourself.",
      button: "Invite people",
      to: "/app/settings",
      done: staff === null ? null : staff >= 2,
      fact: staff !== null && staff >= 2 ? `${staff} people` : "",
      lock: null,
    },
    {
      id: "materiality",
      title: "Set materiality",
      why: "Scrutiny uses performance materiality to decide what is worth raising.",
      need: "Choose a benchmark such as revenue or profit, and enter its value.",
      button: "Open planning",
      to: "/app/planning",
      done: !hasClient ? false : data.materiality === undefined ? null : overall !== null,
      fact: overall !== null ? inr(Number(overall)) : "",
      lock: hasClient ? null : "Opens after the client is added",
    },
    {
      id: "import",
      title: "Import the books",
      why: "Sync from TallyPrime, or upload an export or trial balance.",
      need: "Have ready: the client's accounting file and last year's closing trial balance.",
      button: "Import data",
      to: "/app/import",
      done: imported,
      fact: "",
      lock: hasClient ? null : "Opens after the client is added",
    },
    {
      id: "ready",
      title: "Check the data is ready",
      why: "Scrutiny stays locked until the dataset is complete.",
      need: "You will see any missing months and whether opening balances are in.",
      button: "Check readiness",
      to: "/app/dataset",
      done: ready,
      fact: ready && data.readiness === "READY_WITH_WARNINGS" ? "with warnings" : "",
      lock: imported === false ? "Opens after the books are imported" : null,
    },
    {
      id: "scrutiny",
      title: "Run scrutiny",
      why: "Fixed rules check the books and list what needs attention. It also builds the document list.",
      need: "Running it again is safe. Findings you have reviewed keep their status.",
      button: "Run scrutiny",
      to: "/app/scrutiny",
      done: scrutinised,
      fact: "",
      lock: !scrutinised && ready === false ? "Opens when the data is ready" : null,
    },
    {
      id: "documents",
      title: "Ask the client for documents",
      why: "Send the requests early; replies take the longest.",
      need: "Requests open as a Gmail draft or WhatsApp message for you to check and send.",
      button: "Request documents",
      to: "/app/documents",
      done: asked,
      fact: "",
      lock: !asked && scrutinised === false ? "Opens after scrutiny has run" : null,
    },
  ];
  // Only an admin can manage the team.
  return data.isAdmin ? steps : steps.filter((s) => s.id !== "team");
}

/** The first step known to be open; a step that could not be checked never claims to be next. */
export const nextStep = (steps: readonly SetupStep[]): SetupStep | null => steps.find((s) => s.done === false) ?? null;
