/**
 * Deadline Rescue: intake, planning and the planning assistant on one page.
 *
 * Layout, top to bottom:
 * 1. Intake: paste text or upload a PDF to get draft assignments, import an
 *    .ics calendar, review each draft against its source excerpt, confirm.
 * 2. Planning: a two-column region on wide screens. Left: "Plan study time"
 *    (planning window, actions, status, explanation, weekly calendar).
 *    Right: the planning assistant chat. Stacks on narrow screens.
 * 3. Saved data: remaining-work checklist, study limits, busy times, plan
 *    history, and deleting everything.
 *
 * One `busy` flag (an intake action, an assistant turn or a schedule request
 * in flight) locks every control that would make the in-flight request stale.
 * Each action reports its result next to the form that caused it and then
 * moves focus to a sensible place (the section heading, or the first field
 * the server rejected), because the form's own controls were disabled while
 * it ran. Every major panel sits in its own error boundary.
 */
import { useCallback, useEffect, useRef, useState } from "react";
import {
  api,
  isMissingRoute,
  json,
  requestJson,
  requestNoContent,
} from "./api.js";
import AddAssignments from "./AddAssignments.jsx";
import AgentChat from "./AgentChat.jsx";
import BusyTimes from "./BusyTimes.jsx";
import CalendarImport from "./CalendarImport.jsx";
import Checklist from "./Checklist.jsx";
import DeleteAllData from "./DeleteAllData.jsx";
import {
  blankDraft,
  draftFieldId,
  MAX_REVIEW,
  mergeDrafts,
  mergeSummary,
  taskHeadingId,
} from "./drafts.js";
import ErrorBoundary from "./ErrorBoundary.jsx";
import PlanningWindow from "./PlanningWindow.jsx";
import ReviewDrafts from "./ReviewDrafts.jsx";
import ScheduleDraft from "./ScheduleDraft.jsx";
import StudyLimits from "./StudyLimits.jsx";
import { deviceTimeZone, formatInstant, localToday } from "./time.js";

const EMPTY_WORKSPACE = { tasks: [], busy: [], plans: [] };
const NO_FEEDBACK = { section: "", status: "", error: "" };
const INPUTS_CHANGED =
  "Your saved inputs changed, so the calendar was cleared. Replan to update it.";
const WINDOW_CHANGED =
  "The planning window changed. Generate a draft for the new window.";

/** Keep list fields usable even if the server omits them. */
function workspaceShape(data) {
  return {
    ...data,
    tasks: Array.isArray(data?.tasks) ? data.tasks : [],
    busy: Array.isArray(data?.busy) ? data.busy : [],
    plans: Array.isArray(data?.plans) ? data.plans : [],
  };
}

