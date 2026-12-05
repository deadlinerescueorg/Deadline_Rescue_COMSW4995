/** English text for the app shell (App.jsx): steps, settings wrappers, toasts. */
export default {
  "app.working": "Working…",
  "app.error.generic": "Something went wrong. Try again.",
  "app.error.restorePlan": "Could not restore the approved plan. {message}",
  "app.retry": "Try again",
  "app.settings": "Settings",
  "app.inputsChanged":
    "Your details changed, so this plan was set aside. Replan to update it.",
  "app.windowChanged":
    "The planning dates changed. Make a plan for the new dates.",

  // The three-step track and its panels.
  "app.steps.label": "Steps",
  "app.steps.add": "Add work",
  "app.steps.check": "Check details",
  "app.steps.plan": "Your plan",
  "app.steps.done": "(done)",
  "app.intake.legend": "Assignment intake",
  "app.addWork.doneAdding": "Done adding",
  "app.addWork.noDocument": "No document?",
  "app.addWork.byHand": "Type one in by hand",
  "app.check.hint": "Fix anything that looks off, then save.",
  "app.tabs.label": "Sections",
  "app.tabs.plan": "Plan",
  "app.tabs.assistant": "Assistant",

  // The one-line summary of the add-work step once it is collapsed.
  "app.stepSummary.base": "{title}, {progress}.",
  "app.stepSummary.withCalendars": "{title}, {progress}, {calendars}.",
  "app.stepSummary.saved": {
    one: "{count} assignment saved",
    other: "{count} assignments saved",
  },
  "app.stepSummary.found": {
    one: "{count} found so far",
    other: "{count} found so far",
  },
  "app.stepSummary.calendars": {
    one: "{count} calendar",
    other: "{count} calendars",
  },
  "app.addMore": "Add more",
  "app.addCalendar": "Add a calendar",

  // Names shown in "Something went wrong in {name}".
  "app.boundary.intake": "assignment intake",
  "app.boundary.schedule": "the schedule",
  "app.boundary.assignments": "your assignments",
  "app.boundary.assistant": "the planning assistant",
  "app.boundary.settings": "settings",

  // Settings drawer wrappers.
  "app.settings.planningDates": "Planning dates",
  "app.history.title": "Plan history",
  "app.history.latest": "Latest plan, made {time}",
  "app.history.numbered": "Plan {number}, made {time}",
  "app.history.session": "{title}: {start} to {end}",
  "app.history.remake": "Make a new draft from this plan",
  "app.history.empty": "No plans yet.",
  "app.history.cannotRestore": "This schedule could not be restored.",

  // Results of actions.
  "app.pace.unchanged": "Those estimates had already changed.",
  "app.pace.updated": {
    one: "Updated {count} estimate. Rechecking your plan.",
    other: "Updated {count} estimates. Rechecking your plan.",
  },
  "app.extract.reading": "Reading your syllabus… this can take a minute or two",
  "app.extract.none":
    "No assignments found in that. Try pasting the part with the due date, or add one by hand.",
  "app.extract.nothingNew":
    "Nothing new: every assignment found is already in your list.",
  // Spanish agrees in number ("encontrada(s)"), so there are two keys.
  "app.extract.foundOne": "found. Check the details below",
  "app.extract.foundMany": "found. Check the details below",
  "app.extract.fromAssistant": "from the assistant to check",
  "app.extract.assistantDuplicate":
    "The assistant’s assignments are already in your list to check.",
  "app.confirm.savedNext": {
    one: "{count} assignment saved. Next, make your plan.",
    other: "{count} assignments saved. Next, make your plan.",
  },
  "app.confirm.savedReplan": {
    one: "{count} assignment saved. Rechecking your plan.",
    other: "{count} assignments saved. Rechecking your plan.",
  },
  "app.confirm.skippedDocuments": {
    one: "The assistant will only see short excerpts from one document: its full text was not kept. You can manage saved documents in Settings.",
    other:
      "The assistant will only see short excerpts from {count} documents: its full text was not kept. You can manage saved documents in Settings.",
  },
  "app.calendar.replaced": {
    one: "Updated {source}: {count} busy time now saved.",
    other: "Updated {source}: {count} busy times now saved.",
  },
  "app.calendar.added": {
    one: "Added {source}: {count} busy time. Plans will work around them.",
    other: "Added {source}: {count} busy times. Plans will work around them.",
  },
  "app.work.saved": "Progress saved.",
  "app.finishEarly.done":
    "Done early — nice. We’ll remember you’re quicker at these.",
  "app.priority.saved": "Priority saved. Make the plan again to use it.",
  "app.kind.saved": "Saved. Make the plan again to spread its review.",
  "app.stage.added": "Step added.",
  "app.stage.movedAll":
    "Moved {moved} from {name}’s estimate, so your total stays the same.",
  "app.stage.movedSome":
    "Moved {moved} from {name}’s estimate; it keeps {kept} for its final step.",
  "app.stage.reordered": "Steps reordered. Make the plan again to use it.",

  // Removing things (confirmations and results).
  "app.remove.task.unavailable":
    "Removing assignments is not available on this server.",
  "app.remove.calendar.unavailable":
    "Removing calendars is not available on this server.",
  "app.remove.workspace.unavailable":
    "Deleting all data is not available on this server.",
  "app.remove.confirm":
    "Remove “{title}”? Minutes already logged still count toward your daily limit. This cannot be undone.",
  "app.remove.confirmWithSteps":
    "Remove “{title}”? Its steps go with it. Minutes already logged still count toward your daily limit. This cannot be undone.",
  "app.remove.alreadyRemoved": "“{title}” was already removed.",
  "app.remove.removed": "Removed “{title}”.",
  "app.clearFinished.confirm": {
    one: "Remove {count} finished assignment? Minutes already logged still count toward your daily limit. This cannot be undone.",
    other:
      "Remove {count} finished assignments? Minutes already logged still count toward your daily limit. This cannot be undone.",
  },
  "app.clearFinished.unavailable":
    "Clearing finished assignments is not available on this server.",
  "app.clearFinished.done": {
    one: "Removed {count} finished assignment.",
    other: "Removed {count} finished assignments.",
  },
  "app.removeCalendar.confirm":
    "Remove the busy times imported from {source}? You can import the file again later.",
  "app.removeCalendar.alreadyRemoved":
    "The busy times from {source} were already removed.",
  "app.removeCalendar.removed": "Removed the busy times from {source}.",
  "app.deleteAll.done": "All your data was deleted. You’re starting fresh.",
};
