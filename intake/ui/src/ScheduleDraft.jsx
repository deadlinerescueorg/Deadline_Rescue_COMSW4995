/**
 * Generate, replan, approve, and export workspace schedule versions.
 *
 * Renders the planning actions, a persistent status line, the server's
 * explanation of what moved (or why the work cannot fit), and the weekly
 * calendar. The parent owns the "Plan study time" section and the planning
 * window inputs, and remounts this component (via its key) whenever the
 * window or the saved inputs change.
 */
import { useEffect, useRef, useState } from "react";
import { json, requestCalendar, requestJson, saveCalendar } from "./api.js";
import { formatClock } from "./time.js";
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

/** A failed draft carries the server's explanation of why it cannot fit. */
class DraftFailure extends Error {
  constructor(message, explanation) {
    super(message);
    this.explanation = explanation;
  }
}

/**
 * @param {object} props
 * @param {string} props.startDate First day of the planning window.
 * @param {string} props.timeZone IANA zone of the planning window.
 * @param {object[]} props.tasks Saved tasks, for calendar titles.
 * @param {boolean} props.disabled Lock actions while another request runs.
 * @param {string|null} props.previousVersion Baseline for "Replan schedule".
 * @param {object|null} props.restoredPlan Approved plan restored on load.
 * @param {object|null} [props.initialDraft] Draft produced by the assistant.
 * @param {(version: string, entry?: object) => void} props.onDraftVersion
 *   Report a new validated draft version.
 * @param {(busy: boolean) => void} [props.onBusy] Report a request in flight.
 */
export default function ScheduleDraft({
  startDate,
  timeZone,
  tasks,
  disabled,
  previousVersion,
  restoredPlan,
  initialDraft = null,
  onDraftVersion,
  onBusy = () => {},
}) {
  // The parent remounts this component (via its key) when the assistant
  // produces a new draft, so the initial value is the only one needed.
  const [draft, setDraft] = useState(initialDraft);
  // When this browser received the draft, to name it on the Approve button.
  const [draftTime, setDraftTime] = useState(() => new Date());
  const [approvedVersion, setApprovedVersion] = useState(null);
  const [pending, setPending] = useState(null);
  const [error, setError] = useState(null);
  const activeRequest = useRef(null);
  const downloadButton = useRef(null);
  const statusLine = useRef(null);
  // Set after approval so focus can move once the new buttons render.
  const focusAfterApproval = useRef(false);
  const plan = draft ?? restoredPlan;
  const version = plan?.version_id;
  const versionPath = version
    ? `/api/scheduling/versions/${encodeURIComponent(version)}`
    : null;
  const approved = Boolean(
    version &&
    (version === approvedVersion || version === restoredPlan?.version_id),
  );
  const sessions = draft ? draft.result?.sessions : restoredPlan?.sessions;
  const hasSessions = Boolean(sessions?.length);
  const stale = !draft && Boolean(restoredPlan?.inputs_changed);
  const calendarTasks = stale
    ? Object.entries(restoredPlan.titles ?? {}).map(([id, title]) => ({
        id,
        title,
      }))
    : tasks;

  useEffect(() => () => activeRequest.current?.abort(), []);

  // Let the page lock other edits while a request here is in flight.
  useEffect(() => {
    onBusy(pending !== null);
  }, [pending, onBusy]);
  useEffect(() => () => onBusy(false), [onBusy]);

  // The Approve button disappears on approval; keep focus nearby.
  useEffect(() => {
    if (!focusAfterApproval.current || pending) return;
    focusAfterApproval.current = false;
    (downloadButton.current ?? statusLine.current)?.focus();
  }, [approvedVersion, pending]);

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
          explanation: error.explanation ?? null,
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
        const status = preview?.result?.status;
        if (status !== "feasible" && status !== "optimal") {
          throw new DraftFailure(
            OUTCOMES.get(status) ?? FAILED_DRAFT,
            typeof preview?.explanation === "string"
              ? preview.explanation
              : null,
          );
        }
        setDraft(preview);
        setDraftTime(new Date());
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
        if (receipt?.version_id !== version || !receipt.approved_at) {
          throw Error("The server did not confirm approval for this version.");
        }
        focusAfterApproval.current = true;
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
  if (stale) draftStatus = "Approved, now out of date.";
  if (
    [pending, error?.action].some(
      (action) => action === "generate" || action === "replan",
    )
  ) {
    draftStatus = approved
      ? "Showing the previous approved plan."
      : "Showing the previous draft.";
  }
  const excluded = draft?.excluded_task_ids?.length ?? 0;
  const explanation =
    draft && typeof draft.explanation === "string" ? draft.explanation : null;
  const canDownload = versionPath && approved && hasSessions && !stale;
  return (
    <div className="schedule-draft">
      <div className="row actions">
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
        {versionPath && !approved && (
          <button
            type="button"
            className="secondary"
            disabled={locked}
            onClick={approve}
          >
            Approve draft from {formatClock(draftTime)}
          </button>
        )}
        {canDownload && (
          <button
            type="button"
            className="secondary"
            ref={downloadButton}
            disabled={locked}
            onClick={download}
          >
            Download .ics
          </button>
        )}
      </div>
      {/* Always mounted so screen readers announce every change. */}
      <p role="status" ref={statusLine} tabIndex={-1} className="status-line">
        {pending ? PROGRESS[pending] : plan ? draftStatus : ""}
      </p>
      {error && (
        <div className="error" role="alert">
          {error.message}
          {error.explanation && (
            <p className="explanation">{error.explanation}</p>
          )}
        </div>
      )}
      {explanation && <p className="explanation">{explanation}</p>}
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
      {plan && (
        <WeeklySchedule
          startDate={plan.start_date}
          timeZone={plan.timezone}
          tasks={calendarTasks}
          sessions={sessions ?? []}
          changes={draft?.changes}
        />
      )}
    </div>
  );
}
