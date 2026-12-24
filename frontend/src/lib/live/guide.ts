// What each page's "Show steps" tab says. No React / browser imports so node --test can load this file.
// **Bold** marks a button, tab or field, spelled as it appears on the page: change both together.

export interface Guide {
  purpose: string;
  /** Only a real blocker; left out when there is none. */
  before?: string;
  steps: string[];
  done: string;
  know: string[];
  next?: { to: string; label: string };
  table?: { question: string; head: string[]; rows: string[][] };
}

export const MAX_STEPS = 5;

const reconciliations: Guide = {
  purpose: "Matches portal and bank files against the books and lists the differences.",
  before: "Download the file you want to match. If the books came from Tally, most kinds need no second file.",
  steps: [
    "Click **Upload recon input** and choose the kind.",
    "Read **What you need**, then add the file.",
    "Set the amount tolerance. Use 1 or 10 to absorb rounding.",
    "Open the result and explain each exception, or use **Ask client**.",
    "Click **Mark reviewed**, then a partner approves it.",
  ],
  done: "Every reconciliation is Approved.",
  know: [
    "A reconciliation that is not approved blocks the audit pack. Discard any you uploaded by mistake.",
    "Use the TDS page for a 26AS PDF, and the PF & ESI page for a full payroll check.",
  ],
  next: { to: "/app/tds", label: "TDS reconciliation" },
  table: {
    question: "Which file do I need?",
    head: ["To check", "File", "Where it comes from"],
    rows: [
      ["Purchases and input credit", "GSTR-2B Excel, all months together", "GST portal"],
      ["Sales", "GSTR-1 Excel, CSV or filed PDF", "GST portal"],
      ["GST summary return", "Filed GSTR-3B PDF, or a CSV / XLSX summary", "GST portal"],
      ["Bank balance", "Statement as CSV or XLSX, one at a time", "Net banking"],
      ["Professional tax", "Payroll file and challan file", "Client"],
    ],
  },
};

