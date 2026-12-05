/**
 * The words at the top of the page: one headline and one supporting line
 * for each state the student can be in, from an empty workspace to an
 * approved plan. Kept apart from the component so the copy can be tested
 * on its own.
 */
import { formatDate } from "./i18n/format.js";
import { t } from "./i18n/index.js";
import {
  durationWords,
  plannedMinutes,
  remainingWork,
  studyDays,
} from "./plan.js";

/**
 * Where the server's triage explanation turns from "what happened" into
 * "why". The headline keeps only the first part; the reason stays in the plan
 * panel. Cutting at this phrase, not at full stops, keeps titles like
 * "Ch. 3 reading" whole. It lists the wording of each language.
 */
const WHY_MARKER = /\s*(?:Here['’]s why|Este es el motivo|El motivo)\b/;

const dueDay = (iso, timeZone) =>
  formatDate(iso, {
    timeZone,
    weekday: "short",
    month: "short",
    day: "numeric",
  });

/**
 * Choose the headline and supporting line for the current state.
 *
 * @returns {{title: string, detail: string, action?: "plan"|"add"|"review"}}
 */
export function summary({ ready, tasks, drafts, planState, timeZone, now }) {
  if (!ready) return { title: t("summary.loading"), detail: "" };
  const work = remainingWork(tasks, now);
  const phase = planState?.phase ?? "none";
  const sessions = planState?.sessions ?? [];
  if (drafts.length) {
    const attention = drafts.filter((d) => !d.due || !d.minutes).length;
    const n = drafts.length;
    let detail = t("summary.review.complete");
    if (attention === n) {
      detail = t(
        n === 1 ? "summary.review.needsOne" : "summary.review.needsAll",
      );
    } else if (attention) {
      detail = t("summary.review.needsSome", { count: attention });
    }
    return {
      title: t("summary.review.title", { count: n }),
      detail,
      action: "review",
    };
  }
  if (!tasks.length) {
    return {
      title: t("summary.empty.title"),
      detail: t("summary.empty.detail"),
      action: "add",
    };
  }
  if (phase === "infeasible") {
    return {
      title: t("summary.infeasible.title"),
      detail: t("summary.infeasible.detail"),
    };
  }
  if (phase === "stale") {
    return {
      title: t("summary.stale.title"),
      detail: t("summary.stale.detail"),
      action: "plan",
    };
  }
  if (!work.open.length) {
    const overdue = tasks.filter(
      (task) =>
        Number(task.minutes) > 0 && !(Date.parse(task.due) > now.getTime()),
    ).length;
    if (overdue) {
      return {
        title: t("summary.overdue.title"),
        detail: t("summary.overdue.detail", { count: overdue }),
      };
    }
    return {
      title: t("summary.done.title"),
      detail: t("summary.done.detail"),
      action: "add",
    };
  }
  const hours = durationWords(work.minutes);
  const last = dueDay(work.lastDue.due, timeZone);
  if (phase === "working") {
    return {
      title: t("summary.working.title"),
      detail: t("summary.working.detail", { work: hours, last }),
    };
  }
  if (phase === "triage") {
    // The headline keeps to what happened and what gets less time. The
    // server's "Here's why: …" reason (scheduling/explain.py) stays in the
    // plan panel below, so the top of the page reads as reassurance, not a
    // wall of numbers.
    const line = String(planState?.explanation ?? "")
      .split("\n")[0]
      .split(WHY_MARKER)[0]
      .trim();
    const approved = Boolean(planState?.approved);
    const body = line || t("summary.triage.fallback");
    return {
      title: approved
        ? t("summary.triage.approvedTitle")
        : t("summary.triage.draftTitle"),
      detail: approved ? body : `${body} ${t("summary.lookOver")}`,
    };
  }
  const planned = plannedMinutes(sessions, now);
  const days = studyDays(sessions, timeZone, now);
  const spread = t("summary.spread", {
    work: durationWords(planned),
    count: days,
  });
  const covered =
    (planState?.excluded ?? 0) > 0
      ? t("summary.covered.excluded")
      : t("summary.covered.all");
  if (phase === "approved" && planned) {
    return {
      title: t("summary.approved.title"),
      detail: t("summary.approved.detail", { spread, covered }),
    };
  }
  if (phase === "draft" && planned) {
    return {
      title: t("summary.draft.title", { spread }),
      detail: t("summary.draft.detail", { covered }),
    };
  }
  return {
    title: t("summary.open.title", { work: hours, last }),
    detail: t("summary.open.detail"),
    action: "plan",
  };
}
