/** Generate, replan, approve, and export workspace schedule versions. */
import React, { useEffect, useId, useRef, useState } from "react";
import { json, requestCalendar, requestJson } from "./api.js";
import WeeklySchedule from "./WeeklySchedule.jsx";

const FAILED_DRAFT = "Could not generate a schedule draft. Try again.";
const PROGRESS = {
  generate: "Generating draft…",
  replan: "Replanning schedule…",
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
  previousVersion,
  restoredPlan,
  initialDraft = null,
  onDraftVersion,
}) {
  const titleId = useId();
  // The parent remounts this component (via its key) when the assistant
  // produces a new draft, so the initial value is the only one needed.
  const [draft, setDraft] = useState(initialDraft);
  const [approvedVersion, setApprovedVersion] = useState(null);
  const [pending, setPending] = useState(null);
  const [error, setError] = useState(null);
  const activeRequest = useRef(null);
  const plan = draft ?? restoredPlan;
  const version = plan?.version_id;
  const versionPath = version
    ? `/api/scheduling/versions/${encodeURIComponent(version)}`
    : null;
  const approved = Boolean(
    version &&
    (version === approvedVersion || version === restoredPlan?.version_id),
  );
  const sessions = draft?.result.sessions ?? restoredPlan?.sessions;
  const hasSessions = Boolean(sessions?.length);
  const stale = !draft && restoredPlan?.inputs_changed;
  const calendarTasks = stale
    ? Object.entries(restoredPlan.titles).map(([id, title]) => ({ id, title }))
    : tasks;

  useEffect(() => () => activeRequest.current?.abort(), []);

  async function run(action, request, onSuccess) {
    if (activeRequest.current) return;
    const controller = new AbortController();
    activeRequest.current = controller;
    setPending(action);
    setError(null);
    try {
      const result = await request(controller.signal);
      if (!controller.signal.aborted) onSuccess(result);
    } catch (error) {
      if (!controller.signal.aborted) {
        setError({
          action,
          message: error.message || "The request failed. Try again.",
        });
      }
    } finally {
      if (activeRequest.current === controller) {
        activeRequest.current = null;
        if (!controller.signal.aborted) setPending(null);
      }
    }
  }

  function schedule(action) {
    const endpoint =
      action === "replan"
        ? `/api/scheduling/versions/${encodeURIComponent(previousVersion)}/replan`
        : "/api/scheduling/preview";
    return run(
      action,
      (signal) =>
        requestJson(endpoint, {
          ...json({ start_date: startDate, timezone: timeZone }),
          signal,
        }),
      (preview) => {
        const status = preview.result?.status;
        if (status !== "feasible" && status !== "optimal") {
          throw Error(OUTCOMES.get(status) ?? FAILED_DRAFT);
        }
        setDraft(preview);
        setApprovedVersion(null);
        if (preview.version_id)
          onDraftVersion(preview.version_id, preview.history_entry);
      },
    );
  }

  function approve() {
    return run(
      "approve",
      (signal) =>
        requestJson(`${versionPath}/approve`, { method: "POST", signal }),
      (receipt) => {
        if (receipt.version_id !== version || !receipt.approved_at) {
          throw Error("The server did not confirm approval for this version.");
        }
        setApprovedVersion(version);
      },
    );
  }

  function download() {
    return run(
      "download",
      (signal) => requestCalendar(`${versionPath}/calendar.ics`, { signal }),
      saveCalendar,
    );
  }

  const locked = disabled || pending !== null;
  const planningDisabled = locked || !startDate || !timeZone.trim();
  let draftStatus = approved ? "Plan approved." : "Draft ready for review.";
  if (
    [pending, error?.action].some(
      (action) => action === "generate" || action === "replan",
    )
  ) {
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
              disabled={planningDisabled}
              onClick={() => schedule("generate")}
            >
              Generate draft
            </button>
            {previousVersion && (
              <button
                type="button"
                className="secondary"
                disabled={planningDisabled}
                onClick={() => schedule("replan")}
              >
                Replan schedule
              </button>
            )}
            {versionPath && (!approved || (hasSessions && !stale)) && (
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
        {plan && <p>{draftStatus}</p>}
        {stale && (
          <p>
            Workspace inputs changed since approval. Replan using the current
            inputs.
          </p>
        )}
        {plan && !hasSessions && (
          <p>No remaining study sessions in this window.</p>
        )}
        {excluded > 0 && (
          <p>
            {excluded === 1 ? "1 assignment is" : `${excluded} assignments are`}{" "}
            outside this planning window.
          </p>
        )}
      </section>
      {plan && (
        <WeeklySchedule
          startDate={plan.start_date}
          timeZone={plan.timezone}
          tasks={calendarTasks}
          sessions={sessions}
          changes={draft?.changes}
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
