import { useEffect, useRef } from "react";

/** 5-minute background polling interval (300,000 ms) for live transaction/quote feeds. */
export const LIVE_POLL_INTERVAL_MS = 300_000;

/**
 * Runs a background live-feed callback on a fixed interval without coupling
 * to form state or triggering full-page reloads.
 */
export function useLiveFeedPolling(
  callback: () => void | Promise<void>,
  enabled: boolean,
  intervalMs: number = LIVE_POLL_INTERVAL_MS
): void {
  const savedCallback = useRef(callback);

  useEffect(() => {
    savedCallback.current = callback;
  }, [callback]);

  useEffect(() => {
    if (!enabled) return;
    const id = setInterval(() => {
      void savedCallback.current();
    }, intervalMs);
    return () => clearInterval(id);
  }, [enabled, intervalMs]);
}
