import { ThemeProvider } from "./theme";
import { RoleProvider } from "./role";
import { ToastProvider } from "./toast";

interface ProviderProps {
  children: React.ReactNode;
}

// App-level providers: theme (dark/light), demo role (Partner/Manager/Article), toasts.
export function Provider({ children }: ProviderProps) {
  return (
    <ThemeProvider>
      <RoleProvider>
        <ToastProvider>{children}</ToastProvider>
      </RoleProvider>
    </ThemeProvider>
  );
}
