/** English text for making, approving and exporting a plan (`ScheduleDraft.jsx`). */
export default {
  "scheduleDraft.failedDraft": "Could not make a plan. Try again.",
  "scheduleDraft.requestFailed": "The request failed. Try again.",
  "scheduleDraft.approvalUnconfirmed":
    "The server did not confirm approval for this version.",
  "scheduleDraft.studySession": "Study session",

  "scheduleDraft.progress.generate": "Making your plan…",
  "scheduleDraft.progress.replan": "Updating your plan…",
  "scheduleDraft.progress.approve": "Approving your plan…",
  "scheduleDraft.progress.download": "Preparing the calendar file…",

  "scheduleDraft.outcome.infeasible":
    "The work doesn’t fit in these two weeks as things stand.",
  "scheduleDraft.outcome.unresolved":
    "Planning took too long to finish. Try again, or loosen a limit in Settings.",
  "scheduleDraft.outcome.invalid_plan":
    "The plan didn’t pass its final check. Try again.",

  "scheduleDraft.approved.plain": "Plan approved.",
  "scheduleDraft.approved.covered": {
    one: "Plan approved: {duration} over {count} day. Every deadline in these two weeks is covered.",
    other:
      "Plan approved: {duration} over {count} days. Every deadline in these two weeks is covered.",
  },
  "scheduleDraft.approved.triage": {
    one: "Plan approved: {duration} over {count} day. The most important work comes first.",
    other:
      "Plan approved: {duration} over {count} days. The most important work comes first.",
  },
  "scheduleDraft.approved.partial": {
    one: "Plan approved: {duration} over {count} day.",
    other: "Plan approved: {duration} over {count} days.",
  },

  "scheduleDraft.staleProgress":
    "Saved, but the progress bars may be out of date. Reload to refresh them.",
  "scheduleDraft.focus.missed": "No problem, it happens.",
  "scheduleDraft.focus.nice": "Nice.",
  "scheduleDraft.focus.thanks": "Thanks.",
  "scheduleDraft.focus.logged": "{duration} logged.",
  "scheduleDraft.focus.focused": "You focused for {duration}.",
  "scheduleDraft.focus.longer":
    "Taking longer than planned is normal; your pace learns from it.",
  "scheduleDraft.focus.running": "Your session on {title} is still running.",
  "scheduleDraft.focus.waiting":
    "Your session on {title} is waiting for a check-in.",
  "scheduleDraft.focus.return": "Return to your session",
  "scheduleDraft.focus.fitRest": "Fit the rest into my week",

  "scheduleDraft.status.restored": "Your last draft, waiting for approval.",
  "scheduleDraft.status.triage":
    "Here’s the best plan that fits. Look it over, then approve it.",
  "scheduleDraft.status.draft": "Draft ready. Look it over, then approve it.",
  "scheduleDraft.status.stale":
    "Approved earlier, but your details changed since.",
  "scheduleDraft.status.unfit": "This approved plan no longer fits; replan.",
  "scheduleDraft.status.previousApproved":
    "Showing the previous approved plan.",
  "scheduleDraft.status.previousDraft": "Showing the previous draft.",

  "scheduleDraft.approve": "Approve this plan",
  "scheduleDraft.download": "Download calendar (.ics)",
  "scheduleDraft.replan": "Replan, keeping what I can",
  "scheduleDraft.makeNew": "Make a new draft",
  "scheduleDraft.startFresh": "Start fresh",
  "scheduleDraft.makePlan": "Make my plan",

  "scheduleDraft.triage.fallback":
    "Here’s the best plan that fits. Some work gets less time.",
  "scheduleDraft.triage.again": "Make the best plan again",
  "scheduleDraft.triage.changeRest": "Change my rest rules",
  "scheduleDraft.restOnceHint":
    "This plan uses some of your rest time, just this once. Your rest rules still apply to every plan after it.",
  "scheduleDraft.aboutPlan": "About this plan",
  "scheduleDraft.staleUnfit":
    "This approved plan no longer fits. Replan to fit your details.",
  "scheduleDraft.staleChanged":
    "Your details changed since you approved this plan. Replan to fit them.",
  "scheduleDraft.noSessions": "No study sessions left in these two weeks.",
  "scheduleDraft.excluded": {
    one: "{count} assignment falls outside these two weeks, so it isn’t in this plan.",
    other:
      "{count} assignments fall outside these two weeks, so they aren’t in this plan.",
  },
};
