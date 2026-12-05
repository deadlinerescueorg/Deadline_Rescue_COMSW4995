/**
 * "Preview how this changes my week": see a change before it is saved.
 *
 * Posts one proposed change to `POST /api/scheduling/what-if` (nothing is
 * saved by it) and shows the calm answer: what would be added, moved or
 * dropped, and either "Everything is still on time." or "Something would have
 * to give: …" with the honest shortfall. The student then chooses:
 *
 * - "Save this change" calls `onSave`, the form's own real save (which sends
 *   the revision the student saw, so a stale one is the usual calm 409);
 * - "Never mind" discards the preview and puts focus back on the button.
 *
 * A preview describes the inputs it was made from. When `resetKey` changes
 * (the student kept editing) the shown preview disappears instead of
 * describing something else.
 */
import { useEffect, useId, useRef, useState } from "react";
import { json, requestJson } from "./api.js";
import { useI18n } from "./i18n/index.js";

export const WHAT_IF = "/api/scheduling/what-if";

/** The state before any preview, and after one is discarded or saved. */
const IDLE = { phase: "idle" };

/**
 * @param {object} props
 * @param {() => object} props.build Returns the proposed change, e.g.
 *   `{limits: {...}}`; may throw an Error whose message is shown.
 * @param {string} props.startDate First planning day, `YYYY-MM-DD`.
 * @param {string} props.timeZone IANA planning zone.
 * @param {() => Promise<void>|void} props.onSave The real save.
 * @param {boolean} [props.disabled] Lock the buttons (page busy).
 * @param {string} [props.resetKey] Changes whenever the proposed change does.
 * @param {string} [props.label] The preview button's text.
 * @param {(error: Error) => Promise<void>|void} [props.onConflict] Called when
 *   the preview is refused with 409 (the inputs changed since the student
 *   looked), so the host can reload them as a refused save would.
 * @param {string} [props.context] What is being previewed, read aloud after
 *   the label so several previews on one page can be told apart.
 */
export default function WhatIfPreview({
  build,
  startDate,
  timeZone,
  onSave,
  disabled = false,
  resetKey = "",
  label,
  context = "",
  onConflict,
}) {
  const { t, lang } = useI18n();
  const headingId = useId();
  const [state, setState] = useState(IDLE);
  const button = useRef(null);
  const heading = useRef(null);
  // Counts previews and discards, so a late answer to a discarded one is ignored.
  const ticket = useRef(0);

  // A preview is only good for the change and planning window it was made
  // for, and for the language its sentences were written in.
  const identity = JSON.stringify([startDate, timeZone, resetKey, lang]);
  const shown = state.phase === "shown" && state.key === identity;
  useEffect(() => {
    if (shown) heading.current?.focus();
  }, [shown]);

  async function preview() {
    const mine = ++ticket.current;
    let change;
    try {
      change = build();
    } catch (e) {
      setState({ phase: "error", message: e.message });
      return;
    }
    setState({ phase: "loading" });
    try {
      const result = await requestJson(
        WHAT_IF,
        json({ start_date: startDate, timezone: timeZone, ...change }),
      );
      if (mine === ticket.current)
        setState({ phase: "shown", result, key: identity });
    } catch (e) {
      if (mine !== ticket.current) return;
      setState({ phase: "error", message: e.message });
      // The inputs changed elsewhere (409): let the form reload the latest
      // ones, as it does when a save is refused, so a retry can succeed.
      // A failed reload leaves the message above, which is already honest.
      if (e?.status === 409)
        await Promise.resolve(onConflict?.(e)).catch(() => undefined);
    }
  }

  function discard() {
    ticket.current += 1;
    setState(IDLE);
    button.current?.focus();
  }

  function save() {
    ticket.current += 1;
    setState(IDLE);
    return onSave();
  }

  const result = shown ? state.result : null;
  const lines = (result?.explanation ?? "").split("\n").filter(Boolean);
  return (
    <div className="whatif">
      <button
        ref={button}
        type="button"
        className="secondary"
        disabled={disabled || state.phase === "loading"}
        onClick={preview}
      >
        {label ?? t("whatIf.preview")}
        {context && (
          <>
            {" "}
            <span className="visually-hidden">({context})</span>
          </>
        )}
      </button>
      <p className="notice" role="status">
        {state.phase === "loading" ? t("whatIf.working") : ""}
      </p>
      {state.phase === "error" && (
        <p className="error" role="alert">
          {state.message}
        </p>
      )}
      {result && (
        <section
          className={`whatif__result whatif__result--${result.status}`}
          aria-labelledby={headingId}
        >
          <h3 id={headingId} tabIndex={-1} ref={heading}>
            {t("whatIf.heading")}
          </h3>
          <p className="whatif__summary">{result.summary}</p>
          {lines.length > 0 && (
            <details>
              <summary>{t("whatIf.details")}</summary>
              <ul className="whatif__lines">
                {lines.map((line, i) => (
                  <li key={`${i}-${line}`}>{line}</li>
                ))}
              </ul>
            </details>
          )}
          <p className="hint">{t("whatIf.nothingSaved")}</p>
          <div className="actions">
            <button type="button" disabled={disabled} onClick={save}>
              {t("whatIf.save")}
            </button>
            <button
              type="button"
              className="secondary"
              disabled={disabled}
              onClick={discard}
            >
              {t("whatIf.neverMind")}
            </button>
          </div>
        </section>
      )}
    </div>
  );
}
