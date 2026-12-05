/**
 * Logic for the one-time "Add to home screen" hint, kept free of React so it
 * can be tested directly.
 *
 * The hint is offered on phones only, never inside the installed app, and
 * once the student dismisses it (or installs) it is never shown again.
 */

/** localStorage key remembering that the hint was dismissed or acted on. */
export const HINT_KEY = "dr.installHintDismissed";

/** Whether the student already dismissed the hint. */
export function isDismissed(storage) {
  try {
    // Read the `localStorage` getter inside the try: it throws when blocked.
    return (storage ?? globalThis.localStorage).getItem(HINT_KEY) === "1";
  } catch {
    return false;
  }
}

/** Remember the dismissal (best effort when storage is blocked). */
export function markDismissed(storage) {
  try {
    (storage ?? globalThis.localStorage).setItem(HINT_KEY, "1");
  } catch {
    // The hint then shows again next visit; harmless.
  }
}

/** Whether the page runs as an installed app. */
export function isStandalone(env = globalThis) {
  return (
    env.matchMedia?.("(display-mode: standalone)")?.matches === true ||
    env.navigator?.standalone === true
  );
}

/** Whether this is iOS Safari-style browsing, which has no install event. */
export function isIos(userAgent = globalThis.navigator?.userAgent ?? "") {
  return /iPhone|iPad|iPod/.test(userAgent);
}

/**
 * Whether to show the hint now.
 *
 * @param {object} facts
 * @param {boolean} facts.mobile A phone-sized, touch screen.
 * @param {boolean} facts.standalone Already running as the installed app.
 * @param {boolean} facts.dismissed Dismissed or installed before.
 * @param {boolean} facts.canPrompt The browser gave us an install prompt.
 * @param {boolean} facts.ios Browser that installs through the Share sheet.
 * @returns {"prompt"|"ios"|null} Which wording to use, or null for none.
 */
export function hintKind({ mobile, standalone, dismissed, canPrompt, ios }) {
  if (!mobile || standalone || dismissed) return null;
  if (canPrompt) return "prompt";
  return ios ? "ios" : null;
}
