/**
 * "Add assignments": paste instructions or upload a PDF for extraction.
 *
 * The pasted text and chosen file live in this component, so typing a long
 * syllabus re-renders only this form rather than the whole app.
 */
import { useId, useState } from "react";
import SectionStatus from "./SectionStatus.jsx";

const MODES = ["Paste text", "Upload PDF"];

/**
 * @param {object} props
 * @param {(source: {text?: string, file?: File}) => void} props.onExtract
 *   Extract candidates from pasted text or a PDF file.
 * @param {object} props.feedback Latest action feedback (see SectionStatus).
 * @param {import("react").Ref<HTMLHeadingElement>} props.headingRef
 *   Focus target after an action in this section.
 * @param {import("react").Ref<HTMLElement>} props.fieldRef The text or file
 *   input, focused when extraction fails.
 */
export default function AddAssignments({
  onExtract,
  feedback,
  headingRef,
  fieldRef,
}) {
  const titleId = useId();
  const [mode, setMode] = useState(MODES[0]);
  const [text, setText] = useState("");
  const [pdf, setPdf] = useState(null);
  return (
    <section aria-labelledby={titleId}>
      <h2 id={titleId} ref={headingRef} tabIndex={-1}>
        Add assignments
      </h2>
      <div className="tabs">
        {MODES.map((m) => (
          <button
            type="button"
            key={m}
            aria-pressed={mode === m}
            onClick={() => setMode(m)}
          >
            {m}
          </button>
        ))}
      </div>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          onExtract(mode === MODES[0] ? { text } : { file: pdf });
        }}
      >
        {mode === MODES[0] ? (
          <label>
            Assignment instructions
            <textarea
              ref={fieldRef}
              required
              maxLength={80000}
              value={text}
              onChange={(e) => setText(e.target.value)}
              placeholder={
                "COMS W4111\nProblem Set 3 due November 29, 2026 at 5:00 PM"
              }
            />
          </label>
        ) : (
          <label>
            Selectable-text PDF · up to 5 MiB
            <input
              ref={fieldRef}
              type="file"
              accept=".pdf"
              required
              onChange={(e) => setPdf(e.target.files[0] ?? null)}
            />
          </label>
        )}
        <button>Extract assignments</button>
      </form>
      <SectionStatus section="extract" feedback={feedback} />
    </section>
  );
}
