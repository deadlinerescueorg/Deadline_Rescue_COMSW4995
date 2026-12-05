/**
 * "Check details": edit, discard or add found assignments, then save them.
 *
 * Only the fields that need the student are highlighted: a deadline the
 * text did not state clearly, or a missing time estimate (with one-tap
 * suggestions). Where each assignment came from stays one click away, and
 * opens on its own when something needs checking. Input ids follow
 * `draftFieldId(draft, field)` so a server validation error for "task 2,
 * due" can move focus straight to that field.
 *
 * Time needed is entered in hours (the way people estimate work) and
 * stored in minutes, which is what the server expects.
 */
import {
  draftFieldId,
  MAX_REVIEW,
  readSuggestion,
  withoutReader,
} from "./drafts.js";
import { formatNumber } from "./i18n/format.js";
import { t, useI18n } from "./i18n/index.js";
import { timeOfDay } from "./time.js";
import WhatIfPreview from "./WhatIfPreview.jsx";

/** A draft still missing a due date or a time estimate. */
const isIncomplete = (d) => !d.due || d.minutes === "" || d.minutes == null;

/** Priority values, lowest first; the catalog has text for each. */
const PRIORITIES = ["low", "normal", "high"];
// Quiet provenance labels; drafts without a `reader` (older ones) get none.
const READERS = ["assistant", "built-in"];
const QUICK_HOURS = [1, 2, 3, 5];
/** Time a suggested date starts at when the source gave none (see drafts.js). */
const END_OF_DAY = "23:59";

/**
 * A priority the server suggested from the syllabus's grade weights, or
 * null when the field is missing or malformed. It is advice only: the draft's
 * own `priority` changes when the student presses the button, never before.
 *
 * @param {object} draft
 * @returns {{priority: string, label: string, quote: string, where: string,
 *   basis: string} | null}
 */
function readPriorityAdvice(draft) {
  const s = draft.priority_suggestion;
  const percent = Number(s?.percent);
  const perItem = Number(s?.per_item);
  if (
    !s ||
    !PRIORITIES.includes(s.priority) ||
    typeof s.quote !== "string" ||
    !s.quote ||
    !Number.isFinite(percent) ||
    !Number.isFinite(perItem)
  ) {
    return null;
  }
  const source = String(draft.source ?? "");
  const where = /\.pdf$/i.test(source)
    ? t("reviewDrafts.whereFile", { source, page: s.page })
    : t("reviewDrafts.wherePasted");
  const items = Number(s.items);
  const basis =
    items > 1
      ? t("reviewDrafts.basisShared", {
          category: s.category,
          percent: formatNumber(percent),
          items,
          each: formatNumber(perItem),
        })
      : t("reviewDrafts.basis", {
          category: s.category,
          percent: formatNumber(percent),
        });
  return {
    priority: s.priority,
    label: t(`reviewDrafts.priorityName.${s.priority}`),
    quote: s.quote,
    where,
    basis,
  };
}

/**
 * The exam word the server spotted in a title ("Midterm"), or null when the
 * field is missing or malformed. Advice only: the draft's own `kind` changes
 * when the student presses the button, never before.
 *
 * @param {object} draft
 * @returns {{word: string} | null}
 */
function readKindAdvice(draft) {
  const s = draft.kind_suggestion;
  if (!s || s.kind !== "exam" || typeof s.word !== "string" || !s.word) {
    return null;
  }
  return { word: s.word };
}

/** Minutes string to an hours value for the input ("" stays empty). */
function toHours(minutes) {
  const n = Number(minutes);
  return minutes === "" || minutes == null || !Number.isFinite(n)
    ? ""
    : String(Math.round((n / 60) * 100) / 100);
}

/** Hours typed by the student to whole minutes ("" stays empty). */
function toMinutes(hours) {
  if (hours === "") return "";
  const n = Number(hours);
  return Number.isFinite(n) ? String(Math.round(n * 60)) : "";
}

/**
 * @param {object} props
 * @param {object[]} props.drafts Drafts under review.
 * @param {(id: string, field: string, value: string) => void} props.onEdit
 * @param {(id: string) => void} props.onDiscard
 * @param {() => void} props.onAdd Add a blank manual draft.
 * @param {() => void} props.onConfirm Save every draft.
 * @param {{startDate: string, timeZone: string, disabled: boolean, onSave: () => void}} [props.whatIf]
 *   Offers "Preview how this changes my week" before saving; `onSave` is the
 *   real save that follows a preview.
 */
