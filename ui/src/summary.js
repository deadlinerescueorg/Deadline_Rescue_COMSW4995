/**
 * The words at the top of the page: one headline and one supporting line
 * for each state the student can be in, from an empty workspace to an
 * approved plan. Kept apart from the component so the copy can be tested
 * on its own.
 */
import {
  durationWords,
  plannedMinutes,
  remainingWork,
  studyDays,
} from "./plan.js";

const dueDay = (iso, timeZone) =>
  new Intl.DateTimeFormat("en-US", {
    timeZone,
    weekday: "short",
    month: "short",
    day: "numeric",
  }).format(new Date(iso));

/**
 * Choose the headline and supporting line for the current state.
 *
 * @returns {{title: string, detail: string, action?: "plan"|"add"|"review"}}
 */
export function summary({ ready, tasks, drafts, planState, timeZone, now }) {
  if (!ready) return { title: "Getting your plan ready…", detail: "" };
  const work = remainingWork(tasks, now);
  const phase = planState?.phase ?? "none";
  const sessions = planState?.sessions ?? [];
  if (drafts.length) {
    const attention = drafts.filter((d) => !d.due || !d.minutes).length;
    const n = drafts.length;
    return {
      title: `Check ${n === 1 ? "this assignment" : `these ${n} assignments`}, then we’ll plan.`,
      detail: attention
        ? `${attention === n ? (n === 1 ? "It needs" : "They need") : `${attention} of them ${attention === 1 ? "needs" : "need"}`} a due date or a time estimate from you.`
        : "Everything was found. Save them when they look right.",
      action: "review",
    };
  }
  if (!tasks.length) {
    return {
      title: "Let’s get you a plan.",
      detail:
        "Add what’s due and when. We’ll fit the work around the rest of your week.",
      action: "add",
    };
  }
  if (phase === "infeasible") {
    return {
      title: "This stretch is tight, but there are options.",
      detail:
        "There’s more work than free time before some deadlines. A small change below can make it fit.",
    };
  }
  if (phase === "stale") {
    return {
      title: "Your plan needs a quick refresh.",
      detail:
        "Something changed since you approved it. Replan and it will fit the new details.",
      action: "plan",
    };
  }
  if (!work.open.length) {
    const overdue = tasks.filter(
      (t) => Number(t.minutes) > 0 && !(Date.parse(t.due) > now.getTime()),
    ).length;
    if (overdue) {
      return {
        title: "Some deadlines have passed.",
        detail: `${overdue === 1 ? "One assignment still has" : `${overdue} assignments still have`} time left on it. Log what you finished, or remove what no longer matters.`,
      };
    }
    return {
      title: "Everything’s done. Nice work.",
      detail: "Add the next assignment whenever it comes in.",
      action: "add",
    };
  }
  const hours = durationWords(work.minutes);
  const last = dueDay(work.lastDue.due, timeZone);
  if (phase === "working") {
    return {
      title: "Fitting your work around your week…",
      detail: `${hours} of work, due by ${last}.`,
    };
  }
  if (phase === "triage") {
    // The headline keeps to what happened and what gets less time. The
    // server's "Here's why: …" reason (scheduling/explain.py) stays in the
    // plan panel below, so the top of the page reads as reassurance, not a
    // wall of numbers. Cutting at that phrase, not at full stops, keeps
    // titles like "Ch. 3 reading" whole.
    const line = String(planState?.explanation ?? "")
      .split("\n")[0]
      .split(/\s*Here['’]s why\b/)[0]
      .trim();
    const approved = Boolean(planState?.approved);
    return {
      title: approved
        ? "Your best plan is approved."
        : "Here’s the best plan that fits.",
      detail:
        (line ||
          "The most important work comes first, and some work gets less time.") +
        (approved ? "" : " Look it over, then approve it."),
    };
  }
  const planned = plannedMinutes(sessions, now);
  const days = studyDays(sessions, timeZone, now);
  const spread = `${durationWords(planned)} over ${days} day${days === 1 ? "" : "s"}`;
  const covered =
    (planState?.excluded ?? 0) > 0
      ? "Some assignments fall outside these two weeks."
      : "Every deadline is covered.";
  if (phase === "approved" && planned) {
    return { title: "You’re on track.", detail: `${spread}. ${covered}` };
  }
  if (phase === "draft" && planned) {
    return {
      title: `Here’s your plan: ${spread}.`,
      detail: `${covered} Look it over, then approve it.`,
    };
  }
  return {
    title: `You have ${hours} of work before ${last}.`,
    detail: "Make a plan and we’ll spread it across your free time.",
    action: "plan",
  };
}
