/**
 * "Your data": delete everything this browser workspace stored on the server.
 *
 * The confirmation is an inline `alertdialog` rather than `window.confirm`,
 * so it can list exactly what is deleted, keeps keyboard focus inside the
 * page, and works the same in tests. Escape or Cancel closes it and returns
 * focus to the button that opened it. While the page is busy the dialog stays
 * open but "Delete everything" is locked, like every other action.
 */
import { useEffect, useId, useRef, useState } from "react";
import SectionStatus from "./SectionStatus.jsx";

const DELETED = [
  "every saved assignment and the progress you logged",
  "imported calendars and busy times",
  "study limits and blocked periods",
  "schedule drafts, approvals, session check-ins and plan history",
  "the assistant conversation, action log and proposals",
];

/**
 * @param {object} props
 * @param {boolean} [props.available] False hides the action (the server has
 *   no delete route); the section stays to show why.
 * @param {boolean} props.disabled Lock the action (page busy).
 * @param {() => Promise<boolean>} props.onDelete Delete everything; resolves
 *   true on success.
 * @param {object} props.feedback Latest action feedback (see SectionStatus).
 * @param {import("react").Ref<HTMLHeadingElement>} props.headingRef
 */
export default function DeleteAllData({
  available = true,
  disabled,
  onDelete,
  feedback,
  headingRef,
}) {
  const titleId = useId();
  const dialogTitle = useId();
  const dialogText = useId();
  const [open, setOpen] = useState(false);
  const opener = useRef(null);
  const cancel = useRef(null);
  // Set by Cancel/Escape so focus returns to the re-mounted opener.
  const returnFocus = useRef(false);

  useEffect(() => {
    if (open) {
      cancel.current?.focus();
    } else if (returnFocus.current) {
      returnFocus.current = false;
      opener.current?.focus();
    }
  }, [open]);

  function close() {
    returnFocus.current = true;
    setOpen(false);
  }

  // Focus stays on the dialog's two buttons, so they carry the Escape key
  // handler (the alertdialog container itself is not interactive).
  function closeOnEscape(event) {
    if (event.key !== "Escape") return;
    // Close only this confirmation, not the settings drawer around it.
    event.stopPropagation();
    close();
  }

  async function confirmDelete() {
    // The page may have become busy after the dialog opened (a chat turn
    // or a draft request); deleting now would race with that work.
    if (disabled) return;
    setOpen(false);
    await onDelete();
  }

  return (
    <section aria-labelledby={titleId} className="panel">
      <h2 id={titleId} ref={headingRef} tabIndex={-1}>
        Your data
      </h2>
      <p className="hint">
        Your work is saved on the server for this browser only.
      </p>
      <SectionStatus section="data" feedback={feedback} />
      {!available ? null : open ? (
        <div
          role="alertdialog"
          aria-modal="false"
          aria-labelledby={dialogTitle}
          aria-describedby={dialogText}
          className="confirm"
        >
          <h3 id={dialogTitle}>Delete all your data?</h3>
          <div id={dialogText}>
            <p>This permanently deletes:</p>
            <ul>
              {DELETED.map((item) => (
                <li key={item}>{item}</li>
              ))}
            </ul>
            <p>
              Calendar files you already downloaded stay on your device. This
              cannot be undone.
            </p>
          </div>
          <div className="row">
            <button
              type="button"
              className="danger"
              disabled={disabled}
              onClick={confirmDelete}
              onKeyDown={closeOnEscape}
            >
              Delete everything
            </button>
            <button
              type="button"
              className="secondary"
              ref={cancel}
              onClick={close}
              onKeyDown={closeOnEscape}
            >
              Cancel
            </button>
          </div>
        </div>
      ) : (
        <button
          type="button"
          className="danger"
          ref={opener}
          disabled={disabled}
          onClick={() => setOpen(true)}
        >
          Delete all my data
        </button>
      )}
    </section>
  );
}
