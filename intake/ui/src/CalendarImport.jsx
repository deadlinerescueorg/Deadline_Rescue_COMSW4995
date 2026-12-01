/**
 * "Import busy times": upload an .ics file for the current planning window.
 *
 * The window (first day and time zone) is the same one the schedule uses and
 * is edited under "Plan study time"; this form only names it, so a calendar
 * cannot silently be imported for a different window than the plan.
 */
import { useId, useState } from "react";
import SectionStatus from "./SectionStatus.jsx";
import { windowRange } from "./time.js";

/**
 * @param {object} props
 * @param {string} props.startDate First day of the planning window.
 * @param {string} props.timeZone Planning time zone.
 * @param {(file: File) => void} props.onImport Upload the chosen file.
 * @param {object} props.feedback Latest action feedback (see SectionStatus).
 * @param {import("react").Ref<HTMLHeadingElement>} props.headingRef
 *   Focus target after an import.
 */
export default function CalendarImport({
  startDate,
  timeZone,
  onImport,
  feedback,
  headingRef,
}) {
  const titleId = useId();
  const windowId = useId();
  const [file, setFile] = useState(null);
  const range = windowRange(startDate);
  return (
    <section aria-labelledby={titleId}>
      <h2 id={titleId} ref={headingRef} tabIndex={-1}>
        Import busy times
      </h2>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          onImport(file);
        }}
      >
        <label>
          Calendar file (.ics)
          <input
            required
            type="file"
            accept=".ics"
            aria-describedby={windowId}
            onChange={(e) => setFile(e.target.files[0] ?? null)}
          />
        </label>
        <p id={windowId} className="hint">
          {range
            ? `Imports events in the planning window: ${range} (${timeZone}). ` +
              "Change the window under Plan study time."
            : "Choose the first day of the planning window under Plan study time."}
        </p>
        <button disabled={!range}>Import calendar</button>
      </form>
      <SectionStatus section="calendar" feedback={feedback} />
    </section>
  );
}
