/**
 * Pure helpers that turn saved work and a schedule into plain-language
 * summaries and calendar blocks.
 *
 * The solver works in 30-minute blocks, so a two-hour session arrives as four
 * records. `mergeSessions` joins back-to-back blocks of the same assignment so
 * the calendar shows one "Lab report, 4:00–6:00 PM" instead of four cards.
 * The other helpers feed the summary at the top of the page.
 */

import {
  dateTimeFormat,
  formatDuration,
  uses24HourClock,
} from "./i18n/format.js";
import { t } from "./i18n/index.js";
import { resolveLanguage } from "./i18n/language.js";

/**
 * A title without a trailing full stop, as extracted from prose
 * ("Final project report." becomes "Final project report").
 *
 * @param {string} title
 * @returns {string}
 */
export function cleanTitle(title) {
  return String(title ?? "")
    .trim()
    .replace(/\.$/, "");
}

/**
 * The short name for tight spaces such as calendar blocks: the clean title
 * without a trailing parenthetical ("Lab Report 4 (indexing benchmark)."
 * becomes "Lab Report 4"). The full title stays in tooltips and labels.
 *
 * @param {string} title
 * @returns {string}
 */
export function shortTitle(title) {
  const clean = cleanTitle(title);
  const short = clean.replace(/\s*\([^()]*\)$/, "").trim();
  return short || clean;
}

/**
 * "2 hours 30 minutes", "1 hour", "45 minutes" ("2 horas y 30 minutos" in
 * Spanish).
 *
 * @param {number} minutes Non-negative whole minutes.
 * @returns {string}
 */
export function durationWords(minutes) {
  return formatDuration(clampMinutes(minutes));
}

/** Whole, non-negative minutes from any input. */
function clampMinutes(minutes) {
  return Math.max(0, Math.round(Number(minutes) || 0));
}

/**
 * Compact form for tight spaces: "2 h 30 min", "1 h", "45 min".
 *
 * @param {number} minutes Non-negative whole minutes.
 * @returns {string}
 */
export function durationShort(minutes) {
  return formatDuration(clampMinutes(minutes), { compact: true });
}

/**
 * Join back-to-back sessions of the same assignment into one block.
 *
 * @param {{task_id: string, start: string, end: string}[]} sessions
 * @returns {{task_id: string, start: string, end: string, parts: object[]}[]}
 *   Blocks in start order; `parts` are the original sessions inside each.
 */
export function mergeSessions(sessions) {
  const sorted = [...(sessions ?? [])]
    .filter((s) => s && !Number.isNaN(Date.parse(s.start)))
    .sort((a, b) => Date.parse(a.start) - Date.parse(b.start));
  const blocks = [];
  for (const session of sorted) {
    const last = blocks.at(-1);
    if (
      last &&
      last.task_id === session.task_id &&
      Date.parse(last.end) === Date.parse(session.start)
    ) {
      last.end = session.end;
      last.parts.push(session);
    } else {
      blocks.push({
        task_id: session.task_id,
        start: session.start,
        end: session.end,
        parts: [session],
      });
    }
  }
  return blocks;
}

/**
 * A stable key for one session: its assignment and start instant. Offsets
 * are normalised, so "...Z" and "...+00:00" name the same session.
 *
 * @param {string} taskId
 * @param {string} start ISO timestamp.
 * @returns {string}
 */
export function checkInKey(taskId, start) {
  return `${taskId}|${Date.parse(start)}`;
}

/**
 * Sessions that have ended and still wait for a check-in.
 *
 * @param {object[]} sessions Schedule sessions (30-minute blocks).
 * @param {{task_id: string, start: string}[]} checkIns Recorded check-ins.
 * @param {Date} [now]
 * @returns {object[]} Blocks from `mergeSessions`, in start order.
 */
export function awaitingCheckIn(sessions, checkIns, now = new Date()) {
  const answered = new Set(
    (checkIns ?? []).map((c) => checkInKey(c.task_id, c.start)),
  );
  return mergeSessions(sessions).filter(
    (block) =>
      Date.parse(block.end) <= now.getTime() &&
      !answered.has(checkInKey(block.task_id, block.start)),
  );
}

