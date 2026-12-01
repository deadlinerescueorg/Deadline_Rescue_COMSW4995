/**
 * "Remaining-work checklist": saved assignments with progress logging and
 * removal.
 *
 * Each assignment has its own status region so "Progress saved." or a
 * conflict message appears beside the form that caused it. Progress entries
 * carry a retry UUID (`data-entry`) that is reused while the amount is
 * unchanged, so a resubmitted request cannot log the same work twice.
 */
import { useId } from "react";
import { taskHeadingId } from "./drafts.js";
import SectionStatus from "./SectionStatus.jsx";
import { formatInstant, newId } from "./time.js";

/**
 * @param {object} props
 * @param {object[]} props.tasks Saved assignments.
 * @param {string} props.timeZone Zone for due dates.
 * @param {boolean} props.disabled Lock every control (page busy).
 * @param {(task: object, entryId: string, minutes: number, input: HTMLInputElement) => void} props.onLog
 * @param {((task: object) => void)|null} props.onRemove Null hides "Remove".
 * @param {object} props.feedback Latest action feedback (see SectionStatus).
 * @param {import("react").Ref<HTMLHeadingElement>} props.headingRef
 */
export default function Checklist({
  tasks,
  timeZone,
  disabled,
  onLog,
  onRemove,
  feedback,
  headingRef,
}) {
  const titleId = useId();
  return (
    <section aria-labelledby={titleId}>
      <h2 id={titleId} ref={headingRef} tabIndex={-1}>
        Remaining-work checklist <small>{tasks.length}</small>
      </h2>
      <SectionStatus section="checklist" feedback={feedback} />
      {tasks.length === 0 ? (
        <p>No assignments saved yet.</p>
      ) : (
        tasks.map((t) => (
          <article key={t.id} aria-labelledby={taskHeadingId(t)}>
            <div className="row">
              <h3 id={taskHeadingId(t)} tabIndex={-1}>
                {t.title}
              </h3>
              {onRemove && (
                <button
                  type="button"
                  className="link"
                  disabled={disabled}
                  aria-label={`Remove ${t.title}`}
                  onClick={() => onRemove(t)}
                >
                  Remove
                </button>
              )}
            </div>
            <p>
              {t.course} · Due {formatInstant(t.due, timeZone)} · {t.minutes}{" "}
              min remaining · {t.priority} priority
            </p>
            <p>
              {t.completed_minutes ?? 0} of {t.estimated_minutes ?? t.minutes}{" "}
              minutes completed
            </p>
            {t.minutes === 0 ? (
              <strong>✓ Complete</strong>
            ) : (
              <form
                key={t.minutes}
                onSubmit={(e) => {
                  e.preventDefault();
                  const form = e.currentTarget;
                  const input = form.elements.namedItem("minutes");
                  const minutes = Number(input.value);
                  const key = String(minutes);
                  if (form.dataset.amount !== key) {
                    form.dataset.entry = newId();
                    form.dataset.amount = key;
                  }
                  onLog(t, form.dataset.entry, minutes, input);
                }}
              >
                <fieldset disabled={disabled}>
                  <legend className="visually-hidden">
                    Log progress on {t.title}
                  </legend>
                  <label>
                    Minutes worked on {t.title}
                    <input
                      name="minutes"
                      required
                      type="number"
                      min="1"
                      max={t.minutes}
                      defaultValue={Math.min(30, t.minutes)}
                    />
                  </label>
                  <button>Log completed work</button>
                </fieldset>
              </form>
            )}
            <SectionStatus section={`task:${t.id}`} feedback={feedback} />
            <details>
              <summary>
                {t.source}
                {String(t.source ?? "").endsWith(".pdf")
                  ? " · page " + t.page
                  : ""}
              </summary>
              <blockquote>{t.excerpt}</blockquote>
            </details>
          </article>
        ))
      )}
    </section>
  );
}
