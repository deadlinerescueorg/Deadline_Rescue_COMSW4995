/**
 * Optional, calm pace suggestions: "Plan with a little more room?"
 *
 * The server learns how long the student's finished work really took compared
 * with their estimates and offers a new estimate for tasks still in progress.
 * Nothing changes until the student accepts: one task at a time ("Use for ...")
 * or all at once, and "Not now" hides a suggestion. A dismissal is remembered
 * in this browser against the exact change (task, estimate seen, estimate
 * offered), so a different suggestion later is shown again. The wording stays
 * about the estimate, never the student. The button the student pressed
 * disappears with its row, so focus moves on: to the next suggestion's "Use
 * this" button, else the card heading, else (nothing left) a short
 * acknowledgement, never back to the page body.
 *
 * Each item carries the task revision the student saw; the server answers 409
 * if the task changed since, and the page then refreshes and re-offers.
 *
 * Accepting is the page's job (`onApply`): it edits estimates through the
 * server and replans through the normal path.
 */
import { useEffect, useId, useRef, useState } from "react";
import { cleanTitle, durationShort } from "./plan.js";
import SectionStatus from "./SectionStatus.jsx";
import WhatIfPreview from "./WhatIfPreview.jsx";

export const DISMISSED_KEY = "deadline-rescue:pace-dismissed";
const LIMIT = 200;

function storage() {
  try {
    return globalThis.localStorage ?? null;
  } catch {
    return null;
  }
}

/** Identify one offered change, so a different offer is not hidden. */
const keyOf = (s) => `${s.task_id}:${s.from_minutes}:${s.to_minutes}`;

function loadDismissed() {
  try {
    const parsed = JSON.parse(storage()?.getItem(DISMISSED_KEY) ?? "[]");
    return Array.isArray(parsed)
      ? parsed.filter((k) => typeof k === "string")
      : [];
  } catch {
    return [];
  }
}

function saveDismissed(keys) {
  try {
    storage()?.setItem(DISMISSED_KEY, JSON.stringify(keys.slice(-LIMIT)));
  } catch {
    // Storage can be full or blocked; the suggestion then simply returns.
  }
}

/**
 * @param {object} props
 * @param {object[]} props.suggestions From `GET /api/scheduling/pace`.
 * @param {boolean} [props.disabled] Lock the buttons (page busy).
 * @param {(items: {task_id: string, from_minutes: number, to_minutes: number, revision: number}[]) => Promise<void>|void} props.onApply
 * @param {object} props.feedback Latest action feedback (see SectionStatus).
 * @param {string} [props.startDate] First planning day; with it, the card
 *   offers "Preview how this changes my week" for using every shown estimate.
 * @param {string} [props.timeZone] Planning zone, for that preview.
 * @param {() => Promise<void>|void} [props.onStale] Reloads the work (and so
 *   the suggestions) when the preview finds a task changed since it was shown.
 */
export default function PaceSuggestions({
  suggestions,
  disabled = false,
  onApply,
  feedback,
  startDate,
  timeZone,
  onStale,
}) {
  const headingId = useId();
  const [dismissed, setDismissed] = useState(loadDismissed);
  const shown = (suggestions ?? []).filter(
    (s) => !dismissed.includes(keyOf(s)),
  );

  // Where focus goes after the next dismissal re-renders: "item:<key>" or "".
  const focusAfter = useRef("");
  const headingRef = useRef(null);
  // True once the student has put every suggestion aside in this visit.
  const [settled, setSettled] = useState(false);
  const doneRef = useRef(null);

  useEffect(() => {
    const wanted = focusAfter.current;
    if (!wanted) return;
    focusAfter.current = "";
    const target = wanted.startsWith("item:")
      ? document.querySelector(
          `[data-pace-use="${CSS.escape(wanted.slice(5))}"]`,
        )
      : null;
    (target ?? headingRef.current ?? doneRef.current)?.focus();
  }, [dismissed]);

  function dismiss(items) {
    const gone = new Set(items.map(keyOf));
    const at = shown.findIndex((s) => gone.has(keyOf(s)));
    const after = shown.slice(at + 1).find((s) => !gone.has(keyOf(s)));
    const prev = shown
      .slice(0, at)
      .reverse()
      .find((s) => !gone.has(keyOf(s)));
    const heir = after ?? prev;
    focusAfter.current = heir ? `item:${keyOf(heir)}` : "done";
    setSettled(!heir);
    const next = [...dismissed, ...items.map(keyOf)];
    setDismissed(next);
    saveDismissed(next);
  }

  const apply = (items) =>
    onApply(
      items.map((s) => ({
        task_id: s.task_id,
        from_minutes: s.from_minutes,
        to_minutes: s.to_minutes,
        revision: s.revision,
      })),
    );

  if (!shown.length)
    return (
      <>
        {settled && (
          <p className="notice" tabIndex={-1} ref={doneRef}>
            Okay, your estimates stay as they are.
          </p>
        )}
        <SectionStatus section="pace" feedback={feedback} />
      </>
    );
  const messages = new Set(shown.map((s) => s.message));
  const lead =
    messages.size === 1
      ? shown[0].message
      : "Your pace in some courses suggests giving a few estimates a little more room. Plan with that?";
  return (
    <section className="pace" aria-labelledby={headingId}>
      <h3 id={headingId} tabIndex={-1} ref={headingRef}>
        Plan with a little more room?
      </h3>
      <p>{lead}</p>
      <ul className="pace__list">
        {shown.map((s) => (
          <li key={keyOf(s)} className="pace__item">
            <div className="pace__what">
              <strong>{cleanTitle(s.title)}</strong>
              <span>
                {durationShort(s.from_minutes)} to {durationShort(s.to_minutes)}
              </span>
            </div>
            <div className="pace__actions">
              <button
                type="button"
                disabled={disabled}
                data-pace-use={keyOf(s)}
                aria-label={`Use for ${cleanTitle(s.title)}`}
                onClick={() => apply([s])}
              >
                Use this
              </button>
              <button
                type="button"
                className="secondary"
                disabled={disabled}
                aria-label={`Not now for ${cleanTitle(s.title)}`}
                onClick={() => dismiss([s])}
              >
                Not now
              </button>
            </div>
          </li>
        ))}
      </ul>
      <p className="pace__all">
        <button type="button" disabled={disabled} onClick={() => apply(shown)}>
          Use for all ({shown.length})
        </button>{" "}
        <button
          type="button"
          className="secondary"
          disabled={disabled}
          onClick={() => dismiss(shown)}
        >
          Not now
        </button>
      </p>
      {startDate && (
        <WhatIfPreview
          build={() => ({
            edits: shown.map((s) => ({
              id: s.task_id,
              minutes: s.to_minutes,
              revision: s.revision,
            })),
          })}
          resetKey={shown.map((s) => `${keyOf(s)}@${s.revision}`).join("|")}
          startDate={startDate}
          timeZone={timeZone}
          disabled={disabled}
          context="new estimates"
          onConflict={onStale}
          onSave={() => apply(shown)}
        />
      )}
      <p className="hint">
        Nothing changes unless you say so, and your plan is rechecked after.
      </p>
      <SectionStatus section="pace" feedback={feedback} />
    </section>
  );
}
