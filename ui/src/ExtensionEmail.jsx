/**
 * "Draft an email asking for more time": a calm dialog with an email the
 * student can edit, copy, or open in their own email app.
 *
 * The button asks `POST /api/agent/extension-draft` for a draft of one
 * assignment. Only identifiers are sent (assignment, plan version, planning
 * window); the server works out every fact in the email itself. When the
 * student has saved a model key, it travels in the usual headers so the
 * assistant can phrase the email; without one the server fills a fixed
 * template, so the feature works for everyone.
 *
 * Deadline Rescue never sends email. The dialog says so, and the only ways
 * out are Copy and a `mailto:` link that opens the student's own mail app.
 *
 * Accessibility: the dialog is modal, moves focus to its heading, keeps Tab
 * inside, closes on Escape, and returns focus to the button that opened it.
 */
import { useEffect, useId, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { json, modelHeaders, requestJson } from "./api.js";
import {
  copiedNote,
  copyFailedNote,
  copyText,
  EXTENSION_DRAFT,
  mailtoHref,
  REASONS,
  sendNote,
} from "./emailDraft.js";
import { useI18n } from "./i18n/index.js";
import { LANGUAGES } from "./i18n/language.js";
import { useModelKey } from "./modelKey.js";

/**
 * @param {object} props
 * @param {string} props.taskId The assignment to write about.
 * @param {string|null} [props.versionId] The plan version on screen, if any.
 * @param {string} props.startDate First day of the planning window.
 * @param {string} props.timeZone IANA zone of the planning window.
 * @param {boolean} [props.disabled] Lock the button (page busy).
 */
export default function ExtensionEmailButton({
  taskId,
  versionId = null,
  startDate,
  timeZone,
  disabled = false,
}) {
  const { t } = useI18n();
  const [open, setOpen] = useState(false);
  const opener = useRef(null);
  return (
    <>
      <button
        type="button"
        className="secondary"
        ref={opener}
        disabled={disabled}
        onClick={() => setOpen(true)}
      >
        {t("extensionEmail.open")}
      </button>
      {open && (
        <ExtensionEmailDialog
          request={{
            task_id: taskId,
            start_date: startDate,
            timezone: timeZone,
            ...(versionId ? { version_id: versionId } : {}),
          }}
          onClose={() => {
            setOpen(false);
            opener.current?.focus();
          }}
        />
      )}
    </>
  );
}

/**
 * The dialog itself: loads one draft, then lets the student edit it.
 *
 * @param {object} props
 * @param {object} props.request Body for the extension-draft endpoint.
 * @param {() => void} props.onClose
 */
export function ExtensionEmailDialog({ request, onClose }) {
  const { t, lang } = useI18n();
  const titleId = useId();
  const languageId = useId();
  const noteId = useId();
  const subjectId = useId();
  const bodyId = useId();
  const panel = useRef(null);
  const heading = useRef(null);
  const modelKey = useModelKey();
  const [attempt, setAttempt] = useState(0);
  const [state, setState] = useState({ phase: "loading" });
  const [subject, setSubject] = useState("");
  const [body, setBody] = useState("");
  const [copy, setCopy] = useState("");
  // The email's language: the interface's until the student picks one, which
  // then rides in the request (the server defaults to X-Chat-Language).
  const [chosenLanguage, setChosenLanguage] = useState(null);
  const requestJsonBody = JSON.stringify(request);

  useEffect(() => {
    const controller = new AbortController();
    requestJson(EXTENSION_DRAFT, {
      ...json({
        ...JSON.parse(requestJsonBody),
        ...(chosenLanguage ? { language: chosenLanguage } : {}),
      }),
      headers: {
        "Content-Type": "application/json",
        ...(modelKey ? modelHeaders(modelKey) : {}),
      },
      signal: controller.signal,
    }).then(
      (draft) => {
        setSubject(draft.subject);
        setBody(draft.body);
        setState({ phase: "ready", draft });
      },
      (error) => {
        if (controller.signal.aborted) return;
        // The server's "nothing to ask for" 409s (the assignment fits, or is
        // not at risk yet) are good news, so they are said calmly and without
        // a retry that could only give the same answer. Every other failure,
        // including retryable 409s, keeps the alert and "Try again".
        if (
          error.status === 409 &&
          /nothing to ask for|no hace falta pedir nada/i.test(
            String(error.detail ?? ""),
          )
        ) {
          setState({ phase: "nothing", message: error.message });
          return;
        }
        setState({
          phase: "failed",
          message: error.message || t("extensionEmail.failed"),
        });
      },
    );
    return () => controller.abort();
    // `lang` matters too: with no choice made, the server writes the email in
    // the interface's language (the request header), which can change while
    // the dialog is open (another tab), and the picker follows it.
  }, [requestJsonBody, chosenLanguage, lang, modelKey, attempt, t]);

  useEffect(() => {
    heading.current?.focus();
    const listener = (event) => onKeyDown(event, panel.current, onClose);
    document.addEventListener("keydown", listener);
    return () => document.removeEventListener("keydown", listener);
  }, [onClose]);

  async function copyEmail() {
    try {
      await navigator.clipboard.writeText(copyText(subject, body));
      setCopy(copiedNote());
    } catch {
      setCopy(copyFailedNote());
    }
  }

  const draft = state.phase === "ready" ? state.draft : null;
  const source =
    draft?.source === "assistant"
      ? t("extensionEmail.sourceAssistant")
      : t("extensionEmail.sourceTemplate");
  return createPortal(
    <>
      <button
        type="button"
        className="drawer-backdrop"
        aria-label={t("common.close")}
        tabIndex={-1}
        onClick={onClose}
      />
      <div
        ref={panel}
        className="email-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={noteId}
      >
        <h2 id={titleId} ref={heading} tabIndex={-1}>
          {t("extensionEmail.title")}
        </h2>
        <p id={noteId} className="hint">
          {sendNote()} {t("extensionEmail.neverSends")}
        </p>
        <label htmlFor={languageId}>{t("extensionEmail.language")}</label>
        <select
          id={languageId}
          value={chosenLanguage ?? lang}
          onChange={(e) => {
            setState({ phase: "loading" });
            setChosenLanguage(e.target.value);
          }}
        >
          {LANGUAGES.map((choice) => (
            <option key={choice} value={choice} lang={choice}>
              {t(`settings.language.${choice}`)}
            </option>
          ))}
        </select>
        <div role="status" aria-live="polite">
          {state.phase === "loading" && <p>{t("extensionEmail.writing")}</p>}
          {state.phase === "nothing" && (
            <div className="calm-note">
              <p>{state.message}</p>
              <p className="hint">{t("extensionEmail.nothingHint")}</p>
            </div>
          )}
        </div>
        {state.phase === "failed" && (
          <div className="error" role="alert">
            <p>{state.message}</p>
            <button
              type="button"
              className="secondary"
              onClick={() => {
                setState({ phase: "loading" });
                setAttempt((n) => n + 1);
              }}
            >
              {t("extensionEmail.tryAgain")}
            </button>
          </div>
        )}
        {draft && (
          <>
            <p className="hint">
              {source}
              {draft.reason && REASONS[draft.reason]
                ? ` ${REASONS[draft.reason]}`
                : ""}{" "}
              {t("extensionEmail.fillIn")}
            </p>
            <label htmlFor={subjectId}>{t("extensionEmail.subject")}</label>
            <input
              id={subjectId}
              type="text"
              value={subject}
              onChange={(e) => setSubject(e.target.value)}
            />
            <label htmlFor={bodyId}>{t("extensionEmail.email")}</label>
            <textarea
              id={bodyId}
              rows={12}
              value={body}
              onChange={(e) => setBody(e.target.value)}
            />
            <div className="actions">
              <button type="button" onClick={copyEmail}>
                {t("extensionEmail.copy")}
              </button>
              <a className="button secondary" href={mailtoHref(subject, body)}>
                {t("extensionEmail.openMail")}
              </a>
            </div>
            <p role="status" className="hint">
              {copy}
            </p>
          </>
        )}
        <div className="actions">
          <button type="button" className="secondary" onClick={onClose}>
            {t("common.close")}
          </button>
        </div>
      </div>
    </>,
    document.body,
  );
}

/** Keep Tab inside the dialog and close on Escape. */
function onKeyDown(event, panel, onClose) {
  if (event.key === "Escape") {
    event.stopPropagation();
    onClose();
    return;
  }
  if (event.key !== "Tab" || !panel) return;
  const focusable = [
    ...panel.querySelectorAll(
      "button, [href], input, select, textarea, [tabindex]:not([tabindex='-1'])",
    ),
  ].filter((el) => !el.disabled);
  if (!focusable.length) return;
  const first = focusable[0];
  const last = focusable.at(-1);
  // The heading holds focus on open but is not a tab stop, so treat any
  // element outside the list like the edge it sits before.
  const active = document.activeElement;
  const inList = focusable.includes(active);
  if (event.shiftKey && (active === first || !inList)) {
    event.preventDefault();
    last.focus();
  } else if (!event.shiftKey && (active === last || !inList)) {
    event.preventDefault();
    first.focus();
  }
}
