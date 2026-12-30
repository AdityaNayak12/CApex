import { useRef, useState } from "react";
import { Link } from "wouter";
import { compareClientTrialBalance } from "../audit-api";
import type { ClientTbComparison, ClientTbLine } from "../audit-api";
import { useSession } from "./session";
import { useToast } from "./toast";
import { LoadingScreen } from "./LoadingScreen";
import { Card, Pill, Td, Th } from "./ui/bits";
import { BASE_URL, requestErrorMessage } from "../utils";
import { inr } from "../lib/format";

const STATUS_LABEL: Record<ClientTbLine["status"], string> = {
  agrees: "Agrees",
  differs: "Differs",
  missing_in_client_tb: "Not in client's TB",
  missing_in_books: "No balance in books",
  not_in_books: "Not a ledger in the books",
};

const money = (value: number | null) => (value === null ? "—" : inr(value));

// Agree the client's closing trial balance to the books, ledger by ledger. Differences become findings server-side.
export default function ClientTrialBalanceCheck({ engagementId, canWrite }: { engagementId: number; canWrite: boolean }) {
  const { authFetch } = useSession();
  const { toast } = useToast();
  const inputRef = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<ClientTbComparison | null>(null);

  const upload = (file: File) => {
    setBusy(true);
    compareClientTrialBalance(BASE_URL, authFetch, engagementId, file)
      .then((report) => {
        setResult(report);
        toast("Trial balance compared", report.finding_count ? `${report.finding_count} difference${report.finding_count === 1 ? "" : "s"} raised as findings.` : "Every ledger agrees to the books.", "info");
      })
      .catch((err: unknown) => toast("Could not compare the trial balance", requestErrorMessage(err), "info"))
      .finally(() => setBusy(false));
  };

  const issues = result ? result.lines.filter((line) => line.status !== "agrees") : [];
  const agreed = result?.counts.agrees ?? 0;

  return (
    <Card
      className="@5xl:col-span-2"
      title="Client trial balance vs books"
      pad={false}
      action={
        canWrite && (
          <>
            <button type="button" disabled={busy} onClick={() => inputRef.current?.click()} className="rounded-md border px-2.5 py-1 text-[12px] hover:bg-elevated disabled:opacity-50">
              {busy ? "Comparing…" : result ? "Upload another" : "Upload client's TB (.xlsx)"}
            </button>
            <input
              ref={inputRef}
              type="file"
              accept=".xlsx"
              className="hidden"
              onChange={(e) => {
                const f = e.target.files?.[0];
                e.target.value = "";
                if (f && /\.xlsx$/i.test(f.name)) upload(f);
                else if (f) toast("Unsupported file", "Upload the trial balance as an .xlsx file.", "info");
              }}
            />
          </>
        )
      }
    >
      <LoadingScreen title={busy ? "Comparing the trial balance with the books…" : null} />
      {!result ? (
        <div className="px-4 py-3 text-[12px] text-muted-foreground">
          Upload the closing trial balance the client gave you (Tally, Busy or Zoho export). Each ledger is matched by code or name and its closing balance agreed to the books; differences of more than ₹1 are raised as findings.
        </div>
      ) : (
        <>
          <div className="flex flex-wrap items-center gap-3 border-b px-4 py-2 text-[12px] text-muted-foreground">
            <span className="font-medium text-foreground">{result.filename}</span>
            <span>{agreed} agree</span>
            <span>{issues.length} to look at</span>
            {result.finding_count > 0 && (
              <Link to="/app/findings" className="text-teal hover:underline">
                {result.finding_count} finding{result.finding_count === 1 ? "" : "s"} raised
              </Link>
            )}
          </div>
          {issues.length === 0 ? (
            <div className="px-4 py-3 text-[12px] text-muted-foreground">Every ledger in the client's trial balance agrees to the books.</div>
          ) : (
            <table className="w-full text-[13px]">
              <thead>
                <tr>
                  <Th>Ledger</Th>
                  <Th right>Client's TB</Th>
                  <Th right>Books</Th>
                  <Th right>Difference</Th>
                  <Th>Result</Th>
                </tr>
              </thead>
              <tbody>
                {issues.map((line) => (
                  <tr key={`${line.ledger_account_id ?? "row"}-${line.row_number ?? line.name}`} className="border-b last:border-0">
                    <Td>{line.name}</Td>
                    <Td right mono>{money(line.client_closing)}</Td>
                    <Td right mono>{money(line.books_closing)}</Td>
                    <Td right mono>{money(line.difference)}</Td>
                    <Td>
                      <Pill state={line.status === "not_in_books" ? "neutral" : "warn"}>{STATUS_LABEL[line.status]}</Pill>
                    </Td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </>
      )}
    </Card>
  );
}
