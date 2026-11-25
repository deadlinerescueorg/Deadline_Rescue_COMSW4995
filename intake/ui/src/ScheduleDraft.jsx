/** Generate, review, and export workspace schedule versions. */
import React, { useId, useState } from "react";
import { json, requestCalendar, requestJson } from "./api.js";
import WeeklySchedule from "./WeeklySchedule.jsx";

const FAILED_DRAFT = "Could not generate a schedule draft. Try again.";
const PROGRESS = {
  generate: "Generating draft…",
  approve: "Approving plan…",
  download: "Downloading calendar…",
};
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
  const [approvedVersion, setApprovedVersion] = useState(null);
  const [pending, setPending] = useState(null);
  const [error, setError] = useState(null);
  const version = draft?.version_id;
  const versionPath = version
    ? `/api/scheduling/versions/${encodeURIComponent(version)}`
    : null;
  const approved = Boolean(version && version === approvedVersion);

  async function run(action, work) {
    setPending(action);
    setError(null);
    try {
      await work();
    } catch (error) {
      setError({
        action,
        message: error.message || "The request failed. Try again.",
      });
    } finally {
      setPending(null);
    }
  }

  function generate() {
    return run("generate", async () => {
      const preview = await requestJson(
        "/api/scheduling/preview",
        json({ start_date: startDate, timezone: timeZone }),
      );
      const status = preview.result?.status;
      if (status !== "feasible" && status !== "optimal") {
        throw Error(OUTCOMES.get(status) ?? FAILED_DRAFT);
      }
      setDraft(preview);
      setApprovedVersion(null);
    });
  }

  function approve() {
    return run("approve", async () => {
      const receipt = await requestJson(`${versionPath}/approve`, {
        method: "POST",
      });
      if (receipt.version_id !== version || !receipt.approved_at) {
        throw Error("The server did not confirm approval for this version.");
      }
      setApprovedVersion(version);
    });
  }

  function download() {
    return run("download", async () => {
      saveCalendar(await requestCalendar(`${versionPath}/calendar.ics`));
    });
  }

  const locked = disabled || pending !== null;
  let draftStatus = approved ? "Plan approved." : "Draft ready for review.";
  if (pending === "generate" || error?.action === "generate") {
    draftStatus = approved
      ? "Showing the previous approved plan."
      : "Showing the previous draft.";
  }
  const excluded = draft?.excluded_task_ids.length ?? 0;
  return (
    <>
      <section aria-labelledby={titleId}>
        <div className="row">
          <h2 id={titleId}>Plan study time</h2>
          <div className="row">
            <button
              type="button"
              disabled={locked || !startDate || !timeZone.trim()}
              onClick={generate}
            >
              Generate draft
            </button>
            {versionPath && (
              <button
                type="button"
                className="secondary"
                disabled={locked}
                onClick={approved ? download : approve}
              >
                {approved ? "Download .ics" : "Approve plan"}
              </button>
            )}
          </div>
        </div>
        <p>Uses the selected first day, time zone, and saved busy times.</p>
        {pending && <p role="status">{PROGRESS[pending]}</p>}
        {error && (
          <p className="error" role="alert">
            {error.message}
          </p>
        )}
        {draft && <p>{draftStatus}</p>}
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

function saveCalendar(calendar) {
  const url = URL.createObjectURL(calendar);
  const link = document.createElement("a");
  link.href = url;
  link.download = "deadline-rescue.ics";
  document.body.append(link);
  try {
    link.click();
  } finally {
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 0);
  }
}
