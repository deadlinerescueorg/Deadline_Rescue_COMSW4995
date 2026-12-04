/**
 * The current time as React state, refreshed on a timer, so things that
 * depend on the clock (a session that just ended) appear without a reload.
 */
import { useEffect, useState } from "react";

/** How often the clock is re-read; a minute is fine for session end times. */
const ONE_MINUTE = 60_000;

/**
 * @param {number} [intervalMs] Refresh period in milliseconds.
 * @returns {Date}
 */
export default function useNow(intervalMs = ONE_MINUTE) {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const timer = setInterval(() => setNow(new Date()), intervalMs);
    return () => clearInterval(timer);
  }, [intervalMs]);
  return now;
}
