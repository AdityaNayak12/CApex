import { useState } from "react";
import { closeMyAccount, exportMyData, type AuthFetch } from "../audit-api";
import { saveBlob } from "../lib/download";
import { requestErrorMessage } from "../utils";
import { Card } from "./ui/bits";

const quietBtn = "rounded-md border px-3 py-1.5 text-[12px] hover:bg-elevated disabled:opacity-50";

/** Self-service privacy: download your personal data, or close your account. */
export default function YourData({ baseUrl, authFetch, email, onClosed }: { baseUrl: string; authFetch: AuthFetch; email: string; onClosed: () => void }) {
  const [busy, setBusy] = useState<"export" | "close" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [confirming, setConfirming] = useState(false);
  const [typed, setTyped] = useState("");

  const download = async () => {
    setBusy("export");
    setError(null);
    try {
      saveBlob(await exportMyData(baseUrl, authFetch), "capex-my-data.json");
    } catch (err: unknown) {
      setError(requestErrorMessage(err));
    } finally {
      setBusy(null);
    }
  };

  const close = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setBusy("close");
    setError(null);
    try {
      await closeMyAccount(baseUrl, authFetch, typed);
      onClosed();
    } catch (err: unknown) {
      setError(requestErrorMessage(err));
      setBusy(null);
    }
  };

  const matches = typed.trim().toLowerCase() === email.toLowerCase();
  return (
    <Card title="Your data">
      <p className="text-[12px] text-muted-foreground">Download what CAPEX holds about you: your account and a log of your actions. Client and engagement records belong to your firm.</p>
      <button type="button" onClick={() => void download()} disabled={busy !== null} className={`${quietBtn} mt-3`}>
        {busy === "export" ? "Preparing…" : "Download my data"}
      </button>

      <div className="mt-5 border-t pt-4">
        <div className="text-[13px] font-semibold">Close my account</div>
        <p className="mt-1 text-[12px] text-muted-foreground">
          You are signed out everywhere and can no longer sign in. Your email stays on audit records you worked on, because firms must keep their audit files.
        </p>
        {!confirming ? (
          <button type="button" onClick={() => setConfirming(true)} disabled={busy !== null} className={`${quietBtn} mt-3 border-rose-700/60 text-rose-400`}>
            Close my account…
          </button>
        ) : (
          <form onSubmit={(e) => void close(e)} className="mt-3 space-y-2">
            <label htmlFor="close-confirm" className="block text-[12px]">
              Type <span className="font-semibold">{email}</span> to confirm
            </label>
            <input
              id="close-confirm"
              type="email"
              autoComplete="off"
              value={typed}
              onChange={(e) => setTyped(e.target.value)}
              className="w-full rounded-md border bg-background px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-rose-500/50"
            />
            <div className="flex gap-2">
              <button type="submit" disabled={!matches || busy !== null} className="rounded-md bg-rose-600 px-3 py-1.5 text-[12px] font-semibold text-white hover:bg-rose-600/90 disabled:opacity-50">
                {busy === "close" ? "Closing…" : "Close my account"}
              </button>
              <button type="button" onClick={() => { setConfirming(false); setTyped(""); }} className={quietBtn}>
                Cancel
              </button>
            </div>
          </form>
        )}
      </div>

      {error && (
        <p role="alert" className="mt-3 text-[13px] text-rose-400">
          {error}
        </p>
      )}
    </Card>
  );
}
