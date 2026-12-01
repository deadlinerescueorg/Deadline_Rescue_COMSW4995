/**
 * "Your calendars": imported busy times, grouped by source file, with a
 * "Remove calendar" action per source when the server supports it. Each
 * calendar shows how many busy times it holds; the times themselves are one
 * click away, since the week calendar already draws them.
 */
import { useId } from "react";
import SectionStatus from "./SectionStatus.jsx";
import { formatInstant } from "./time.js";

/** Group intervals by source, keeping first-seen order. */
function bySource(busy) {
  const groups = new Map();
  for (const interval of busy) {
    const source = String(interval?.source ?? "");
    if (!groups.has(source)) groups.set(source, []);
    groups.get(source).push(interval);
  }
  return [...groups];
}

/**
 * @param {object} props
 * @param {object[]} props.busy Saved busy intervals `{source, start, end}`.
 * @param {string} props.timeZone Zone for displayed times.
 * @param {boolean} props.disabled Lock the remove buttons (page busy).
 * @param {((source: string) => void)|null} props.onRemove Null hides removal.
 * @param {object} props.feedback Latest action feedback (see SectionStatus).
 * @param {import("react").Ref<HTMLHeadingElement>} props.headingRef
 */
export default function BusyTimes({
  busy,
  timeZone,
  disabled,
  onRemove,
  feedback,
  headingRef,
}) {
  const titleId = useId();
  return (
    <section aria-labelledby={titleId} className="panel">
      <h2 id={titleId} ref={headingRef} tabIndex={-1}>
        Your calendars
      </h2>
      <SectionStatus section="busy" feedback={feedback} />
      {busy.length === 0 ? (
        <p className="hint">
          No calendars yet. Add one from the first step so plans avoid your
          classes and shifts.
        </p>
      ) : (
        bySource(busy).map(([source, intervals]) => {
          const seen = new Set();
          return (
            <div key={source} className="busy-source">
              <div className="row">
                <h3>{source}</h3>
                {onRemove && (
                  <button
                    type="button"
                    className="link"
                    disabled={disabled}
                    aria-label={`Remove calendar ${source}`}
                    onClick={() => onRemove(source)}
                  >
                    Remove calendar
                  </button>
                )}
              </div>
              <details>
                <summary>
                  {intervals.length} busy time
                  {intervals.length === 1 ? "" : "s"}
                </summary>
                <ul>
                  {intervals.map((b, i) => {
                    // Overlapping imports can repeat an interval; keep keys unique.
                    let key = `${b.source}|${b.start}|${b.end}`;
                    if (seen.has(key)) key += `#${i}`;
                    seen.add(key);
                    return (
                      <li key={key}>
                        {formatInstant(b.start, timeZone)} –{" "}
                        {formatInstant(b.end, timeZone)}
                      </li>
                    );
                  })}
                </ul>
              </details>
            </div>
          );
        })
      )}
    </section>
  );
}