export default function ReviewDrafts({
  drafts,
  onEdit,
  onDiscard,
  onAdd,
  onConfirm,
  whatIf,
}) {
  const { t } = useI18n();
  const full = drafts.length >= MAX_REVIEW;
  return (
    <div className="review">
      {full && (
        <p className="hint">{t("reviewDrafts.full", { max: MAX_REVIEW })}</p>
      )}
      <form
        onSubmit={(e) => {
          e.preventDefault();
          onConfirm();
        }}
      >
        <div className="candidates">
          {drafts.map((d, i) => {
            const needsDate = !d.due;
            const needsTime = d.minutes === "" || d.minutes == null;
            const attention = needsDate || needsTime;
            const from = String(d.source ?? "");
            // Offered only while the due date is empty, and never applied
            // unless the student clicks.
            const suggestion = needsDate
              ? readSuggestion(d.suggested_due)
              : null;
            // Likewise for a priority suggested from the grade weights.
            const advice = readPriorityAdvice(d);
            const kindAdvice = readKindAdvice(d);
            const isExam = d.kind === "exam";
            return (
              <article
                key={d.id}
                aria-labelledby={draftFieldId(d, "heading")}
                className={`candidate${attention ? " needs-attention" : ""}`}
              >
                <div className="row">
                  <div className="candidate-head">
                    <h3 id={draftFieldId(d, "heading")}>
                      {t("reviewDrafts.heading", { number: i + 1 })}
                    </h3>
                    {/\.(pdf|ics)$/i.test(from) && (
                      <span className="from hint">
                        {from.toLowerCase().endsWith(".pdf")
                          ? t("reviewDrafts.fromPage", {
                              source: from,
                              page: d.page,
                            })
                          : t("reviewDrafts.fromFile", { source: from })}
                      </span>
                    )}
                  </div>
                  <button
                    type="button"
                    className="link"
                    aria-label={t("reviewDrafts.discardLabel", {
                      number: i + 1,
                    })}
                    onClick={() => onDiscard(d.id)}
                  >
                    {t("reviewDrafts.discard")}
                  </button>
                </div>
                <label>
                  <span className="visually-hidden">
                    {t("reviewDrafts.titleLabel")}
                  </span>
                  <input
                    id={draftFieldId(d, "title")}
                    className="title-input"
                    required
                    maxLength={200}
                    placeholder={t("reviewDrafts.titleLabel")}
                    value={d.title ?? ""}
                    onChange={(e) => onEdit(d.id, "title", e.target.value)}
                  />
                </label>
                <div className="fields">
                  <div className="field">
                    <label htmlFor={draftFieldId(d, "course")}>
                      {t("reviewDrafts.course")}
                    </label>
                    <input
                      id={draftFieldId(d, "course")}
                      required
                      maxLength={200}
                      value={d.course ?? ""}
                      onChange={(e) => onEdit(d.id, "course", e.target.value)}
                    />
                  </div>
                  <div
                    className={`field${needsDate ? " field-attention" : ""}`}
                  >
                    <label htmlFor={draftFieldId(d, "due")}>
                      {t("reviewDrafts.due")}
                    </label>
                    <input
                      id={draftFieldId(d, "due")}
                      type="datetime-local"
                      required
                      aria-describedby={
                        needsDate ? draftFieldId(d, "due-note") : undefined
                      }
                      value={d.due ?? ""}
                      onChange={(e) => onEdit(d.id, "due", e.target.value)}
                    />
                    {needsDate && (
                      <span
                        className="field-note"
                        id={draftFieldId(d, "due-note")}
                      >
                        {t("reviewDrafts.dueUnclear")}
                      </span>
                    )}
                    {suggestion && (
                      <span className="field-note">
                        <button
                          type="button"
                          className="link"
                          onClick={() => onEdit(d.id, "due", suggestion.value)}
                        >
                          {t("reviewDrafts.useDate", {
                            date: suggestion.label,
                          })}
                        </button>
                        {!suggestion.hasTime && (
                          <span className="hint">
                            {" "}
                            {t("reviewDrafts.noTime", {
                              time: timeOfDay(END_OF_DAY),
                            })}
                          </span>
                        )}
                      </span>
                    )}
                  </div>
                  <div
                    className={`field${needsTime ? " field-attention" : ""}`}
                  >
                    <label htmlFor={draftFieldId(d, "minutes")}>
                      {t("reviewDrafts.timeNeeded")}
                    </label>
                    <input
                      id={draftFieldId(d, "minutes")}
                      type="number"
                      required
                      min={0.5}
                      max={336}
                      step={0.5}
                      inputMode="decimal"
                      aria-describedby={
                        needsTime ? draftFieldId(d, "minutes-note") : undefined
                      }
                      value={toHours(d.minutes)}
                      onChange={(e) =>
                        onEdit(d.id, "minutes", toMinutes(e.target.value))
                      }
                    />
                    {needsTime && (
                      <span
                        className="field-note"
                        id={draftFieldId(d, "minutes-note")}
                      >
                        {t("reviewDrafts.roughGuess")}
                      </span>
                    )}
                  </div>
                </div>
                {needsTime && (
                  <div
                    className="chips quick-guess"
                    role="group"
                    aria-label={t("reviewDrafts.quickLabel", {
                      number: i + 1,
                    })}
                  >
                    <span className="hint" aria-hidden="true">
                      {t("reviewDrafts.quickGuess")}
                    </span>
                    {QUICK_HOURS.map((h) => (
                      <button
                        type="button"
                        key={h}
                        onClick={() => onEdit(d.id, "minutes", String(h * 60))}
                      >
                        {t("reviewDrafts.hours", { count: h })}
                      </button>
                    ))}
                  </div>
                )}
                <fieldset className="priority">
                  <legend>{t("reviewDrafts.priority")}</legend>
                  <div className="segmented">
                    {PRIORITIES.map((value) => (
                      <label key={value}>
                        <input
                          type="radio"
                          name={`priority-${d.id}`}
                          id={
                            value === "normal"
                              ? draftFieldId(d, "priority")
                              : undefined
                          }
                          value={value}
                          checked={(d.priority ?? "normal") === value}
                          onChange={() => onEdit(d.id, "priority", value)}
                        />
                        <span>{t(`reviewDrafts.priority.${value}`)}</span>
                      </label>
                    ))}
                  </div>
                </fieldset>
                {advice && (
                  <div className="priority-suggestion">
                    <p className="hint">
                      <span>
                        {t("reviewDrafts.suggested", {
                          priority: advice.label,
                          quote: advice.quote,
                          where: advice.where,
                        })}
                      </span>
                      {(d.priority ?? "normal") !== advice.priority && (
                        <>
                          {" "}
                          <button
                            type="button"
                            className="link"
                            aria-label={t("reviewDrafts.usePriorityLabel", {
                              priority: advice.label,
                              number: i + 1,
                            })}
                            onClick={() =>
                              onEdit(d.id, "priority", advice.priority)
                            }
                          >
                            {t("reviewDrafts.usePriority", {
                              priority: advice.label,
                            })}
                          </button>
                        </>
                      )}
                    </p>
                    <p className="hint">{advice.basis}</p>
                  </div>
                )}
                <label className="priority-pick">
                  <input
                    type="checkbox"
                    id={draftFieldId(d, "kind")}
                    checked={isExam}
                    onChange={(e) =>
                      onEdit(
                        d.id,
                        "kind",
                        e.target.checked ? "exam" : "assignment",
                      )
                    }
                  />
                  <span>{t("reviewDrafts.examOrQuiz")}</span>
                </label>
                {kindAdvice && !isExam && (
                  <p className="hint">
                    <span>
                      {t("reviewDrafts.looksLikeExam", {
                        word: kindAdvice.word,
                      })}
                    </span>{" "}
                    <button
                      type="button"
                      className="link"
                      aria-label={t("reviewDrafts.markExamLabel", {
                        number: i + 1,
                      })}
                      onClick={() => onEdit(d.id, "kind", "exam")}
                    >
                      {t("reviewDrafts.markExam")}
                    </button>
                  </p>
                )}
                {d.note && <p className="hint">{d.note}</p>}
                {READERS.includes(d.reader) && (
                  <p className="hint reader-label">
                    {t(`reviewDrafts.reader.${d.reader}`)}
                  </p>
                )}
                {d.excerpt && (
                  <details open={needsDate || undefined}>
                    <summary>{t("reviewDrafts.whereFrom")}</summary>
                    <p className="hint">{t("reviewDrafts.fromDocument")}</p>
                    <blockquote>{d.excerpt}</blockquote>
                  </details>
                )}
              </article>
            );
          })}
        </div>
        <div className="actions review-actions">
          {drafts.length > 0 && (
            <button>{t("reviewDrafts.save", { count: drafts.length })}</button>
          )}
          <button
            type="button"
            className="secondary"
            disabled={full}
            onClick={onAdd}
          >
            {t("reviewDrafts.addByHand")}
          </button>
        </div>
        {whatIf && drafts.length > 0 && (
          <WhatIfPreview
            build={() => {
              if (drafts.some(isIncomplete))
                throw new Error(t("reviewDrafts.incomplete"));
              return { tasks: drafts.map(withoutReader) };
            }}
            resetKey={JSON.stringify(drafts.map(withoutReader))}
            startDate={whatIf.startDate}
            timeZone={whatIf.timeZone}
            disabled={whatIf.disabled}
            context={t("reviewDrafts.previewContext")}
            onSave={whatIf.onSave}
          />
        )}
      </form>
    </div>
  );
}
