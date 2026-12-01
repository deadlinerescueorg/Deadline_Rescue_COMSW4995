/**
 * Track a CSS media query from React.
 *
 * Used to switch the week calendar to a day-by-day agenda and the page to
 * tabs on phones. Environments without `matchMedia` (tests, old browsers)
 * report `false`, which means the full desktop layout.
 */
import { useSyncExternalStore } from "react";

/**
 * @param {string} query For example "(max-width: 700px)".
 * @returns {boolean}
 */
export default function useMediaQuery(query) {
  return useSyncExternalStore(
    (onChange) => {
      const list = globalThis.matchMedia?.(query);
      list?.addEventListener?.("change", onChange);
      return () => list?.removeEventListener?.("change", onChange);
    },
    () => Boolean(globalThis.matchMedia?.(query)?.matches),
    () => false,
  );
}
