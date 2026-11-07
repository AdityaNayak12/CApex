import { useCallback, useEffect, useState } from "react";
import { createConnectorToken, formatServerTimestamp, listConnectorTokens, revokeConnectorToken, type AuthFetch } from "../audit-api";
import type { ConnectorToken, ConnectorTokenCreated, PlanningRole } from "../types";
import { canManageConnector } from "../permissions";
import { requestErrorMessage } from "../utils";

interface ConnectorSettingsProps {
  baseUrl: string;
  authFetch: AuthFetch;
  role: PlanningRole | null;
}

export const setupSteps = [
  "Download TallyConnector.exe from your administrator.",
  "In TallyPrime press F1 (Help) > Settings > Connectivity, set \"TallyPrime acts as\" to Server or Both, port 9000, restart Tally and open the company.",
  "Run TallyConnector.exe, paste the server URL and a connector token, click Pair.",
  "Pick the Tally company and the client it belongs to, choose the financial year, click Sync.",
];

export default function ConnectorSettings({ baseUrl, authFetch, role }: ConnectorSettingsProps) {
  const [tokens, setTokens] = useState<ConnectorToken[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [creating, setCreating] = useState(false);
  const [revokingId, setRevokingId] = useState<number | null>(null);
  // The plaintext token lives only in this state; it is never stored or logged.
  const [newToken, setNewToken] = useState<ConnectorTokenCreated | null>(null);
  const [copyState, setCopyState] = useState<"idle" | "copied" | "failed">("idle");
  const allowed = canManageConnector(role);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setTokens(await listConnectorTokens(baseUrl, authFetch));
    } catch (err: unknown) {
      setError(requestErrorMessage(err));
      setTokens([]);
    } finally {
      setLoading(false);
    }
  }, [authFetch, baseUrl]);

  useEffect(() => {
    if (allowed) void load();
  }, [allowed, load]);

  if (!allowed) {
    return <div role="status" className="rounded-lg border border-slate-700 bg-slate-900/60 p-4 text-sm text-slate-400">Connector tokens can only be managed by an admin, partner or manager.</div>;
  }

  const submit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!name.trim() || creating || newToken) return;
    setCreating(true);
    setError(null);
    try {
      const created = await createConnectorToken(baseUrl, authFetch, name);
      setNewToken(created);
      setCopyState("idle");
      setName("");
      await load();
    } catch (err: unknown) {
      setError(requestErrorMessage(err));
    } finally {
      setCreating(false);
    }
  };

  const copyToken = async () => {
    if (!newToken) return;
    try {
      await navigator.clipboard.writeText(newToken.token);
      setCopyState("copied");
    } catch {
      setCopyState("failed");
    }
  };

  const revoke = async (token: ConnectorToken) => {
    if (!window.confirm(`Revoke connector token "${token.name}"? Any connector paired with it will stop syncing and must be paired again.`)) return;
    setRevokingId(token.id);
    setError(null);
    try {
      await revokeConnectorToken(baseUrl, authFetch, token.id);
      await load();
    } catch (err: unknown) {
      setError(requestErrorMessage(err));
    } finally {
      setRevokingId(null);
    }
  };

  return <section aria-labelledby="connector-title" className="connector-settings flex flex-col gap-4">
    <div>
      <p className="m-0 text-xs font-bold uppercase tracking-widest text-indigo-300">Tally integration</p>
      <h2 id="connector-title" className="mt-1 mb-0 text-2xl font-bold text-slate-100">Tally connector</h2>
      <p className="mt-1 mb-0 text-sm text-slate-400">Tokens let the TallyConnector desktop app upload data from TallyPrime to this workspace. Each token acts on behalf of the user who created it.</p>
    </div>

    <ol aria-label="Connector setup steps" className="m-0 flex list-decimal flex-col gap-1 rounded-lg border border-slate-700 bg-slate-900/60 py-4 pl-9 pr-4 text-sm text-slate-300">
      {setupSteps.map((step) => <li key={step}>{step}</li>)}
    </ol>

    <form onSubmit={submit} className="flex flex-wrap items-end gap-3 rounded-lg border border-slate-700 bg-slate-900/60 p-4">
      <label className="flex min-w-[16rem] flex-1 flex-col gap-1 text-sm text-slate-300">Token name
        <input
          type="text"
          value={name}
          disabled={newToken !== null}
          maxLength={100}
          placeholder="e.g. Accounts office PC"
          onChange={(event) => setName(event.target.value)}
          className="min-h-11 rounded-md border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100"
        />
      </label>
      <button type="submit" disabled={creating || !name.trim() || newToken !== null} className="min-h-11 rounded-md bg-indigo-600 px-4 py-2 text-sm font-bold text-white hover:bg-indigo-500 disabled:cursor-not-allowed disabled:opacity-60">
        {creating ? "Creating…" : "Create token"}
      </button>
    </form>
    {newToken && <p role="status" className="m-0 -mt-2 text-xs text-slate-400">Copy the token below and click "I have copied it" before creating another one.</p>}

    {newToken && <div role="alert" className="flex flex-col gap-3 rounded-lg border border-amber-700 bg-amber-950/40 p-4 text-sm text-amber-100">
      <p className="m-0 font-bold">Copy this token now. It is shown only once and cannot be retrieved later.</p>
      <p className="m-0 text-amber-200/80">Token for "{newToken.name}"</p>
      <code data-testid="connector-new-token" className="block break-all rounded-md border border-amber-800 bg-slate-950 p-3 font-mono text-xs text-amber-100">{newToken.token}</code>
      <div className="flex flex-wrap items-center gap-3">
        <button type="button" onClick={() => void copyToken()} className="min-h-11 rounded-md border border-amber-600 px-4 py-2 text-sm font-bold text-amber-100 hover:bg-amber-900/40">
          {copyState === "copied" ? "Copied" : "Copy token"}
        </button>
        <button type="button" onClick={() => { setNewToken(null); setCopyState("idle"); }} className="min-h-11 rounded-md bg-indigo-600 px-4 py-2 text-sm font-bold text-white hover:bg-indigo-500">
          I have copied it
        </button>
        {copyState === "failed" && <span role="status" className="text-xs text-rose-300">Copy failed. Select the token and copy it manually.</span>}
      </div>
    </div>}

    {error && <div role="alert" className="rounded-lg border border-rose-800 bg-rose-950/50 p-3 text-sm text-rose-200">{error}<button type="button" className="ml-3 underline" onClick={() => void load()}>Retry</button></div>}

    {loading && tokens.length === 0 ? <div role="status" className="rounded-lg border border-slate-700 bg-slate-900/50 p-6 text-sm text-slate-400">Loading connector tokens…</div> : tokens.length === 0 ? <div className="rounded-lg border border-dashed border-slate-700 p-6 text-sm text-slate-400">No connector tokens yet. Create one to pair a TallyConnector.</div> : <div className="overflow-x-auto rounded-lg border border-slate-700">
      <table className="w-full min-w-[40rem] border-collapse text-left text-sm">
        <caption className="sr-only">Connector tokens</caption>
        <thead className="bg-slate-900 text-xs uppercase tracking-wider text-slate-400">
          <tr>
            <th scope="col" className="px-3 py-2">Name</th>
            <th scope="col" className="px-3 py-2">Prefix</th>
            <th scope="col" className="px-3 py-2">Created</th>
            <th scope="col" className="px-3 py-2">Last used</th>
            <th scope="col" className="px-3 py-2">Status</th>
            <th scope="col" className="px-3 py-2"><span className="sr-only">Actions</span></th>
          </tr>
        </thead>
        <tbody>
          {tokens.map((token) => {
            const revoked = token.revoked_at !== null;
            return <tr key={token.id} className="border-t border-slate-800 text-slate-200">
              <td className="px-3 py-2 font-semibold">{token.name}</td>
              <td className="px-3 py-2 font-mono text-xs">tcn_{token.token_prefix}…</td>
              <td className="px-3 py-2">{formatServerTimestamp(token.created_at)}</td>
              <td className="px-3 py-2">{formatServerTimestamp(token.last_used_at)}</td>
              <td className="px-3 py-2">
                <span className={`rounded-full border px-2.5 py-0.5 text-xs font-semibold ${revoked ? "border-slate-700 bg-slate-900 text-slate-400" : "border-emerald-800/60 bg-emerald-950 text-emerald-300"}`}>{revoked ? "Revoked" : "Active"}</span>
              </td>
              <td className="px-3 py-2 text-right">
                {!revoked && <button type="button" disabled={revokingId === token.id} onClick={() => void revoke(token)} className="min-h-11 rounded-md border border-rose-800 px-3 py-1.5 text-xs font-bold text-rose-300 hover:bg-rose-950/50 disabled:cursor-wait disabled:opacity-60">
                  {revokingId === token.id ? "Revoking…" : "Revoke"}
                </button>}
              </td>
            </tr>;
          })}
        </tbody>
      </table>
    </div>}
  </section>;
}
