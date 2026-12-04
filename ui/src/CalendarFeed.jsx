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
    setStatus("Working…");
    try {
      await task();
    } catch (e) {
      setStatus("");
      setError(e.message || "Something went wrong. Try again.");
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
      setStatus(
        "Calendar link turned off. Calendar apps that had it will stop updating.",
      );
      focusNext.current = "subscribe";
    });

  async function copy() {
    try {
      await navigator.clipboard.writeText(link);
      setError("");
      setStatus("Link copied. Keep it private.");
    } catch {
      linkInput.current?.select();
      setStatus("");
      setError("Copying was blocked. The link is selected: copy it by hand.");
    }
  }

  if (state === "hidden") return null;

  const webcal = link ? webcalUrl(link) : "";
  const local = isLocalAddress(window.location.hostname);
  return (
    <section aria-labelledby={titleId} className="panel calendar-feed">
      <h2 id={titleId}>Calendar</h2>
      <p className="hint">
        Subscribe once and every plan you approve shows up in your calendar app
        by itself. Updates can take a few hours to appear.
      </p>
      <p className="attention">
        Anyone with this link can see your study-session titles and times. Keep
        it private. If it leaks, get a new link: the old one stops working.
      </p>

      {state === "loading" && <p className="hint">Checking…</p>}
      {state === "failed" && (
        <button
          type="button"
          className="secondary"
          onClick={() => location.reload()}
        >
          Try again
        </button>
      )}

      {state === "off" && (
        <button
          type="button"
          ref={subscribe}
          disabled={busy}
          onClick={() =>
            create("Your calendar link is ready. Add it in your calendar app.")
          }
        >
          Subscribe in your calendar app
        </button>
      )}

      {state === "on" && (
        <>
          {link ? (
            <>
              <label htmlFor={linkId}>Your calendar link</label>
              <input
                id={linkId}
                ref={linkInput}
                readOnly
                value={link}
                onFocus={(e) => e.target.select()}
              />
            </>
          ) : (
            <p>
              Your calendar link is on. For your safety it is only shown when it
              is made, so use Get a new link if you need to see one again.
            </p>
          )}
          <div className="button-row">
            {link && (
              <>
                <a className="button-link" href={webcal}>
                  Subscribe in your calendar app
                </a>
                <button
                  type="button"
                  className="secondary"
                  disabled={busy}
                  onClick={copy}
                >
                  Copy link
                </button>
              </>
            )}
            <button
              type="button"
              className="secondary"
              disabled={busy}
              onClick={() =>
                create("New link ready. The old link no longer works.")
              }
            >
              Get a new link
            </button>
            <button
              type="button"
              className="secondary"
              disabled={busy}
              onClick={turnOff}
            >
              Turn off
            </button>
          </div>
          {link && (
            <>
              {local && (
                <p className="hint">
                  This copy of Deadline Rescue is on your own computer. Google
                  Calendar and Outlook on the web fetch the link from their
                  servers, so they can only follow it once the app is online.
                </p>
              )}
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
  const google = `https://calendar.google.com/calendar/render?cid=${encodeURIComponent(link)}`;
  return (
    <div className="feed-steps">
      <details>
        <summary>Google Calendar</summary>
        <ol>
          <li>
            <a href={google} target="_blank" rel="noopener noreferrer">
              Open Google Calendar with this link
            </a>
            , or on the web choose Other calendars, then From URL.
          </li>
          <li>Paste your link and choose Add calendar.</li>
          <li>Google checks for changes on its own schedule.</li>
        </ol>
      </details>
      <details>
        <summary>Apple Calendar</summary>
        <ol>
          <li>
            Choose the Subscribe in your calendar app link above and confirm in
            Calendar.
          </li>
          <li>
            Or on a Mac use File, New Calendar Subscription, and on iPhone use
            Settings, Calendar, Accounts, Add Account, Other, Add Subscribed
            Calendar. Paste your link.
          </li>
        </ol>
      </details>
      <details>
        <summary>Outlook</summary>
        <ol>
          <li>
            On the web, choose Add calendar, then Subscribe from web, and paste
            your link.
          </li>
          <li>
            In the desktop app, use Add Calendar, then From Internet, and paste
            your link.
          </li>
        </ol>
      </details>
    </div>
  );
}
