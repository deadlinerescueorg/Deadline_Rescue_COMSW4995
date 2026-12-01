/**
 * Per-section feedback: a status line and, after a failure, an alert.
 *
 * The app keeps one feedback record `{section, status, error}` for the most
 * recent action. Each form renders a `SectionStatus` for its own section
 * name, so results appear next to the control that caused them instead of at
 * the top of the page. The status paragraph is always mounted (even when
 * empty) because screen readers only announce changes to live regions that
 * already exist.
 */

/**
 * @param {object} props
 * @param {string} props.section Name of the section this region belongs to.
 * @param {{section: string, status: string, error: string}} props.feedback
 *   Latest action feedback from the app.
 */
export default function SectionStatus({ section, feedback }) {
  const mine = feedback.section === section;
  return (
    <>
      <p className="notice" role="status">
        {mine ? feedback.status : ""}
      </p>
      {mine && feedback.error && (
        <p className="error" role="alert">
          {feedback.error}
        </p>
      )}
    </>
  );
}
