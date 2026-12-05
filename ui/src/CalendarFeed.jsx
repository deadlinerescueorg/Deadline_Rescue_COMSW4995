/**
 * Settings → Calendar: subscribe to approved plans from Google, Apple or
 * Outlook Calendar.
 *
 * Talks to `/api/scheduling/feed`:
 * - `GET` → `{active, created_at?}`; never the link itself.
 * - `POST` (create or replace) → `{url, created_at}`. The link is shown once,
 *   so it only exists in this component's state until the panel remounts.
 * - `DELETE` turns the link off.
 *
 * The link is a secret: anyone who has it can read study-session titles and
 * times, so the panel says so next to it. The panel hides itself when the
 * server has no feed route (404/405).
 */
import { useEffect, useId, useRef, useState } from "react";
import { isMissingRoute, requestJson, requestNoContent } from "./api.js";
import { FEED, webcalUrl } from "./calendarFeed.js";
import { useI18n } from "./i18n/index.js";

/** True when calendar services on the internet could not reach this address. */
function isLocalAddress(hostname) {
  return (
    hostname === "localhost" ||
    hostname.endsWith(".local") ||
    /^(127\.|10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.|\[?::1\]?$)/.test(
      hostname,
    )
  );
}

export default function CalendarFeed() {
  const { t } = useI18n();
  const titleId = useId();
  const linkId = useId();
  const [state, setState] = useState("loading"); // loading | off | on | hidden | failed
  const [link, setLink] = useState(""); // absolute https link, only after creating
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");
  const linkInput = useRef(null);
  const subscribe = useRef(null);
  const focusNext = useRef(null);

  useEffect(() => {
    let live = true;
    requestJson(FEED)
      .then((data) => live && setState(data.active ? "on" : "off"))
      .catch((e) => {
        if (!live) return;
        if (isMissingRoute(e)) setState("hidden");
        else {
          setState("failed");
          setError(e.message);
        }
      });
    return () => {
      live = false;
    };
  }, []);

  // Move focus after the controls it was on disappear or change.
  useEffect(() => {
    if (!focusNext.current) return;
    const target = focusNext.current === "link" ? linkInput : subscribe;
    focusNext.current = null;
    target.current?.focus();
  });

  async function act(task) {
    setBusy(true);
    setError("");
    setStatus(t("calendarFeed.working"));
    try {
      await task();
    } catch (e) {
      setStatus("");
      setError(e.message || t("calendarFeed.failedGeneric"));
    } finally {
      setBusy(false);
    }
  }

  const create = (message) =>
    act(async () => {
      const data = await requestJson(FEED, { method: "POST" });
      setLink(new URL(data.url, window.location.origin).href);
      setState("on");
      setStatus(message);
      focusNext.current = "link";
    });

  const turnOff = () =>
    act(async () => {
      await requestNoContent(FEED, { method: "DELETE" });
      setLink("");
      setState("off");
      setStatus(t("calendarFeed.turnedOff"));
      focusNext.current = "subscribe";
    });

  async function copy() {
    try {
      await navigator.clipboard.writeText(link);
      setError("");
      setStatus(t("calendarFeed.copied"));
    } catch {
      linkInput.current?.select();
      setStatus("");
      setError(t("calendarFeed.copyBlocked"));
    }
  }

  if (state === "hidden") return null;

  const webcal = link ? webcalUrl(link) : "";
  const local = isLocalAddress(window.location.hostname);
  return (
    <section aria-labelledby={titleId} className="panel calendar-feed">
      <h2 id={titleId}>{t("calendarFeed.title")}</h2>
      <p className="hint">{t("calendarFeed.hint")}</p>
      <p className="attention">{t("calendarFeed.attention")}</p>

      {state === "loading" && (
        <p className="hint">{t("calendarFeed.checking")}</p>
      )}
      {state === "failed" && (
        <button
          type="button"
          className="secondary"
          onClick={() => location.reload()}
        >
          {t("calendarFeed.tryAgain")}
        </button>
      )}

      {state === "off" && (
        <button
          type="button"
          ref={subscribe}
          disabled={busy}
          onClick={() => create(t("calendarFeed.ready"))}
        >
          {t("calendarFeed.subscribe")}
        </button>
      )}

      {state === "on" && (
        <>
          {link ? (
            <>
              <label htmlFor={linkId}>{t("calendarFeed.linkLabel")}</label>
              <input
                id={linkId}
                ref={linkInput}
                readOnly
                value={link}
                onFocus={(e) => e.target.select()}
              />
            </>
          ) : (
            <p>{t("calendarFeed.linkOn")}</p>
          )}
          <div className="button-row">
            {link && (
              <>
                <a className="button-link" href={webcal}>
                  {t("calendarFeed.subscribe")}
                </a>
                <button
                  type="button"
                  className="secondary"
                  disabled={busy}
                  onClick={copy}
                >
                  {t("calendarFeed.copy")}
                </button>
              </>
            )}
            <button
              type="button"
              className="secondary"
              disabled={busy}
              onClick={() => create(t("calendarFeed.newReady"))}
            >
              {t("calendarFeed.newLink")}
            </button>
            <button
              type="button"
              className="secondary"
              disabled={busy}
              onClick={turnOff}
            >
              {t("calendarFeed.turnOff")}
            </button>
          </div>
          {link && (
            <>
              {local && <p className="hint">{t("calendarFeed.local")}</p>}
              <Instructions link={link} />
            </>
          )}
        </>
      )}

      <p className="notice" role="status">
        {status}
      </p>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
    </section>
  );
}

/** Short, per-app steps for adding the link. */
function Instructions({ link }) {
  const { t, tRich } = useI18n();
  const google = `https://calendar.google.com/calendar/render?cid=${encodeURIComponent(link)}`;
  return (
    <div className="feed-steps">
      <details>
        <summary>{t("calendarFeed.google")}</summary>
        <ol>
          <li>
            {tRich("calendarFeed.googleStep1", {
              link: (
                <a href={google} target="_blank" rel="noopener noreferrer">
                  {t("calendarFeed.googleOpen")}
                </a>
              ),
            })}
          </li>
          <li>{t("calendarFeed.googleStep2")}</li>
          <li>{t("calendarFeed.googleStep3")}</li>
        </ol>
      </details>
      <details>
        <summary>{t("calendarFeed.apple")}</summary>
        <ol>
          <li>
            {t("calendarFeed.appleStep1", {
              subscribe: t("calendarFeed.subscribe"),
            })}
          </li>
          <li>{t("calendarFeed.appleStep2")}</li>
        </ol>
      </details>
      <details>
        <summary>{t("calendarFeed.outlook")}</summary>
        <ol>
          <li>{t("calendarFeed.outlookStep1")}</li>
          <li>{t("calendarFeed.outlookStep2")}</li>
        </ol>
      </details>
    </div>
  );
}
