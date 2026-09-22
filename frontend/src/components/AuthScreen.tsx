import React, { useState, useEffect, useCallback } from "react";
import type { AuthUser } from "../types";
import { requestErrorMessage, responseError } from "../utils";

declare global {
  interface Window {
    google?: any;
  }
}

let googleGisInitialized = false;
let googleCredentialResponse: ((response: any) => void) | null = null;

function AuthVisual() {
  return (
    <div className="auth-visual" aria-labelledby="auth-visual-title">
      <div className="auth-visual__grid" aria-hidden="true" />
      <div className="auth-visual__content">
        <div className="auth-kicker">
          <span className="auth-kicker__mark" aria-hidden="true">01</span>
          CAPEX / PRE-AUDIT SCRUTINY
        </div>
        <h2 id="auth-visual-title">Login to the <span>audit engine.</span></h2>
        <p>Bring every ledger into focus before the numbers reach the audit room.</p>
        <div className="auth-visual__footer" aria-hidden="true">
          <span>Structured review</span>
          <span>•</span>
          <span>Clearer decisions</span>
        </div>
      </div>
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
  const [mode, setMode] = useState<"login" | "register">("login");
  const [organizationName, setOrganizationName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [authError, setAuthError] = useState<string | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);

  // Pending Google Registration state (when 422 requires organization_name)
  const [pendingGoogleToken, setPendingGoogleToken] = useState<string | null>(null);
  const [googleOrgNamePrompt, setGoogleOrgNamePrompt] = useState("");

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
        setPendingGoogleToken(idToken);
        setAuthError(null);
        setIsSubmitting(false);
        return;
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

  const handleGoogleOrgSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!pendingGoogleToken || !googleOrgNamePrompt.trim()) return;

    setAuthError(null);
    setIsSubmitting(true);

    try {
      const res = await fetch(`${baseUrl}/auth/google`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          id_token: pendingGoogleToken,
          organization_name: googleOrgNamePrompt.trim(),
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

  const handleRegisterSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setAuthError(null);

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

  // If new Google account needs Organization Name, render prompt view
  if (pendingGoogleToken) {
    return (
      <div className="auth-screen">
        <div className="auth-layout">
          <AuthVisual />
          <div className="auth-form-area" aria-labelledby="google-org-title">
            <div className="auth-panel">
              <div className="auth-panel__topline">
                <span>SECURE ACCESS</span>
                <span className="auth-panel__signal" aria-hidden="true" />
              </div>

              <div className="auth-panel__heading">
                <div className="auth-panel__icon" aria-hidden="true">
                  <svg className="w-6 h-6" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                    <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.7} d="M19 21V5a2 2 0 00-2-2H7a2 2 0 00-2 2v16m14 0h2m-2 0h-5m-9 0H3m2 0h5M9 7h1m-1 4h1m4-4h1m-1 4h1m-5 10v-5a1 1 0 011-1h2a1 1 0 011 1v5m-4 0h4" />
                  </svg>
                </div>
                <div>
                  <h2 id="google-org-title">Complete Google registration</h2>
                  <p>One last detail to set up your organization workspace.</p>
                </div>
              </div>

              {authError && (
                <div className="auth-alert" role="alert" aria-live="assertive">
                  <svg className="auth-alert__icon" fill="none" viewBox="0 0 24 24" stroke="currentColor" aria-hidden="true">
                    <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 8v4m0 4h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z" />
                  </svg>
                  <span>{authError}</span>
                </div>
              )}

              <form onSubmit={handleGoogleOrgSubmit} className="auth-form" aria-busy={isSubmitting}>
                <div className="auth-field">
                  <label htmlFor="google-organization-name">CA firm / organization name</label>
                  <input
                    id="google-organization-name"
                    name="organization"
                    type="text"
                    required
                    autoComplete="organization"
                    value={googleOrgNamePrompt}
                    onChange={(e) => setGoogleOrgNamePrompt(e.target.value)}
                    placeholder="e.g. Shah & Mehta Chartered Accountants"
                  />
                </div>

                <div className="auth-actions auth-actions--split">
                  <button type="button" onClick={() => setPendingGoogleToken(null)} className="auth-button auth-button--muted">
                    Cancel
                  </button>
                  <button type="submit" disabled={isSubmitting} className="auth-button auth-button--primary">
                    {isSubmitting ? "Completing..." : "Complete registration"}
                  </button>
                </div>
              </form>
            </div>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="auth-screen">
      <div className="auth-layout">
        <AuthVisual />
        <div className="auth-form-area" aria-labelledby="auth-title">
          <div className="auth-panel">
            <div className="auth-panel__topline">
              <span>SECURE ACCESS</span>
              <span className="auth-panel__signal" aria-hidden="true" />
            </div>

            <div className="auth-panel__heading">
              <div className="auth-panel__icon" aria-hidden="true">
                <svg className="w-6 h-6" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.7} d="M12 15v2m-6 4h12a2 2 0 002-2v-6a2 2 0 00-2-2H6a2 2 0 00-2 2v6a2 2 0 002 2zm10-10V7a4 4 0 00-8 0v4h8z" />
                </svg>
              </div>
              <div>
                <h2 id="auth-title">{mode === "login" ? "Sign in to your workspace" : "Register your CA firm"}</h2>
                <p>
                  {mode === "login"
                    ? "Access your firm's audit workspaces and scrutiny engine."
                    : "Set up an organization workspace to start analyzing Tally exports."}
                </p>
              </div>
            </div>

            {authError && (
              <div className="auth-alert" role="alert" aria-live="assertive">
                <svg className="auth-alert__icon" fill="none" viewBox="0 0 24 24" stroke="currentColor" aria-hidden="true">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 8v4m0 4h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z" />
                </svg>
                <span>{authError}</span>
              </div>
            )}

            <div className="auth-google-block">
              {googleClientId ? (
                <div id="google-signin-btn" className="auth-google-button flex justify-center w-full min-h-[44px]" />
              ) : (
                <div className="auth-google-fallback">
                  Set <code>VITE_GOOGLE_CLIENT_ID</code> in <code>frontend/.env</code> to enable Google login.
                </div>
              )}

              <div className="auth-divider" aria-hidden="true">
                <span>Or continue with email</span>
              </div>
            </div>

            <form onSubmit={mode === "login" ? handleLoginSubmit : handleRegisterSubmit} className="auth-form" aria-busy={isSubmitting}>
              {mode === "register" && (
                <div className="auth-field">
                  <label htmlFor="organization-name">CA firm / organization name</label>
                  <input
                    id="organization-name"
                    name="organization"
                    type="text"
                    required
                    autoComplete="organization"
                    value={organizationName}
                    onChange={(e) => setOrganizationName(e.target.value)}
                    placeholder="e.g. Acme & Co. Chartered Accountants"
                  />
                </div>
              )}

              <div className="auth-field">
                <label htmlFor="email-address">Email address</label>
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
                />
              </div>

              <div className="auth-field">
                <label htmlFor="password">Password</label>
                <input
                  id="password"
                  name="password"
                  type="password"
                  required
                  autoComplete={mode === "login" ? "current-password" : "new-password"}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder="Enter your password"
                />
              </div>

              {mode === "register" && (
                <div className="auth-field">
                  <label htmlFor="confirm-password">Confirm password</label>
                  <input
                    id="confirm-password"
                    name="confirm-password"
                    type="password"
                    required
                    autoComplete="new-password"
                    value={confirmPassword}
                    onChange={(e) => setConfirmPassword(e.target.value)}
                    placeholder="Repeat your password"
                  />
                </div>
              )}

              <button type="submit" disabled={isSubmitting} className="auth-button auth-button--primary auth-submit">
                {isSubmitting ? (
                  <>
                    <span className="auth-spinner" aria-hidden="true" />
                    <span aria-live="polite">Please wait...</span>
                  </>
                ) : mode === "login" ? (
                  "Sign in to workspace"
                ) : (
                  "Register firm & continue"
                )}
              </button>
            </form>

            <div className="auth-mode-toggle">
              {mode === "login" ? (
                <p>
                  Don't have a firm account?{" "}
                  <button
                    type="button"
                    onClick={() => {
                      setMode("register");
                      setAuthError(null);
                    }}
                  >
                    Register CA firm
                  </button>
                </p>
              ) : (
                <p>
                  Already registered?{" "}
                  <button
                    type="button"
                    onClick={() => {
                      setMode("login");
                      setAuthError(null);
                    }}
                  >
                    Log in
                  </button>
                </p>
              )}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
