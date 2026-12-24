import { useCallback, useEffect, useRef } from "react";

/**
 * Returns a signal that aborts when the page is left or `key` (the engagement) changes, so a large report nobody will
 * see is not downloaded and parsed. Call this hook before the effects that load. Say nothing about a request whose
 * signal is aborted: the user is already elsewhere.
 */
export function useLeaveSignal(key: unknown): () => AbortSignal {
  const controller = useRef(new AbortController());
  useEffect(() => {
    const mine = new AbortController();
    controller.current = mine;
    return () => mine.abort();
  }, [key]);
  return useCallback(() => controller.current.signal, []);
}
