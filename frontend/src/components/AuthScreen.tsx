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
          width: 380,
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
      <div className="flex-1 flex items-center justify-center p-6 bg-slate-900">
        <div className="w-full max-w-md bg-slate-950/80 border border-indigo-500/40 rounded-2xl p-8 shadow-2xl backdrop-blur-xl">
          <div className="text-center mb-6">
            <div className="inline-flex items-center justify-center w-14 h-14 rounded-2xl bg-indigo-600/20 border border-indigo-500/30 text-indigo-400 mb-4 shadow-lg">
              <svg className="w-7 h-7" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 21V5a2 2 0 00-2-2H7a2 2 0 00-2 2v16m14 0h2m-2 0h-5m-9 0H3m2 0h5M9 7h1m-1 4h1m4-4h1m-1 4h1m-5 10v-5a1 1 0 011-1h2a1 1 0 011 1v5m-4 0h4" />
              </svg>
            </div>
            <h2 className="text-xl font-bold text-white tracking-tight">Complete Google Registration</h2>
            <p className="text-xs text-slate-400 mt-2">
              Welcome! Please enter your CA Firm / Organization Name to finish setting up your account.
            </p>
          </div>

          {authError && (
            <div className="mb-4 p-3 bg-rose-950/60 border border-rose-800 text-rose-300 text-xs rounded-xl flex items-center gap-2">
              <span>{authError}</span>
            </div>
          )}

          <form onSubmit={handleGoogleOrgSubmit} className="space-y-4">
            <div>
              <label className="block text-xs font-semibold text-slate-300 mb-1.5 uppercase tracking-wider">
                CA Firm / Organization Name *
              </label>
              <input
                type="text"
                required
                value={googleOrgNamePrompt}
                onChange={(e) => setGoogleOrgNamePrompt(e.target.value)}
                placeholder="e.g. Shah & Mehta Chartered Accountants"
                className="w-full bg-slate-900 border border-slate-700 rounded-xl px-4 py-3 text-sm text-slate-100 placeholder-slate-500 focus:outline-none focus:border-indigo-500"
              />
            </div>

            <div className="flex gap-3">
              <button
                type="button"
                onClick={() => setPendingGoogleToken(null)}
                className="w-1/3 bg-slate-800 hover:bg-slate-700 text-slate-300 font-semibold rounded-xl py-3 text-xs transition-colors cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={isSubmitting}
                className="w-2/3 bg-indigo-600 hover:bg-indigo-500 text-white font-semibold rounded-xl py-3 text-xs transition-all shadow-lg cursor-pointer"
              >
                {isSubmitting ? "Completing..." : "Complete Registration"}
              </button>
            </div>
          </form>
        </div>
      </div>
    );
  }

  return (
    <div className="flex-1 flex items-center justify-center p-6 bg-slate-900">
      <div className="w-full max-w-md bg-slate-950/80 border border-slate-800/90 rounded-2xl p-8 shadow-2xl backdrop-blur-xl">

        {/* HEADER ICON & TITLE */}
        <div className="text-center mb-8">
          <div className="inline-flex items-center justify-center w-14 h-14 rounded-2xl bg-indigo-600/20 border border-indigo-500/30 text-indigo-400 mb-4 shadow-lg shadow-indigo-950/50">
            <svg className="w-7 h-7" fill="none" viewBox="0 0 24 24" stroke="currentColor">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 15v2m-6 4h12a2 2 0 002-2v-6a2 2 0 00-2-2H6a2 2 0 00-2 2v6a2 2 0 002 2zm10-10V7a4 4 0 00-8 0v4h8z" />
            </svg>
          </div>
          <h2 className="text-2xl font-bold text-white tracking-tight">
            {mode === "login" ? "Sign In to Firm Workspace" : "Register Your CA Firm"}
          </h2>
          <p className="text-xs text-slate-400 mt-2 leading-relaxed">
            {mode === "login"
              ? "Access your firm's multi-tenant client audit workspaces and pre-audit scrutiny engine"
              : "Set up a new organization workspace to start analyzing Tally exports"}
          </p>
        </div>

        {/* ERROR ALERT BANNER */}
        {authError && (
          <div className="mb-6 p-3.5 bg-rose-950/60 border border-rose-800/80 text-rose-300 text-xs rounded-xl flex items-center gap-2.5">
            <svg className="w-4 h-4 text-rose-400 flex-shrink-0" fill="none" viewBox="0 0 24 24" stroke="currentColor">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 8v4m0 4h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z" />
            </svg>
            <span>{authError}</span>
          </div>
        )}

        {/* GOOGLE SIGN-IN BUTTON CONTAINER */}
        <div className="mb-6">
          {googleClientId ? (
            <div id="google-signin-btn" className="flex justify-center w-full min-h-[44px]"></div>
          ) : (
            <div className="p-3 bg-slate-900/60 border border-slate-800 rounded-xl text-center text-xs text-slate-500">
              Set <code className="text-indigo-400">VITE_GOOGLE_CLIENT_ID</code> in <code className="text-indigo-400">frontend/.env</code> to enable "Continue with Google"
            </div>
          )}

          <div className="relative my-6 text-center">
            <div className="absolute inset-0 flex items-center">
              <div className="w-full border-t border-slate-800"></div>
            </div>
            <span className="relative bg-slate-950 px-4 text-xxs font-semibold uppercase tracking-wider text-slate-500">
              Or continue with email
            </span>
          </div>
        </div>

        {/* FORM */}
        <form onSubmit={mode === "login" ? handleLoginSubmit : handleRegisterSubmit} className="space-y-4">
          {mode === "register" && (
            <div>
              <label className="block text-xs font-semibold text-slate-300 mb-1.5 uppercase tracking-wider">
                CA Firm / Organization Name
              </label>
              <input
                type="text"
                required
                value={organizationName}
                onChange={(e) => setOrganizationName(e.target.value)}
                placeholder="e.g. Acme & Co. Chartered Accountants"
                className="w-full bg-slate-900 border border-slate-700/80 rounded-xl px-4 py-3 text-sm text-slate-100 placeholder-slate-500 focus:outline-none focus:border-indigo-500 focus:ring-1 focus:ring-indigo-500 transition-colors"
              />
            </div>
          )}

          <div>
            <label className="block text-xs font-semibold text-slate-300 mb-1.5 uppercase tracking-wider">
              Email Address
            </label>
            <input
              type="email"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="auditor@cafirm.com"
              className="w-full bg-slate-900 border border-slate-700/80 rounded-xl px-4 py-3 text-sm text-slate-100 placeholder-slate-500 focus:outline-none focus:border-indigo-500 focus:ring-1 focus:ring-indigo-500 transition-colors"
            />
          </div>

          <div>
            <label className="block text-xs font-semibold text-slate-300 mb-1.5 uppercase tracking-wider">
              Password
            </label>
            <input
              type="password"
              required
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="••••••••••••"
              className="w-full bg-slate-900 border border-slate-700/80 rounded-xl px-4 py-3 text-sm text-slate-100 placeholder-slate-500 focus:outline-none focus:border-indigo-500 focus:ring-1 focus:ring-indigo-500 transition-colors"
            />
          </div>

          {mode === "register" && (
            <div>
              <label className="block text-xs font-semibold text-slate-300 mb-1.5 uppercase tracking-wider">
                Confirm Password
              </label>
              <input
                type="password"
                required
                value={confirmPassword}
                onChange={(e) => setConfirmPassword(e.target.value)}
                placeholder="••••••••••••"
                className="w-full bg-slate-900 border border-slate-700/80 rounded-xl px-4 py-3 text-sm text-slate-100 placeholder-slate-500 focus:outline-none focus:border-indigo-500 focus:ring-1 focus:ring-indigo-500 transition-colors"
              />
            </div>
          )}

          <button
            type="submit"
            disabled={isSubmitting}
            className="w-full mt-2 bg-indigo-600 hover:bg-indigo-500 disabled:bg-indigo-800/50 text-white font-semibold rounded-xl py-3 text-sm transition-all shadow-lg shadow-indigo-950/60 cursor-pointer flex items-center justify-center gap-2"
          >
            {isSubmitting ? (
              <>
                <div className="w-4 h-4 border-2 border-white border-t-transparent rounded-full animate-spin"></div>
                <span>Please wait...</span>
              </>
            ) : mode === "login" ? (
              "Sign In to Workspace"
            ) : (
              "Register Firm & Continue"
            )}
          </button>
        </form>

        {/* MODE TOGGLE LINK */}
        <div className="mt-6 pt-6 border-t border-slate-800/80 text-center">
          {mode === "login" ? (
            <p className="text-xs text-slate-400">
              Don't have a firm account?{" "}
              <button
                type="button"
                onClick={() => {
                  setMode("register");
                  setAuthError(null);
                }}
                className="text-indigo-400 hover:text-indigo-300 font-semibold transition-colors cursor-pointer"
              >
                Register CA Firm
              </button>
            </p>
          ) : (
            <p className="text-xs text-slate-400">
              Already registered?{" "}
              <button
                type="button"
                onClick={() => {
                  setMode("login");
                  setAuthError(null);
                }}
                className="text-indigo-400 hover:text-indigo-300 font-semibold transition-colors cursor-pointer"
              >
                Log In
              </button>
            </p>
          )}
        </div>

      </div>
    </div>
  );
}