/**
 * Today's sessions that can still be started: blocks on today's local date
 * (in the plan's zone) or in progress, that have not ended and have no
 * check-in yet. Ended ones wait in "How did it go?" instead.
 *
 * @param {object[]} sessions Schedule sessions (30-minute blocks).
 * @param {{task_id: string, start: string}[]} checkIns Recorded check-ins.
 * @param {string} timeZone IANA zone of the plan.
 * @param {Date} [now]
 * @returns {object[]} Blocks from `mergeSessions`, in start order.
 */
export function todayBlocks(sessions, checkIns, timeZone, now = new Date()) {
  const answered = new Set(
    (checkIns ?? []).map((c) => checkInKey(c.task_id, c.start)),
  );
  const today = localDay(now, timeZone);
  return mergeSessions(sessions).filter(
    (block) =>
      Date.parse(block.end) > now.getTime() &&
      // In progress counts too, even when it began before midnight.
      (localDay(block.start, timeZone) === today ||
        Date.parse(block.start) <= now.getTime()) &&
      !answered.has(checkInKey(block.task_id, block.start)),
  );
}

/**
 * Total minutes across sessions that have not ended yet.
 *
 * @param {object[]} sessions Schedule sessions.
 * @param {Date} [now]
 * @returns {number}
 */
export function plannedMinutes(sessions, now = new Date()) {
  let total = 0;
  for (const s of sessions ?? []) {
    const end = Date.parse(s.end);
    const start = Date.parse(s.start);
    if (Number.isNaN(end) || Number.isNaN(start) || end <= now.getTime())
      continue;
    total += (end - Math.max(start, now.getTime())) / 60000;
  }
  return Math.round(total);
}

/**
 * How many distinct local days the remaining sessions fall on.
 *
 * @param {object[]} sessions Schedule sessions.
 * @param {string} timeZone IANA zone.
 * @param {Date} [now]
 * @returns {number}
 */
export function studyDays(sessions, timeZone, now = new Date()) {
  const format = dayKeyFormat(timeZone);
  const days = new Set();
  for (const s of sessions ?? []) {
    if (Date.parse(s.end) <= now.getTime()) continue;
    days.add(format.format(new Date(s.start)));
  }
  return days.size;
}

/**
 * The first block that has not ended yet, merged with its neighbours.
 *
 * @param {object[]} sessions Schedule sessions.
 * @param {Date} [now]
 * @returns {object|null} A block from `mergeSessions`.
 */
export function nextBlock(sessions, now = new Date()) {
  return (
    mergeSessions(sessions).find((b) => Date.parse(b.end) > now.getTime()) ??
    null
  );
}

/**
 * Remaining work across saved assignments, and the deadlines that bound it.
 *
 * @param {object[]} tasks Saved assignments (`minutes` is what is left).
 * @param {Date} [now]
 * @returns {{minutes: number, open: object[], nextDue: object|null, lastDue: object|null}}
 *   `open` are unfinished assignments due in the future, soonest first.
 */
export function remainingWork(tasks, now = new Date()) {
  const open = (tasks ?? [])
    .filter((t) => Number(t.minutes) > 0 && Date.parse(t.due) > now.getTime())
    .sort((a, b) => Date.parse(a.due) - Date.parse(b.due));
  return {
    minutes: open.reduce((sum, t) => sum + Number(t.minutes), 0),
    open,
    nextDue: open[0] ?? null,
    lastDue: open.at(-1) ?? null,
  };
}

const dayKeyFormats = new Map();

/** Cached "YYYY-MM-DD"-like key formatter for a zone. */
function dayKeyFormat(timeZone) {
  let format = dayKeyFormats.get(timeZone);
  if (!format) {
    format = new Intl.DateTimeFormat("en-CA", {
      timeZone,
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
    });
    dayKeyFormats.set(timeZone, format);
  }
  return format;
}

/**
 * Local calendar date of an instant, as YYYY-MM-DD.
 *
 * @param {string|Date} instant
 * @param {string} timeZone IANA zone.
 * @returns {string}
 */
