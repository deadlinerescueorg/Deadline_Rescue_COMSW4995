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
import { useI18n } from "./i18n/index.js";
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
  const { t } = useI18n();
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
            {t("addAssignments.paste")}
            <textarea
              ref={fieldRef}
              maxLength={80000}
              value={text}
              onChange={(e) => setText(e.target.value)}
              placeholder={t("addAssignments.placeholder")}
            />
          </label>
          <div className="add-work__or" aria-hidden="true">
            {t("addAssignments.or")}
          </div>
          <div className="add-work__file">
            <span className="label-text" aria-hidden="true">
              {t("addAssignments.upload")}
            </span>
            <DropZone
              label={t("addAssignments.fileLabel")}
              prompt={t("addAssignments.dropPrompt")}
              hint={t("addAssignments.dropHint")}
              accept=".pdf"
              file={pdf}
              onFile={setPdf}
            />
          </div>
        </div>
        <button disabled={!ready}>{t("addAssignments.submit")}</button>
      </form>
      <SectionStatus section="extract" feedback={feedback} />
    </div>
  );
}
