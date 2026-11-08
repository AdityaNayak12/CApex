import { Component, type ErrorInfo, type ReactNode } from "react";

type Props = { children: ReactNode; resetKey: string };
type State = { error: Error | null; failedAt: string | null };

/** Shows a recovery screen instead of a blank page when rendering throws; navigating clears it. */
export class ErrorBoundary extends Component<Props, State> {
  state: State = { error: null, failedAt: null };

  static getDerivedStateFromError(error: Error): Partial<State> {
    return { error };
  }

  static getDerivedStateFromProps(props: Props, state: State): Partial<State> | null {
    // Record where it failed; once the URL changes, try rendering again.
    if (state.error && state.failedAt === null) return { failedAt: props.resetKey };
    if (state.error && state.failedAt !== props.resetKey) return { error: null, failedAt: null };
    return null;
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error("Render error", error, info.componentStack);
  }

  render() {
    const { error } = this.state;
    if (!error) return this.props.children;
    return (
      <main className="flex min-h-screen items-center justify-center bg-background p-6 text-foreground">
        <div role="alert" className="w-full max-w-md rounded-lg border bg-card p-6">
          <h1 className="text-lg font-bold">Something went wrong on this page</h1>
          <p className="mt-2 text-sm text-muted-foreground">Your data is safe. Reload the page, or go back to the overview and try again.</p>
          <div className="mt-5 flex flex-wrap gap-2">
            <button type="button" onClick={() => window.location.reload()} className="rounded-md bg-teal px-4 py-2 text-sm font-semibold text-ink-900 hover:bg-teal/90">
              Reload page
            </button>
            <a href="/app" className="rounded-md border px-4 py-2 text-sm hover:bg-elevated">
              Go to overview
            </a>
          </div>
          <details className="mt-5 text-[12px] text-muted-foreground">
            <summary className="cursor-pointer">Error details</summary>
            <pre className="mono mt-2 whitespace-pre-wrap break-words">{error.message}</pre>
          </details>
        </div>
      </main>
    );
  }
}
