/**
 * "Add work": paste assignment instructions or drop a syllabus PDF.
 *
 * Both ways sit side by side, so there is nothing to switch between. A
 * chosen PDF wins over pasted text; after it is read the file is cleared so
 * the next extraction starts fresh. The pasted text and file live in this
 * component, so typing a long syllabus re-renders only this form.
 */
import { useState } from "react";
import DropZone from "./DropZone.jsx";
import SectionStatus from "./SectionStatus.jsx";

/**
 * @param {object} props
 * @param {(source: {text?: string, file?: File}) => void} props.onExtract
 *   Find candidates in pasted text or a PDF file.
 * @param {object} props.feedback Latest action feedback (see SectionStatus).
 * @param {import("react").Ref<HTMLElement>} props.fieldRef The text box,
 *   focused when extraction fails or the student asks to add work.
 */
export default function AddAssignments({ onExtract, feedback, fieldRef }) {
  const [text, setText] = useState("");
  const [pdf, setPdf] = useState(null);
  const ready = Boolean(pdf || text.trim());
  return (
    <div className="add-work">
      <form
        onSubmit={(e) => {
          e.preventDefault();
          if (pdf) {
            onExtract({ file: pdf });
            setPdf(null);
          } else {
            onExtract({ text });
          }
        }}
      >
        <div className="add-work__ways">
          <label>
            Paste assignment instructions
            <textarea
              ref={fieldRef}
              maxLength={80000}
              value={text}
              onChange={(e) => setText(e.target.value)}
              placeholder={
                "COMS W4111\nProblem Set 3 due November 29, 2026 at 5:00 PM ET.\nExpect about 4 hours."
              }
            />
          </label>
          <div className="add-work__or" aria-hidden="true">
            or
          </div>
          <div className="add-work__file">
            <span className="label-text" aria-hidden="true">
              Upload a syllabus
            </span>
            <DropZone
              label="Syllabus or assignment PDF"
              prompt="Drop a PDF here"
              hint="or click to choose one. Text PDFs up to 5 MB."
              accept=".pdf"
              file={pdf}
              onFile={setPdf}
            />
          </div>
        </div>
        <button disabled={!ready}>Find assignments</button>
      </form>
      <SectionStatus section="extract" feedback={feedback} />
    </div>
  );
}
