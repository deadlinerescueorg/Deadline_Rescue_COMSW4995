/**
 * Locale-aware dates, times, numbers, lists and durations.
 *
 * Every helper reads the current language, so output follows the picker. The
 * conventions are explicit rather than left to the browser:
 *
 * - English uses `en-US` with a 12-hour clock ("4:00 PM").
 * - Spanish uses `es-419` (Latin American Spanish) with a 24-hour clock
 *   ("16:00"), the everyday convention for Spanish speakers.
 *
 * `Intl` formatters are costly to build and the app re-renders on every
 * keystroke, so they are cached per locale and option set.
 */
import { activeLocale, resolveLanguage } from "./language.js";
import { t } from "./index.js";

const formatters = new Map();

/** The clock style for a language: `h12` for English, `h23` for Spanish. */
export function hourCycleFor(lang = resolveLanguage()) {
  return lang === "es" ? "h23" : "h12";
}

/**
 * A cached `Intl.DateTimeFormat` for the current language.
 *
 * `hourCycle` is added whenever the options show an hour, so the 12h/24h
 * choice never depends on the browser's own region.
 *
 * @param {Intl.DateTimeFormatOptions} options
 * @returns {Intl.DateTimeFormat}
 */
export function dateTimeFormat(options) {
  const lang = resolveLanguage();
  const showsHour = "hour" in options || "timeStyle" in options;
  const full = showsHour
    ? { ...options, hourCycle: hourCycleFor(lang) }
    : options;
  const key = `${lang}|${JSON.stringify(full)}`;
  let format = formatters.get(key);
  if (!format) {
    format = new Intl.DateTimeFormat(activeLocale(lang), full);
    formatters.set(key, format);
  }
  return format;
}

/**
 * Format a date or instant.
 *
 * @param {Date | number | string} value
 * @param {Intl.DateTimeFormatOptions} options
 * @returns {string}
 */
export function formatDate(value, options) {
  return dateTimeFormat(options).format(new Date(value));
}

/**
 * Format a number in the current language.
 *
 * @param {number} value
 * @param {Intl.NumberFormatOptions} [options]
 * @returns {string}
 */
export function formatNumber(value, options) {
  return new Intl.NumberFormat(activeLocale(), options).format(value);
}

/**
 * Join items as "a, b and c" ("a, b y c" in Spanish).
 *
 * @param {string[]} items
 * @param {"conjunction" | "disjunction"} [type]
 * @returns {string}
 */
export function formatList(items, type = "conjunction") {
  return new Intl.ListFormat(activeLocale(), { style: "long", type }).format(
    items,
  );
}

/**
 * A length of time in whole minutes as words ("2 hours 30 minutes",
 * "2 horas y 30 minutos") or, with `compact`, as "2 h 30 min".
 *
 * @param {number} minutes Non-negative whole minutes.
 * @param {{compact?: boolean}} [options]
 * @returns {string}
 */
export function formatDuration(minutes, { compact = false } = {}) {
  const total = Math.max(0, Math.round(Number(minutes) || 0));
  const hours = Math.floor(total / 60);
  const rest = total % 60;
  const style = compact ? "short" : "long";
  const h = t(`common.duration.${style}.hours`, { count: hours });
  const m = t(`common.duration.${style}.minutes`, { count: rest });
  if (!hours) return m;
  return rest
    ? t(`common.duration.${style}.both`, { hours: h, minutes: m })
    : h;
}

/**
 * Whether `lang` writes times on a 24-hour clock (exported for tests and for
 * code that has to choose a layout).
 *
 * @param {"en" | "es"} lang
 * @returns {boolean}
 */
export function uses24HourClock(lang) {
  return hourCycleFor(lang) === "h23";
}
