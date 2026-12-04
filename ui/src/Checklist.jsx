/**
 * "Your assignments": saved work as progress, with quick time logging.
 *
 * Each assignment shows how much is left as a bar in its calendar colour.
 * "Log time" opens a small form with one-tap amounts; logging is idempotent:
 * each entry carries a retry UUID (`data-entry`) that is reused while the
 * amount is unchanged, so a resubmitted request cannot log the same work
 * twice. Each assignment has its own status region so "Progress saved." or
 * a conflict message appears beside the form that caused it.
 *
 * Each assignment also has a priority control (what a "best plan" weighs
 * when not everything fits) and, when the current plan cuts it short, a
 * note saying how much time it gets.
 */
import { useId, useState } from "react";
import { taskHeadingId } from "./drafts.js";
import ExtensionEmailButton from "./ExtensionEmail.jsx";
import { cleanTitle, colorSlots, durationShort } from "./plan.js";
import SectionStatus from "./SectionStatus.jsx";
import { formatInstant, newId } from "./time.js";

const QUICK = [30, 60, 120];
const PRIORITIES = [
  ["low", "Low"],
  ["normal", "Normal"],
  ["high", "High"],
];

/** How the current plan treats a task it cuts short, or null if it fits. */
function shortfallNote(shortfall) {
  if (!shortfall) return null;
  if (!shortfall.planned_minutes) return "Not in this plan";
  return `Gets ${durationShort(shortfall.planned_minutes)} of ${durationShort(shortfall.remaining_minutes)} in this plan`;
}

/**
 * @param {object} props
 * @param {object[]} props.tasks Saved assignments.
 * @param {string} props.timeZone Zone for due dates.
 * @param {boolean} props.disabled Lock every control (page busy).
 * @param {(task: object, entryId: string, minutes: number, input: HTMLInputElement) => void} props.onLog
 * @param {((task: object) => void)|null} props.onRemove Null hides "Remove".
 * @param {((count: number) => void)|null} [props.onClearFinished] Remove every
 *   finished assignment at once; null hides "Clear finished".
 * @param {((task: object, priority: string) => void)|null} [props.onPriority]
 *   Save a new priority; null shows it as text only.
 * @param {object[]} [props.shortfalls] Tasks the current plan cuts short.
 * @param {string} [props.startDate] First day of the planning window.
 * @param {string|null} [props.versionId] The plan on screen, for the
 *   "Draft an email asking for more time" action on a cut-short task.
 * @param {object} props.feedback Latest action feedback (see SectionStatus).
 * @param {import("react").Ref<HTMLHeadingElement>} props.headingRef
 */
export default function Checklist({
  tasks,
  timeZone,
  disabled,
  onLog,
  onRemove,
  onClearFinished = null,
  onPriority = null,
  shortfalls = [],
  startDate = "",
  versionId = null,
  feedback,
  headingRef,
}) {
  const titleId = useId();
  const colors = colorSlots(tasks);
  const ordered = [...tasks].sort(
    (a, b) => (Date.parse(a.due) || 0) - (Date.parse(b.due) || 0),
  );
  const finished = tasks.filter((t) => !(Number(t.minutes) > 0)).length;
  return (
    <section aria-labelledby={titleId} className="panel">
      <div className="panel-head">
        <h2 id={titleId} ref={headingRef} tabIndex={-1}>
          Your assignments
        </h2>
        <span className="hint">{tasks.length} saved</span>
        {onClearFinished && finished > 0 && (
          <button
            type="button"
            className="link"
            disabled={disabled}
            onClick={() => onClearFinished(finished)}
          >
            Clear finished ({finished})
          </button>
        )}
      </div>
      <SectionStatus section="checklist" feedback={feedback} />
      {tasks.length === 0 ? (
        <p>No assignments saved yet.</p>
      ) : (
        <ul className="assignments">
          {ordered.map((t) => (
            <Assignment
              key={t.id}
              task={t}
              color={colors.get(t.id) ?? 0}
              timeZone={timeZone}
              disabled={disabled}
              onLog={onLog}
              onRemove={onRemove}
              onPriority={onPriority}
              shortfall={shortfalls.find((s) => s.task_id === t.id)}
              startDate={startDate}
              versionId={versionId}
              feedback={feedback}
            />
          ))}
        </ul>
      )}
    </section>
  );
}

