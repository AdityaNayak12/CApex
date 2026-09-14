import type { AuthUser } from "../types";

interface AppHeaderProps {
  isAuthenticated: boolean;
  user: AuthUser | null;
  onLogout: () => void;
}

export default function AppHeader({ isAuthenticated, user, onLogout }: AppHeaderProps) {
  return (
    <header className={`bg-slate-950 border-b border-slate-800 py-4 px-6 flex items-center justify-between shadow-lg${isAuthenticated ? " sticky top-0 z-40" : ""}`}>
      <div className="flex items-center gap-3">
        <img src="/capex-logo.svg" alt="CApex" className="h-12 w-16 object-contain" />
        <div>
          <h1 className="text-xl font-bold tracking-tight text-white m-0">CApex</h1>
          <p className="text-xs text-indigo-400 font-semibold tracking-wider uppercase">CA Pre-Audit Scrutiny Engine</p>
        </div>
      </div>

      {isAuthenticated && (
        <>
          {/* RIGHT CONTROLS: live user session */}
          <div className="flex items-center gap-4">
            <div className="flex items-center gap-3 pl-4 border-l border-slate-800">
              <div className="flex flex-col text-right">
                <span className="text-xs text-slate-400 font-medium">Logged in as</span>
                <span className="text-sm font-semibold text-slate-200 truncate max-w-[180px]">
                  {user?.organization_name || user?.email}
                </span>
              </div>
              <button
                onClick={onLogout}
                className="px-3.5 py-2 text-xs font-semibold text-slate-300 hover:text-rose-400 bg-slate-900 hover:bg-rose-950/40 border border-slate-800 hover:border-rose-800/60 rounded-xl transition-all cursor-pointer flex items-center gap-1.5 shadow-sm"
                title="Log out of session"
              >
                <svg className="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth="2" d="M17 16l4-4m0 0l-4-4m4 4H7m6 4v1a3 3 0 01-3 3H6a3 3 0 01-3-3V7a3 3 0 013-3h4a3 3 0 013 3v1" />
                </svg>
                Log Out
              </button>
            </div>
          </div>
        </>
      )}
    </header>
  );
}
