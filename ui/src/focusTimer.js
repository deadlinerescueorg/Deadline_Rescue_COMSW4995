/**
 * The focus timer: pure time maths plus its one slot in localStorage.
 *
 * A timer never counts ticks. It stores when it started (`startedAt`), the
 * paused intervals (`pauses`, `[from, to]` epoch milliseconds, `to` null
 * while paused) and when it finished (`finishedAt`), and every reading is
 * computed from those and the current time. A reload, a sleeping laptop or a
 * throttled background tab therefore cannot make it drift.
 *
 * There is at most one timer, kept under `FOCUS_KEY` together with the
 * session it belongs to (plan `version`, `task_id`, session `start`/`end`
 * and the title shown), so starting another session means finishing or
 * discarding this one first.
 *
 * Storage can be missing, full or blocked (private browsing); every helper
 * then quietly does nothing, and the timer still works until the page
 * closes.
 */
import { checkInKey, mergeSessions } from "./plan.js";

export const FOCUS_KEY = "deadline-rescue:focus-timer";
export const CHIME_KEY = "deadline-rescue:focus-chime";

const MS_PER_MINUTE = 60_000;
/** The API's limit for a check-in's real minutes: one day. */
export const MAX_ACTUAL_MINUTES = 24 * 60;
/**
 * How early a session may be started; matches the server's
 * `EARLY_CHECK_IN`, before which its check-in would be refused.
 */
export const EARLY_START_MS = 15 * MS_PER_MINUTE;
/** Beyond this many times the planned length, ask whether the timer ran on. */
export const LONG_RUN_FACTOR = 2;

/**
 * Whether the timer reads far more than the plan (more than
 * `LONG_RUN_FACTOR` times its length), so it may have been left running.
 *
 * @param {FocusTimer} timer
 * @param {number} now
 * @returns {boolean}
 */
export function isLongRun(timer, now) {
  const planned = plannedMs(timer);
  return planned > 0 && elapsedMs(timer, now) > LONG_RUN_FACTOR * planned;
}

/**
 * Whether `block` can be started (and so checked in) at `now`.
 *
 * @param {{start: string}} block
 * @param {number} now Epoch milliseconds.
 * @returns {boolean}
 */
export function canStartAt(block, now) {
  return Date.parse(block.start) - EARLY_START_MS <= now;
}

/**
 * @typedef {object} FocusTimer
 * @property {string} version Approved plan version the session belongs to.
 * @property {string} task_id Assignment of the session.
 * @property {string} start Session start (ISO), as the plan has it.
 * @property {string} end Session end (ISO).
 * @property {string} title Assignment title shown in the focus view.
 * @property {number} startedAt When the timer started (epoch ms).
 * @property {[number, number|null][]} pauses Paused intervals, in order.
 * @property {number|null} finishedAt When "I'm done" was pressed, or null.
 * @property {boolean} chimed The planned-end chime has played (or was due
 *   while the chime was off), so it never plays twice.
 * @property {boolean} [hidden] The student stepped back to the plan; the
 *   focus view stays closed (even after a reload) until they return.
 */

/**
 * Start timing a planned session.
 *
 * @param {{version: string, block: {task_id: string, start: string, end: string}, title: string}} session
 * @param {number} now Epoch milliseconds.
 * @returns {FocusTimer}
 */
export function startTimer({ version, block, title }, now) {
  return {
    version,
    task_id: block.task_id,
    start: block.start,
    end: block.end,
    title,
    startedAt: now,
    pauses: [],
    finishedAt: null,
    chimed: false,
    hidden: false,
  };
}

/** @param {FocusTimer} timer */
export function isPaused(timer) {
  const last = timer.pauses.at(-1);
  return Boolean(last) && last[1] === null;
}

/**
 * Pause a running timer (a paused or finished one is returned unchanged).
 *
 * @param {FocusTimer} timer
 * @param {number} now
 * @returns {FocusTimer}
 */
export function pauseTimer(timer, now) {
  if (timer.finishedAt !== null || isPaused(timer)) return timer;
  return { ...timer, pauses: [...timer.pauses, [now, null]] };
}

/**
 * Resume a paused timer (anything else is returned unchanged).
 *
 * @param {FocusTimer} timer
 * @param {number} now
 * @returns {FocusTimer}
 */
export function resumeTimer(timer, now) {
  if (timer.finishedAt !== null || !isPaused(timer)) return timer;
  const pauses = timer.pauses.slice(0, -1);
  const [from] = timer.pauses.at(-1);
  return { ...timer, pauses: [...pauses, [from, Math.max(from, now)]] };
}

/**
 * Stop the timer for good ("I'm done"); an open pause ends here too, so the
 * paused stretch is still left out.
 *
 * @param {FocusTimer} timer
 * @param {number} now
 * @returns {FocusTimer}
 */
export function finishTimer(timer, now) {
  if (timer.finishedAt !== null) return timer;
  return { ...resumeTimer(timer, now), finishedAt: now };
}

/**
 * Undo an accidental "I'm done": the timer runs again and the time since the
 * finish counts as a pause.
 *
 * @param {FocusTimer} timer
 * @param {number} now
 * @returns {FocusTimer}
 */
export function reopenTimer(timer, now) {
  if (timer.finishedAt === null) return timer;
  const from = timer.finishedAt;
  return {
    ...timer,
    finishedAt: null,
    pauses: [...timer.pauses, [from, Math.max(from, now)]],
  };
}

/**
 * Milliseconds of focus so far: wall time since the start, up to the finish
 * (or `now`), minus every paused interval. Never negative.
 *
 * @param {FocusTimer} timer
 * @param {number} now
 * @returns {number}
 */
