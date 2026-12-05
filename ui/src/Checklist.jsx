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
import { t, useI18n } from "./i18n/index.js";
import { cleanTitle, colorSlots, durationShort } from "./plan.js";
import SectionStatus from "./SectionStatus.jsx";
import { formatInstant, newId } from "./time.js";

const QUICK = [30, 60, 120];
/** Priority values, lowest first; the catalog has a label for each. */
const PRIORITIES = ["low", "normal", "high"];

/** How the current plan treats a task it cuts short, or null if it fits. */
function shortfallNote(shortfall) {
  if (!shortfall) return null;
  if (!shortfall.planned_minutes) return t("checklist.shortfall.none");
  return t("checklist.shortfall.some", {
    planned: durationShort(shortfall.planned_minutes),
    remaining: durationShort(shortfall.remaining_minutes),
  });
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
  const { t } = useI18n();
  const titleId = useId();
  const colors = colorSlots(tasks);
  const ids = new Set(tasks.map((task) => task.id));
  // Steps nest under their assignment; a step whose assignment is missing is
  // listed like any other task.
  const isStep = (task) => task.parent != null && ids.has(task.parent);
  const ordered = tasks
    .filter((task) => !isStep(task))
    .sort((a, b) => (Date.parse(a.due) || 0) - (Date.parse(b.due) || 0));
  const stagesOf = (id) =>
    tasks
      .filter((task) => task.parent === id)
      .sort((a, b) => (a.stage ?? 0) - (b.stage ?? 0));
  const finished = tasks.filter((task) => !(Number(task.minutes) > 0)).length;
  return (
    <section aria-labelledby={titleId} className="panel">
      <div className="panel-head">
        <h2 id={titleId} ref={headingRef} tabIndex={-1}>
          {t("checklist.title")}
        </h2>
        <span className="hint">
          {t("checklist.saved", { count: tasks.length })}
        </span>
        {onClearFinished && finished > 0 && (
          <button
            type="button"
            className="link"
            disabled={disabled}
            onClick={() => onClearFinished(finished)}
          >
            {t("checklist.clearFinished", { count: finished })}
          </button>
        )}
      </div>
      <SectionStatus section="checklist" feedback={feedback} />
      {tasks.length === 0 ? (
        <p>{t("checklist.empty")}</p>
      ) : (
        <ul className="assignments">
          {ordered.map((task) => {
            const stages = stagesOf(task.id);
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
            const view = (item, extra = {}) => (
              <Assignment
                key={item.id}
                task={item}
                color={colors.get(item.id) ?? 0}
                shortfall={shortfalls.find((s) => s.task_id === item.id)}
                {...shared}
                {...extra}
              />
            );
            return view(task, {
              onPriority,
              onKind,
              // The assignment's own step comes after its steps, so it can
              // only be done early once they are all done.
              openSteps: stages.some((st) => Number(st.minutes) > 0),
              onAddStage: task.stage == null ? onAddStage : null,
              stages: stages.map((st, i) =>
                view(st, {
                  stepNumber: st.stage ?? i + 1,
                  onMoveUp:
                    onMoveStages && i > 0
                      ? () =>
                          onMoveStages(task, swapped(stages, i, i - 1), st.id)
                      : null,
                  onMoveDown:
                    onMoveStages && i < stages.length - 1
                      ? () =>
                          onMoveStages(task, swapped(stages, i, i + 1), st.id)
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

/** The "course, due ..." line, with the high-priority and exam notes. */
function metaLine(task, timeZone, onPriority, onKind) {
  const high = !onPriority && task.priority === "high";
  const exam = !onKind && task.kind === "exam";
  let variant = "plain";
  if (high && exam) variant = "both";
  else if (high) variant = "high";
  else if (exam) variant = "exam";
  return t(`checklist.meta.${variant}`, {
    course: task.course,
    when: formatInstant(task.due, timeZone),
  });
}

function Assignment({
  task,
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
  const { t } = useI18n();
  const [logging, setLogging] = useState(false);
  const formId = useId();
  const total = Number(task.estimated_minutes ?? task.minutes) || 0;
  const done = Number(task.completed_minutes ?? 0);
  const left = Number(task.minutes) || 0;
  const percent = total ? Math.min(100, Math.round((done / total) * 100)) : 0;
  const canFinish = onFinishEarly && left > 0 && done > 0 && !openSteps;
  return (
    <li className="assignment" aria-labelledby={taskHeadingId(task)}>
      <div className="assignment-head">
        {stepNumber == null ? (
          <h3 id={taskHeadingId(task)} tabIndex={-1}>
            {cleanTitle(task.title)}
          </h3>
        ) : (
          <h4 id={taskHeadingId(task)} tabIndex={-1}>
            {t("checklist.step", {
              number: stepNumber,
              title: cleanTitle(task.title),
            })}
          </h4>
        )}
        <div className="actions">
          {showMove && (
            <>
              <button
                type="button"
                className="link"
                disabled={disabled || !onMoveUp}
                aria-label={t("checklist.moveUpLabel", { title: task.title })}
                onClick={onMoveUp}
              >
                {t("checklist.moveUp")}
              </button>
              <button
                type="button"
                className="link"
                disabled={disabled || !onMoveDown}
                aria-label={t("checklist.moveDownLabel", {
                  title: task.title,
                })}
                onClick={onMoveDown}
              >
                {t("checklist.moveDown")}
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
              {t("checklist.logTime")}
            </button>
          )}
          {canFinish && (
            <button
              type="button"
              className="link"
              disabled={disabled}
              aria-label={t("checklist.doneEarlyLabel", { title: task.title })}
              onClick={() => onFinishEarly(task)}
            >
              {t("checklist.doneEarly")}
            </button>
          )}
          {onRemove && (
            <button
              type="button"
              className="link"
              disabled={disabled}
              aria-label={t("checklist.removeLabel", { title: task.title })}
              onClick={() => onRemove(task)}
            >
              {t("common.remove")}
            </button>
          )}
        </div>
      </div>
      <p className="meta">{metaLine(task, timeZone, onPriority, onKind)}</p>
      {onKind && stepNumber == null && (
        <label className="priority-pick">
          <input
            type="checkbox"
            id={`task-${task.id}-kind`}
            checked={task.kind === "exam"}
            disabled={disabled}
            onChange={(e) =>
              onKind(task, e.target.checked ? "exam" : "assignment")
            }
          />
          <span>{t("checklist.examOrQuiz")}</span>
        </label>
      )}
      {task.kind === "exam" && stepNumber == null && (
        <p className="hint">{t("checklist.examHint")}</p>
      )}
      {onPriority && stepNumber == null && (
        <label className="priority-pick">
          <span>{t("checklist.priority")}</span>
          <select
            id={`task-${task.id}-priority`}
            aria-label={t("checklist.priorityFor", { title: task.title })}
            value={task.priority ?? "normal"}
            disabled={disabled}
            onChange={(e) => onPriority(task, e.target.value)}
          >
            {PRIORITIES.map((value) => (
              <option key={value} value={value}>
                {t(`checklist.priority.${value}`)}
              </option>
            ))}
          </select>
        </label>
      )}
      {shortfall && (
        <div className="shortfall-row">
          <p className="hint shortfall">{shortfallNote(shortfall)}</p>
          <ExtensionEmailButton
            taskId={task.id}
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
        aria-label={t("checklist.progressLabel", { title: task.title })}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={percent}
        aria-valuetext={t("checklist.progressText", {
          done: durationShort(done),
          total: durationShort(total),
        })}
      >
        <span style={{ width: `${percent}%`, background: "var(--c0-edge)" }} />
      </div>
      <p className="hint">
        {left === 0 ? (
          <strong className="complete">{t("checklist.done")}</strong>
        ) : done > 0 ? (
          t("checklist.doneAndLeft", {
            done: durationShort(done),
            left: durationShort(left),
          })
        ) : (
          t("checklist.left", { left: durationShort(left) })
        )}
      </p>
      {left > 0 && logging && (
        <LogForm
          // A new remaining amount means the last entry was saved; start a
          // fresh retry id for the next one.
          key={left}
          id={formId}
          task={task}
          disabled={disabled}
          onLog={onLog}
          max={left}
        />
      )}
      {stages.length > 0 && (
        <ul
          className="stages"
          aria-label={t("checklist.stepsFor", { title: task.title })}
        >
          {stages}
        </ul>
      )}
      {onAddStage && (
        <StepForm
          task={task}
          stepCount={stages.length}
          disabled={disabled}
          onAdd={onAddStage}
        />
      )}
      <SectionStatus section={`task:${task.id}`} feedback={feedback} />
      {task.excerpt && (
        <details>
          <summary>{t("checklist.whereFrom")}</summary>
          <blockquote>{task.excerpt}</blockquote>
        </details>
      )}
    </li>
  );
}

function LogForm({ id, task, disabled, onLog, max }) {
  const { t } = useI18n();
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
        onLog(task, form.dataset.entry, amount, input);
      }}
    >
      <fieldset disabled={disabled}>
        <legend className="visually-hidden">
          {t("checklist.logProgress", { title: task.title })}
        </legend>
        <div
          className="chips"
          role="group"
          aria-label={t("checklist.quickAmounts")}
        >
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
              {t("checklist.minutes")}
              <span className="visually-hidden">
                {t("checklist.workedOn", { title: task.title })}
              </span>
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
          <button>{t("checklist.logCompleted")}</button>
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
function StepForm({ task, stepCount, disabled, onAdd }) {
  const { t } = useI18n();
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
      <summary>{t("checklist.breakIntoSteps")}</summary>
      {/* Rendered only while open, so a closed form adds no fields. */}
      {open && (
        <>
          <p className="hint">{t("checklist.stepsHint")}</p>
          <form
            onSubmit={async (e) => {
              e.preventDefault();
              const minutes = Math.round(Number(hours) * 60);
              if (await onAdd(task, { title: title.trim(), minutes, due })) {
                setTitle("");
                setHours("");
                setDue("");
              }
            }}
          >
            <fieldset disabled={disabled}>
              <legend className="visually-hidden">
                {stepCount
                  ? t("checklist.addStepLegendAfter", {
                      title: task.title,
                      count: stepCount,
                    })
                  : t("checklist.addStepLegend", { title: task.title })}
              </legend>
              <div className="field">
                <label htmlFor={`task-${task.id}-step-name`}>
                  {t("checklist.stepName")}
                </label>
                <input
                  id={`task-${task.id}-step-name`}
                  required
                  maxLength={200}
                  value={title}
                  onChange={(e) => setTitle(e.target.value)}
                />
              </div>
              <div className="field">
                <label htmlFor={`${id}-hours`}>
                  {t("checklist.timeNeeded")}
                </label>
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
                <label htmlFor={`${id}-due`}>{t("checklist.finishBy")}</label>
                <input
                  id={`${id}-due`}
                  type="datetime-local"
                  aria-describedby={`${id}-due-note`}
                  value={due}
                  onChange={(e) => setDue(e.target.value)}
                />
                <span className="field-note" id={`${id}-due-note`}>
                  {t("checklist.finishNote")}
                </span>
              </div>
              <button>{t("checklist.addStep")}</button>
            </fieldset>
          </form>
        </>
      )}
    </details>
  );
}
