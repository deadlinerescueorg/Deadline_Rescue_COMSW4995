/**
 * Optional, calm pace suggestions: "Plan with a little more room?"
 *
 * The server learns how long the student's finished work really took compared
 * with their estimates and offers a new estimate for tasks still in progress.
 * Nothing changes until the student accepts: one task at a time ("Use for ...")
 * or all at once, and "Not now" hides a suggestion. A dismissal is remembered
 * in this browser against the exact change (task, estimate seen, estimate
 * offered), so a different suggestion later is shown again. The wording stays
 * about the estimate, never the student.
 *
 * Each item carries the task revision the student saw; the server answers 409
 * if the task changed since, and the page then refreshes and re-offers.
 *
 * Accepting is the page's job (`onApply`): it edits estimates through the
 * server and replans through the normal path.
 */
import { useId, useState } from "react";
import { cleanTitle, durationShort } from "./plan.js";
import SectionStatus from "./SectionStatus.jsx";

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
 */
export default function PaceSuggestions({
  suggestions,
  disabled = false,
  onApply,
  feedback,
}) {
  const headingId = useId();
  const [dismissed, setDismissed] = useState(loadDismissed);
  const shown = (suggestions ?? []).filter(
    (s) => !dismissed.includes(keyOf(s)),
  );

  function dismiss(items) {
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
    return <SectionStatus section="pace" feedback={feedback} />;
  const messages = new Set(shown.map((s) => s.message));
  const lead =
    messages.size === 1
      ? shown[0].message
      : "Your pace in some courses suggests giving a few estimates a little more room. Plan with that?";
  return (
    <section className="pace" aria-labelledby={headingId}>
      <h3 id={headingId}>Plan with a little more room?</h3>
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
      <p className="hint">
        Nothing changes unless you say so, and your plan is rechecked after.
      </p>
      <SectionStatus section="pace" feedback={feedback} />
    </section>
  );
}
