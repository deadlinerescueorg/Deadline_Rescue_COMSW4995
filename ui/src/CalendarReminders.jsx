/**
 * Settings → Reminders: how long before each study session the student's
 * calendar app reminds them.
 *
 * Talks to `/api/scheduling/reminders`:
 * - `GET` → `{minutes, revision}`; `minutes` is 0 (Off), 5, 10, 15 or 30.
 * - `PUT {minutes, revision}` saves. A 409 means another tab saved first, so
 *   the control shows the latest value and asks the student to choose again.
 *
 * The alarm lives in the exported `.ics` and the subscription feed, so the
 * calendar app does the reminding; nothing here sends notifications. The
 * panel hides itself when the server has no such route (404/405).
 */
import { useEffect, useId, useState } from "react";
import { isMissingRoute, json, requestJson } from "./api.js";
import { REMINDER_CHOICES, REMINDERS } from "./calendarReminders.js";

const CHANGED_ELSEWHERE =
  "Your reminder changed in another tab. Here is the latest. Choose again if you still want to change it.";

export default function CalendarReminders() {
  const titleId = useId();
  const selectId = useId();
  const [state, setState] = useState("loading"); // loading | ready | hidden | failed
  const [minutes, setMinutes] = useState(10);
  const [revision, setRevision] = useState(0);
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    let live = true;
    requestJson(REMINDERS)
      .then((data) => {
        if (!live) return;
        setMinutes(data.minutes);
        setRevision(data.revision);
        setState("ready");
      })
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

  async function choose(next) {
    setBusy(true);
    setError("");
    setStatus("Saving…");
    try {
      const saved = await requestJson(
        REMINDERS,
        json({ minutes: next, revision }, "PUT"),
      );
      setMinutes(saved.minutes);
      setRevision(saved.revision);
      setStatus(
        saved.minutes
          ? `Saved. Your calendar will remind you ${saved.minutes} minutes before each session.`
          : "Saved. Your calendar won't remind you before sessions.",
      );
    } catch (e) {
      setStatus("");
      if (e?.status === 409) {
        try {
          const latest = await requestJson(REMINDERS);
          setMinutes(latest.minutes);
          setRevision(latest.revision);
          setError(CHANGED_ELSEWHERE);
        } catch {
          setError(
            "Your reminder changed in another tab, and the latest could not be loaded. Reload the page to see it.",
          );
        }
      } else setError(e.message || "Something went wrong. Try again.");
    } finally {
      setBusy(false);
    }
  }

  if (state === "hidden") return null;

  return (
    <section aria-labelledby={titleId} className="panel calendar-reminders">
      <h2 id={titleId}>Reminders</h2>
      <p className="hint">
        Your calendar app will remind you before each session.
      </p>
      {state === "failed" ? (
        <button
          type="button"
          className="secondary"
          onClick={() => location.reload()}
        >
          Try again
        </button>
      ) : (
        <>
          <label htmlFor={selectId}>Remind me</label>
          <select
            id={selectId}
            value={String(minutes)}
            disabled={busy || state === "loading"}
            onChange={(e) => choose(Number(e.target.value))}
          >
            {REMINDER_CHOICES.map(([value, label]) => (
              <option key={value} value={String(value)}>
                {label}
              </option>
            ))}
          </select>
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
