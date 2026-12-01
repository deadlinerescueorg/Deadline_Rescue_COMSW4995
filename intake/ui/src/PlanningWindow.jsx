/**
 * Planning window controls: the workspace time zone and the first day of the
 * 14-day window used by drafts, replans, the assistant and calendar imports.
 *
 * Changing either value discards the current draft (the parent remounts the
 * schedule), so the time zone is only committed once it is a real zone: as
 * soon as the typed text exactly matches a listed zone, or on blur if the
 * runtime accepts it (aliases such as "UTC"). Half-typed text never reaches
 * the parent.
 */
import { memo, useId, useState } from "react";
import { isListedZone, isTimeZone, timeZones, windowRange } from "./time.js";

/** The ~420 zone suggestions, rendered once for the life of the page. */
const ZoneOptions = memo(function ZoneOptions({ id }) {
  return (
    <datalist id={id}>
      {timeZones().map((zone) => (
        <option key={zone} value={zone} />
      ))}
    </datalist>
  );
});

/**
 * @param {object} props
 * @param {string} props.timeZone Committed IANA zone.
 * @param {string} props.startDate Committed first day (YYYY-MM-DD).
 * @param {(zone: string) => void} props.onTimeZone Commit a valid zone.
 * @param {(date: string) => void} props.onStartDate Commit a first day.
 */
export default function PlanningWindow({
  timeZone,
  startDate,
  onTimeZone,
  onStartDate,
}) {
  const listId = useId();
  const errorId = useId();
  const [text, setText] = useState(timeZone);
  const [committed, setCommitted] = useState(timeZone);
  const [invalid, setInvalid] = useState(false);
  // Follow outside changes (restored plan, reset) without an effect.
  if (committed !== timeZone) {
    setCommitted(timeZone);
    setText(timeZone);
    setInvalid(false);
  }

  function change(value) {
    setText(value);
    setInvalid(false);
    if (value !== timeZone && isListedZone(value)) onTimeZone(value);
  }

  function blur() {
    const value = text.trim();
    if (value === timeZone) return setText(value);
    if (isTimeZone(value)) onTimeZone(value);
    else setInvalid(true);
  }

  const range = windowRange(startDate);
  return (
    <fieldset className="planning-window">
      <legend>Planning window</legend>
      <div className="fields">
        <label>
          Workspace time zone
          <input
            required
            value={text}
            list={listId}
            autoComplete="off"
            aria-invalid={invalid || undefined}
            aria-describedby={invalid ? errorId : undefined}
            onChange={(e) => change(e.target.value)}
            onBlur={blur}
          />
        </label>
        <label>
          First day of the 14-day window
          <input
            required
            type="date"
            value={startDate}
            onChange={(e) => onStartDate(e.target.value)}
          />
        </label>
      </div>
      <ZoneOptions id={listId} />
      {invalid && (
        <p id={errorId} className="error">
          “{text}” is not a time zone this browser knows. Pick one from the
          list, for example America/New_York. Still planning in {timeZone}.
        </p>
      )}
      <p className="hint">
        {range ? `${range} · ${timeZone}` : "Choose the first day to plan."}
      </p>
    </fieldset>
  );
}
