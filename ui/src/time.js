/**
 * Time-zone, date and identifier helpers shared by the planning screens.
 *
 * Everything that is expensive to build (the browser's zone list,
 * `Intl.DateTimeFormat` instances) is created once and cached, because the
 * app re-renders on every keystroke in a form.
 */

import { dateTimeFormat, uses24HourClock } from "./i18n/format.js";
import { resolveLanguage } from "./i18n/language.js";

/** Days in the planning window the scheduler and calendar import use. */
export const WINDOW_DAYS = 14;

let zoneList;
let zoneSet;
const partFormats = new Map();

/**
 * Sorted IANA zone names this browser knows, computed once per page.
 *
 * @returns {readonly string[]} Empty when `Intl.supportedValuesOf` is missing.
 */
export function timeZones() {
  zoneList ??= Object.freeze(Intl.supportedValuesOf?.("timeZone") ?? []);
  return zoneList;
}

/**
 * Whether `zone` is exactly one of the listed zones (cheap; for typing).
 *
 * @param {string} zone Candidate zone name.
 * @returns {boolean}
 */
export function isListedZone(zone) {
  zoneSet ??= new Set(timeZones());
  return zoneSet.has(zone);
}

/**
 * Whether the runtime accepts `zone`, including aliases such as "UTC".
 *
 * @param {string} zone Candidate zone name.
 * @returns {boolean}
 */
export function isTimeZone(zone) {
  if (typeof zone !== "string" || !zone.trim()) return false;
  try {
    new Intl.DateTimeFormat("en-US", { timeZone: zone });
    return true;
  } catch {
    return false;
  }
}

/**
 * Today's date on this device as YYYY-MM-DD, evaluated at call time so a tab
 * left open overnight does not keep yesterday's date.
 *
 * @param {Date} [now] Instant to use (tests pass a fixed one).
 * @returns {string}
 */
export function localToday(now = new Date()) {
  const pad = (n) => String(n).padStart(2, "0");
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}

/** The browser's own zone, or New York when it cannot tell. */
export function deviceTimeZone() {
  return Intl.DateTimeFormat().resolvedOptions().timeZone || "America/New_York";
}

/**
 * Format an instant as a medium date and short time in `zone`, in the
 * current language.
 *
 * Formatters are cached per language and zone. Unparsable values or unknown zones fall
 * back to the raw value instead of throwing during render.
 *
 * @param {string} value ISO 8601 instant.
 * @param {string} zone IANA zone.
 * @returns {string}
 */
export function formatInstant(value, zone) {
  try {
    // `dateTimeFormat` caches per language, so no cache is kept here.
    return dateTimeFormat({
      timeZone: zone,
      dateStyle: "medium",
      timeStyle: "short",
    }).format(new Date(value));
  } catch {
    return value;
  }
}

/**
 * Format a time as "9:41 AM" in `zone` (or the device zone).
 *
 * @param {Date} instant Time to show.
 * @param {string} [zone] IANA zone.
 * @returns {string}
 */
export function formatClock(instant, zone) {
  try {
    return dateTimeFormat({
      timeZone: zone,
      hour: "numeric",
      minute: "2-digit",
    }).format(instant);
  } catch {
    return dateTimeFormat({ hour: "numeric", minute: "2-digit" }).format(
      instant,
    );
  }
}

/**
 * Format a wall-clock "HH:MM" (or "HH:MM:SS") string as "9 AM" or "9:30 PM".
 * Unparsable input is returned unchanged.
 *
 * @param {string} value Time of day as the server stores it.
 * @returns {string}
 */
export function timeOfDay(value) {
  const match = /^(\d{1,2}):(\d{2})(?::\d{2})?$/.exec(value ?? "");
  if (!match) return String(value ?? "");
  const hour = Number(match[1]);
  const minute = match[2];
  if (hour > 24) return value;
  // 24-hour languages show "09:00" / "21:30" rather than AM/PM, with the
  // same two-digit hour that `Intl` gives, so a grid never mixes "9:00" and
  // "09:00".
  if (uses24HourClock(resolveLanguage())) {
    return `${String(hour % 24).padStart(2, "0")}:${minute}`;
  }
  const clock = hour % 12 || 12;
  const suffix = hour % 24 < 12 ? "AM" : "PM";
  return `${clock}${minute === "00" ? "" : `:${minute}`} ${suffix}`;
}

/** Cached formatter that splits an instant into numeric wall-clock parts. */
function partsFormat(zone) {
  let format = partFormats.get(zone);
  if (!format) {
    format = new Intl.DateTimeFormat("en-US", {
      timeZone: zone,
      hourCycle: "h23",
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
    });
    partFormats.set(zone, format);
  }
  return format;
}

/** Wall-clock fields of `ms` in `zone`, as numbers. */
function wallClock(ms, zone) {
  const fields = {};
  for (const { type, value } of partsFormat(zone).formatToParts(ms))
    fields[type] = Number(value);
  return fields;
}

