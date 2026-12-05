/**
 * The focus view: one calm, full-screen space for a planned session.
 *
 * While the timer runs it shows only the assignment, a large elapsed clock
 * counting toward the planned length, Pause/Resume and "I'm done". The time
 * left is said in words, and once the planned time is up the view says so
 * gently instead of counting down below zero. Nothing else on the page is
 * reachable from the keyboard while it is open (focus stays inside), and
 * Escape steps back to the plan with the timer still running.
 *
 * After "I'm done" the same view asks "How did it go?" with Done, Partly and
 * Missed, pre-filled from the real elapsed time. The answer goes through the
 * ordinary check-in endpoint, so its validation, idempotency and day
 * splitting all apply; the real minutes travel along as `actual_minutes`,
 * which the server keeps for pace learning without changing logged work.
 *
 * Every reading comes from the stored timestamps (focusTimer.js); the
 * one-second re-render only refreshes the display.
 */
import { useEffect, useId, useRef, useState } from "react";
import { json, requestJson } from "./api.js";
import {
  clockText,
  elapsedMs,
  finishTimer,
  isLongRun,
  isPaused,
  MAX_ACTUAL_MINUTES,
  pauseTimer,
  plannedMs,
  prefill,
  reopenTimer,
  resumeTimer,
} from "./focusTimer.js";
import {
  clockRange,
  durationShort,
  durationWords,
  relativeDay,
} from "./plan.js";
import { useI18n } from "./i18n/index.js";
import { primeChime } from "./useFocusTimer.js";
import useNow from "./useNow.js";

const ONE_SECOND = 1000;
const MS_PER_MINUTE = 60_000;

/** A whole number from an input, or NaN. */
const whole = (text) => (/^\d+$/.test(text.trim()) ? Number(text) : NaN);

/**
 * @param {object} props
 * @param {import("./focusTimer.js").FocusTimer} props.timer
 * @param {string} props.timeZone Zone used to show the planned times.
 * @param {boolean} props.chime The soft chime at the planned end is on.
 * @param {(on: boolean) => void} props.onChime Turn the chime on or off.
 * @param {(next: object) => void} props.onChange Save a changed timer.
 * @param {() => void} props.onHide Back to the plan; the timer keeps going.
 * @param {() => void} props.onDiscard Throw the timer away unrecorded.
 * @param {(receipt: object) => void} props.onSaved The check-in was stored.
 */
