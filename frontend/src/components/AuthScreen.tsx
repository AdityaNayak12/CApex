import React, { useState, useEffect, useCallback } from "react";
import { ArrowRight, Lock, Moon, Sun } from "lucide-react";
import type { AuthUser } from "../types";
import { requestPasswordReset, resendVerification } from "../audit-api";
import { requestErrorMessage, responseError } from "../utils";
import PasswordInput from "./ui/PasswordInput";
import { useTheme } from "./theme";

declare global {
  interface Window {
    google?: any;
  }
}

let googleGisInitialized = false;
let googleCredentialResponse: ((response: any) => void) | null = null;

// CAPEX login chrome; the card is passed in as children.
export function AuthLayout({ children }: { children: React.ReactNode }) {
  const { theme, toggle } = useTheme();
  return (
    <div className="grid min-h-screen lg:grid-cols-[1.1fr_1fr]">
      <div className="relative hidden flex-col justify-between overflow-hidden bg-ink-900 p-10 text-mist lg:flex">
        <div className="grid-bg absolute inset-0 opacity-40" />
        <div className="absolute -right-32 -top-32 size-[520px] rounded-full bg-teal/20 blur-3xl" />
        <div className="relative flex items-center gap-3">
          <img src="/images/logo-light.png" alt="CAPEX" className="size-9" />
          <div>
            <div className="text-lg font-extrabold tracking-tight">CAPEX</div>
            <div className="caps text-mist/60">CA at apex</div>
          </div>
        </div>
        <div className="relative max-w-lg">
          <h1 className="text-4xl font-extrabold leading-[1.1] tracking-tight">
            The audit does itself.
            <br />
            <span className="text-teal">The CA still decides.</span>
          </h1>
          <p className="mt-5 text-[15px] leading-relaxed text-mist/70">
            Rule-based ledger scrutiny, evidence-linked workpapers, reconciliations and partner-controlled audit packs. From Tally file to signed pack, in one
            organisation-scoped workspace.
          </p>
        </div>
        <div className="relative flex items-center justify-between text-[11px] text-mist/50">
          <span>© 2026 CAPEX</span>
        </div>
      </div>

      <div className="flex flex-col items-center justify-center p-8">
        <div className="mb-6 flex w-full max-w-sm items-center justify-between lg:hidden">
          <img src={theme === "dark" ? "/images/logo-light.png" : "/images/logo-dark.png"} alt="" className="size-8" />
        </div>
        <div className="card rise w-full max-w-sm p-7">{children}</div>
        <button onClick={toggle} className="mt-6 flex items-center gap-2 rounded-md border px-3 py-1.5 text-[12px] text-muted-foreground hover:bg-elevated">
          {theme === "dark" ? <Sun className="size-3.5" /> : <Moon className="size-3.5" />} Switch to {theme === "dark" ? "light" : "dark"} theme
        </button>
      </div>
    </div>
  );
}

type GoogleInvite = { id: number; role: string; organization_name: string };

const inputClass = "mt-1 w-full rounded-md border bg-background px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-teal/50";

function AuthError({ message }: { message: string | null }) {
  if (!message) return null;
  return (
    <div role="alert" aria-live="assertive" className="mt-4 rounded-md border border-critical/30 bg-critical/10 p-3 text-[12px]">
      {message}
    </div>
  );
}

