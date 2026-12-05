/** Path and choices for the calendar-reminder setting. */
import { t } from "./i18n/index.js";

/** Read (GET) or save (PUT) how long before a session the calendar reminds. */
export const REMINDERS = "/api/scheduling/reminders";

/** The offered lead times, in minutes; 0 is Off. */
export const REMINDER_CHOICES = [0, 5, 10, 15, 30];

/**
 * The menu label for a lead time, in the current language ("Off",
 * "10 minutes before"). Call it when rendering, never at import time.
 *
 * @param {number} minutes One of `REMINDER_CHOICES`.
 * @returns {string}
 */
export function reminderLabel(minutes) {
  return minutes
    ? t("calendarReminders.before", { count: minutes })
    : t("calendarReminders.off");
}
