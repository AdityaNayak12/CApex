import { ThemeProvider } from "./theme";
import { SessionProvider } from "./session";
import { ToastProvider } from "./toast";

interface ProviderProps {
  children: React.ReactNode;
}

// App-level providers: theme (dark/light), session (real login + engagements), toasts.
export function Provider({ children }: ProviderProps) {
  return (
    <ThemeProvider>
      <SessionProvider>
        <ToastProvider>{children}</ToastProvider>
      </SessionProvider>
    </ThemeProvider>
  );
}
