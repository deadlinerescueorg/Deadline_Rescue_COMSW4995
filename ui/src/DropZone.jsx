/**
 * A file picker shown as a calm drop area.
 *
 * The real `<input type="file">` covers the whole area (transparent), so
 * clicking, keyboard focus, screen readers, form validation and dropping a
 * file all work as for a normal file input. Dragging a file over the area
 * highlights it. A dropped file of the wrong type is ignored; the server
 * checks the content anyway.
 */
import { useId, useState } from "react";
import { useI18n } from "./i18n/index.js";

/**
 * @param {object} props
 * @param {string} props.label Accessible name of the file input.
 * @param {string} props.prompt Main line, e.g. "Drop a syllabus PDF here".
 * @param {string} [props.hint] Second line, e.g. size limits.
 * @param {string} props.accept File types, e.g. ".pdf".
 * @param {File|null} props.file The chosen file, shown by name.
 * @param {(file: File|null) => void} props.onFile
 * @param {boolean} [props.required]
 * @param {import("react").Ref<HTMLInputElement>} [props.inputRef]
 * @param {string} [props.describedBy] Extra description id.
 */
export default function DropZone({
  label,
  prompt,
  hint,
  accept,
  file,
  onFile,
  required = false,
  inputRef,
  describedBy,
}) {
  const { t } = useI18n();
  const [dragging, setDragging] = useState(false);
  const hintId = useId();
  const types = accept.split(",").map((type) => type.trim().toLowerCase());
  const accepts = (f) =>
    types.some((type) => f.name.toLowerCase().endsWith(type));
  return (
    <div className={`drop-zone${dragging ? " dragging" : ""}`}>
      <strong aria-hidden="true">
        {file ? <span className="file-name">{file.name}</span> : prompt}
      </strong>
      <span className="hint" id={hintId}>
        {file ? t("dropZone.change") : hint}
      </span>
      <input
        ref={inputRef}
        type="file"
        accept={accept}
        required={required && !file}
        aria-label={label}
        aria-describedby={[hintId, describedBy].filter(Boolean).join(" ")}
        onDragEnter={() => setDragging(true)}
        onDragLeave={() => setDragging(false)}
        onDrop={() => setDragging(false)}
        onChange={(e) => {
          const chosen = e.target.files[0] ?? null;
          if (chosen && !accepts(chosen)) {
            e.target.value = "";
            return onFile(null);
          }
          onFile(chosen);
        }}
      />
    </div>
  );
}
