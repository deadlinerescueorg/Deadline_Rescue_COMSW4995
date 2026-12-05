/**
 * Pure helpers for the assignment review list.
 *
 * Candidates arrive from PDF/text extraction, from the assistant, and from
 * manual entry. The server confirms at most 30 tasks per batch, so the review
 * list is capped at that size, and re-extracting the same document must not
 * stack identical copies of a draft, even after the student edited one. Each
 * merged draft therefore remembers `origin`: the identity of the candidate
 * it came from, before any edits.
 */
import { newId } from "./time.js";

/** Largest batch the confirm endpoint accepts (intake `MAX_TASKS`). */
export const MAX_REVIEW = 30;

/**
 * Identity of a draft's content, ignoring its id and edits to effort.
 *
 * @param {object} draft Candidate or draft assignment.
 * @returns {string}
 */
export function draftKey(draft) {
  return JSON.stringify([
    draft.title ?? "",
    draft.course ?? "",
    draft.due ?? "",
    draft.source ?? "",
    draft.excerpt ?? "",
  ]);
}

/**
 * Append new candidates, skipping duplicates and anything past the cap.
 *
 * @param {object[]} existing Drafts already under review.
 * @param {object[]} candidates Newly extracted candidates.
 * @returns {{drafts: object[], added: number, duplicates: number, overflow: number}}
 */
export function mergeDrafts(existing, candidates) {
  // Edits change a draft's content but not where it came from.
  const seen = new Set(
    existing.map((draft) => draft.origin ?? draftKey(draft)),
  );
  const drafts = [...existing];
  let duplicates = 0;
  let overflow = 0;
  for (const candidate of Array.isArray(candidates) ? candidates : []) {
    if (!candidate || typeof candidate !== "object") continue;
    const key = draftKey(candidate);
    if (seen.has(key)) {
      duplicates += 1;
    } else if (drafts.length >= MAX_REVIEW) {
      overflow += 1;
    } else {
      seen.add(key);
      drafts.push({ ...candidate, id: candidate.id ?? newId(), origin: key });
    }
  }
  return {
    drafts,
    added: drafts.length - existing.length,
    duplicates,
    overflow,
  };
}

/**
 * Describe the outcome of `mergeDrafts` for the student.
 *
 * @param {{added: number, duplicates: number, overflow: number}} result
 * @param {string} found Phrase for new candidates, e.g. "ready for review".
 * @returns {string}
 */
export function mergeSummary({ added, duplicates, overflow }, found) {
  const parts = [];
  if (added)
    parts.push(`${added} assignment${added === 1 ? "" : "s"} ${found}.`);
  if (duplicates)
    parts.push(
      `${duplicates} already in your review list ${duplicates === 1 ? "was" : "were"} skipped.`,
    );
  if (overflow)
    parts.push(
      `Review holds at most ${MAX_REVIEW} assignments at a time, so ${overflow} ` +
        `${overflow === 1 ? "was" : "were"} not added. Save these first, ` +
        "then add the rest.",
    );
  return parts.join(" ");
}

/**
 * DOM id of one draft's input, so validation errors can focus it.
 *
 * @param {{id: string}} draft
 * @param {string} field Field name, e.g. "due".
 * @returns {string}
 */
export function draftFieldId(draft, field) {
  return `draft-${draft.id}-${field}`;
}

/**
 * DOM id of a saved assignment's heading in the checklist.
 *
 * @param {{id: string}} task
 * @returns {string}
 */
export function taskHeadingId(task) {
  return `task-${task.id}-title`;
}

/** A blank draft for manual entry. */
export function blankDraft() {
  return {
    id: newId(),
    title: "",
    course: "",
    due: "",
    minutes: "",
    priority: "normal",
    kind: "assignment",
    source: "Manual entry",
    page: 1,
    excerpt: "",
    note: "",
  };
}

const FALLBACK_NOTICE =
  "The assistant couldn't read this, so the built-in reader was used.";
// Short, kind reasons appended to the fallback notice for fixable cases.
const FALLBACK_REASONS = {
  rate_limited: "The assistant is busy right now.",
  key_rejected: "Check your key in Settings → Assistant.",
  settings: "Check your key in Settings → Assistant.",
};
const FLAGS_NOTICE =
  "Parts of this document read like instructions; they were treated as text only.";

/**
 * Sentences that tell the student how a document was read, from the parse
 * response headers: `X-Intake-Fallback` (a saved key was sent but the
 * built-in reader answered) and `X-Intake-Flags` (instruction-like text).
 *
 * @param {Headers} headers Parse response headers.
 * @returns {string[]} Zero or more calm sentences, to follow the result.
 */
export function parseNotices(headers) {
  const notices = [];
  const fallback = headers.get("X-Intake-Fallback");
  if (fallback) {
    notices.push(FALLBACK_NOTICE);
    if (FALLBACK_REASONS[fallback]) notices.push(FALLBACK_REASONS[fallback]);
  }
  if (headers.get("X-Intake-Flags")) notices.push(FLAGS_NOTICE);
  return notices;
}

/**
 * A draft as the confirm endpoint expects it: `reader` only drives the
 * review label, so it is not sent.
 *
 * @param {object} draft
 * @returns {object}
 */
export function withoutReader(draft) {
  const task = { ...draft };
  delete task.reader;
  // A suggestion is only a hint for the review screen; the student's own
  // due date is what gets saved.
  delete task.suggested_due;
  // Likewise `kind_suggestion`: only the student's own `kind` is saved.
  delete task.kind_suggestion;
  task.kind = task.kind === "exam" ? "exam" : "assignment";
  return task;
}

/** Time used when a suggested date has none: the end of the day. */
const DEFAULT_SUGGESTION_TIME = "23:59";

/**
 * Parse a server `suggested_due` ("YYYY-MM-DD" or "YYYY-MM-DDTHH:MM").
 *
 * @param {unknown} suggested
 * @returns {{value: string, label: string, hasTime: boolean} | null} The
 *   value for a datetime-local input, the "Nov 29, 2026" label, and whether
 *   the source stated the time; `null` when there is no usable suggestion.
 */
export function readSuggestion(suggested) {
  const found = /^(\d{4})-(\d{2})-(\d{2})(?:T(\d{2}:\d{2}))?$/.exec(
    String(suggested ?? ""),
  );
  if (!found) return null;
  const [, year, month, day, time] = found;
  const when = new Date(Date.UTC(+year, +month - 1, +day));
  if (Number.isNaN(when.getTime()) || when.getUTCDate() !== +day) return null;
  const label = when.toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
    timeZone: "UTC",
  });
  return {
    value: `${year}-${month}-${day}T${time ?? DEFAULT_SUGGESTION_TIME}`,
    label,
    hasTime: Boolean(time),
  };
}
