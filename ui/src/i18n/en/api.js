/** English text the API client builds itself (server text arrives as sent). */
export default {
  "api.serverError":
    "The server could not complete the request. Please try again.",
  "api.noCalendar": "The server did not return a calendar file.",
  "api.tooLarge": "The file is too large to upload.",
  "api.rateLimitedWait": "Too many requests. Try again in {seconds} seconds.",
  "api.rateLimited": "Too many requests. Try again shortly.",
  "api.checkFields": "Check the required fields and try again.",
  "api.invalidValue": "Invalid value",
  "api.problem.missing": "Field required",
  "api.andMore": "and {count} more",
  "api.problem": "{where}: {text}",
  "api.fieldWithItems": "{field} ({items})",
  "api.itemNumber": "{item} {number}",

  // Student-facing names for request fields that FastAPI reports in `loc`.
  "api.field.title": "Assignment",
  "api.field.course": "Course",
  "api.field.due": "Due date",
  "api.field.minutes": "Time needed",
  "api.field.priority": "Priority",
  "api.field.source": "Source",
  "api.field.page": "Page",
  "api.field.excerpt": "Excerpt",
  "api.field.timezone": "Time zone",
  "api.field.text": "Assignment instructions",
  "api.field.file": "File",
  "api.field.start": "Start",
  "api.field.end": "End",
  "api.field.label": "Label",
  "api.field.entry_id": "Work entry",
  "api.field.daily_max_minutes": "Daily study limit",
  "api.field.study_start": "Study hours start",
  "api.field.study_end": "Study hours end",
  "api.field.start_date": "First day",
  "api.field.message": "Message",

  // Collections whose items are numbered for the student ("task 2").
  "api.item.tasks": "task",
  "api.item.blocked": "blocked period",
  "api.item.other": "item",
};
