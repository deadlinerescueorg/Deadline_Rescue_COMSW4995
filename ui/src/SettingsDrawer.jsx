/**
 * Settings: the things a student sets once and rarely touches, kept off the
 * main page so the plan stays the focus.
 *
 * A modal panel that slides in from the right. While open, the rest of the
 * page is `inert` (the parent passes that), focus moves to the panel
 * heading, Tab stays inside, and Escape, the Close button or a click on the
 * backdrop closes it and returns focus to the button that opened it.
 */
import { useEffect, useId, useRef } from "react";
import { useI18n } from "./i18n/index.js";

/**
 * @param {object} props
 * @param {boolean} props.open
 * @param {() => void} props.onClose
 * @param {import("react").ReactNode} props.children Settings panels.
 */
export default function SettingsDrawer({ open, onClose, children }) {
  const { t } = useI18n();
  const titleId = useId();
  const panel = useRef(null);
  const heading = useRef(null);

  useEffect(() => {
    if (!open) return;
    heading.current?.focus();
    const listener = (event) => onKeyDown(event, panel.current, onClose);
    document.addEventListener("keydown", listener);
    return () => document.removeEventListener("keydown", listener);
  }, [open, onClose]);

  if (!open) return null;

  return (
    <>
      {/* Clicking outside closes; keyboard users have Escape and Close. */}
      <button
        type="button"
        className="drawer-backdrop"
        aria-label={t("settings.closeLabel")}
        tabIndex={-1}
        onClick={onClose}
      />
      <div
        ref={panel}
        className="drawer"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
      >
        <div className="panel-head">
          <h2 id={titleId} ref={heading} tabIndex={-1}>
            {t("settings.title")}
          </h2>
          <button type="button" className="secondary" onClick={onClose}>
            {t("settings.close")}
          </button>
        </div>
        {children}
      </div>
    </>
  );
}

/** Keep Tab inside the panel and close on Escape. */
function onKeyDown(event, panel, onClose) {
  if (event.key === "Escape") {
    event.stopPropagation();
    onClose();
    return;
  }
  if (event.key !== "Tab") return;
  const focusable = [
    ...panel.querySelectorAll(
      "button, [href], input, select, textarea, summary, [tabindex]:not([tabindex='-1'])",
    ),
  ].filter((el) => !el.disabled && el.offsetParent !== null);
  if (!focusable.length) return;
  const first = focusable[0];
  const last = focusable.at(-1);
  if (event.shiftKey && document.activeElement === first) {
    event.preventDefault();
    last.focus();
  } else if (!event.shiftKey && document.activeElement === last) {
    event.preventDefault();
    first.focus();
  }
}
