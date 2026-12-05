/** Path and choices for the calendar-reminder setting. */

/** Read (GET) or save (PUT) how long before a session the calendar reminds. */
export const REMINDERS = "/api/scheduling/reminders";

/** The offered lead times, in minutes; 0 is Off. */
export const REMINDER_CHOICES = [
  [0, "Off"],
  [5, "5 minutes before"],
  [10, "10 minutes before"],
  [15, "15 minutes before"],
  [30, "30 minutes before"],
];