export default function FocusSession({
  timer,
  timeZone,
  chime,
  onChime,
  onChange,
  onHide,
  onDiscard,
  onSaved,
}) {
  const { t } = useI18n();
  const titleId = useId();
  const root = useRef(null);
  const heading = useRef(null);
  const now = useNow(ONE_SECOND).getTime();
  const finished = timer.finishedAt !== null;
  const paused = isPaused(timer);
  const elapsed = elapsedMs(timer, now);
  const planned = plannedMs(timer);
  const left = planned - elapsed;
  const fill = prefill(timer, now);
  const [partlyOpen, setPartlyOpen] = useState(false);
  const [partly, setPartly] = useState("");
  const [actual, setActual] = useState("");
  const [problem, setProblem] = useState("");
  const [saving, setSaving] = useState(false);

  // Land on the heading when the view opens and when it turns into the
  // check-in, so screen readers hear where they are.
  useEffect(() => {
    heading.current?.focus();
  }, [finished]);

  // Keep Tab inside the view and let Escape step back to the plan. The
  // listener is on the document while the view is open, so it still works
  // when focus fell to the page body (a click on empty space, or a button
  // that became disabled). It always calls the latest onHide.
  const hide = useRef(onHide);
  useEffect(() => {
    hide.current = onHide;
  }, [onHide]);
  useEffect(() => {
    const dialog = root.current;
    function onKeyDown(event) {
      if (event.key === "Escape") {
        event.stopPropagation();
        hide.current();
        return;
      }
      if (event.key !== "Tab") return;
      // Only controls that can take focus now: not disabled, and not
      // inside a closed <details> (its summary still counts).
      const items = [
        ...dialog.querySelectorAll(
          "button:not([disabled]), input:not([disabled]), summary",
        ),
      ].filter((item) => {
        const fold = item.closest("details");
        return !fold || fold.open || item.tagName === "SUMMARY";
      });
      if (!items.length) return;
      const first = items[0];
      const last = items.at(-1);
      const inside = dialog.contains(document.activeElement);
      if (!inside || (event.shiftKey && document.activeElement === first)) {
        event.preventDefault();
        (event.shiftKey ? last : first).focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    }
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, []);

  // Browsers only play sound after a gesture on the page; any tap here
  // wakes the chime (useful after a reload, before the planned end).
  useEffect(() => {
    if (!chime) return undefined;
    document.addEventListener("pointerdown", primeChime);
    return () => document.removeEventListener("pointerdown", primeChime);
  }, [chime]);

  function done() {
    setProblem("");
    onChange(finishTimer(timer, Date.now()));
  }

  /** The real minutes to send: the student's correction or the timer's. */
  function realMinutes() {
    if (!actual.trim()) return { value: fill.actual };
    const value = whole(actual);
    if (!(value >= 1 && value <= MAX_ACTUAL_MINUTES)) {
      return {
        error: t("focusSession.realMinutesRange", { max: MAX_ACTUAL_MINUTES }),
      };
    }
    return { value };
  }

  async function submit(outcome, minutes) {
    if (saving) return;
    const real = outcome === "missed" ? { value: null } : realMinutes();
    if (real.error) {
      setProblem(real.error);
      return;
    }
    const body = { task_id: timer.task_id, start: timer.start, outcome };
    if (minutes !== undefined) body.minutes = minutes;
    if (real.value !== null && real.value !== undefined)
      body.actual_minutes = real.value;
    setSaving(true);
    setProblem("");
    try {
      const receipt = await requestJson(
        `/api/scheduling/versions/${encodeURIComponent(timer.version)}/checkins`,
        json(body),
      );
      onSaved(receipt);
    } catch (e) {
      setProblem(
        e?.status === 409 && /not started/i.test(e.message ?? "")
          ? t("focusSession.notStarted")
          : e?.message || t("focusSession.failed"),
      );
      setSaving(false);
    }
  }

  function submitPartly(event) {
    event.preventDefault();
    const minutes = whole(partly);
    if (!(minutes >= 1 && minutes <= fill.length)) {
      setProblem(t("focusSession.partlyRange", { max: fill.length }));
      return;
    }
    submit("partly", minutes);
  }

  const plannedText = t("focusSession.planned", {
    day: relativeDay(timer.start, timeZone, new Date(now)),
    range: clockRange(timer.start, timer.end, timeZone),
  });
  let lead = t("focusSession.left", {
    left: durationShort(Math.ceil(left / MS_PER_MINUTE)),
    total: durationWords(Math.round(planned / MS_PER_MINUTE)),
  });
  if (left <= 0) lead = t("focusSession.timeUp");
  if (paused) lead = t("focusSession.paused");
  const share = planned ? Math.min(1, elapsed / planned) : 1;
  const longRun = finished && isLongRun(timer, now);
  const realInput = (
    <label>
      {t("focusSession.realMinutes")}
      <input
        type="number"
        inputMode="numeric"
        min={1}
        max={MAX_ACTUAL_MINUTES}
        placeholder={fill.actual ? String(fill.actual) : ""}
        value={actual}
        onChange={(event) => setActual(event.target.value)}
      />
    </label>
  );

  return (
    <div
      className="focus"
      role="dialog"
      aria-modal="true"
      aria-labelledby={titleId}
      tabIndex={-1}
      ref={root}
    >
      <div className="focus__top">
        <span className="focus__label">{t("focusSession.label")}</span>
        <button type="button" className="secondary" onClick={onHide}>
          {t("focusSession.back")}
        </button>
      </div>
      {!finished ? (
        <div className="focus__body">
          <h2 id={titleId} ref={heading} tabIndex={-1} className="focus__title">
            {timer.title}
          </h2>
          <p className="focus__planned">{plannedText}</p>
          <p
            className={`focus__clock${paused ? " is-paused" : ""}`}
            role="timer"
            aria-live="off"
            aria-label={t("focusSession.timeFocused", {
              time: durationWords(Math.floor(elapsed / MS_PER_MINUTE)),
            })}
          >
            {clockText(elapsed)}
          </p>
          <div className="focus__bar" aria-hidden="true">
            <span style={{ width: `${Math.round(share * 100)}%` }} />
          </div>
          <p className="focus__lead">{lead}</p>
          <div className="focus__actions">
            {paused ? (
              <button
                type="button"
                className="secondary"
                onClick={() => onChange(resumeTimer(timer, Date.now()))}
              >
                {t("focusSession.resume")}
              </button>
            ) : (
              <button
                type="button"
                className="secondary"
                onClick={() => onChange(pauseTimer(timer, Date.now()))}
              >
                {t("focusSession.pause")}
              </button>
            )}
            <button type="button" className="primary-large" onClick={done}>
              {t("focusSession.finish")}
            </button>
          </div>
          <label className="focus__chime">
            <input
              type="checkbox"
              checked={chime}
              onChange={(event) => onChime(event.target.checked)}
            />
            {t("focusSession.chime")}
          </label>
        </div>
      ) : (
        <div className="focus__body">
          <h2 id={titleId} ref={heading} tabIndex={-1} className="focus__title">
            {fill.actual
              ? t("focusSession.focusedFor", {
                  time: durationWords(fill.actual),
                })
              : t("focusSession.readyWhenYouAre")}
          </h2>
          <p className="focus__planned">
            {timer.title} · {plannedText}
          </p>
          <p className="focus__lead">{t("focusSession.howDidItGo")}</p>
          <div className="focus__actions">
            <button
              type="button"
              disabled={saving}
              onClick={() => submit("done")}
            >
              {t("focusSession.outcomeDone")}
            </button>
            <button
              type="button"
              className="secondary"
              aria-expanded={partlyOpen}
              disabled={saving}
              onClick={() => {
                setPartlyOpen(!partlyOpen);
                setPartly(partly || String(fill.partly));
              }}
            >
              {t("focusSession.outcomePartly")}
            </button>
            <button
              type="button"
              className="secondary"
              disabled={saving}
              onClick={() => submit("missed")}
            >
              {t("focusSession.outcomeMissed")}
            </button>
          </div>
          {partlyOpen && (
            <form className="focus__form" noValidate onSubmit={submitPartly}>
              <label>
                {t("focusSession.partlyMinutes")}
                <input
                  type="number"
                  inputMode="numeric"
                  min={1}
                  max={fill.length}
                  value={partly}
                  onChange={(event) => setPartly(event.target.value)}
                />
              </label>
              <button type="submit" className="secondary" disabled={saving}>
                {t("focusSession.logMinutes")}
              </button>
            </form>
          )}
          {longRun ? (
            // Far past the plan: likely a timer that kept running, so the
            // correction is in view rather than folded away.
            <div className="focus__fix">
              <p>{t("focusSession.longRun")}</p>
              {realInput}
            </div>
          ) : (
            <details className="focus__fix">
              <summary>{t("focusSession.notRight")}</summary>
              {realInput}
            </details>
          )}
          {problem && (
            <p className="error" role="alert">
              {problem}
            </p>
          )}
          <div className="focus__quiet">
            <button
              type="button"
              className="secondary"
              disabled={saving}
              onClick={() => {
                setProblem("");
                onChange(reopenTimer(timer, Date.now()));
              }}
            >
              {t("focusSession.backToTimer")}
            </button>
            <button
              type="button"
              className="secondary"
              disabled={saving}
              onClick={onDiscard}
            >
              {t("focusSession.discard")}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
