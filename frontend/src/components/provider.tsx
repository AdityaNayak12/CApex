import { ThemeProvider } from "./ThemeProvider";
import { SessionProvider } from "./SessionProvider";
import { ToastProvider } from "./ToastProvider";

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
