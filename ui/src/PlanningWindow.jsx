/**
 * Planning window controls: the workspace time zone and the first day of the
 * 14-day window used by drafts, replans, the assistant and calendar imports.
 *
 * Changing either value discards the current draft (the parent remounts the
 * schedule), so the time zone is only committed once it is a real zone: as
 * soon as the typed text exactly matches a listed zone, or on blur if the
 * runtime accepts it (aliases such as "UTC"). Half-typed text never reaches
 * the parent. The first day works the same way: only a complete, plausible
 * date is committed, and leaving the field restores the committed day. Both
 * fields are locked while the page is busy, so a running request never sees
 * its window change underneath it.
 */
import { memo, useId, useState } from "react";
import { useI18n } from "./i18n/index.js";
import { zoneCity, zoneName } from "./plan.js";
import {
  isListedZone,
  isPlanningDay,
  isTimeZone,
  timeZones,
  windowRange,
} from "./time.js";

/** "Eastern Time, New York" for a suggestion. */
function friendly(zone) {
  const name = zoneName(zone);
  const city = zoneCity(zone);
  return name === zone ? city : `${name}, ${city}`;
}

/**
 * The ~420 zone suggestions. The list itself is computed once per page
 * (`timeZones()`), and `memo` keeps re-renders of the window from rebuilding
 * the options.
 */
const ZoneOptions = memo(function ZoneOptions({ id }) {
  return (
    <datalist id={id}>
      {timeZones().map((zone) => (
        <option key={zone} value={zone} label={friendly(zone)} />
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
 * @param {boolean} [props.disabled] Lock both fields (page busy).
 */
export default function PlanningWindow({
  timeZone,
  startDate,
  onTimeZone,
  onStartDate,
  disabled = false,
}) {
  const { t, lang } = useI18n();
  const listId = useId();
  const errorId = useId();
  const [text, setText] = useState(timeZone);
  const [committed, setCommitted] = useState(timeZone);
  const [invalid, setInvalid] = useState(false);
  // The ~420 suggestions are only built once the field is first focused, so
  // the initial page render (and every DOM query in tests) skips them.
  const [suggest, setSuggest] = useState(false);
  const [day, setDay] = useState(startDate);
  const [committedDay, setCommittedDay] = useState(startDate);
  // Follow outside changes (restored plan, reset) without an effect.
  if (committed !== timeZone) {
    setCommitted(timeZone);
    setText(timeZone);
    setInvalid(false);
  }
  if (committedDay !== startDate) {
    setCommittedDay(startDate);
    setDay(startDate);
  }

  function changeDay(value) {
    setDay(value);
    if (value !== startDate && isPlanningDay(value)) onStartDate(value);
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
    <fieldset className="planning-window" disabled={disabled}>
      <legend>{t("planningWindow.legend")}</legend>
      <div className="fields">
        <label>
          {t("planningWindow.timeZone")}
          <input
            required
            value={text}
            list={listId}
            autoComplete="off"
            aria-invalid={invalid || undefined}
            aria-describedby={invalid ? errorId : undefined}
            onFocus={() => setSuggest(true)}
            onChange={(e) => change(e.target.value)}
            onBlur={blur}
          />
        </label>
        <label>
          {t("planningWindow.startsOn")}
          <input
            required
            type="date"
            value={day}
            onChange={(e) => changeDay(e.target.value)}
            onBlur={() => setDay(startDate)}
          />
        </label>
      </div>
      {/* Keyed by language: the zone names in the labels are translated. */}
      {suggest && <ZoneOptions key={lang} id={listId} />}
      {invalid && (
        <p id={errorId} className="error">
          {t("planningWindow.invalid", { text, zone: zoneName(timeZone) })}
        </p>
      )}
      <p className="hint">
        {range
          ? t("planningWindow.range", { zone: zoneName(timeZone), range })
          : t("planningWindow.chooseDay")}
      </p>
    </fieldset>
  );
}
