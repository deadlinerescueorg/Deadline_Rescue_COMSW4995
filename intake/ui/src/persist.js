/**
 * Keep the review list across page reloads.
 *
 * Extracted assignments are only saved on the server once the student
 * confirms them, so before that they live in this browser's localStorage.
 * The workspace itself is tied to this browser (a cookie), so one key per
 * browser matches its scope. Deleting all data or confirming clears it.
 *
 * Storage can be missing, full or blocked (private browsing); every helper
 * then quietly does nothing instead of breaking the page.
 */

export const REVIEW_KEY = "deadline-rescue:review";

/** Most drafts worth restoring; matches the review cap. */
const LIMIT = 30;

function storage() {
  try {
    return globalThis.localStorage ?? null;
  } catch {
    return null;
  }
}

/**
 * Read saved drafts, keeping only well-formed entries.
 *
 * @returns {object[]}
 */
export function loadReview() {
  try {
    const raw = storage()?.getItem(REVIEW_KEY);
    const parsed = raw ? JSON.parse(raw) : [];
    return Array.isArray(parsed)
      ? parsed
          .filter((d) => d && typeof d === "object" && typeof d.id === "string")
          .slice(0, LIMIT)
      : [];
  } catch {
    return [];
  }
}

/**
 * Save the current drafts (or remove the key when there are none).
 *
 * @param {object[]} drafts
 */
export function saveReview(drafts) {
  try {
    const store = storage();
    if (!store) return;
    if (drafts.length) store.setItem(REVIEW_KEY, JSON.stringify(drafts));
    else store.removeItem(REVIEW_KEY);
  } catch {
    // Quota exceeded or storage blocked: the list still works for this visit.
  }
}
