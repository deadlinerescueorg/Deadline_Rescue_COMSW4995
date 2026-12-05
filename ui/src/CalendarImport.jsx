/**
 * Optional busy calendar: upload an .ics file so study time avoids classes,
 * shifts and other commitments.
 *
 * Events are imported for the current planning window (first day and time
 * zone, set in Settings); this form names that window so a calendar cannot
 * silently be imported for a different one than the plan. Imported
 * calendars are listed, and can be removed, in Settings.
 */
import { useId, useState } from "react";
import DropZone from "./DropZone.jsx";
import { useI18n } from "./i18n/index.js";
import { zoneName } from "./plan.js";
import SectionStatus from "./SectionStatus.jsx";
import { windowRange } from "./time.js";

/**
 * @param {object} props
 * @param {string} props.startDate First day of the planning window.
 * @param {string} props.timeZone Planning time zone (named in the hint).
 * @param {(file: File) => void} props.onImport Upload the chosen file.
 * @param {object} props.feedback Latest action feedback (see SectionStatus).
 * @param {number} [props.calendars] How many calendars are saved already.
 */
export default function CalendarImport({
  startDate,
  timeZone,
  onImport,
  feedback,
  calendars = 0,
}) {
  const { t } = useI18n();
  const windowId = useId();
  const [file, setFile] = useState(null);
  const range = windowRange(startDate);
  return (
    <form
      className="calendar-import"
      onSubmit={(e) => {
        e.preventDefault();
        onImport(file);
        setFile(null);
      }}
    >
      <h3>{t("calendarImport.title")}</h3>
      <p className="hint" id={windowId}>
        {[
          calendars
            ? t("calendarImport.added", { count: calendars })
            : t("calendarImport.optional"),
          range
            ? t("calendarImport.covers", { range, zone: zoneName(timeZone) })
            : "",
        ]
          .filter(Boolean)
          .join(" ")}
      </p>
      <DropZone
        label={t("calendarImport.fileLabel")}
        prompt={t("calendarImport.dropPrompt")}
        hint={t("calendarImport.dropHint")}
        accept=".ics"
        file={file}
        onFile={setFile}
        describedBy={windowId}
      />
      <button className="secondary" disabled={!range || !file}>
        {t("calendarImport.submit")}
      </button>
      <SectionStatus section="calendar" feedback={feedback} />
    </form>
  );
}
