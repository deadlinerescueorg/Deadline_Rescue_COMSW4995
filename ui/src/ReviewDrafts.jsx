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
import WhatIfPreview from "./WhatIfPreview.jsx";

/** A draft still missing a due date or a time estimate. */
const isIncomplete = (d) => !d.due || d.minutes === "" || d.minutes == null;

const PRIORITIES = [
  ["low", "Low"],
  ["normal", "Normal"],
  ["high", "High"],
];
// Quiet provenance labels; drafts without a `reader` (older ones) get none.
const READER_LABELS = {
  assistant: "Read by the assistant",
  "built-in": "Read by the built-in reader",
};
const QUICK_HOURS = [1, 2, 3, 5];
const PRIORITY_LABELS = Object.fromEntries(PRIORITIES);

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
    !PRIORITY_LABELS[s.priority] ||
    typeof s.quote !== "string" ||
    !s.quote ||
    !Number.isFinite(percent) ||
    !Number.isFinite(perItem)
  ) {
    return null;
  }
  const source = String(draft.source ?? "");
  const where = /\.pdf$/i.test(source)
    ? `${source}, page ${s.page}`
    : "pasted text";
  const items = Number(s.items);
  const share =
    items > 1 ? `, split across ${items} assignments (${perItem}% each)` : "";
  return {
    priority: s.priority,
    label: PRIORITY_LABELS[s.priority],
    quote: s.quote,
    where,
    basis: `${s.category}: ${percent}% of the grade${share}.`,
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
  const full = drafts.length >= MAX_REVIEW;
  return (
    <div className="review">
      {full && (
        <p className="hint">
          Review holds at most {MAX_REVIEW} assignments at a time. Save these
          before adding more.
        </p>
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
                    <h3 id={draftFieldId(d, "heading")}>Assignment {i + 1}</h3>
                    {/\.(pdf|ics)$/i.test(from) && (
                      <span className="from hint">
                        from {from}
                        {from.toLowerCase().endsWith(".pdf")
                          ? `, page ${d.page}`
                          : ""}
                      </span>
                    )}
                  </div>
                  <button
                    type="button"
                    className="link"
                    aria-label={`Discard assignment ${i + 1}`}
                    onClick={() => onDiscard(d.id)}
                  >
                    Discard
                  </button>
                </div>
                <label>
                  <span className="visually-hidden">Assignment title</span>
                  <input
                    id={draftFieldId(d, "title")}
                    className="title-input"
                    required
                    maxLength={200}
                    placeholder="Assignment title"
                    value={d.title ?? ""}
                    onChange={(e) => onEdit(d.id, "title", e.target.value)}
                  />
                </label>
                <div className="fields">
                  <div className="field">
                    <label htmlFor={draftFieldId(d, "course")}>Course</label>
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
                    <label htmlFor={draftFieldId(d, "due")}>Due</label>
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
                        The text didn’t say clearly. When is it due?
                      </span>
                    )}
                    {suggestion && (
                      <span className="field-note">
                        <button
                          type="button"
                          className="link"
                          onClick={() => onEdit(d.id, "due", suggestion.value)}
                        >
                          Use this date ({suggestion.label})
                        </button>
                        {!suggestion.hasTime && (
                          <span className="hint">
                            {" "}
                            The time wasn’t stated, so this starts at 11:59 PM.
                          </span>
                        )}
                      </span>
                    )}
                  </div>
                  <div
                    className={`field${needsTime ? " field-attention" : ""}`}
                  >
                    <label htmlFor={draftFieldId(d, "minutes")}>
                      Time needed (hours)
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
                        A rough guess is fine.
                      </span>
                    )}
                  </div>
                </div>
                {needsTime && (
                  <div
                    className="chips quick-guess"
                    role="group"
                    aria-label={`Quick estimates for assignment ${i + 1}`}
                  >
                    <span className="hint" aria-hidden="true">
                      Quick guess:
                    </span>
                    {QUICK_HOURS.map((h) => (
                      <button
                        type="button"
                        key={h}
                        onClick={() => onEdit(d.id, "minutes", String(h * 60))}
                      >
                        {h} {h === 1 ? "hour" : "hours"}
                      </button>
                    ))}
                  </div>
                )}
                <fieldset className="priority">
                  <legend>Priority</legend>
                  <div className="segmented">
                    {PRIORITIES.map(([value, label]) => (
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
                        <span>{label}</span>
                      </label>
                    ))}
                  </div>
                </fieldset>
                {advice && (
                  <div className="priority-suggestion">
                    <p className="hint">
                      <span>
                        {`Suggested: ${advice.label} priority — “${advice.quote}” (${advice.where})`}
                      </span>
                      {(d.priority ?? "normal") !== advice.priority && (
                        <>
                          {" "}
                          <button
                            type="button"
                            className="link"
                            aria-label={`Use ${advice.label} priority for assignment ${i + 1}`}
                            onClick={() =>
                              onEdit(d.id, "priority", advice.priority)
                            }
                          >
                            Use {advice.label} priority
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
                  <span>Exam or quiz</span>
                </label>
                {kindAdvice && !isExam && (
                  <p className="hint">
                    <span>{`Looks like an exam (“${kindAdvice.word}”)`}</span>{" "}
                    <button
                      type="button"
                      className="link"
                      aria-label={`Mark assignment ${i + 1} as an exam`}
                      onClick={() => onEdit(d.id, "kind", "exam")}
                    >
                      Mark as exam
                    </button>
                  </p>
                )}
                {d.note && <p className="hint">{d.note}</p>}
                {READER_LABELS[d.reader] && (
                  <p className="hint reader-label">{READER_LABELS[d.reader]}</p>
                )}
                {d.excerpt && (
                  <details open={needsDate || undefined}>
                    <summary>See where this came from</summary>
                    <p className="hint">From the document</p>
                    <blockquote>{d.excerpt}</blockquote>
                  </details>
                )}
              </article>
            );
          })}
        </div>
        <div className="actions review-actions">
          {drafts.length > 0 && (
            <button>
              Save {drafts.length} assignment{drafts.length === 1 ? "" : "s"}
            </button>
          )}
          <button
            type="button"
            className="secondary"
            disabled={full}
            onClick={onAdd}
          >
            Add one by hand
          </button>
        </div>
        {whatIf && drafts.length > 0 && (
          <WhatIfPreview
            build={() => {
              if (drafts.some(isIncomplete))
                throw new Error(
                  "Fill in each due date and time needed first, then preview.",
                );
              return { tasks: drafts.map(withoutReader) };
            }}
            resetKey={JSON.stringify(drafts.map(withoutReader))}
            startDate={whatIf.startDate}
            timeZone={whatIf.timeZone}
            disabled={whatIf.disabled}
            context="new assignments"
            onSave={whatIf.onSave}
          />
        )}
      </form>
    </div>
  );
}
