/** Generate and display a validated draft for the current workspace inputs. */
import React, { useId, useState } from "react";
import { json, requestJson } from "./api.js";
import WeeklySchedule from "./WeeklySchedule.jsx";

const FAILED_DRAFT = "Could not generate a schedule draft. Try again.";
const OUTCOMES = new Map([
  ["infeasible", "The confirmed work cannot fit within this planning window."],
  [
    "unresolved",
    "The solver timed out before it could determine whether the work fits.",
  ],
  ["invalid_plan", "The generated draft did not pass validation."],
]);

export default function ScheduleDraft({
  startDate,
  timeZone,
  tasks,
  disabled,
}) {
  const titleId = useId();
  const [draft, setDraft] = useState(null);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");

  async function generate() {
    setPending(true);
    setError("");
    try {
      const preview = await requestJson(
        "/api/scheduling/preview",
        json({ start_date: startDate, timezone: timeZone }),
      );
      const status = preview.result?.status;
      if (status === "feasible" || status === "optimal") {
        setDraft(preview);
      } else {
        setError(OUTCOMES.get(status) ?? FAILED_DRAFT);
      }
    } catch (error) {
      setError(error.message || FAILED_DRAFT);
    } finally {
      setPending(false);
    }
  }

  const excluded = draft?.excluded_task_ids.length ?? 0;
  return (
    <>
      <section aria-labelledby={titleId}>
        <div className="row">
          <h2 id={titleId}>Plan study time</h2>
          <button
            type="button"
            disabled={disabled || pending || !startDate || !timeZone.trim()}
            onClick={generate}
          >
            Generate draft
          </button>
        </div>
        <p>Uses the selected first day, time zone, and saved busy times.</p>
        {pending && <p role="status">Generating draft…</p>}
        {error && (
          <p className="error" role="alert">
            {error}
          </p>
        )}
        {draft && (
          <p>
            {pending || error
              ? "Showing the previous draft."
              : "Draft ready for review."}
          </p>
        )}
        {excluded > 0 && (
          <p>
            {excluded === 1 ? "1 assignment is" : `${excluded} assignments are`}{" "}
            outside this planning window.
          </p>
        )}
      </section>
      {draft && (
        <WeeklySchedule
          startDate={draft.start_date}
          timeZone={draft.timezone}
          tasks={tasks}
          sessions={draft.result.sessions}
        />
      )}
    </>
  );
}