/** Minutes `zone` is ahead of UTC at instant `ms`. */
function offsetMinutes(ms, zone) {
  const f = wallClock(ms, zone);
  const asUtc = Date.UTC(
    f.year,
    f.month - 1,
    f.day,
    f.hour,
    f.minute,
    f.second,
  );
  return Math.round((asUtc - Math.floor(ms / 1000) * 1000) / 60000);
}

const pad2 = (n) => String(n).padStart(2, "0");

/**
 * Convert a `datetime-local` value read as wall time in `zone` to an aware
 * ISO 8601 string with that zone's UTC offset, e.g.
 * ("2026-11-26T18:00", "America/New_York") -> "2026-11-26T18:00:00-05:00".
 *
 * A wall time skipped by a daylight-saving jump moves forward by the length
 * of the jump (02:30 becomes 03:30); a repeated wall time resolves to its
 * first occurrence. This matches Temporal's "compatible" disambiguation.
 *
 * @param {string} local "YYYY-MM-DDTHH:MM" (seconds optional).
 * @param {string} zone IANA zone.
 * @returns {string|null} Null for empty or malformed input or unknown zones.
 */
export function zonedToIso(local, zone) {
  const match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/.exec(local ?? "");
  if (!match || !isTimeZone(zone)) return null;
  const [year, month, day, hour, minute] = match.slice(1).map(Number);
  const wall = Date.UTC(year, month - 1, day, hour, minute);
  // Try the offsets in force just before and after this wall time; the
  // earlier matching instant wins, as for a repeated hour.
  const candidates = [
    wall - offsetMinutes(wall - 864e5, zone) * 6e4,
    wall - offsetMinutes(wall + 864e5, zone) * 6e4,
  ].sort((a, b) => a - b);
  const exact = candidates.find(
    (ms) => ms + offsetMinutes(ms, zone) * 6e4 === wall,
  );
  const instant = exact ?? candidates[1];
  return isoWithOffset(instant, zone);
}

/** Format instant `ms` as wall time in `zone` with its numeric offset. */
function isoWithOffset(ms, zone) {
  const f = wallClock(ms, zone);
  const offset = offsetMinutes(ms, zone);
  const sign = offset < 0 ? "-" : "+";
  const abs = Math.abs(offset);
  return (
    `${f.year}-${pad2(f.month)}-${pad2(f.day)}T${pad2(f.hour)}:` +
    `${pad2(f.minute)}:00${sign}${pad2(Math.floor(abs / 60))}:${pad2(abs % 60)}`
  );
}

/**
 * Show an aware ISO instant as a `datetime-local` value in `zone`.
 *
 * @param {string} iso ISO 8601 instant.
 * @param {string} zone IANA zone.
 * @returns {string} "YYYY-MM-DDTHH:MM", or "" when either input is invalid.
 */
export function isoToZonedLocal(iso, zone) {
  const ms = Date.parse(iso);
  if (Number.isNaN(ms) || !isTimeZone(zone)) return "";
  const f = wallClock(ms, zone);
  return `${f.year}-${pad2(f.month)}-${pad2(f.day)}T${pad2(f.hour)}:${pad2(f.minute)}`;
}

/** Date-range formatter in the current language (cached by `dateTimeFormat`). */
const rangeFormat = () =>
  dateTimeFormat({
    month: "short",
    day: "numeric",
    year: "numeric",
    timeZone: "UTC",
  });

/**
 * Describe the planning window that starts on `startDate`, e.g.
 * "Nov 25 – Dec 8, 2026".
 *
 * @param {string} startDate YYYY-MM-DD.
 * @returns {string} Empty when the date is invalid.
 */
export function windowRange(startDate) {
  const first = new Date(`${startDate}T00:00:00Z`);
  if (Number.isNaN(first.getTime())) return "";
  const last = new Date(first);
  last.setUTCDate(last.getUTCDate() + WINDOW_DAYS - 1);
  return rangeFormat().formatRange(first, last);
}

/**
 * Whether a date input value is a complete first day worth planning from.
 *
 * Date inputs report every keystroke: a cleared field gives "", and typing
 * a year digit by digit gives "0002-…", "0020-…", "0202-…" first. Only real
 * dates in 2000–2099 count, so those intermediate values are never used.
 *
 * @param {string | undefined} value `YYYY-MM-DD` from a date input.
 * @returns {boolean}
 */
export function isPlanningDay(value) {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value ?? "");
  if (!match) return false;
  const [year, month, day] = match.slice(1).map(Number);
  if (year < 2000 || year > 2099) return false;
  const date = new Date(Date.UTC(year, month - 1, day));
  return date.getUTCMonth() === month - 1 && date.getUTCDate() === day;
}

/**
 * A random RFC 4122 version 4 UUID.
 *
 * `crypto.randomUUID` only exists in secure contexts (HTTPS or localhost), so
 * a LAN address over plain HTTP falls back to `crypto.getRandomValues`.
 *
 * @returns {string}
 */
export function newId() {
  if (typeof crypto.randomUUID === "function") return crypto.randomUUID();
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, "0"));
  return [
    hex.slice(0, 4),
    hex.slice(4, 6),
    hex.slice(6, 8),
    hex.slice(8, 10),
    hex.slice(10),
  ]
    .map((group) => group.join(""))
    .join("-");
}
