/**
 * A small typed-by-convention i18n layer: message catalogs, `t(key, params)`
 * with plural support, and a React hook that re-renders on a language change.
 *
 * Catalogs live in `en/<domain>.js` and `es/<domain>.js`. Each file default
 * exports a flat object whose keys all start with `<domain>.`, for example
 * `settings.language.title`. A value is either
 *
 * - a string, where `{name}` is replaced by `params.name`, or
 * - a plural object `{one, other}` (any of `zero`, `one`, `two`, `few`,
 *   `many`, `other`), chosen by `params.count` through `Intl.PluralRules`.
 *   `other` is required; `zero` wins for an exact 0 when it is present.
 *
 * Both languages must define the same keys with the same `{placeholders}`;
 * `i18n.test.js` fails otherwise. At runtime a key missing from Spanish falls
 * back to English, and a key missing everywhere shows the key itself, so a
 * gap is visible but never blank.
 *
 * Components get `t` from `useI18n()` (it subscribes to language changes).
 * Plain modules call the exported `t` directly, which reads the current
 * language each time, so never cache its result at import time.
 */
import { createElement, Fragment, useMemo, useSyncExternalStore } from "react";
import {
  activeLocale,
  applyDocumentLanguage,
  resolveLanguage,
  subscribeLanguage,
} from "./language.js";

/** Collect every `<lang>/<domain>.js` file into one flat catalog per language. */
function loadCatalogs() {
  const modules = import.meta.glob("./{en,es}/*.js", {
    eager: true,
    import: "default",
  });
  const catalogs = { en: {}, es: {} };
  for (const [path, entries] of Object.entries(modules)) {
    const [, lang] = /^\.\/(en|es)\//.exec(path);
    for (const [key, value] of Object.entries(entries)) {
      if (key in catalogs[lang]) throw Error(`Duplicate i18n key: ${key}`);
      catalogs[lang][key] = value;
    }
  }
  return catalogs;
}

/** Every message, by language then key. Exported for the catalog tests. */
export const CATALOGS = loadCatalogs();

const PLACEHOLDER = /\{(\w+)\}/g;

const pluralRules = new Map();

/** Plural category ("one", "other", ...) of `count` in `locale`. */
function pluralCategory(locale, count) {
  let rules = pluralRules.get(locale);
  if (!rules) {
    rules = new Intl.PluralRules(locale);
    pluralRules.set(locale, rules);
  }
  return rules.select(count);
}

/** Pick the string for `entry`, resolving plural objects with `params.count`. */
function pick(entry, lang, params) {
  if (typeof entry === "string") return entry;
  const count = Number(params?.count);
  if (count === 0 && entry.zero !== undefined) return entry.zero;
  return entry[pluralCategory(activeLocale(lang), count)] ?? entry.other;
}

/** Look a key up in `lang`, falling back to English. */
function lookup(lang, key) {
  return CATALOGS[lang]?.[key] ?? CATALOGS.en[key];
}

/**
 * Translate `key` into `lang`.
 *
 * @param {"en" | "es"} lang
 * @param {string} key Catalog key.
 * @param {Record<string, string | number>} [params] Placeholder values; a
 *   numeric `count` also selects the plural form.
 * @returns {string} The key itself when no catalog has it.
 */
export function translate(lang, key, params) {
  const entry = lookup(lang, key);
  if (entry === undefined) return key;
  return pick(entry, lang, params).replace(PLACEHOLDER, (whole, name) =>
    params && name in params ? String(params[name]) : whole,
  );
}

/**
 * Translate into the current language. Prefer `useI18n().t` in components so
 * they re-render when the student switches language.
 *
 * @param {string} key
 * @param {Record<string, string | number>} [params]
 * @returns {string}
 */
export function t(key, params) {
  return translate(resolveLanguage(), key, params);
}

/**
 * Like `t`, but placeholders may be React nodes (a link, a `<strong>`), and
 * the result is an array of nodes to render in place.
 *
 * @param {string} key
 * @param {Record<string, import("react").ReactNode>} params
 * @returns {import("react").ReactNode}
 */
export function tRich(key, params) {
  const lang = resolveLanguage();
  const entry = lookup(lang, key);
  if (entry === undefined) return key;
  const parts = pick(entry, lang, params).split(PLACEHOLDER);
  // split() with one capture group alternates text, name, text, name, ...
  return createElement(
    Fragment,
    null,
    ...parts.map((part, index) =>
      index % 2 === 0
        ? part
        : createElement(
            Fragment,
            { key: index },
            params?.[part] ?? `{${part}}`,
          ),
    ),
  );
}

/** Web app manifest per language (see `public/manifest.es.webmanifest`). */
const MANIFESTS = {
  en: "/manifest.webmanifest",
  es: "/manifest.es.webmanifest",
};

/**
 * Keep the parts of the page outside React in the current language: `<html
 * lang>`, the tab title and the manifest link. `public/theme-init.js` does the
 * same before first paint; this covers a switch made while the page is open.
 */
function syncDocument() {
  if (typeof document === "undefined") return;
  applyDocumentLanguage();
  document.title = t("common.pageTitle");
  document
    .querySelector('link[rel="manifest"]')
    ?.setAttribute("href", MANIFESTS[resolveLanguage()]);
}

// Lives as long as the page: a switch in Settings, or in another tab, must
// always reach the document.
subscribeLanguage(syncDocument);

/**
 * The language, its `Intl` locale and `t`, kept current: a component that
 * calls this re-renders when the language changes.
 *
 * @returns {{lang: "en" | "es", locale: string, t: typeof t, tRich: typeof tRich}}
 */
export function useI18n() {
  const lang = useSyncExternalStore(subscribeLanguage, resolveLanguage, () =>
    resolveLanguage(),
  );
  return useMemo(
    () => ({ lang, locale: activeLocale(lang), t, tRich }),
    [lang],
  );
}
