/**
 * The instant the end-to-end suite pretends it is: Monday 7 December 2026,
 * 10:00 in New York.
 *
 * The demo server is started with this instant (`--now`, see
 * playwright.config.js) so its seed and planner never read the real clock, and
 * every spec pins the browser to the same instant with `freezeBrowserClock`.
 * The server and the page therefore agree on "today" whatever time or weekday
 * the suite really runs.
 */

/** ISO 8601 instant, with the offset `scripts.demo --now` requires. */
export const E2E_NOW = "2026-12-07T10:00:00-05:00";

/**
 * Freeze the browser's `Date` at {@link E2E_NOW}; timers keep running.
 * @param {import("@playwright/test").Page} page
 */
export async function freezeBrowserClock(page) {
  await page.clock.setFixedTime(new Date(E2E_NOW));
}
