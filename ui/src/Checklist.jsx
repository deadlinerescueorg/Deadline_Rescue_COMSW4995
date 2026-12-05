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
 * Once some time is logged, "Done early" finishes an assignment at that time
 * (the server lowers its estimate), so pace learning sees quicker work too.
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
 * @param {((task: object) => void)|null} [props.onFinishEarly] Finish a task
 *   at the time logged so far; null hides "Done early".
 * @param {((count: number) => void)|null} [props.onClearFinished] Remove every
 *   finished assignment at once; null hides "Clear finished".
 * @param {((task: object, priority: string) => void)|null} [props.onPriority]
 *   Save a new priority; null shows it as text only.
 * @param {((task: object, kind: "assignment"|"exam") => void)|null} [props.onKind]
 *   Save whether a task is an exam or quiz (its study is spread over several
 *   days); null shows it as text only.
 * @param {((task: object, step: {title: string, minutes: number, due: string}) => Promise<boolean>)|null} [props.onAddStage]
 *   Split an assignment into a new step; resolves true when saved. Null hides
 *   "Break into steps".
 * @param {((parent: object, order: string[], movedId: string) => void)|null} [props.onMoveStages]
 *   Save a new step order; null hides Move up / Move down.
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
  onFinishEarly = null,
  onClearFinished = null,
  onPriority = null,
  onKind = null,
  onAddStage = null,
  onMoveStages = null,
  shortfalls = [],
  startDate = "",
  versionId = null,
  feedback,
  headingRef,
}) {
  const titleId = useId();
  const colors = colorSlots(tasks);
  const ids = new Set(tasks.map((t) => t.id));
  // Steps nest under their assignment; a step whose assignment is missing is
  // listed like any other task.
  const isStep = (t) => t.parent != null && ids.has(t.parent);
  const ordered = tasks
    .filter((t) => !isStep(t))
    .sort((a, b) => (Date.parse(a.due) || 0) - (Date.parse(b.due) || 0));
  const stagesOf = (id) =>
    tasks
      .filter((t) => t.parent === id)
      .sort((a, b) => (a.stage ?? 0) - (b.stage ?? 0));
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
          {ordered.map((t) => {
            const stages = stagesOf(t.id);
            const shared = {
              timeZone,
              disabled,
              onLog,
              onRemove,
              onFinishEarly,
              startDate,
              versionId,
              feedback,
            };
            const view = (task, extra = {}) => (
              <Assignment
                key={task.id}
                task={task}
                color={colors.get(task.id) ?? 0}
                shortfall={shortfalls.find((s) => s.task_id === task.id)}
                {...shared}
                {...extra}
              />
            );
            return view(t, {
              onPriority,
              onKind,
              // The assignment's own step comes after its steps, so it can
              // only be done early once they are all done.
              openSteps: stages.some((st) => Number(st.minutes) > 0),
              onAddStage: t.stage == null ? onAddStage : null,
              stages: stages.map((st, i) =>
                view(st, {
                  stepNumber: st.stage ?? i + 1,
                  onMoveUp:
                    onMoveStages && i > 0
                      ? () => onMoveStages(t, swapped(stages, i, i - 1), st.id)
                      : null,
                  onMoveDown:
                    onMoveStages && i < stages.length - 1
                      ? () => onMoveStages(t, swapped(stages, i, i + 1), st.id)
                      : null,
                  showMove: Boolean(onMoveStages),
                }),
              ),
            });
          })}
        </ul>
      )}
    </section>
  );
}

/** Ids of `stages` with positions `a` and `b` swapped. */
function swapped(stages, a, b) {
  const order = stages.map((s) => s.id);
  [order[a], order[b]] = [order[b], order[a]];
  return order;
}