export default function AuthScreen({
  baseUrl,
  onSuccess,
}: {
  baseUrl: string;
  onSuccess: (token: string, user: AuthUser) => void;
}) {
  const [mode, setMode] = useState<"login" | "register" | "forgot" | "verify">("login");
  const [resetSent, setResetSent] = useState(false);
  const [resent, setResent] = useState(false);
  const [organizationName, setOrganizationName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [authError, setAuthError] = useState<string | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);

  // Pending Google Registration state (when 422 requires organization_name)
  const [pendingGoogleToken, setPendingGoogleToken] = useState<string | null>(null);
  const [googleOrgNamePrompt, setGoogleOrgNamePrompt] = useState("");
  // Firms that invited this address (409): the person picks one or sets up their own.
  const [googleInvites, setGoogleInvites] = useState<GoogleInvite[]>([]);

  const googleClientId = import.meta.env.VITE_GOOGLE_CLIENT_ID || "";

  const handleGoogleCredentialResponse = useCallback(async (response: any) => {
    if (!response?.credential) return;
    setAuthError(null);
    setIsSubmitting(true);
    const idToken = response.credential;

    try {
      const res = await fetch(`${baseUrl}/auth/google`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          id_token: idToken,
        }),
      });

      if (res.status === 422) {
        // New Google account requires an Organization Name
        setGoogleInvites([]);
        setPendingGoogleToken(idToken);
        setAuthError(null);
        setIsSubmitting(false);
        return;
      }

      if (res.status === 409) {
        const { invites } = await res.clone().json();
        if (invites?.length) {
          setGoogleInvites(invites);
          setPendingGoogleToken(idToken);
          return;
        }
      }

      if (!res.ok) {
        throw await responseError(res, "Google authentication failed");
      }

      const data = await res.json();
      onSuccess(data.access_token, {
        email: data.email,
        organization_name: data.organization_name,
        role: data.role,
      });
    } catch (err: unknown) {
      setAuthError(requestErrorMessage(err));
    } finally {
      setIsSubmitting(false);
    }
  }, [baseUrl, onSuccess]);

  useEffect(() => {
    googleCredentialResponse = handleGoogleCredentialResponse;
    return () => {
      if (googleCredentialResponse === handleGoogleCredentialResponse) {
        googleCredentialResponse = null;
      }
    };
  }, [handleGoogleCredentialResponse]);

  const finishGoogleSignUp = async (choice: { organization_name: string } | { invite_id: number }) => {
    if (!pendingGoogleToken) return;

    setAuthError(null);
    setIsSubmitting(true);

    try {
      const res = await fetch(`${baseUrl}/auth/google`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          id_token: pendingGoogleToken,
          ...choice,
        }),
      });

      if (!res.ok) {
        throw await responseError(res, "Google registration failed");
      }

      const data = await res.json();
      setPendingGoogleToken(null);
      onSuccess(data.access_token, {
        email: data.email,
        organization_name: data.organization_name,
        role: data.role,
      });
    } catch (err: unknown) {
      setAuthError(requestErrorMessage(err));
    } finally {
      setIsSubmitting(false);
    }
  };

  useEffect(() => {
    const initializeGoogle = () => {
      if (!googleClientId || googleGisInitialized || !window.google?.accounts?.id) return;

      try {
        window.google.accounts.id.initialize({
          client_id: googleClientId,
          callback: (response: any) => googleCredentialResponse?.(response),
        });
        googleGisInitialized = true;
      } catch (e) {
        console.error("GIS initialization error:", e);
      }
    };

    const googleScript = document.querySelector<HTMLScriptElement>('script[src="https://accounts.google.com/gsi/client"]');
    initializeGoogle();
    googleScript?.addEventListener("load", initializeGoogle);
    window.addEventListener("load", initializeGoogle);
    return () => {
      googleScript?.removeEventListener("load", initializeGoogle);
      window.removeEventListener("load", initializeGoogle);
    };
  }, [googleClientId]);

  useEffect(() => {
    const renderGoogleButton = () => {
      if (!googleClientId || pendingGoogleToken || !googleGisInitialized || !window.google?.accounts?.id) return;

      const btnContainer = document.getElementById("google-signin-btn");
      if (btnContainer) {
        btnContainer.innerHTML = "";
        window.google.accounts.id.renderButton(btnContainer, {
          theme: "outline",
          size: "large",
          width: Math.min(380, Math.max(240, btnContainer.clientWidth || 380)),
          text: mode === "login" ? "signin_with" : "signup_with",
          shape: "rectangular",
        });
      }
    };

    const googleScript = document.querySelector<HTMLScriptElement>('script[src="https://accounts.google.com/gsi/client"]');
    renderGoogleButton();
    googleScript?.addEventListener("load", renderGoogleButton);
    window.addEventListener("load", renderGoogleButton);
    return () => {
      googleScript?.removeEventListener("load", renderGoogleButton);
      window.removeEventListener("load", renderGoogleButton);
    };
  }, [googleClientId, mode, pendingGoogleToken]);

  const handleLoginSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setAuthError(null);
    setIsSubmitting(true);

    try {
      const res = await fetch(`${baseUrl}/auth/login`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email: email.trim(), password }),
      });

      if (res.status === 401) {
        throw await responseError(res, "Invalid credentials");
      }
      if (res.status === 403) {
        // Right password, address not confirmed yet.
        showMode("verify");
        return;
      }

      if (!res.ok) {
        throw await responseError(res, "Login failed");
      }

      const data = await res.json();
      onSuccess(data.access_token, {
        email: data.email,
        organization_name: data.organization_name,
        role: data.role,
      });
    } catch (err: unknown) {
      setAuthError(requestErrorMessage(err));
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleForgotSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setAuthError(null);
    setIsSubmitting(true);
    try {
      const res = await requestPasswordReset(baseUrl, email);
      if (!res.ok) throw await responseError(res, "Could not send the reset link");
      setResetSent(true);
    } catch (err: unknown) {
      setAuthError(requestErrorMessage(err));
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleResend = async () => {
    setAuthError(null);
    setIsSubmitting(true);
    try {
      const res = await resendVerification(baseUrl, email);
      if (!res.ok) throw await responseError(res, "Could not send a new link");
      setResent(true);
    } catch (err: unknown) {
      setAuthError(requestErrorMessage(err));
    } finally {
      setIsSubmitting(false);
    }
  };

  const showMode = (next: "login" | "register" | "forgot" | "verify") => {
    setMode(next);
    setAuthError(null);
    setResetSent(false);
    setResent(false);
  };

  const handleRegisterSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setAuthError(null);

    if (password.length < 12) {
      setAuthError("Password must be at least 12 characters");
      return;
    }
    if (password !== confirmPassword) {
      setAuthError("Passwords do not match");
      return;
    }

    setIsSubmitting(true);

    try {
      const res = await fetch(`${baseUrl}/auth/register`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          organization_name: organizationName.trim(),
          email: email.trim(),
          password,
        }),
      });

      if (!res.ok) {
        throw await responseError(res, "Registration failed");
      }
      // No session yet: the account works once the emailed link is opened.
      setPassword("");
      setConfirmPassword("");
      showMode("verify");
    } catch (err: unknown) {
      setAuthError(requestErrorMessage(err));
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleGoogleOrgSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (googleOrgNamePrompt.trim()) void finishGoogleSignUp({ organization_name: googleOrgNamePrompt.trim() });
  };

  // If new Google account needs Organization Name, render prompt view
  if (pendingGoogleToken) {
    return (
      <AuthLayout>
        <div className="caps mb-1">Google sign-in</div>
        <h2 className="text-xl font-bold">{googleInvites.length ? "Which firm are you joining?" : "Complete Google registration"}</h2>
        <p className="mt-1 text-sm text-muted-foreground">
          {googleInvites.length
            ? "Join only a firm you know: its team can see the work you do there."
            : "One last detail to set up your organisation workspace."}
        </p>
        <AuthError message={authError} />
        {googleInvites.map((invite) => (
          <button
            key={invite.id}
            type="button"
            disabled={isSubmitting}
            onClick={() => void finishGoogleSignUp({ invite_id: invite.id })}
            className="mt-4 w-full break-words rounded-md border bg-card px-4 py-2.5 text-left text-sm font-medium hover:bg-elevated disabled:opacity-60"
          >
            Join {invite.organization_name} as {invite.role}
          </button>
        ))}
        {googleInvites.length > 0 && <p className="mt-6 text-sm text-muted-foreground">Or set up your own firm instead:</p>}
        <form onSubmit={handleGoogleOrgSubmit} aria-busy={isSubmitting}>
          <label htmlFor="google-organization-name" className="caps mt-6 block">
            CA firm / organisation name
          </label>
          <input
            id="google-organization-name"
            name="organization"
            type="text"
            required
            autoComplete="organization"
            value={googleOrgNamePrompt}
            onChange={(e) => setGoogleOrgNamePrompt(e.target.value)}
            placeholder="e.g. Shah & Mehta Chartered Accountants"
            className={inputClass}
          />
          <div className="mt-5 grid grid-cols-2 gap-3">
            <button
              type="button"
              onClick={() => setPendingGoogleToken(null)}
              className="flex w-full items-center justify-center gap-2 rounded-md border bg-card px-4 py-2.5 text-sm font-medium hover:bg-elevated"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={isSubmitting}
              className="flex w-full items-center justify-center gap-2 rounded-md bg-teal px-4 py-2.5 text-sm font-semibold text-ink-900 hover:bg-teal/90 disabled:opacity-60"
            >
              {isSubmitting ? "Completing…" : "Complete"}
            </button>
          </div>
        </form>
      </AuthLayout>
    );
  }

  if (mode === "verify") {
    return (
      <AuthLayout>
        <div className="caps mb-1">Confirm your email</div>
        <h2 className="text-xl font-bold">Check your inbox</h2>
        <p role="status" className="mt-2 text-sm text-muted-foreground">
          We sent a confirmation link to {email.trim()}. Open it to finish signing up. It works once and expires in 24 hours.
        </p>
        <AuthError message={authError} />
        {resent && (
          <p role="status" className="mt-3 text-sm text-muted-foreground">
            If {email.trim()} still needs confirming, a new link is on its way.
          </p>
        )}
        <button
          type="button"
          onClick={() => void handleResend()}
          disabled={isSubmitting}
          className="mt-5 flex w-full items-center justify-center gap-2 rounded-md border bg-card px-4 py-2.5 text-sm font-medium hover:bg-elevated disabled:opacity-60"
        >
          {isSubmitting ? "Sending…" : "Send a new link"}
        </button>
        <button type="button" onClick={() => showMode("login")} className="mt-4 text-[12px] text-teal hover:underline">
          Back to sign in
        </button>
      </AuthLayout>
    );
  }

  if (mode === "forgot") {
    return (
      <AuthLayout>
        <div className="caps mb-1">Password reset</div>
        <h2 className="text-xl font-bold">Forgot your password?</h2>
        {resetSent ? (
          <p role="status" className="mt-2 text-sm text-muted-foreground">
            If {email.trim()} has an account, a reset link is on its way. It works once and expires in 24 hours.
          </p>
        ) : (
          <>
            <p className="mt-1 text-sm text-muted-foreground">Enter your work email and we will send you a link to choose a new password.</p>
            <AuthError message={authError} />
            <form onSubmit={handleForgotSubmit} aria-busy={isSubmitting}>
              <label htmlFor="forgot-email" className="caps mt-6 block">
                Work email
              </label>
              <input
                id="forgot-email"
                name="email"
                type="email"
                required
                autoComplete="email"
                autoCapitalize="none"
                spellCheck={false}
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="auditor@cafirm.com"
                className={inputClass}
              />
              <button
                type="submit"
                disabled={isSubmitting}
                className="mt-5 flex w-full items-center justify-center gap-2 rounded-md bg-teal px-4 py-2.5 text-sm font-semibold text-ink-900 hover:bg-teal/90 disabled:opacity-60"
              >
                {isSubmitting ? "Sending…" : "Send reset link"}
              </button>
            </form>
          </>
        )}
        <button type="button" onClick={() => showMode("login")} className="mt-4 text-[12px] text-teal hover:underline">
          Back to sign in
        </button>
      </AuthLayout>
    );
  }

  return (
    <AuthLayout>
      <div className="caps mb-1">{mode === "login" ? "Sign in" : "Register"}</div>
      <h2 className="text-xl font-bold">{mode === "login" ? "Welcome back" : "Register your CA firm"}</h2>
      <p className="mt-1 text-sm text-muted-foreground">
        {mode === "login"
          ? "Access is organisation-scoped. You will only see your firm's entities."
          : "Set up an organisation workspace to start analysing Tally exports."}
      </p>
      <AuthError message={authError} />

      {googleClientId ? (
        <div id="google-signin-btn" className="mt-6 flex min-h-[44px] w-full justify-center" />
      ) : (
        <button
          type="button"
          disabled
          title="Set VITE_GOOGLE_CLIENT_ID in frontend/.env to enable Google login."
          className="mt-6 flex w-full items-center justify-center gap-2 rounded-md border bg-card px-4 py-2.5 text-sm font-medium opacity-60"
        >
          <svg className="size-4" viewBox="0 0 24 24">
            <path fill="#EA4335" d="M12 10.2v3.9h5.5c-.2 1.3-1.6 3.8-5.5 3.8-3.3 0-6-2.7-6-6.1s2.7-6.1 6-6.1c1.9 0 3.1.8 3.8 1.5l2.6-2.5C16.8 3.1 14.6 2 12 2 6.5 2 2 6.5 2 12s4.5 10 10 10c5.8 0 9.6-4.1 9.6-9.8 0-.7-.1-1.2-.2-1.7H12z" />
          </svg>
          Continue with Google
        </button>
      )}
      <div className="my-5 flex items-center gap-3 text-[11px] text-muted-foreground">
        <div className="h-px flex-1 bg-border" /> or with email <div className="h-px flex-1 bg-border" />
      </div>

      <form onSubmit={mode === "login" ? handleLoginSubmit : handleRegisterSubmit} aria-busy={isSubmitting}>
        {mode === "register" && (
          <>
            <label htmlFor="organization-name" className="caps">
              Firm / organisation name
            </label>
            <input
              id="organization-name"
              name="organization"
              type="text"
              required
              autoComplete="organization"
              value={organizationName}
              onChange={(e) => setOrganizationName(e.target.value)}
              placeholder="e.g. Acme & Co. Chartered Accountants"
              className={inputClass}
            />
          </>
        )}
        <label htmlFor="email-address" className={mode === "register" ? "caps mt-4 block" : "caps"}>
          Work email
        </label>
        <input
          id="email-address"
          name="email"
          type="email"
          required
          autoComplete="email"
          autoCapitalize="none"
          spellCheck={false}
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          placeholder="auditor@cafirm.com"
          className={inputClass}
        />
        <div className="mt-4 flex items-baseline justify-between">
          <label htmlFor="password" className="caps">
            Password
          </label>
          {mode === "login" && (
            <button type="button" onClick={() => showMode("forgot")} className="text-[12px] text-teal hover:underline">
              Forgot password?
            </button>
          )}
        </div>
        <PasswordInput
          id="password"
          name="password"
          required
          autoComplete={mode === "login" ? "current-password" : "new-password"}
          minLength={mode === "register" ? 12 : undefined}
          aria-describedby={mode === "register" ? "password-hint" : undefined}
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          className={inputClass}
        />
        {mode === "register" && (
          <p id="password-hint" className="mt-1 text-[11px] text-muted-foreground">
            At least 12 characters.
          </p>
        )}
        {mode === "register" && (
          <>
            <label htmlFor="confirm-password" className="caps mt-4 block">
              Confirm password
            </label>
            <PasswordInput
              id="confirm-password"
              name="confirm-password"
              required
              autoComplete="new-password"
              value={confirmPassword}
              onChange={(e) => setConfirmPassword(e.target.value)}
              className={inputClass}
            />
          </>
        )}
        <button
          type="submit"
          disabled={isSubmitting}
          className="mt-5 flex w-full items-center justify-center gap-2 rounded-md bg-teal px-4 py-2.5 text-sm font-semibold text-ink-900 hover:bg-teal/90 disabled:opacity-60"
        >
          {isSubmitting ? (mode === "login" ? "Signing in…" : "Registering…") : mode === "login" ? "Sign in" : "Register firm & continue"}{" "}
          {!isSubmitting && <ArrowRight className="size-4" />}
        </button>
      </form>
      <div className="mt-4 flex items-center justify-between text-[12px]">
        <span className="flex items-center gap-1 text-muted-foreground">
          <Lock className="size-3" /> JWT · bcrypt · org isolation
        </span>
        <button
          type="button"
          onClick={() => showMode(mode === "login" ? "register" : "login")}
          className="text-teal hover:underline"
        >
          {mode === "login" ? "New firm? Register" : "Already registered? Sign in"}
        </button>
      </div>
    </AuthLayout>
  );
}