export default function App() {
  const [saved, setSaved] = useState(EMPTY_WORKSPACE);
  const [drafts, setDrafts] = useState([]);
  const draftsRef = useRef(drafts);
  draftsRef.current = drafts;
  const [tz, setTz] = useState(deviceTimeZone);
  const [start, setStart] = useState(localToday);
  const [feedback, setFeedback] = useState(NO_FEEDBACK);
  const [loadError, setLoadError] = useState("");
  const [working, setWorking] = useState(false);
  const [ready, setReady] = useState(false);
  const [workspaceRevision, setWorkspaceRevision] = useState(0);
  const [previousVersion, setPreviousVersion] = useState(null);
  const [restoredPlan, setRestoredPlan] = useState(null);
  // Why the calendar disappeared, shown until the next draft.
  const [planNotice, setPlanNotice] = useState("");
  // The latest validated draft produced by the assistant, shown for review.
  const [agentDraft, setAgentDraft] = useState(null);
  // Requests in flight elsewhere; any of them pauses conflicting edits.
  const [assistantBusy, setAssistantBusy] = useState(false);
  const [scheduleBusy, setScheduleBusy] = useState(false);
  // Delete routes are optional; hide each after the server says it has none.
  const [removable, setRemovable] = useState({
    task: true,
    calendar: true,
    workspace: true,
  });
  // Incremented after deleting all data to remount stateful panels.
  const [generation, setGeneration] = useState(0);
  // Incremented by "Try again" to rerun the initial workspace load.
  const [loadAttempt, setLoadAttempt] = useState(0);
  // Called once the current action ends and its controls are enabled again.
  const pendingFocus = useRef(null);
  const headings = {
    extract: useRef(null),
    calendar: useRef(null),
    review: useRef(null),
    checklist: useRef(null),
    busy: useRef(null),
    data: useRef(null),
  };
  const extractField = useRef(null);
  const busy = working || assistantBusy || scheduleBusy;
  const hasPlan = Boolean(previousVersion);
  const hasPlanRef = useRef(hasPlan);
  hasPlanRef.current = hasPlan;

  /**
   * Reload saved tasks and busy times after a successful write. The schedule
   * is remounted (its draft no longer matches the inputs), so say why.
   */
  const refresh = useCallback(async () => {
    setRestoredPlan(null);
    setAgentDraft(null);
    setWorkspaceRevision((current) => current + 1);
    if (hasPlanRef.current) setPlanNotice(INPUTS_CHANGED);
    setSaved(workspaceShape(await api("/workspace")));
  }, []);

  // Load the workspace on mount (and on retry); ignore stale replies.
  useEffect(() => {
    let active = true;
    api("/workspace").then(
      async (data) => {
        if (!active) return;
        // Load approval after intake has established the workspace cookie.
        let plan;
        try {
          ({ plan } = await requestJson(
            "/api/scheduling/versions/latest-approved",
          ));
        } catch (e) {
          // The standalone intake server has no scheduling routes.
          if (active && e.status !== 404) {
            setLoadError(`Could not restore the approved plan. ${e.message}`);
          }
        }
        if (!active) return;
        setSaved(workspaceShape(data));
        if (plan?.version_id) {
          setRestoredPlan(plan);
          setPreviousVersion(plan.version_id);
          if (plan.start_date) setStart(plan.start_date);
          if (plan.timezone) setTz(plan.timezone);
        }
        setReady(true);
      },
      (e) => active && setLoadError(e.message),
    );
    return () => {
      active = false;
    };
  }, [loadAttempt]);

  // Move focus once the finished action's controls are enabled again.
  useEffect(() => {
    if (working) return;
    const target = pendingFocus.current?.();
    pendingFocus.current = null;
    target?.focus();
  }, [working, feedback]);

  function retryLoad() {
    setLoadError("");
    setLoadAttempt((n) => n + 1);
  }

  /**
   * Run one action with the page locked and feedback in `section`.
   *
   * @param {string} section Where the status or error is shown.
   * @param {() => Promise<string|void>} task Returns the success message.
   * @param {(error: Error|null) => (HTMLElement|null|undefined)} [focus]
   *   Chooses what to focus afterwards; defaults to nothing.
   */
  async function run(section, task, focus) {
    setWorking(true);
    setFeedback({ section, status: "Working…", error: "" });
    try {
      const status = await task();
      setFeedback({ section, status: status ?? "", error: "" });
      if (focus) pendingFocus.current = () => focus(null);
    } catch (e) {
      setFeedback({
        section,
        status: "",
        error: e?.message || "Something went wrong. Try again.",
      });
      if (focus) pendingFocus.current = () => focus(e);
    } finally {
      setWorking(false);
    }
  }

  function edit(id, field, value) {
    setDrafts((ds) =>
      ds.map((d) => (d.id === id ? { ...d, [field]: value } : d)),
    );
  }

  /** Add candidates to the review list (deduplicated, capped). */
  function stage(candidates) {
    const result = mergeDrafts(draftsRef.current, candidates);
    setDrafts(result.drafts);
    return result;
  }

  function extract({ text, file }) {
    return run(
      "extract",
      async () => {
        let rows;
        if (file === undefined) {
          rows = await api("/parse/text", json({ text }));
        } else {
          const data = new FormData();
          if (file) data.append("file", file);
          rows = await api("/parse/pdf", { method: "POST", body: data });
        }
        if (!rows?.length)
          return "No assignments identified. Add one manually in Review.";
        const result = stage(rows);
        return (
          mergeSummary(result, "ready for review") ||
          "Nothing new to review: every candidate is already in your list."
        );
      },
      (error) =>
        error
          ? extractField.current
          : draftsRef.current.length
            ? headings.review.current
            : headings.extract.current,
    );
  }

  function confirm() {
    const count = drafts.length;
    return run(
      "review",
      async () => {
        await api("/confirm", json({ timezone: tz, tasks: drafts }));
        await refresh();
        setDrafts([]);
        return `${count} assignment${count === 1 ? "" : "s"} confirmed and saved to your checklist.`;
      },
      (error) => {
        // Focus the first field the server rejected, e.g. task 2's deadline.
        for (const { loc } of error?.fields ?? []) {
          const at = loc.indexOf("tasks");
          const draft = at >= 0 ? draftsRef.current[loc[at + 1]] : null;
          if (!draft) continue;
          const field = String(loc[at + 2] ?? "title");
          return (
            document.getElementById(draftFieldId(draft, field)) ??
            document.getElementById(draftFieldId(draft, "title"))
          );
        }
        return headings.review.current;
      },
    );
  }

  function importCalendar(file) {
    return run(
      "calendar",
      async () => {
        const data = new FormData();
        if (file) data.append("file", file);
        data.append("timezone", tz);
        data.append("start", start);
        const result = await api("/calendar", { method: "POST", body: data });
        await refresh();
        return result.replaced
          ? `Replaced the busy times from ${result.source}: ${result.count} interval(s) now saved.`
          : `${result.count} busy interval(s) imported from ${result.source}.`;
      },
      () => headings.calendar.current,
    );
  }

  function logWork(task, entryId, minutes, input) {
    return run(
      `task:${task.id}`,
      async () => {
        await api(
          `/tasks/${encodeURIComponent(task.id)}/work`,
          json({ entry_id: entryId, minutes }),
        );
        await refresh();
        return "Progress saved.";
      },
      (error) =>
        error && input.isConnected
          ? input
          : document.getElementById(taskHeadingId(task)),
    );
  }

  /** Mark an optional delete route as missing and explain, or rethrow. */
  function deleteFailure(error, route, what) {
    if (!isMissingRoute(error)) throw error;
    setRemovable((current) => ({ ...current, [route]: false }));
    throw Error(`${what} is not available on this server.`);
  }

  function removeTask(task) {
    const ok = window.confirm(
      `Remove “${task.title}”? Its logged progress is deleted too. ` +
        "This cannot be undone.",
    );
    if (!ok) return;
    return run(
      "checklist",
      async () => {
        try {
          await requestNoContent(
            `/api/intake/tasks/${encodeURIComponent(task.id)}`,
            { method: "DELETE" },
          );
        } catch (e) {
          if (e.status === 404 && !isMissingRoute(e)) {
            await refresh();
            return `“${task.title}” was already removed.`;
          }
          deleteFailure(e, "task", "Removing assignments");
        }
        await refresh();
        return `Removed “${task.title}”.`;
      },
      () => headings.checklist.current,
    );
  }

  function removeCalendar(source) {
    const ok = window.confirm(
      `Remove the busy times imported from ${source}? You can import the ` +
        "file again later.",
    );
    if (!ok) return;
    return run(
      "busy",
      async () => {
        try {
          await requestNoContent(
            `/api/intake/calendars/${encodeURIComponent(source)}`,
            { method: "DELETE" },
          );
        } catch (e) {
          if (e.status === 404 && !isMissingRoute(e)) {
            await refresh();
            return `The busy times from ${source} were already removed.`;
          }
          deleteFailure(e, "calendar", "Removing calendars");
        }
        await refresh();
        return `Removed the busy times from ${source}.`;
      },
      () => headings.busy.current,
    );
  }

  function deleteEverything() {
    return run(
      "data",
      async () => {
        try {
          await requestNoContent("/api/intake/workspace", {
            method: "DELETE",
          });
        } catch (e) {
          deleteFailure(e, "workspace", "Deleting all data");
        }
        // Start over as a brand-new workspace (the server cleared the cookie).
        setDrafts([]);
        setRestoredPlan(null);
        setAgentDraft(null);
        setPreviousVersion(null);
        setPlanNotice("");
        setGeneration((n) => n + 1);
        setWorkspaceRevision((n) => n + 1);
        setSaved(workspaceShape(await api("/workspace")));
        return "All your data was deleted. This page now shows an empty workspace.";
      },
      () => headings.data.current,
    );
  }

  /** Record a new draft version in history and make it the replan baseline. */
  const showDraftVersion = useCallback((version, entry) => {
    if (entry)
      setSaved((current) => ({
        ...current,
        plans: [
          entry,
          ...(current.plans ?? []).filter((p) => p.version !== version),
        ],
      }));
    setRestoredPlan(null);
    setPreviousVersion(version);
    setPlanNotice("");
  }, []);
  const showAgentPlan = useCallback(
    (preview) => {
      showDraftVersion(preview.version_id, preview.history_entry);
      setAgentDraft(preview);
    },
    [showDraftVersion],
  );
  /** A draft made in the calendar panel replaces any assistant draft. */
  const showManualDraft = useCallback(
    (version, entry) => {
      showDraftVersion(version, entry);
      setAgentDraft(null);
    },
    [showDraftVersion],
  );
  /** Stage the assistant's parsed candidates without taking focus. */
  function stageCandidates(candidates) {
    const result = stage(candidates);
    // Focus stays in the chat; the message waits beside the review list.
    setFeedback({
      section: "review",
      status:
        mergeSummary(result, "from the assistant to review") ||
        "The assistant's candidates are already in your review list.",
      error: "",
    });
  }

  /** Change the planning window, explaining why the calendar went away. */
  function changeWindow(nextStart, nextTz) {
    if (nextStart === start && nextTz === tz) return;
    const kept = [restoredPlan, agentDraft].some(
      (p) => p?.start_date === nextStart && p?.timezone === nextTz,
    );
    if (kept) setPlanNotice("");
    else if (hasPlan) setPlanNotice(WINDOW_CHANGED);
    setStart(nextStart);
    setTz(nextTz);
  }

  const time = (value) => formatInstant(value, tz);
  const tasks = saved.tasks;
  return (
    <>
      <header>
        <span className="brand">Deadline Rescue</span>
        <span>Student workspace</span>
      </header>
      <main>
        <h1>Your study plan</h1>
        <p className="intro">
          Bring in your coursework, check each deadline, then plan and approve
          study time around your calendar.
        </p>
        {loadError && (
          <div className="error" role="alert">
            {loadError}
            {!ready && (
              <>
                {" "}
                <button type="button" className="link" onClick={retryLoad}>
                  Try again
                </button>
              </>
            )}
          </div>
        )}
        <ErrorBoundary name="assignment intake">
          <fieldset disabled={busy || !ready} className="intake">
            <legend className="visually-hidden">Assignment intake</legend>
            <div className="columns">
              <AddAssignments
                onExtract={extract}
                feedback={feedback}
                headingRef={headings.extract}
                fieldRef={extractField}
              />
              <CalendarImport
                startDate={start}
                timeZone={tz}
                onImport={importCalendar}
                feedback={feedback}
                headingRef={headings.calendar}
              />
            </div>
            <ReviewDrafts
              drafts={drafts}
              onEdit={edit}
              onDiscard={(id) =>
                setDrafts((ds) => ds.filter((v) => v.id !== id))
              }
              onAdd={() =>
                setDrafts((ds) =>
                  ds.length >= MAX_REVIEW ? ds : [...ds, blankDraft()],
                )
              }
              onConfirm={confirm}
              feedback={feedback}
              headingRef={headings.review}
            />
          </fieldset>
        </ErrorBoundary>
        <div className="planning">
          <ErrorBoundary name="the schedule">
            <section aria-labelledby="plan-title" className="plan">
              <h2 id="plan-title">Plan study time</h2>
              <PlanningWindow
                timeZone={tz}
                startDate={start}
                onTimeZone={(zone) => changeWindow(start, zone)}
                onStartDate={(date) => changeWindow(date, tz)}
                disabled={busy}
              />
              {planNotice && <p className="notice">{planNotice}</p>}
              {!ready ? (
                <p>Loading your workspace…</p>
              ) : tasks.length > 0 || previousVersion ? (
                <ScheduleDraft
                  key={`${generation}:${workspaceRevision}:${start}:${tz}:${agentDraft?.version_id ?? ""}`}
                  startDate={start}
                  timeZone={tz}
                  tasks={tasks}
                  disabled={working || assistantBusy}
                  previousVersion={previousVersion}
                  initialDraft={
                    agentDraft?.start_date === start &&
                    agentDraft.timezone === tz
                      ? agentDraft
                      : null
                  }
                  restoredPlan={
                    restoredPlan?.start_date === start &&
                    restoredPlan.timezone === tz
                      ? restoredPlan
                      : null
                  }
                  onDraftVersion={showManualDraft}
                  onBusy={setScheduleBusy}
                />
              ) : (
                <p>Confirm assignments above to plan study time for them.</p>
              )}
            </section>
          </ErrorBoundary>
          {ready && (
            <ErrorBoundary name="the planning assistant">
              <AgentChat
                key={generation}
                startDate={start}
                timeZone={tz}
                disabled={working || scheduleBusy}
                onPlan={showAgentPlan}
                onCandidates={stageCandidates}
                onWorkspaceChange={refresh}
                onBusy={setAssistantBusy}
              />
            </ErrorBoundary>
          )}
        </div>
        <ErrorBoundary name="your saved work">
          <Checklist
            tasks={tasks}
            timeZone={tz}
            disabled={busy || !ready}
            onLog={logWork}
            onRemove={removable.task ? removeTask : null}
            feedback={feedback}
            headingRef={headings.checklist}
          />
          {ready && (
            <StudyLimits
              key={generation}
              timeZone={tz}
              disabled={busy}
              run={run}
              onSaved={refresh}
              feedback={feedback}
            />
          )}
          <BusyTimes
            busy={saved.busy}
            timeZone={tz}
            disabled={busy || !ready}
            onRemove={removable.calendar ? removeCalendar : null}
            feedback={feedback}
            headingRef={headings.busy}
          />
          <section aria-labelledby="history-title">
            <h2 id="history-title">Plan history</h2>
            {saved.plans.length ? (
              saved.plans.map((plan) => (
                <details key={plan.version}>
                  <summary>
                    Version {String(plan.version).slice(0, 8)} ·{" "}
                    {time(plan.recorded)}
                  </summary>
                  <ol>
                    {(plan.sessions ?? []).map((slot, i) => (
                      <li key={i}>
                        {slot.title} · {time(slot.start)} – {time(slot.end)}
                      </li>
                    ))}
                  </ol>
                </details>
              ))
            ) : (
              <p>No validated schedules saved yet.</p>
            )}
          </section>
          {ready && (
            <DeleteAllData
              available={removable.workspace}
              disabled={busy}
              onDelete={deleteEverything}
              feedback={feedback}
              headingRef={headings.data}
            />
          )}
        </ErrorBoundary>
      </main>
    </>
  );
}