function Assignment({
  task: t,
  color,
  timeZone,
  disabled,
  onLog,
  onRemove,
  onFinishEarly = null,
  onPriority,
  onKind = null,
  onAddStage = null,
  stages = [],
  openSteps = false,
  stepNumber = null,
  showMove = false,
  onMoveUp = null,
  onMoveDown = null,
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
  const canFinish = onFinishEarly && left > 0 && done > 0 && !openSteps;
  return (
    <li className="assignment" aria-labelledby={taskHeadingId(t)}>
      <div className="assignment-head">
        {stepNumber == null ? (
          <h3 id={taskHeadingId(t)} tabIndex={-1}>
            {cleanTitle(t.title)}
          </h3>
        ) : (
          <h4 id={taskHeadingId(t)} tabIndex={-1}>
            Step {stepNumber}: {cleanTitle(t.title)}
          </h4>
        )}
        <div className="actions">
          {showMove && (
            <>
              <button
                type="button"
                className="link"
                disabled={disabled || !onMoveUp}
                aria-label={`Move up ${t.title}`}
                onClick={onMoveUp}
              >
                Move up
              </button>
              <button
                type="button"
                className="link"
                disabled={disabled || !onMoveDown}
                aria-label={`Move down ${t.title}`}
                onClick={onMoveDown}
              >
                Move down
              </button>
            </>
          )}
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
          {canFinish && (
            <button
              type="button"
              className="link"
              disabled={disabled}
              aria-label={`Mark ${t.title} done early`}
              onClick={() => onFinishEarly(t)}
            >
              Done early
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
        {!onKind && t.kind === "exam" ? ", exam" : ""}
      </p>
      {onKind && stepNumber == null && (
        <label className="priority-pick">
          <input
            type="checkbox"
            id={`task-${t.id}-kind`}
            checked={t.kind === "exam"}
            disabled={disabled}
            onChange={(e) =>
              onKind(t, e.target.checked ? "exam" : "assignment")
            }
          />
          <span>Exam or quiz</span>
        </label>
      )}
      {t.kind === "exam" && stepNumber == null && (
        <p className="hint">
          The plan spreads its review over several days when time allows.
        </p>
      )}
      {onPriority && stepNumber == null && (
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
      {stages.length > 0 && (
        <ul className="stages" aria-label={`Steps for ${t.title}`}>
          {stages}
        </ul>
      )}
      {onAddStage && (
        <StepForm
          task={t}
          stepCount={stages.length}
          disabled={disabled}
          onAdd={onAddStage}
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

/**
 * "Break into steps": a collapsed form that adds one ordered step to an
 * assignment. Time is entered in hours (like the review form) and sent as
 * minutes; an empty due date means the step shares the assignment's deadline.
 */
function StepForm({ task: t, stepCount, disabled, onAdd }) {
  const [title, setTitle] = useState("");
  const [hours, setHours] = useState("");
  const [due, setDue] = useState("");
  const [open, setOpen] = useState(false);
  const id = useId();
  return (
    <details
      className="step-form"
      open={open}
      onToggle={(e) => setOpen(e.currentTarget.open)}
    >
      <summary>Break into steps</summary>
      {/* Rendered only while open, so a closed form adds no fields. */}
      {open && (
        <>
          <p className="hint">
            Steps are planned in order, before the assignment’s final step.
          </p>
          <form
            onSubmit={async (e) => {
              e.preventDefault();
              const minutes = Math.round(Number(hours) * 60);
              if (await onAdd(t, { title: title.trim(), minutes, due })) {
                setTitle("");
                setHours("");
                setDue("");
              }
            }}
          >
            <fieldset disabled={disabled}>
              <legend className="visually-hidden">
                Add a step to {t.title}
                {stepCount ? ` (after ${stepCount})` : ""}
              </legend>
              <div className="field">
                <label htmlFor={`task-${t.id}-step-name`}>Step name</label>
                <input
                  id={`task-${t.id}-step-name`}
                  required
                  maxLength={200}
                  value={title}
                  onChange={(e) => setTitle(e.target.value)}
                />
              </div>
              <div className="field">
                <label htmlFor={`${id}-hours`}>Time needed (hours)</label>
                <input
                  id={`${id}-hours`}
                  type="number"
                  required
                  min={0.5}
                  max={336}
                  step={0.5}
                  inputMode="decimal"
                  value={hours}
                  onChange={(e) => setHours(e.target.value)}
                />
              </div>
              <div className="field">
                <label htmlFor={`${id}-due`}>Finish by (optional)</label>
                <input
                  id={`${id}-due`}
                  type="datetime-local"
                  aria-describedby={`${id}-due-note`}
                  value={due}
                  onChange={(e) => setDue(e.target.value)}
                />
                <span className="field-note" id={`${id}-due-note`}>
                  Leave empty to share the assignment’s deadline.
                </span>
              </div>
              <button>Add step</button>
            </fieldset>
          </form>
        </>
      )}
    </details>
  );
}