export function localDay(instant, timeZone) {
  return dayKeyFormat(timeZone).format(new Date(instant));
}

/**
 * "today", "tomorrow", or a weekday and date such as "Thu, Dec 3".
 *
 * @param {string|Date} instant
 * @param {string} timeZone IANA zone.
 * @param {Date} [now]
 * @returns {string}
 */
export function relativeDay(instant, timeZone, now = new Date()) {
  const day = localDay(instant, timeZone);
  const today = localDay(now, timeZone);
  const tomorrow = localDay(new Date(now.getTime() + 864e5), timeZone);
  if (day === today) return t("common.today");
  if (day === tomorrow) return t("common.tomorrow");
  return dateTimeFormat({
    timeZone,
    weekday: "short",
    month: "short",
    day: "numeric",
  }).format(new Date(instant));
}

/**
 * "4:00 PM" in a zone, without the zone name.
 *
 * @param {string|Date} instant
 * @param {string} timeZone IANA zone.
 * @returns {string}
 */
export function clock(instant, timeZone) {
  return dateTimeFormat({
    timeZone,
    hour: "numeric",
    minute: "2-digit",
  }).format(new Date(instant));
}

/**
 * "4:00–5:30 PM", or "11:00 AM–1:00 PM" when the halves differ.
 *
 * On the two days a year when clocks change, the same local time can occur
 * twice (or not at all), so `withZone` appends the zone abbreviation
 * ("1:00–1:30 AM EST") to keep the two copies apart.
 *
 * @param {string|Date} start
 * @param {string|Date} end
 * @param {string} timeZone IANA zone.
 * @param {boolean} [withZone]
 * @returns {string}
 */
export function clockRange(start, end, timeZone, withZone = false) {
  const a = clock(start, timeZone);
  const b = clock(end, timeZone);
  // Only the 12-hour clock has an AM/PM half to share; "16:00–17:30" never
  // does. Splitting on a space is safe for en-US, which separates the half.
  const [aTime, aHalf] = a.split(" ");
  const [, bHalf] = b.split(" ");
  const shareHalf =
    !uses24HourClock(resolveLanguage()) && aHalf && aHalf === bHalf;
  const range = shareHalf ? `${aTime}–${b}` : `${a}–${b}`;
  if (!withZone) return range;
  const zone = dateTimeFormat({
    timeZone,
    timeZoneName: "short",
  })
    .formatToParts(new Date(start))
    .find((p) => p.type === "timeZoneName")?.value;
  return zone ? `${range} ${zone}` : range;
}

/**
 * A friendly name for a zone, such as "Eastern Time".
 *
 * @param {string} timeZone IANA zone.
 * @returns {string} Falls back to the zone id.
 */
export function zoneName(timeZone) {
  try {
    const part = dateTimeFormat({
      timeZone,
      timeZoneName: "longGeneric",
    })
      .formatToParts(new Date())
      .find((p) => p.type === "timeZoneName");
    return part?.value || timeZone;
  } catch {
    return timeZone;
  }
}

/**
 * The city part of a zone id: "America/New_York" -> "New York".
 *
 * @param {string} timeZone IANA zone.
 * @returns {string}
 */
export function zoneCity(timeZone) {
  return String(timeZone).split("/").at(-1).replaceAll("_", " ");
}

/** Number of calendar colours defined in the stylesheet. */
export const COLOR_SLOTS = 6;

/**
 * Give each assignment its own calendar colour, in deadline order, so
 * neighbouring blocks are easy to tell apart and colours stay stable while
 * the list does not change.
 *
 * @param {{id: string, due?: string}[]} tasks
 * @returns {Map<string, number>} Assignment id to colour slot.
 */
export function colorSlots(tasks) {
  const ordered = [...(tasks ?? [])].sort(
    (a, b) =>
      (Date.parse(a.due) || 0) - (Date.parse(b.due) || 0) ||
      String(a.id).localeCompare(String(b.id)),
  );
  return new Map(ordered.map((t, i) => [t.id, i % COLOR_SLOTS]));
}
