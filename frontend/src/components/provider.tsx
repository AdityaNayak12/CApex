import { ThemeProvider } from "./theme";
import { SessionProvider } from "./session";
import { RoleProvider } from "./role";
import { ToastProvider } from "./toast";

interface ProviderProps {
  children: React.ReactNode;
}

// App-level providers: theme (dark/light), session (real login + engagements), role (mapped from the backend role), toasts.
export function Provider({ children }: ProviderProps) {
  return (
    <ThemeProvider>
      <SessionProvider>
        <RoleProvider>
          <ToastProvider>{children}</ToastProvider>
        </RoleProvider>
      </SessionProvider>
    </ThemeProvider>
  );
}
