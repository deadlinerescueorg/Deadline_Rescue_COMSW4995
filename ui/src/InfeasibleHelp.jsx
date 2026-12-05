/**
 * Ways to make an over-full plan fit, each one click.
 *
 * When the solver reports that the work cannot fit, the student should not
 * be left with only the bad news. This reads the saved study limits and
 * offers the changes that would add free time: a higher daily limit, wider
 * study hours, or asking the assistant which deadline or estimate to change
 * (the assistant can propose those edits for the student to apply). A chosen
 * limit change is saved with the same constraints API as Settings, and the
 * plan is then remade.
 */
import { useEffect, useId, useState } from "react";
import { json, requestJson } from "./api.js";
import ExtensionEmailButton from "./ExtensionEmail.jsx";
import { cleanTitle, durationShort } from "./plan.js";
import { timeOfDay } from "./time.js";
import { CONSTRAINTS } from "./StudyLimits.jsx";
import { ALLOW_REST_ONCE } from "./rest.js";

/** A day's worth of minutes, the server's ceiling for the daily limit. */
const DAY = 24 * 60;
/** How much one click raises the daily limit. */
const RAISE = 2 * 60;
/** Wide study hours offered as an alternative to narrow ones. */
const WIDE_START = "07:00";
const WIDE_END = "23:00";

export const ASK_FOR_HELP =
  "My plan doesn’t fit. Which deadline or estimate should I change to make it work?";

/**
 * @param {object} props
 * @param {boolean} props.disabled Lock the buttons (page busy).
 * @param {() => void} props.onFixed Remake the plan after a saved change.
 * @param {() => void} props.onTriage Make the best plan that fits, most
 *   important work first.
 * @param {(text: string) => void} [props.onAsk] Hand a question to the
 *   assistant; hidden when there is no assistant.
 * @param {object[]} [props.tasks] Saved assignments, so the student can pick
 *   the one to ask an instructor for more time on.
 * @param {string[]} [props.atRisk] Ids of assignments the plan can't fit,
 *   worst first; the picker starts on the first one that is saved.
 * @param {string} [props.startDate] First day of the planning window.
 * @param {string} [props.timeZone] IANA zone of the planning window.
 * @param {boolean} [props.restConflict] Rest rules keep time free that would
 *   help; offer "allow this once" first, and a way to the Rest settings.
 * @param {() => void} [props.onAllowRest] Remake this plan allowing rest
 *   time once.
 * @param {() => void} [props.onOpenRest] Open Settings at Rest.
 */
export default function InfeasibleHelp({
  disabled,
  onFixed,
  onTriage,
  onAsk,
  tasks = [],
  atRisk = [],
  startDate = "",
  timeZone = "",
  restConflict = false,
  onAllowRest,
  onOpenRest,
}) {
  const pickId = useId();
  const [picked, setPicked] = useState("");
  const byDue = [...tasks].sort(
    (a, b) => (Date.parse(a.due) || 0) - (Date.parse(b.due) || 0),
  );
  // Start on the assignment the plan can't fit, so the student need not work
  // out which one is in trouble; otherwise on the earliest deadline.
  const worst = atRisk
    .map((id) => byDue.find((t) => t.id === id))
    .find(Boolean);
  const chosen = byDue.find((t) => t.id === picked) ?? worst ?? byDue[0];
  const [limits, setLimits] = useState(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    requestJson(CONSTRAINTS).then(
      (data) => active && setLimits(data ?? {}),
      // Without readable limits, only the assistant option remains.
      () => active && setLimits({}),
    );
    return () => {
      active = false;
    };
  }, []);

  const daily = limits?.daily_max_minutes;
  const options = [];
  if (Number.isInteger(daily) && daily < DAY) {
    const next = Math.min(DAY, daily + RAISE);
    options.push({
      key: "daily",
      label: `Allow up to ${durationShort(next)} a day`,
      detail: `Your limit is ${durationShort(daily)} a day now.`,
      change: { daily_max_minutes: next },
    });
  }
  const start = limits?.study_start;
  const end = limits?.study_end;
  if (start && end && (start > WIDE_START || end < WIDE_END)) {
    options.push({
      key: "hours",
      label: "Study from 7 AM to 11 PM",
      detail: `Your study hours are ${timeOfDay(start)} to ${timeOfDay(end)} now.`,
      change: { study_start: WIDE_START, study_end: WIDE_END },
    });
  }

  async function apply(option) {
    setSaving(true);
    setError("");
    try {
      const body = {
        daily_max_minutes: limits.daily_max_minutes ?? null,
        blocked: limits.blocked ?? [],
        ...("study_start" in limits || "study_end" in limits
          ? { study_start: start ?? null, study_end: end ?? null }
          : {}),
        ...option.change,
      };
      await requestJson(CONSTRAINTS, json(body, "PUT"));
      setSaving(false);
      onFixed();
    } catch (e) {
      setSaving(false);
      setError(e.message || "Could not save that change. Try again.");
    }
  }

  if (limits === null) return null;
  return (
    <div className="fix-options">
      <h4>Ways to make it fit</h4>
      <ul>
        {restConflict && onAllowRest && (
          <li>
            <button
              type="button"
              disabled={disabled || saving}
              onClick={onAllowRest}
            >
              {ALLOW_REST_ONCE}
            </button>
            <span className="hint">
              Only the rest time this plan needs, and only for this plan. Your
              rest rules stay as they are.
            </span>
            {onOpenRest && (
              <button type="button" className="link" onClick={onOpenRest}>
                Change my rest rules
              </button>
            )}
          </li>
        )}
        <li>
          <button
            type="button"
            className={restConflict && onAllowRest ? "secondary" : undefined}
            disabled={disabled || saving}
            onClick={onTriage}
          >
            Make the best plan anyway
          </button>
          <span className="hint">
            Plan what fits, most important first. You’ll see exactly what gets
            less time.
          </span>
        </li>
        {options.map((option) => (
          <li key={option.key}>
            <button
              type="button"
              className="secondary"
              disabled={disabled || saving}
              onClick={() => apply(option)}
            >
              {option.label}
            </button>
            <span className="hint">{option.detail}</span>
          </li>
        ))}
        {chosen && (
          <li>
            {byDue.length > 1 && (
              <p>
                <label htmlFor={pickId}>Which assignment?</label>
                <select
                  id={pickId}
                  value={chosen.id}
                  onChange={(e) => setPicked(e.target.value)}
                >
                  {byDue.map((t) => (
                    <option key={t.id} value={t.id}>
                      {cleanTitle(t.title)}
                    </option>
                  ))}
                </select>
              </p>
            )}
            <ExtensionEmailButton
              taskId={chosen.id}
              startDate={startDate}
              timeZone={timeZone}
              disabled={disabled || saving}
            />
            <span className="hint">
              A polite note to your instructor, for you to review and send.
            </span>
          </li>
        )}
        {onAsk && (
          <li>
            <button
              type="button"
              className="secondary"
              disabled={disabled || saving}
              onClick={() => onAsk(ASK_FOR_HELP)}
            >
              Ask the assistant what to change
            </button>
            <span className="hint">
              It can suggest a later deadline or a smaller estimate for you to
              apply.
            </span>
          </li>
        )}
      </ul>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
    </div>
  );
}