function Assignment({
  task: t,
  color,
  timeZone,
  disabled,
  onLog,
  onRemove,
  onPriority,
  shortfall,
  startDate,
  versionId,
  feedback,
}) {
  const [logging, setLogging] = useState(false);
  const formId = useId();
  const total = Number(t.estimated_minutes ?? t.minutes) || 0;
  const done = Number(t.completed_minutes ?? 0);
  const left = Number(t.minutes) || 0;
  const percent = total ? Math.min(100, Math.round((done / total) * 100)) : 0;
  return (
    <li className="assignment" aria-labelledby={taskHeadingId(t)}>
      <div className="assignment-head">
        <h3 id={taskHeadingId(t)} tabIndex={-1}>
          {cleanTitle(t.title)}
        </h3>
        <div className="actions">
          {left > 0 && (
            <button
              type="button"
              className="secondary"
              aria-expanded={logging}
              aria-controls={formId}
              disabled={disabled}
              onClick={() => setLogging((v) => !v)}
            >
              Log time
            </button>
          )}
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
      </div>
      <p className="meta">
        {t.course}, due {formatInstant(t.due, timeZone)}
        {!onPriority && t.priority === "high" ? ", high priority" : ""}
      </p>
      {onPriority && (
        <label className="priority-pick">
          <span>Priority</span>
          <select
            id={`task-${t.id}-priority`}
            aria-label={`Priority for ${t.title}`}
            value={t.priority ?? "normal"}
            disabled={disabled}
            onChange={(e) => onPriority(t, e.target.value)}
          >
            {PRIORITIES.map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </label>
      )}
      {shortfall && (
        <div className="shortfall-row">
          <p className="hint shortfall">{shortfallNote(shortfall)}</p>
          <ExtensionEmailButton
            taskId={t.id}
            versionId={versionId}
            startDate={startDate}
            timeZone={timeZone}
            disabled={disabled}
          />
        </div>
      )}
      <div
        className="progress"
        data-color={color}
        role="progressbar"
        aria-label={`Progress on ${t.title}`}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={percent}
        aria-valuetext={`${durationShort(done)} of ${durationShort(total)} done`}
      >
        <span style={{ width: `${percent}%`, background: "var(--c0-edge)" }} />
      </div>
      <p className="hint">
        {left === 0 ? (
          <strong className="complete">Done</strong>
        ) : (
          <>
            {done > 0 ? `${durationShort(done)} done, ` : ""}
            {durationShort(left)} to go
          </>
        )}
      </p>
      {left > 0 && logging && (
        <LogForm
          // A new remaining amount means the last entry was saved; start a
          // fresh retry id for the next one.
          key={left}
          id={formId}
          task={t}
          disabled={disabled}
          onLog={onLog}
          max={left}
        />
      )}
      <SectionStatus section={`task:${t.id}`} feedback={feedback} />
      {t.excerpt && (
        <details>
          <summary>See where this came from</summary>
          <blockquote>{t.excerpt}</blockquote>
        </details>
      )}
    </li>
  );
}

function LogForm({ id, task: t, disabled, onLog, max }) {
  const [minutes, setMinutes] = useState(String(Math.min(30, max)));
  return (
    <form
      id={id}
      className="log-form"
      onSubmit={(e) => {
        e.preventDefault();
        const form = e.currentTarget;
        const input = form.elements.namedItem("minutes");
        const amount = Number(input.value);
        const key = String(amount);
        if (form.dataset.amount !== key) {
          form.dataset.entry = newId();
          form.dataset.amount = key;
        }
        onLog(t, form.dataset.entry, amount, input);
      }}
    >
      <fieldset disabled={disabled}>
        <legend className="visually-hidden">Log progress on {t.title}</legend>
        <div className="chips" role="group" aria-label="Quick amounts">
          {QUICK.filter((q) => q <= max).map((q) => (
            <button
              type="button"
              key={q}
              aria-pressed={minutes === String(q)}
              onClick={() => setMinutes(String(q))}
            >
              {durationShort(q)}
            </button>
          ))}
        </div>
        <div className="log-form__row">
          <label>
            <span>
              Minutes
              <span className="visually-hidden"> worked on {t.title}</span>
            </span>
            <input
              name="minutes"
              required
              type="number"
              min="1"
              max={max}
              value={minutes}
              onChange={(e) => setMinutes(e.target.value)}
            />
          </label>
          <button>Log completed work</button>
        </div>
      </fieldset>
    </form>
  );
}
