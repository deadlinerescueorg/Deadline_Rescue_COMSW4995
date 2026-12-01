/**
 * "Review assignments": edit, discard or add drafts, then confirm the batch.
 *
 * Each draft shows the source excerpt it came from so the student can check
 * the extracted title, deadline and effort against the original text. Input
 * ids follow `draftFieldId(draft, field)` so a server validation error for
 * "task 2, due" can move focus straight to that field.
 */
import { useId } from "react";
import { draftFieldId, MAX_REVIEW } from "./drafts.js";
import SectionStatus from "./SectionStatus.jsx";

const FIELDS = [
  ["title", "Assignment", "text"],
  ["course", "Course", "text"],
  ["due", "Deadline (local)", "datetime-local"],
  ["minutes", "Remaining effort (minutes)", "number"],
];
const PRIORITIES = ["low", "normal", "high"];

/**
 * @param {object} props
 * @param {object[]} props.drafts Drafts under review.
 * @param {(id: string, field: string, value: string) => void} props.onEdit
 * @param {(id: string) => void} props.onDiscard
 * @param {() => void} props.onAdd Add a blank manual draft.
 * @param {() => void} props.onConfirm Confirm and save every draft.
 * @param {object} props.feedback Latest action feedback (see SectionStatus).
 * @param {import("react").Ref<HTMLHeadingElement>} props.headingRef
 */
export default function ReviewDrafts({
  drafts,
  onEdit,
  onDiscard,
  onAdd,
  onConfirm,
  feedback,
  headingRef,
}) {
  const titleId = useId();
  const full = drafts.length >= MAX_REVIEW;
  return (
    <section aria-labelledby={titleId}>
      <div className="row">
        <h2 id={titleId} ref={headingRef} tabIndex={-1}>
          Review assignments
        </h2>
        <button
          type="button"
          className="secondary"
          disabled={full}
          onClick={onAdd}
        >
          Add manually
        </button>
      </div>
      {full && (
        <p className="hint">
          Review holds at most {MAX_REVIEW} assignments at a time. Confirm these
          before adding more.
        </p>
      )}
      <SectionStatus section="review" feedback={feedback} />
      {!drafts.length && (
        <p>Extract assignments or add one manually to start your review.</p>
      )}
      <form
        onSubmit={(e) => {
          e.preventDefault();
          onConfirm();
        }}
      >
        {drafts.map((d, i) => (
          <article key={d.id} aria-labelledby={draftFieldId(d, "heading")}>
            <div className="row">
              <h3 id={draftFieldId(d, "heading")}>Candidate {i + 1}</h3>
              <button
                type="button"
                className="link"
                aria-label={`Discard candidate ${i + 1}`}
                onClick={() => onDiscard(d.id)}
              >
                Discard
              </button>
            </div>
            <div className="fields">
              {FIELDS.map(([key, name, type]) => (
                <label key={key}>
                  {name}
                  <input
                    id={draftFieldId(d, key)}
                    type={type}
                    required
                    min={key === "minutes" ? 1 : undefined}
                    max={key === "minutes" ? 20160 : undefined}
                    maxLength={200}
                    value={d[key] ?? ""}
                    onChange={(e) => onEdit(d.id, key, e.target.value)}
                  />
                </label>
              ))}
              <label>
                Priority
                <select
                  id={draftFieldId(d, "priority")}
                  value={d.priority ?? "normal"}
                  onChange={(e) => onEdit(d.id, "priority", e.target.value)}
                >
                  {PRIORITIES.map((p) => (
                    <option key={p}>{p}</option>
                  ))}
                </select>
              </label>
            </div>
            {d.note && (
              <p>
                {d.needs_date_review && !d.due && (
                  <strong>Deadline needs clarification. </strong>
                )}
                {d.note}
              </p>
            )}
            {d.excerpt && (
              <details open>
                <summary>
                  {d.source}
                  {String(d.source ?? "").endsWith(".pdf")
                    ? " · page " + d.page
                    : ""}
                </summary>
                <blockquote>{d.excerpt}</blockquote>
              </details>
            )}
          </article>
        ))}
        {drafts.length > 0 && (
          <button>
            Confirm and save {drafts.length} assignment
            {drafts.length === 1 ? "" : "s"}
          </button>
        )}
      </form>
    </section>
  );
}
