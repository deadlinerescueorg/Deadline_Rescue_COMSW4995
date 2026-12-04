/** Paths and link helpers for the calendar subscription feed. */

/** Create (POST), inspect (GET) or turn off (DELETE) the feed link. */
export const FEED = "/api/scheduling/feed";

/**
 * The link as a `webcal://` URL, which Apple Calendar and desktop Outlook
 * open directly as a subscription.
 *
 * @param {string} absolute The `http(s)://` feed link.
 * @returns {string}
 */
export function webcalUrl(absolute) {
  return absolute.replace(/^https?:/, "webcal:");
}
