/**
 * The gentle weekly recap, in the plan view.
 *
 * On the first visit of a new week a calm card looks back at last week (if
 * there was any study to talk about); a small "This week" link opens the same
 * kind of card for the week under way, whenever the student wants it. The
 * card is warm and factual: the server writes the sentences (see
 * `scheduling/recap_copy.py`), which never list what was missed, never show
 * red numbers and never compare unkindly. This component only shows them.
 *
 * Dismissing the automatic card is remembered in this browser against the
 * week it was shown in (`DISMISSED_KEY`), so it returns only next week. Focus
 * moves to the card's heading when the student opens it and back to the link
 * when they close it. Both fetches are optional help: a failure shows nothing.
 *
 * @module WeeklyRecap
 */
import { useEffect, useId, useRef, useState } from "react";
import { requestJson } from "./api.js";
import { useI18n } from "./i18n/index.js";

export const DISMISSED_KEY = "deadline-rescue:recap-dismissed-week";
const ONE_WEEK_DAYS = 7;

function storage() {
  try {
    return globalThis.localStorage ?? null;
  } catch {
    return null;
  }
}

/** The student's time zone as the browser knows it, or "" when unknown. */
function browserZone() {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone ?? "";
  } catch {
    return "";
  }
}

/** Add whole days to a `YYYY-MM-DD` date (calendar arithmetic, no zones). */
function addDays(isoDate, days) {
  const [y, m, d] = isoDate.split("-").map(Number);
  const moved = new Date(Date.UTC(y, m - 1, d + days));
  return moved.toISOString().slice(0, 10);
}

/** Build the recap URL for a week (or the current one) in this zone. */
function recapUrl(week) {
  const query = new URLSearchParams();
  const zone = browserZone();
  if (zone) query.set("tz", zone);
  if (week) query.set("week", week);
  const text = query.toString();
  return `/api/scheduling/recap${text ? `?${text}` : ""}`;
}

/**
 * @param {object} props
 * @param {(url: string) => Promise<object>} [props.load] Fetch JSON (tests).
 */
export default function WeeklyRecap({ load = requestJson }) {
  const { t } = useI18n();
  const headingId = useId();
  const headingRef = useRef(null);
  const linkRef = useRef(null);
  // The week under way, and the recap currently shown (null: none).
  const [current, setCurrent] = useState(null);
  const [shown, setShown] = useState(null);
  const [automatic, setAutomatic] = useState(false);
  // Move focus into the card only after the student opened it themselves.
  const focusHeading = useRef(false);
  // Set once the student opens or closes a card, so a slower automatic
  // card can never replace or revive what they chose.
  const chosen = useRef(false);

  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const now = await load(recapUrl());
        if (!active) return;
        setCurrent(now);
        if (storage()?.getItem(DISMISSED_KEY) === now.week_start) return;
        const last = await load(
          recapUrl(addDays(now.week_start, -ONE_WEEK_DAYS)),
        );
        // A card the student has already opened or closed is theirs to keep.
        if (active && !chosen.current && !last.quiet) {
          setShown(last);
          setAutomatic(true);
        }
      } catch {
        // Optional help: without a recap there is simply nothing to show.
      }
    })();
    return () => {
      active = false;
    };
  }, [load]);

  useEffect(() => {
    if (shown && focusHeading.current) {
      focusHeading.current = false;
      headingRef.current?.focus();
    }
  }, [shown]);

  async function open() {
    chosen.current = true;
    // Work may have been logged since the page loaded: read the week afresh,
    // falling back to what was loaded if the server cannot answer now.
    let fresh = current;
    try {
      fresh = await load(recapUrl());
      setCurrent(fresh);
    } catch {
      // Keep the recap loaded earlier.
    }
    focusHeading.current = true;
    setAutomatic(false);
    setShown(fresh);
  }

  function close() {
    chosen.current = true;
    if (automatic && current) {
      try {
        storage()?.setItem(DISMISSED_KEY, current.week_start);
      } catch {
        // Storage can be blocked; the card then returns on the next visit.
      }
    }
    setShown(null);
    setAutomatic(false);
    // The link is rendered again by this update; focus it once it exists.
    queueMicrotask(() => linkRef.current?.focus());
  }

  if (!current) return null;
  if (!shown)
    return (
      <p className="recap-link">
        <button type="button" className="link" ref={linkRef} onClick={open}>
          {t("weeklyRecap.thisWeek")}
        </button>
      </p>
    );
  return (
    <section className="recap" aria-labelledby={headingId}>
      <h3 id={headingId} tabIndex={-1} ref={headingRef}>
        {automatic ? t("weeklyRecap.lastWeek") : t("weeklyRecap.week")}
      </h3>
      <p className="recap__message">{shown.message}</p>
      {shown.details.length > 0 && (
        <ul className="recap__details">
          {shown.details.map((line) => (
            <li key={line}>{line}</li>
          ))}
        </ul>
      )}
      {shown.note && <p>{shown.note}</p>}
      {shown.suggestion && (
        <p className="recap__suggestion">{shown.suggestion}</p>
      )}
      <p className="recap__actions">
        <button type="button" className="secondary" onClick={close}>
          {t("common.dismiss")}
        </button>
      </p>
    </section>
  );
}
