import { useCallback, useEffect, useState } from "react";
import { createConnectorToken, formatServerTimestamp, listConnectorTokens, revokeConnectorToken, type AuthFetch } from "../audit-api";
import type { ConnectorToken, ConnectorTokenCreated, PlanningRole } from "../types";
import { canManageConnector } from "../permissions";
import { requestErrorMessage } from "../utils";
import { Card, Empty, Td, Th } from "./ui/bits";
import { cn } from "@/lib/utils";

interface ConnectorSettingsProps {
  baseUrl: string;
  authFetch: AuthFetch;
  role: PlanningRole | null;
}

const fieldCls = "mt-1 w-full rounded-md border bg-background px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-teal/50";
const primaryBtn = "rounded-md bg-teal px-3 py-2 text-sm font-semibold text-ink-900 hover:bg-teal/90 disabled:opacity-50";
const quietBtn = "rounded-md border px-2.5 py-1 text-[12px] hover:bg-elevated disabled:opacity-50";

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
    return <div role="status" className="rounded-md border p-4 text-[13px] text-muted-foreground">Connector tokens can only be managed by an admin, partner or manager.</div>;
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

  return <Card title="Tally connector">
    <p className="text-[12px] text-muted-foreground">Tokens let the TallyConnector desktop app upload data from TallyPrime to this workspace. Each token acts on behalf of the user who created it.</p>

    <ol aria-label="Connector setup steps" className="mt-3 list-decimal space-y-1 rounded-md border p-3 pl-8 text-[13px]">
      {setupSteps.map((step) => <li key={step}>{step}</li>)}
    </ol>

    <form onSubmit={submit} className="mt-3 grid gap-3 md:grid-cols-[1fr_auto] md:items-end">
      <label className="text-[12px]">
        <span className="caps">Token name</span>
        <input
          type="text"
          value={name}
          disabled={newToken !== null}
          maxLength={100}
          placeholder="e.g. Accounts office PC"
          onChange={(event) => setName(event.target.value)}
          className={fieldCls}
        />
      </label>
      <button type="submit" disabled={creating || !name.trim() || newToken !== null} className={primaryBtn}>
        {creating ? "Creating…" : "Create token"}
      </button>
    </form>
    {newToken && <p role="status" className="mt-1 text-[11px] text-muted-foreground">Copy the token below and click "I have copied it" before creating another one.</p>}

    {newToken && <div role="alert" className="mt-3 space-y-2 rounded-md border border-amber-600/60 bg-amber-500/10 p-3 text-[13px]">
      <div className="font-semibold">Copy this token now. It is shown only once and cannot be retrieved later.</div>
      <div className="text-[12px] text-muted-foreground">Token for "{newToken.name}"</div>
      <code data-testid="connector-new-token" className="mono block break-all rounded border bg-background p-2 text-[12px]">{newToken.token}</code>
      <div className="flex flex-wrap items-center gap-2">
        <button type="button" onClick={() => void copyToken()} className={quietBtn}>
          {copyState === "copied" ? "Copied" : "Copy token"}
        </button>
        <button type="button" onClick={() => { setNewToken(null); setCopyState("idle"); }} className={quietBtn}>
          I have copied it
        </button>
        {copyState === "failed" && <span role="status" className="text-[11px] text-rose-400">Copy failed. Select the token and copy it manually.</span>}
      </div>
    </div>}

    {error && <div role="alert" className="mt-3 rounded-md border border-rose-700/60 bg-rose-500/10 p-3 text-[13px]">{error}<button type="button" className="ml-3 underline" onClick={() => void load()}>Retry</button></div>}

    <div className="mt-4">
      {loading && tokens.length === 0 ? <div role="status" className="text-[13px] text-muted-foreground">Loading connector tokens…</div> : tokens.length === 0 ? <Empty text="No connector tokens yet. Create one to pair a TallyConnector." /> : <div className="overflow-x-auto rounded-md border">
        <table className="w-full min-w-[40rem] border-collapse">
          <caption className="sr-only">Connector tokens</caption>
          <thead>
            <tr>
              <Th>Name</Th>
              <Th>Prefix</Th>
              <Th>Created</Th>
              <Th>Last used</Th>
              <Th>Status</Th>
              <Th right><span className="sr-only">Actions</span></Th>
            </tr>
          </thead>
          <tbody>
            {tokens.map((token) => {
              const revoked = token.revoked_at !== null;
              return <tr key={token.id} className="border-t">
                <Td className="font-medium">{token.name}</Td>
                <Td mono className="text-[12px]">tcn_{token.token_prefix}…</Td>
                <Td>{formatServerTimestamp(token.created_at)}</Td>
                <Td>{formatServerTimestamp(token.last_used_at)}</Td>
                <Td>
                  <span className={cn("rounded-full border px-2 py-0.5 text-[11px] font-semibold", revoked ? "text-muted-foreground" : "border-emerald-600/50 text-emerald-400")}>{revoked ? "Revoked" : "Active"}</span>
                </Td>
                <Td right>
                  {!revoked && <button type="button" disabled={revokingId === token.id} onClick={() => void revoke(token)} className={quietBtn}>
                    {revokingId === token.id ? "Revoking…" : "Revoke"}
                  </button>}
                </Td>
              </tr>;
            })}
          </tbody>
        </table>
      </div>}
    </div>
  </Card>;
}
