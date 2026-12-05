/**
 * Rest rules in the browser: the API's shape, the editor's form state and a
 * calm one-line summary.
 *
 * The server keeps rest rules with the workspace limits (`rest` in
 * `GET /api/scheduling/constraints`) as `{days_off: ["sunday", ...],
 * meals: [{start, end}], no_study_after, no_study_before}`, with local
 * "HH:MM" times or null. `PUT /api/scheduling/constraints/rest` replaces them
 * alone, revision-checked like the limits.
 */
import { formatList } from "./i18n/format.js";
import { t } from "./i18n/index.js";
import { newId, timeOfDay } from "./time.js";

export const REST = "/api/scheduling/constraints/rest";
export const MAX_MEALS = 3;

/**
 * The one-tap "allow this once" label offered when rest is why a plan won't
 * fit, in the current language. Call it when rendering.
 *
 * @returns {string}
 */
export function allowRestOnceLabel() {
  return t("rest.allowOnce");
}

/**
 * @deprecated English only; kept so ScheduleDraft and InfeasibleHelp keep
 * working until they call `allowRestOnceLabel()` instead.
 */
export const ALLOW_REST_ONCE = "Use some rest time, just this once";

/** Weekdays as the API names them, Monday first. */
export const WEEKDAYS = [
  "monday",
  "tuesday",
  "wednesday",
  "thursday",
  "friday",
  "saturday",
  "sunday",
];

/** A weekday's short label ("Mon" / "Lun") for the day chips. */
export function weekdayShort(day) {
  return t(`rest.weekday.${day}.short`);
}

/** A weekday's full name ("Monday" / "Lunes"), read aloud by screen readers. */
export function weekdayName(day) {
  return t(`rest.weekday.${day}.name`);
}

/** Meal windows offered when the student adds one, in this order. */
export const MEAL_DEFAULTS = [
  ["12:00", "13:00"],
  ["18:00", "19:00"],
  ["07:30", "08:00"],
];

/** Trim a server time ("22:00" or "22:00:00") to what a time input shows. */
function hhmm(value) {
  return typeof value === "string" ? value.slice(0, 5) : "";
}

/** Convert the server's rest rules into editable form state. */
export function toRestForm(rest) {
  const days = Array.isArray(rest?.days_off) ? rest.days_off : [];
  return {
    daysOff: WEEKDAYS.filter((day) => days.includes(day)),
    meals: (Array.isArray(rest?.meals) ? rest.meals : []).map((m) => ({
      key: newId(),
      start: hhmm(m?.start),
      end: hhmm(m?.end),
    })),
    after: hhmm(rest?.no_study_after),
    before: hhmm(rest?.no_study_before),
  };
}

/** Build the PUT body from form state; `revision` is the one last loaded. */
export function toRestBody(form, revision) {
  const body = {
    days_off: form.daysOff,
    meals: form.meals.map(({ start, end }) => ({ start, end })),
    no_study_after: form.after || null,
    no_study_before: form.before || null,
  };
  if (Number.isInteger(revision)) body.revision = revision;
  return body;
}

/**
 * One calm sentence describing the rules, or null when there are none.
 *
 * @param {object} form Form state from `toRestForm`.
 */
export function restSummary(form) {
  const parts = [];
  const names = WEEKDAYS.filter((day) => form.daysOff.includes(day)).map(
    (day) => t(`rest.weekday.${day}.plural`),
  );
  if (names.length)
    parts.push(t("rest.summary.daysOff", { days: formatList(names) }));
  if (form.meals.length) {
    const meals = form.meals.map((m) =>
      t("rest.summary.mealRange", {
        start: timeOfDay(m.start),
        end: timeOfDay(m.end),
      }),
    );
    parts.push(t("rest.summary.meals", { times: formatList(meals) }));
  }
  if (form.before)
    parts.push(t("rest.summary.before", { time: timeOfDay(form.before) }));
  if (form.after)
    parts.push(t("rest.summary.after", { time: timeOfDay(form.after) }));
  return parts.length
    ? t("rest.summary.sentence", { parts: capitalize(formatList(parts)) })
    : null;
}

function capitalize(text) {
  return text.charAt(0).toUpperCase() + text.slice(1);
}
