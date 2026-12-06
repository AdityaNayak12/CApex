import { useEffect, useState } from "react";
import { Link, useLocation } from "wouter";
import { AuthLayout } from "../components/AuthScreen";
import PasswordInput from "../components/ui/PasswordInput";
import { useSession } from "../components/session";
import { acceptInvite, inspectInvite, verifyEmail } from "../audit-api";
import { readInviteToken } from "../lib/live/team";
import type { InviteInfo } from "../types";
import { BASE_URL, requestErrorMessage, responseError } from "../utils";

const inputClass = "mt-1 w-full rounded-md border bg-background px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-teal/50";

export default function InvitePage() {
  const { login } = useSession();
  const [, navigate] = useLocation();
  // Read once, then drop the token from the address bar and history.
  const [token] = useState(() => readInviteToken(window.location.search));
  const [info, setInfo] = useState<InviteInfo | null>(null);
  const [loadError, setLoadError] = useState<string | null>(token ? null : "This link is missing its token. Ask your administrator for a new one.");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [formError, setFormError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (!token) return;
    window.history.replaceState(null, "", "/invite");
    let live = true;
    void (async () => {
      try {
        const res = await inspectInvite(BASE_URL, token);
        if (!res.ok) throw await responseError(res, "This link could not be checked");
        const body = (await res.json()) as InviteInfo;
        if (live) setInfo(body);
      } catch (err: unknown) {
        if (live) setLoadError(requestErrorMessage(err));
      }
    })();
    return () => {
      live = false;
    };
  }, [token]);

  const submit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!token) return;
    setFormError(null);
    if (password.length < 12) return setFormError("Password must be at least 12 characters");
    if (password !== confirm) return setFormError("Passwords do not match");
    setSubmitting(true);
    try {
      const res = await acceptInvite(BASE_URL, token, password);
      if (!res.ok) throw await responseError(res, "Could not complete the link");
      const data = await res.json();
      login(data.access_token, { email: data.email, organization_name: data.organization_name, role: data.role });
      navigate("/");
    } catch (err: unknown) {
      setFormError(requestErrorMessage(err));
    } finally {
      setSubmitting(false);
    }
  };

  const confirmEmail = async () => {
    if (!token) return;
    setFormError(null);
    setSubmitting(true);
    try {
      const res = await verifyEmail(BASE_URL, token);
      if (!res.ok) throw await responseError(res, "Could not confirm your email");
      const data = await res.json();
      login(data.access_token, { email: data.email, organization_name: data.organization_name, role: data.role });
      navigate("/");
    } catch (err: unknown) {
      setFormError(requestErrorMessage(err));
    } finally {
      setSubmitting(false);
    }
  };

  const isReset = info?.kind === "password_reset";
  const isVerification = info?.kind === "email_verification";
  return (
    <AuthLayout>
      <div className="caps mb-1">{isVerification ? "Email confirmation" : isReset ? "Password reset" : "Invitation"}</div>
      {loadError ? (
        <>
          <h2 className="text-xl font-bold">Link unavailable</h2>
          <p role="alert" className="mt-2 text-sm text-muted-foreground">
            {loadError}
          </p>
          <Link to="/" className="mt-4 inline-block text-sm font-semibold text-teal hover:underline">
            Go to sign in
          </Link>
        </>
      ) : !info ? (
        <p role="status" className="text-sm text-muted-foreground">
          Checking your link…
        </p>
      ) : isVerification ? (
        <>
          <h2 className="text-xl font-bold">Confirm your email</h2>
          <p className="mt-1 text-sm text-muted-foreground">
            Confirm {info.email} to finish setting up {info.organization_name}. If you did not sign up, close this page.
          </p>
          {formError && (
            <p role="alert" className="mt-3 text-sm text-rose-400">
              {formError}
            </p>
          )}
          <button
            type="button"
            onClick={() => void confirmEmail()}
            disabled={submitting}
            className="mt-5 flex w-full items-center justify-center rounded-md bg-teal px-4 py-2.5 text-sm font-semibold text-ink-900 hover:bg-teal/90 disabled:opacity-60"
          >
            {submitting ? "Confirming…" : "Confirm email and sign in"}
          </button>
        </>
      ) : (
        <>
          <h2 className="text-xl font-bold">{isReset ? "Choose a new password" : `Join ${info.organization_name}`}</h2>
          <p className="mt-1 text-sm text-muted-foreground">
            {isReset ? (
              <>Set a new password for {info.email}.</>
            ) : (
              <>
                You were invited as <span className="font-semibold capitalize">{info.role}</span> with {info.email}. Choose a password to finish, or sign in with Google using
                this address on the{" "}
                <Link to="/" className="font-semibold text-teal hover:underline">
                  sign-in page
                </Link>
                .
              </>
            )}
          </p>
          <form onSubmit={submit} className="mt-5" aria-busy={submitting}>
            <label htmlFor="invite-email" className="caps block">
              Email
            </label>
            <input id="invite-email" type="email" value={info.email} readOnly autoComplete="username" className={`${inputClass} opacity-70`} />
            <label htmlFor="invite-password" className="caps mt-4 block">
              {isReset ? "New password" : "Password"}
            </label>
            <PasswordInput
              id="invite-password"
              required
              minLength={12}
              autoComplete="new-password"
              aria-describedby="invite-password-hint"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className={inputClass}
            />
            <p id="invite-password-hint" className="mt-1 text-[11px] text-muted-foreground">
              At least 12 characters.
            </p>
            <label htmlFor="invite-confirm" className="caps mt-4 block">
              Confirm password
            </label>
            <PasswordInput id="invite-confirm" required autoComplete="new-password" value={confirm} onChange={(e) => setConfirm(e.target.value)} className={inputClass} />
            {formError && (
              <p role="alert" className="mt-3 text-sm text-rose-400">
                {formError}
              </p>
            )}
            <button
              type="submit"
              disabled={submitting}
              className="mt-5 flex w-full items-center justify-center rounded-md bg-teal px-4 py-2.5 text-sm font-semibold text-ink-900 hover:bg-teal/90 disabled:opacity-60"
            >
              {submitting ? "Saving…" : isReset ? "Set password and sign in" : "Create account and sign in"}
            </button>
          </form>
        </>
      )}
    </AuthLayout>
  );
}