export function elapsedMs(timer, now) {
  const end = timer.finishedAt ?? now;
  let paused = 0;
  for (const [from, to] of timer.pauses) {
    const stop = Math.min(to ?? end, end);
    if (stop > from) paused += stop - from;
  }
  return Math.max(0, end - timer.startedAt - paused);
}

/**
 * Length of the planned session in milliseconds.
 *
 * @param {FocusTimer} timer
 * @returns {number}
 */
export function plannedMs(timer) {
  return Math.max(0, Date.parse(timer.end) - Date.parse(timer.start));
}

/**
 * "4:05" or "1:02:09": elapsed time for the big clock.
 *
 * @param {number} ms
 * @returns {string}
 */
export function clockText(ms) {
  const total = Math.floor(Math.max(0, ms) / 1000);
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const seconds = String(total % 60).padStart(2, "0");
  if (!hours) return `${minutes}:${seconds}`;
  return `${hours}:${String(minutes).padStart(2, "0")}:${seconds}`;
}

/**
 * Whether `timer` times the session `block` of plan `version`.
 *
 * @param {FocusTimer|null} timer
 * @param {string} version
 * @param {{task_id: string, start: string}} block
 * @returns {boolean}
 */
export function matchesSession(timer, version, block) {
  return Boolean(
    timer &&
    timer.version === version &&
    checkInKey(timer.task_id, timer.start) ===
      checkInKey(block.task_id, block.start),
  );
}

/**
 * The timer as the shown approved plan should use it.
 *
 * A timer started on an approved version stays valid when the student
 * replans and approves again, and the new plan often keeps the same session.
 * Checking in on the old version would leave the new one asking about that
 * session again (and log it twice), so when the shown plan has the same
 * session (assignment and start) the timer moves to it.
 *
 * @param {FocusTimer|null} timer
 * @param {string|undefined} version The shown approved version.
 * @param {object[]|undefined} sessions Its sessions.
 * @returns {FocusTimer|null}
 */
export function retarget(timer, version, sessions) {
  if (!timer || !version || timer.version === version) return timer;
  const key = checkInKey(timer.task_id, timer.start);
  const same = mergeSessions(sessions).find(
    (block) => checkInKey(block.task_id, block.start) === key,
  );
  return same ? { ...timer, version, end: same.end } : timer;
}

/**
 * What the check-in after a timed session starts with.
 *
 * `actual` is the real minutes to send as `actual_minutes` (null under half a
 * minute, and at most a day); `partly` is the progress offered for "Partly",
 * the real minutes but never more than the session; `length` is the
 * session's planned minutes.
 *
 * @param {FocusTimer} timer
 * @param {number} now Used while the timer still runs.
 * @returns {{actual: number|null, partly: number, length: number}}
 */
export function prefill(timer, now) {
  const length = Math.max(1, Math.round(plannedMs(timer) / MS_PER_MINUTE));
  const minutes = Math.round(elapsedMs(timer, now) / MS_PER_MINUTE);
  const actual = minutes >= 1 ? Math.min(minutes, MAX_ACTUAL_MINUTES) : null;
  return { actual, partly: Math.min(Math.max(1, minutes), length), length };
}

function storage() {
  try {
    return globalThis.localStorage ?? null;
  } catch {
    return null;
  }
}

const isTime = (value) => Number.isFinite(value);
const isPause = (pause) =>
  Array.isArray(pause) &&
  pause.length === 2 &&
  isTime(pause[0]) &&
  (pause[1] === null || isTime(pause[1]));

/** Accept only a complete, well-formed timer. */
function valid(value) {
  return (
    value !== null &&
    typeof value === "object" &&
    !Array.isArray(value) &&
    ["version", "task_id", "start", "end", "title"].every(
      (field) => typeof value[field] === "string",
    ) &&
    !Number.isNaN(Date.parse(value.start)) &&
    !Number.isNaN(Date.parse(value.end)) &&
    isTime(value.startedAt) &&
    Array.isArray(value.pauses) &&
    value.pauses.every(isPause) &&
    (value.finishedAt === null || isTime(value.finishedAt)) &&
    typeof value.chimed === "boolean" &&
    (value.hidden === undefined || typeof value.hidden === "boolean")
  );
}

/**
 * Read the stored timer, or null when there is none or it is damaged.
 *
 * @returns {FocusTimer|null}
 */
export function loadTimer() {
  try {
    const raw = storage()?.getItem(FOCUS_KEY);
    const parsed = raw ? JSON.parse(raw) : null;
    return valid(parsed) ? parsed : null;
  } catch {
    return null;
  }
}

/** @param {FocusTimer} timer */
export function saveTimer(timer) {
  try {
    storage()?.setItem(FOCUS_KEY, JSON.stringify(timer));
  } catch {
    // Quota exceeded or storage blocked: the timer still runs on this page.
  }
}

export function clearTimer() {
  try {
    storage()?.removeItem(FOCUS_KEY);
  } catch {
    // Storage blocked: nothing was kept, so nothing to remove.
  }
}

/**
 * Whether the soft chime at the planned end is on. Off unless the student
 * turned it on: sound is opt-in.
 *
 * @returns {boolean}
 */
export function loadChime() {
  try {
    return storage()?.getItem(CHIME_KEY) === "on";
  } catch {
    return false;
  }
}

/** @param {boolean} on */
export function saveChime(on) {
  try {
    storage()?.setItem(CHIME_KEY, on ? "on" : "off");
  } catch {
    // Not remembered; the choice still applies on this page.
  }
}
