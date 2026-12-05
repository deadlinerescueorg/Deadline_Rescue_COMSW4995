/**
 * Which language the interface speaks, and how that choice is remembered.
 *
 * The student picks "English", "Español" or "Match my browser" in Settings.
 * The pick is one plain string in localStorage under `LANGUAGE_KEY`
 * (`"en"`, `"es"` or `"auto"`; missing means `"auto"`). `public/theme-init.js`
 * reads the same key before first paint to set `<html lang>`, so keep the two
 * in step (`i18n.test.js` runs that script to check).
 *
 * "Match my browser" walks `navigator.languages` in the student's own order
 * and takes the first English or Spanish entry, so a browser set to French
 * then Spanish gets Spanish. Anything else falls back to English.
 *
 * Nothing here is cached except the listeners: every read goes to
 * localStorage, so a choice made in another tab (the `storage` event) or a
 * test that clears storage is always honoured.
 */

export const LANGUAGE_KEY = "deadline-rescue:language";

/** Languages the interface has text for. */
export const LANGUAGES = Object.freeze(["en", "es"]);

/** Settings choices, in the order the picker shows them. */
export const LANGUAGE_PREFERENCES = Object.freeze(["auto", "en", "es"]);

/**
 * Locale used for dates, times and numbers in each language. English keeps
 * US conventions (12-hour clock); Spanish uses the Latin American region
 * (es-419) with an explicit 24-hour clock; see `hourCycleFor` in format.js.
 */
export const LOCALES = Object.freeze({ en: "en-US", es: "es-419" });

const listeners = new Set();

// A choice that could not be written to storage (private mode, full quota).
// It still applies for this page, as the doc above promises, and is dropped
// as soon as a write works again.
let unsavedChoice = null;

/**
 * The saved choice, `"auto"` when nothing valid is stored.
 *
 * @returns {"auto" | "en" | "es"}
 */
export function readLanguagePreference() {
  if (unsavedChoice !== null) return unsavedChoice;
  try {
    const saved = localStorage.getItem(LANGUAGE_KEY);
    return LANGUAGES.includes(saved) ? saved : "auto";
  } catch {
    // Blocked storage: behave as if nothing was saved.
    return "auto";
  }
}

/**
 * Remember a choice, apply it to the page and tell every listener.
 * Storage failures are ignored: the choice still applies to this page.
 *
 * @param {"auto" | "en" | "es"} preference
 */
export function saveLanguagePreference(preference) {
  try {
    if (preference === "auto") localStorage.removeItem(LANGUAGE_KEY);
    else localStorage.setItem(LANGUAGE_KEY, preference);
    unsavedChoice = null;
  } catch {
    // Private mode or a full quota: keep the choice for this page only.
    unsavedChoice = preference;
  }
  applyDocumentLanguage();
  for (const listener of [...listeners]) listener();
}

/**
 * The browser's preferred language tags, most preferred first.
 *
 * @returns {string[]}
 */
function browserTags() {
  const tags = globalThis.navigator?.languages?.length
    ? [...globalThis.navigator.languages]
    : [globalThis.navigator?.language];
  return tags.filter((tag) => typeof tag === "string" && tag);
}

/** Primary subtag of a language tag: "es-MX" gives "es". */
const primary = (tag) => tag.toLowerCase().split(/[-_]/, 1)[0];

/**
 * The first browser language this app has text for.
 *
 * @returns {{lang: "en" | "es", tag: string} | null}
 */
function browserMatch() {
  for (const tag of browserTags()) {
    const lang = primary(tag);
    if (LANGUAGES.includes(lang)) return { lang, tag };
  }
  return null;
}

/**
 * The language the interface shows right now.
 *
 * @param {"auto" | "en" | "es"} [preference] Defaults to the saved choice.
 * @returns {"en" | "es"}
 */
export function resolveLanguage(preference = readLanguagePreference()) {
  if (preference !== "auto") return preference;
  return browserMatch()?.lang ?? "en";
}

/**
 * Locale for `Intl` formatting in the current language.
 *
 * @param {"en" | "es"} [lang] Defaults to the current language.
 * @returns {string} "en-US" or "es-419".
 */
export function activeLocale(lang = resolveLanguage()) {
  return LOCALES[lang];
}

/**
 * Value of the `X-Chat-Language` header sent with every API request so the
 * server writes its own text (explanations, errors, chat) in the same
 * language. An explicit pick is sent as is and overrides the browser; with
 * "Match my browser" the matching browser tag (such as "es-MX") is sent.
 *
 * @returns {string}
 */
export function requestLanguage() {
  const preference = readLanguagePreference();
  if (preference !== "auto") return preference;
  return browserMatch()?.tag ?? "en";
}

/**
 * Subscribe to language changes (this tab through `saveLanguagePreference`,
 * other tabs through the `storage` event).
 *
 * @param {() => void} listener
 * @returns {() => void} Unsubscribe.
 */
export function subscribeLanguage(listener) {
  listeners.add(listener);
  const onStorage = (event) => {
    if (event.key === LANGUAGE_KEY || event.key === null) {
      applyDocumentLanguage();
      listener();
    }
  };
  globalThis.addEventListener?.("storage", onStorage);
  return () => {
    listeners.delete(listener);
    globalThis.removeEventListener?.("storage", onStorage);
  };
}

/**
 * Put the current language on `<html lang>` so screen readers pick the right
 * voice and the browser offers the right spelling and hyphenation.
 */
export function applyDocumentLanguage() {
  if (typeof document === "undefined") return;
  document.documentElement.lang = resolveLanguage();
}