export const GUIDES: Record<string, Guide> = {
  "/app": {
    purpose: "Shows where this audit stands: what is finished, what is open and what to look at next.",
    steps: [
      "Check the client and year at the top left. Press F2 or F3 to switch.",
      "If **Set up your first audit** is showing, do its next step.",
      "Open anything listed under **Findings needing attention**.",
    ],
    done: "Engagement progress reads 100%.",
    know: [
      "Progress counts five stages: planning, evidence, reconciliations, workpapers and audit pack. A stage counts only when everything in it is finished.",
      "A dash means a figure could not load. It does not mean zero.",
    ],
    next: { to: "/app/planning", label: "Planning" },
  },
  "/setup": {
    purpose: "Adds a client and the financial year you are auditing.",
    before: "Have the client's legal name and an overall materiality amount. GSTIN is optional.",
    steps: [
      "Enter the legal name, GSTIN, sector and overall materiality.",
      "Choose a scrutiny rule pack. Core only is the default and suits most clients.",
      "Check the financial year and period dates.",
      "Review, then click **Create engagement & import data**.",
    ],
    done: "You land on Import data with the client's name at the top left.",
    know: ["The Manufacturing pack works only with the Manufacturing sector.", "For a company with branches, add the company here, then add each branch in Settings."],
    next: { to: "/app/import", label: "Import data" },
  },
  "/app/planning": {
    purpose: "Records materiality, risks, sampling, team and tasks, and takes the plan through approval.",
    steps: [
      "In **Materiality**, choose a benchmark, enter its value and set the percentages.",
      "Add the risk areas you have identified, with a rating for each.",
      "Fill in the **Sampling plan** to get a sample size.",
      "Add the team and assign tasks.",
      "Under **Sign-off**, mark the plan prepared, then **Submit for review**.",
    ],
    done: "The sign-off status is Approved. Only a partner or admin can approve.",
    know: [
      "Set materiality before you run scrutiny. If it is blank here, scrutiny uses the client's amount from Settings.",
      "Returning a plan to draft needs a note.",
      "The final audit pack stays blocked until this is approved.",
    ],
    next: { to: "/app/import", label: "Import data" },
  },
  "/app/import": {
    purpose: "Brings the client's books in. Whatever software they come from, they are checked and stored in one format.",
    before: "Know which software the client uses, and have last year's closing trial balance to hand.",
    steps: ["Choose the source.", "Check the period dates.", "Upload the file, or sync from the connector.", "Read the **Validation report** for anything rejected."],
    done: "The file appears under **Imported files** and its validation report shows no errors.",
    know: [
      "Bank statements and challans are not books. Upload those from Reconciliations, TDS or PF & ESI.",
      "A trial balance alone is enough to start, but checks that need vouchers are skipped.",
    ],
    next: { to: "/app/dataset", label: "Dataset readiness" },
    table: {
      question: "Which source should I pick?",
      head: ["The client uses", "Pick", "You get"],
      rows: [
        ["TallyPrime, and you can use that PC", "Tally Connector", "Ledgers and vouchers, synced by a small desktop app"],
        ["TallyPrime, and they send you files", "Tally XML", "Vouchers from the exported day book"],
        ["Zoho or SAP", "Zoho / SAP export", "A checked CSV or XLSX import"],
        ["Busy, Marg, QuickBooks or other software", "Trial balance (other software)", "Balances only"],
        ["Any general ledger you can put in our template", "Fixed-format GL XLSX", "Vouchers from the 11-column template"],
        ["You need opening balances", "Opening balance baseline", "Last year's closing figures as this year's opening"],
      ],
    },
  },
  "/app/dataset": {
    purpose: "Tells you whether the imported books are complete enough to test.",
    before: "Import at least one file.",
    steps: [
      "Read the **Dataset status**.",
      "Look for grey months in **Coverage**. Each one is missing data.",
      "If the opening baseline is missing, import last year's closing trial balance as **Opening balance baseline**.",
      "Click **Run scrutiny** when it unlocks.",
    ],
    done: "The status is READY or READY WITH WARNINGS.",
    know: ["PARTIAL means something is missing. INVALID means the file has errors, such as vouchers that do not balance.", "Checks run again after every import. There is nothing to refresh."],
    next: { to: "/app/scrutiny", label: "Pre-audit scrutiny" },
  },
  "/app/scrutiny": {
    purpose: "Runs fixed accounting and compliance rules over the books and lists what needs attention. No AI is involved.",
    before: "The dataset must be ready. Set materiality in Planning first.",
    steps: ["Click **Run scrutiny**.", "Read the counts by severity.", "Review the documents required.", "Click **Continue to findings**."],
    done: "Last run shows a run number and a findings count.",
    know: [
      "The same data and settings always give the same findings.",
      "Running again is safe. Findings you have reviewed keep their status and notes.",
      "Set the client's constitution (company, LLP, partnership and so on) on Financial statements first. It decides which legal documents are requested.",
    ],
    next: { to: "/app/documents", label: "Documents required" },
  },
  "/app/documents": {
    purpose: "Lists the standard documents for this audit so you can request them in one go.",
    before: "Run scrutiny, which builds the list. Set the firm email and client contact in Settings.",
    steps: [
      "**Remove** anything that does not apply.",
      "Click **Add document** for anything missing.",
      "Tick the documents, then **Request selected**.",
      "Open the Gmail draft or WhatsApp message, check it and press send there.",
      "If the client replies by email, use **Upload** to file what they sent.",
    ],
    done: "The list is empty. A document leaves it once a file is uploaded or you remove it.",
    know: [
      "The app never sends the message itself. The document shows as Requested once the draft opens, so do press send.",
      "Requests about particular ledgers and findings are in the Evidence room, not here.",
    ],
    next: { to: "/app/findings", label: "Findings queue" },
  },
  "/app/findings": {
    purpose: "Holds every issue scrutiny raised, for you to investigate and close.",
    steps: [
      "Start with Critical, then High.",
      "Open a finding to see the rule, the entries behind it and the suggested action.",
      "Send the client their list with **Client correction list**.",
      "Close each finding with a status and a note.",
    ],
    done: "Open findings is zero.",
    know: ["Every open finding blocks the final audit pack, including the low ones.", "For a company with branches, pick one branch before exporting the correction list."],
    next: { to: "/app/evidence", label: "Evidence room" },
  },
  "/app/findings/:id": {
    purpose: "Shows one issue in full: why it was raised, which vouchers caused it and what has been done.",
    steps: [
      "Read **Explanation** for the rule and suggested action.",
      "Check the vouchers under **Journal records**.",
      "Use **Request from client** if you need support.",
      "Add a note saying what you concluded.",
      "Move the status on.",
    ],
    done: "The status is Resolved, Accepted risk or False positive.",
    know: ["**Resolved:** the issue was corrected or explained.", "**Accepted risk:** it is real, and you have decided to live with it.", "**False positive:** the rule does not apply here."],
    next: { to: "/app/findings", label: "Findings queue" },
  },
  "/app/analytics": {
    purpose: "Turns the books into lead schedules, ageing, monthly trends and ratios.",
    before: "Map ledgers to Schedule III on Financial statements. Unmapped ledgers are left out of the schedules.",
    steps: [
      "Clear **Mapping exceptions** on the **Schedule III** tab.",
      "Check **Ageing** for old receivables and payables.",
      "Look for unusual months in **Trends**.",
      "Read **Ratios** for anything out of line.",
      "Upload the client's own trial balance under **Client trial balance vs books** to agree the two.",
    ],
    done: "Every account is mapped and you have explained the variances that matter.",
    know: ["Ratios appear only after the client's constitution is set on Financial statements.", "Differences of more than ₹1 in the trial balance check become findings."],
    next: { to: "/app/reconciliations", label: "Reconciliations" },
  },
  "/app/evidence": {
    purpose: "Keeps every client document, linked to the request, finding or workpaper it supports.",
    steps: [
      "Send draft requests to the client. They cannot see a draft.",
      "Open **To review** to see what has come in.",
      "Open the file, then accept it or reject it with a note.",
      "After a rejection, click **Request resubmission**. The client cannot upload again until you do.",
      "Mark anything the client need not send as **Not to be received**, with a reason.",
    ],
    done: "Nothing is left under **Yet to be received** or **To review**.",
    know: [
      "Each upload is kept as a new version. Earlier versions are never overwritten.",
      "Use **Upload on behalf** for files that arrive by email or WhatsApp.",
      "Only staff can accept or reject.",
    ],
    next: { to: "/app/reconciliations", label: "Reconciliations" },
  },
  "/app/reconciliations": reconciliations,
  "/app/reconciliations/:id": reconciliations,
  "/app/tds": {
    purpose: "Works out the TDS the client should have deducted, then compares it with what was deducted, deposited and reported.",
    before: "Import the books from Tally. Collect challans, 26Q statements and Form 26AS.",
    steps: [
      "On **Ledgers from Tally**, set the nature of payment wherever it is blank.",
      "Upload challans and the quarterly 26Q files.",
      "Upload Form 26AS on the **26AS** tab.",
      "Click **Run TDS reconciliation**.",
      "Resolve or explain each exception until the gates pass.",
    ],
    done: "The gates show Reconciled.",
    know: [
      "26Q covers tax this client deducted from others. 26AS covers tax others deducted from this client.",
      "A revised 26Q replaces the earlier upload for that quarter.",
      "The result feeds Form 3CD clauses 34 and 21(b).",
    ],
    next: { to: "/app/payroll", label: "PF & ESI audit" },
  },
  "/app/payroll": {
    purpose: "Checks PF and ESI for each month: what was due, what was deducted, what was filed and what was paid.",
    before: "Collect the monthly ECR and ESI contribution files, and the challans. A payroll register gives the fullest check.",
    steps: [
      "On **Payroll ledgers**, check each ledger has the right role.",
      "Upload the payroll register, returns and challans.",
      "Click **Run PF audit**, then switch to ESI and run that.",
      "Clear the exceptions on each tab.",
      "Download the **Tax-audit schedule**.",
    ],
    done: "The gates for both PF and ESI show Reconciled.",
    know: [
      "With no register, the payroll is built from the returns, and from the books for months without one.",
      "Damages are an estimate. Interest and disallowance depend on the payment dates in the challans.",
    ],
    next: { to: "/app/ais", label: "AIS reconciliation" },
  },
  "/app/ais": {
    purpose: "Compares what the tax department already knows about the client with the books.",
    before: "Download the AIS as a PDF from the Compliance Portal. The JSON file cannot be read. Have the PDF password and the client's PAN ready.",
    steps: [
      "Save the client's PAN if asked, then upload the PDF.",
      "Match each AIS category to its ledgers and confirm.",
      "Match each reporting party to its ledger.",
      "Click **Run AIS reconciliation**.",
      "Decide on each difference and say why.",
    ],
    done: "Open exceptions is zero.",
    know: [
      "Categories and parties are remembered for the client's next year.",
      "Only an exact match passes. There is no tolerance here.",
      "The password opens the file once and is not stored.",
    ],
    next: { to: "/app/financials", label: "Financial statements" },
  },
  "/app/financials": {
    purpose: "Drafts the balance sheet, profit and loss, cash flow and notes from the books.",
    before: "Import the books. Know whether the client is a company, LLP, firm or trust.",
    steps: [
      "Choose the constitution. It sets the statement format.",
      "On **Mapping**, accept the suggestions and map what is left.",
      "On **Adjustments**, enter audit entries.",
      "Review **Statements**, then complete **Notes**.",
      "On **Checks & release**, clear every failure and click **Release draft**.",
    ],
    done: "A version appears under **Released drafts**.",
    know: [
      "Only a manager, partner or admin can release.",
      "Each release is a numbered version. You can compare any two.",
      "The output is a draft for management to approve, not a signed statement.",
    ],
    next: { to: "/app/workpapers", label: "Workpapers" },
  },
  "/app/workpapers": {
    purpose: "Creates the audit file's working papers from data already in the engagement, then takes them through review.",
    before: "Finish the work a paper is based on. The list shows which types are ready to generate.",
    steps: [
      "Pick a type under **Ready to generate** and create it.",
      "Preview it and link the evidence.",
      "Mark it prepared.",
      "A manager reviews it, then a partner.",
      "Use **Return with review point** if something needs fixing.",
    ],
    done: "Every workpaper is approved.",
    know: [
      "The person who prepared a paper cannot review or approve it (SA 220).",
      "Only a partner or admin can approve, issue or lock.",
      "Types under **Needs data first** say what is missing.",
    ],
    next: { to: "/app/review", label: "Review & controls" },
  },
  "/app/review": {
    purpose: "Collects the questions managers and partners raise, and is where the engagement is approved and locked.",
    steps: [
      "Click **Raise review point** and describe what must be fixed.",
      "Tick **Blocking** if approval must wait for it.",
      "Write a resolution, then resolve or waive each point.",
      "A partner approves the engagement.",
    ],
    done: "No points are open and the engagement is Approved.",
    know: ["An engagement can be approved only after planning is submitted for review.", "Locking is final. Leave it until everything else is done."],
    next: { to: "/app/controls", label: "Internal controls" },
  },
  "/app/controls": {
    purpose: "Documents the client's controls, how you tested them and what failed.",
    steps: [
      "Add a questionnaire, for example Purchases or Payroll.",
      "Add each control with its risk and frequency.",
      "Record a test for each: procedure, sample size and result.",
      "Raise a deficiency where a control failed.",
    ],
    done: "Every test has a result and no deficiency is open.",
    know: ["High and critical deficiencies also raise a blocking review point."],
    next: { to: "/app/audit-pack", label: "Final audit pack" },
  },
  "/app/audit-pack": {
    purpose: "Assembles the finished audit file and records the partner's opinion.",
    before: "Close findings and review points, and approve reconciliations and workpapers.",
    steps: [
      "Click **Build new version**.",
      "Clear each item under **Readiness gate**, then build again.",
      "The partner chooses the opinion, adds a note and enters the UDIN.",
      "Approve, issue, then lock.",
    ],
    done: "The pack is Locked.",
    know: [
      "The gate is a snapshot from when the version was built. Fixing an item does not clear it until you rebuild.",
      "Enter the UDIN before approving. It cannot be added afterwards.",
      "The app never suggests an opinion.",
    ],
  },
  "/app/settings": {
    purpose: "Holds firm details, client defaults, branches and your team.",
    steps: [
      "Admins: set the **Firm email**. Document requests open as Gmail drafts from it.",
      "Fill in **Client contact for document requests**.",
      "Admins: invite teammates and send each one their link yourself.",
    ],
    done: "The firm email, client contact and team are filled in.",
    know: ["An invite link works once and expires after 7 days.", "Changing the rule pack affects new engagements only."],
    table: {
      question: "Which role should I give someone?",
      head: ["Role", "Can do"],
      rows: [
        ["Admin", "Everything, including the team and firm settings"],
        ["Partner", "Everything except the team and firm email; approves engagements and packs"],
        ["Manager", "Reviews work, releases draft statements, manages connector tokens"],
        ["Preparer", "Imports data, runs checks, prepares workpapers"],
        ["Client", "Uploads evidence for the engagements they are added to"],
      ],
    },
  },
};

/** The client's side of the evidence room, the only page a client login has. */
export const CLIENT_GUIDE: Guide = {
  purpose: "Your auditor has asked for some documents.",
  steps: [
    "Open a request marked **requested** to see what is needed.",
    "Click **Upload file** and choose a PDF, image, CSV, Excel or XML file, up to 32 MiB.",
    "Your auditor reviews it. If it is rejected, the review note says what to change.",
    "Upload the corrected file once your auditor marks the request **resubmitted**.",
  ],
  done: "**Yet to be received** reads 0, and you have sent a new file for anything marked **resubmitted**.",
  know: ["Your audit firm can see these files, and so can anyone from your side added to this audit."],
};

export function guideFor(path: string, role?: string | null): Guide | null {
  if (role === "client") return path === "/app/evidence" ? CLIENT_GUIDE : null;
  return GUIDES[path.replace(/\/\d+$/, "/:id")] ?? null;
}

/** Splits "Click **Run**." into plain and bold runs; odd entries are the bold ones. */
export const boldRuns = (text: string): string[] => text.split("**");
