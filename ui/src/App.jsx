/**
 * Deadline Rescue: one calm page from "what's due" to an approved plan.
 *
 * Layout, top to bottom:
 * 1. A one-sentence summary of where the student stands, with the single
 *    most useful next step ("Let's get you a plan.", "You're on track.").
 * 2. The three steps (Add work, Check details, Your plan) as a short track.
 * 3. The flow: only the steps that matter right now are open. Finished
 *    steps shrink to one line. Beside it on wide screens (behind a tab on
 *    phones) sits the planning assistant.
 * 4. Settings, in a drawer: time zone and first day, study limits, rest
 *    (days off, meal times, earliest and latest study times), imported
 *    calendars, plan history, and deleting everything.
 *
 * One `busy` flag (an intake action, an assistant turn or a schedule request
 * in flight) locks every control that would make the in-flight request stale.
 * Each action reports its result next to the form that caused it and then
 * moves focus to a sensible place (a heading, or the first field the server
 * rejected), because the form's own controls were disabled while it ran.
 * Every major panel sits in its own error boundary.
 *
 * Found assignments that are not saved yet survive a reload (localStorage),
 * and so does the latest unapproved draft (it is restored from plan history).
 */
import { useCallback, useEffect, useRef, useState } from "react";
import {
  api,
  apiWithHeaders,
  isMissingRoute,
  json,
  modelHeaders,
  requestJson,
  requestNoContent,
} from "./api.js";
import AddAssignments from "./AddAssignments.jsx";
import AgentChat from "./AgentChat.jsx";
import AppearanceSettings from "./AppearanceSettings.jsx";
import LanguageSettings from "./LanguageSettings.jsx";
import AssistantSettings from "./AssistantSettings.jsx";
import BusyTimes from "./BusyTimes.jsx";
import CalendarFeed from "./CalendarFeed.jsx";
import CalendarReminders from "./CalendarReminders.jsx";
import CalendarImport from "./CalendarImport.jsx";
import Checklist from "./Checklist.jsx";
import DeleteAllData from "./DeleteAllData.jsx";
import {
  blankDraft,
  draftFieldId,
  MAX_REVIEW,
  mergeDrafts,
  mergeSummary,
  parseNotices,
  taskHeadingId,
  withoutReader,
} from "./drafts.js";
import ErrorBoundary from "./ErrorBoundary.jsx";
import Hero from "./Hero.jsx";
import { loadModelKey } from "./modelKey.js";
import { useOffline, writesBlocked } from "./offline.js";
import { clearOfflineData } from "./serviceWorker.js";
import { cleanTitle, durationShort } from "./plan.js";
import { clearTimer } from "./focusTimer.js";
import { loadReview, saveReview } from "./persist.js";
import PaceSuggestions from "./PaceSuggestions.jsx";
import PlanningWindow from "./PlanningWindow.jsx";
import ReviewDrafts from "./ReviewDrafts.jsx";
import SavedDocuments from "./SavedDocuments.jsx";
import ScheduleDraft from "./ScheduleDraft.jsx";
import SectionStatus from "./SectionStatus.jsx";
import SettingsDrawer from "./SettingsDrawer.jsx";
import StudyLimits from "./StudyLimits.jsx";
import { deviceTimeZone, formatInstant, localToday } from "./time.js";

const EMPTY_WORKSPACE = { tasks: [], busy: [], plans: [] };
const NO_FEEDBACK = { section: "", status: "", error: "" };
const NO_PLAN = { phase: "none", sessions: [], excluded: 0 };
const INPUTS_CHANGED =
  "Your details changed, so this plan was set aside. Replan to update it.";
const WINDOW_CHANGED =
  "The planning dates changed. Make a plan for the new dates.";
const STEPS = ["Add work", "Check details", "Your plan"];

/** Keep list fields usable even if the server omits them. */
function workspaceShape(data) {
  return {
    ...data,
    tasks: Array.isArray(data?.tasks) ? data.tasks : [],
    busy: Array.isArray(data?.busy) ? data.busy : [],
    plans: Array.isArray(data?.plans) ? data.plans : [],
  };
}

/**
 * The newest plan in history when it is a draft worth showing again: newer
 * than the approved plan and not started yet (an approval would be refused).
 */
function restorableDraft(plans, approved, start, tz, now = Date.now()) {
  const latest = plans[0];
  if (!latest?.version || latest.version === approved?.version_id) return null;
  if (
    approved?.approved_at &&
    Date.parse(latest.recorded) <= Date.parse(approved.approved_at)
  )
    return null;
  const sessions = Array.isArray(latest.sessions) ? latest.sessions : [];
  if (!sessions.length || sessions.some((s) => Date.parse(s.start) < now))
    return null;
  return {
    version_id: latest.version,
    start_date: latest.start_date ?? start,
    timezone: latest.timezone ?? tz,
    result: {
      status: latest.shortfalls?.length ? "triage" : "feasible",
      sessions,
      shortfalls: latest.shortfalls ?? [],
    },
    explanation: latest.explanation,
    restored: true,
  };
}

export default function App() {
  const [saved, setSaved] = useState(EMPTY_WORKSPACE);
  // Optional estimate suggestions learned from finished work (may be empty).
  const [paceSuggestions, setPaceSuggestions] = useState([]);
  // Set after accepting suggestions: replan once the page is idle again.
  const [replanWanted, setReplanWanted] = useState(false);
  const [drafts, setDrafts] = useState(loadReview);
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
  // Check-ins by approved version id; kept here so a remount of the plan panel
  // cannot bring back a prompt the student already answered.
  const [checkIns, setCheckIns] = useState({});
  // Why the calendar disappeared, shown until the next draft.
  const [planNotice, setPlanNotice] = useState("");
  // The latest validated draft from the assistant (or restored on load).
  const [agentDraft, setAgentDraft] = useState(null);
  // What the schedule panel shows, for the summary at the top.
  const [planState, setPlanState] = useState(NO_PLAN);
  // The last plan left some work short, so the next one asks for triage too.
  const [triageWanted, setTriageWanted] = useState(false);
  // Requests in flight elsewhere; any of them pauses conflicting edits.
  const [assistantBusy, setAssistantBusy] = useState(false);
  const [scheduleBusy, setScheduleBusy] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  // Bumped to open Settings straight at the Assistant section.
  const [assistantFocus, setAssistantFocus] = useState(0);
  // Bumped to open Settings straight at the Rest section.
  const [restFocus, setRestFocus] = useState(0);
  const [addOpen, setAddOpen] = useState(false);
  const [tab, setTab] = useState("plan");
  const [prefill, setPrefill] = useState(null);
  // Delete routes are optional; hide each after the server says it has none.
  const [removable, setRemovable] = useState({
    task: true,
    calendar: true,
    workspace: true,
  });
  // "Clear finished" is a separate, newer route; losing it keeps single removal.
  const [clearable, setClearable] = useState(true);
  // Incremented after deleting all data to remount stateful panels.
  const [generation, setGeneration] = useState(0);
  // Incremented by "Try again" to rerun the initial workspace load.
  const [loadAttempt, setLoadAttempt] = useState(0);
  // Called once the current action ends and its controls are enabled again.
  const pendingFocus = useRef(null);
  const headings = {
    add: useRef(null),
    review: useRef(null),
    plan: useRef(null),
    checklist: useRef(null),
    busy: useRef(null),
    data: useRef(null),
  };
  // Counts completed "Delete everything" runs, to drop reloads that began earlier.
  const deletions = useRef(0);
  const extractField = useRef(null);
  const settingsButton = useRef(null);
  const planControls = useRef(null);
  // Offline (or showing a stored copy), every write waits for a connection;
  // the banner says why (see OfflineBanner).
  const offline = writesBlocked(useOffline());
  const busy = working || assistantBusy || scheduleBusy || offline;
  const hasPlan = Boolean(previousVersion);
  const hasPlanRef = useRef(hasPlan);
  hasPlanRef.current = hasPlan;
  // The window when a load starts; later changes go through changeWindow.
  const windowRef = useRef({ start, tz });
  windowRef.current = { start, tz };

  // Unsaved review drafts survive a reload.
  useEffect(() => saveReview(drafts), [drafts]);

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
        const workspace = workspaceShape(data);
        setSaved(workspace);
        let windowStart = windowRef.current.start;
        let windowZone = windowRef.current.tz;
        if (plan?.version_id) {
          setRestoredPlan(plan);
          setCheckIns({ [plan.version_id]: plan.checkins ?? [] });
          setPreviousVersion(plan.version_id);
          if (plan.start_date) windowStart = plan.start_date;
          if (plan.timezone) windowZone = plan.timezone;
          setStart(windowStart);
          setTz(windowZone);
        }
        const draft = restorableDraft(
          workspace.plans,
          plan,
          windowStart,
          windowZone,
        );
        if (draft) {
          setAgentDraft(draft);
          setStart(draft.start_date);
          setTz(draft.timezone);
          setPreviousVersion(draft.version_id);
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
   * @param {string} [waiting] Status shown while the task runs.
   */
  async function run(section, task, focus, waiting = "Working…") {
    setWorking(true);
    setFeedback({ section, status: waiting, error: "" });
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

  // Learn the pace again whenever the saved work changes. It is optional
  // help, so a failure just hides the suggestions.
  useEffect(() => {
    let active = true;
    requestJson("/api/scheduling/pace").then(
      (report) => active && setPaceSuggestions(report.suggestions ?? []),
      () => active && setPaceSuggestions([]),
    );
    return () => {
      active = false;
    };
  }, [saved]);

  // After accepting, replan through the normal path once the page is idle, so
  // the validator checks the result. Without a plan area it only clears.
  useEffect(() => {
    if (!replanWanted || working) return;
    setReplanWanted(false);
    planControls.current?.generate();
  }, [replanWanted, working]);

  function applyPace(items) {
    return run(
      "pace",
      async () => {
        let applied;
        try {
          ({ applied } = await requestJson(
            "/api/scheduling/pace/apply",
            json({ tasks: items }),
          ));
        } catch (e) {
          if (e?.status !== 409) throw e;
          // The task changed after the suggestion was shown. Reload, which
          // learns the pace again, so the updated suggestion is offered.
          await refresh();
          return e.message;
        }
        await refresh();
        if (!applied.length) return "Those estimates had already changed.";
        setReplanWanted(true);
        return `Updated ${applied.length} estimate${applied.length === 1 ? "" : "s"}. Rechecking your plan.`;
      },
      () => null,
    );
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
        // The student's own key (when saved) lets the server use their model
        // to read the document; it travels only in these headers.
        const saved = loadModelKey();
        const keyHeaders = saved ? modelHeaders(saved) : {};
        let parsed;
        if (file === undefined) {
          const request = json({ text, timezone: tz });
          parsed = await apiWithHeaders("/parse/text", {
            ...request,
            headers: { ...request.headers, ...keyHeaders },
          });
        } else {
          const data = new FormData();
          if (file) data.append("file", file);
          data.append("timezone", tz);
          parsed = await apiWithHeaders("/parse/pdf", {
            method: "POST",
            headers: keyHeaders,
            body: data,
          });
        }
        const { body: rows, headers } = parsed;
        const notices = parseNotices(headers);
        const outcome = !rows?.length
          ? "No assignments found in that. Try pasting the part with the due date, or add one by hand."
          : (() => {
              const result = stage(rows);
              setAddOpen(false);
              return (
                mergeSummary(result, "found. Check the details below") ||
                "Nothing new: every assignment found is already in your list."
              );
            })();
        return [outcome, ...notices].join(" ");
      },
      (error) =>
        error
          ? extractField.current
          : draftsRef.current.length
            ? headings.review.current
            : extractField.current,
      // The student's model can take a minute or two; the built-in reader is
      // instant, so only a saved key gets the longer promise.
      loadModelKey()
        ? "Reading your syllabus… this can take a minute or two"
        : undefined,
    );
  }

  /**
   * After a change the student previewed and saved, replan through the normal
   * path when there is a plan to update. Returns whether it will.
   */
  function replanAfterSave() {
    if (!hasPlanRef.current) return false;
    setReplanWanted(true);
    return true;
  }

  /** Save every draft; `replan` (after a "what if" preview) then rechecks the plan. */
  function confirm({ replan = false } = {}) {
    const count = drafts.length;
    return run(
      "review",
      async () => {
        // `reader` is display-only; the server payload stays as it was.
        const tasks = drafts.map(withoutReader);
        const result = await api("/confirm", json({ timezone: tz, tasks }));
        await refresh();
        setDrafts([]);
        const replanning = replan && replanAfterSave();
        const saved = `${count} assignment${count === 1 ? "" : "s"} saved. ${
          replanning ? "Rechecking your plan." : "Next, make your plan."
        }`;
        // The assignments are always saved; only the document's full text can
        // be left out (expired upload or a full library).
        return result?.documents_skipped > 0
          ? `${saved} The assistant will only see short excerpts from ${result.documents_skipped === 1 ? "one document" : `${result.documents_skipped} documents`}: its full text was not kept. You can manage saved documents in Settings.`
          : saved;
      },
      (error) => {
        if (!error) return headings.plan.current;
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
          ? `Updated ${result.source}: ${result.count} busy time${result.count === 1 ? "" : "s"} now saved.`
          : `Added ${result.source}: ${result.count} busy time${result.count === 1 ? "" : "s"}. Plans will work around them.`;
      },
      () => headings.add.current,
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
          : document.getElementById(`task-${task.id}-title`),
    );
  }

  /**
   * "Done early": finish a task at the time already logged, so pace learning
   * remembers it went quicker. A stale read (409) refreshes and says why.
   */
  function finishEarly(task) {
    return run(
      `task:${task.id}`,
      async () => {
        try {
          await api(
            `/tasks/${encodeURIComponent(task.id)}/finish`,
            json({ revision: task.revision }),
          );
        } catch (e) {
          if (e?.status !== 409) throw e;
          await refresh();
          return e.message;
        }
        await refresh();
        return "Done early — nice. We’ll remember you’re quicker at these.";
      },
      () => document.getElementById(taskHeadingId(task)),
    );
  }

  /**
   * Keep a stored check-in and reload the saved work, without the full
   * `refresh`: that would set the approved plan aside, and doing the work
   * as planned should not.
   */
  const recordCheckIn = useCallback(async (version, receipt) => {
    const deletionsBefore = deletions.current;
    setCheckIns((current) => ({
      ...current,
      [version]: [...(current[version] ?? []), receipt],
    }));
    const data = await api("/workspace");
    // "Delete everything" may have finished while this reload was in flight;
    // an older answer must not bring the deleted work back.
    if (deletions.current === deletionsBefore) setSaved(workspaceShape(data));
  }, []);

  /** Mark an optional delete route as missing and explain, or rethrow. */
  function deleteFailure(error, route, what) {
    if (!isMissingRoute(error)) throw error;
    setRemovable((current) => ({ ...current, [route]: false }));
    throw Error(`${what} is not available on this server.`);
  }

  function setPriority(task, priority) {
    return run(
      `task:${task.id}`,
      async () => {
        try {
          await api(
            `/tasks/${encodeURIComponent(task.id)}`,
            json({ priority, revision: task.revision }, "PATCH"),
          );
        } catch (e) {
          if (e?.status !== 409) throw e;
          // Edited elsewhere since this list loaded: show the latest.
          await refresh();
          return e.message;
        }
        await refresh();
        return "Priority saved. Make the plan again to use it.";
      },
      () => document.getElementById(`task-${task.id}-priority`),
    );
  }

  /** Mark a task as an exam or quiz (or back to an assignment). */
  function setKind(task, kind) {
    return run(
      `task:${task.id}`,
      async () => {
        try {
          await api(
            `/tasks/${encodeURIComponent(task.id)}`,
            json({ kind, revision: task.revision }, "PATCH"),
          );
        } catch (e) {
          if (e?.status !== 409) throw e;
          // Edited elsewhere since this list loaded: show the latest.
          await refresh();
          return e.message;
        }
        await refresh();
        return "Saved. Make the plan again to spread its review.";
      },
      () => document.getElementById(`task-${task.id}-kind`),
    );
  }

  /**
   * Split `parent` into a new step. Resolves to true once it was saved, so
   * the form knows to clear itself.
   */
  async function addStage(parent, { title, minutes, due }) {
    let saved = false;
    await run(
      `task:${parent.id}`,
      async () => {
        let result;
        try {
          result = await api(
            `/tasks/${encodeURIComponent(parent.id)}/stages`,
            json({
              title,
              minutes,
              ...(due ? { due } : {}),
              revision: parent.revision,
            }),
          );
        } catch (e) {
          if (e?.status !== 409) throw e;
          await refresh();
          return e.message;
        }
        // Saved: clear the form now, so a failed reload can't lead to a
        // second, duplicate step.
        saved = true;
        await refresh();
        const moved = Number(result?.moved_minutes) || 0;
        const name = cleanTitle(parent.title);
        if (moved <= 0) return "Step added.";
        if (moved >= minutes)
          return `Moved ${durationShort(moved)} from ${name}’s estimate, so your total stays the same.`;
        const kept = Number(result?.parent_minutes) || 0;
        return `Moved ${durationShort(moved)} from ${name}’s estimate; it keeps ${durationShort(kept)} for its final step.`;
      },
      (e) =>
        document.getElementById(
          e ? `task-${parent.id}-step-name` : taskHeadingId(parent),
        ),
    );
    return saved;
  }

  /** Save a new order for `parent`'s steps (ids, first to last). */
  function moveStages(parent, order, movedId) {
    return run(
      `task:${parent.id}`,
      async () => {
        try {
          await api(
            `/tasks/${encodeURIComponent(parent.id)}/stages`,
            json({ order, revision: parent.revision }, "PUT"),
          );
        } catch (e) {
          if (e?.status !== 409) throw e;
          await refresh();
          return e.message;
        }
        await refresh();
        return "Steps reordered. Make the plan again to use it.";
      },
      () => document.getElementById(taskHeadingId({ id: movedId })),
    );
  }

  function removeTask(task) {
    const hasSteps = saved.tasks.some((t) => t.parent === task.id);
    const ok = window.confirm(
      `Remove “${task.title}”?${hasSteps ? " Its steps go with it." : ""} ` +
        "Minutes already logged still count toward your daily limit. " +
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

  function clearFinished(count) {
    const ok = window.confirm(
      `Remove ${count} finished assignment${count === 1 ? "" : "s"}? ` +
        "Minutes already logged still count toward your daily limit. This cannot be undone.",
    );
    if (!ok) return;
    return run(
      "checklist",
      async () => {
        let result;
        try {
          result = await api("/tasks/clear-finished", { method: "POST" });
        } catch (e) {
          if (!isMissingRoute(e)) throw e;
          setClearable(false);
          throw Error(
            "Clearing finished assignments is not available on this server.",
            { cause: e },
          );
        }
        await refresh();
        const n = result.removed;
        return `Removed ${n} finished assignment${n === 1 ? "" : "s"}.`;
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
        // Start over as a brand-new workspace (the server cleared the cookie)
        // and drop the offline copies of the old one. A focus timer belongs
        // to a deleted plan now; forget it too.
        await clearOfflineData();
        clearTimer();
        setDrafts([]);
        setRestoredPlan(null);
        setAgentDraft(null);
        setPreviousVersion(null);
        setPlanNotice("");
        setPlanState(NO_PLAN);
        setTriageWanted(false);
        deletions.current += 1;
        setGeneration((n) => n + 1);
        setCheckIns({});
        setWorkspaceRevision((n) => n + 1);
        setSaved(workspaceShape(await api("/workspace")));
        return "All your data was deleted. You’re starting fresh.";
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
    // An older note (say "Limits saved") no longer describes the page.
    setFeedback((current) =>
      current.section === "limits" || current.section === "review"
        ? NO_FEEDBACK
        : current,
    );
  }, []);
  const showAgentPlan = useCallback(
    (preview) => {
      showDraftVersion(preview.version_id, preview.history_entry);
      setAgentDraft(preview);
    },
    [showDraftVersion],
  );
  /** Use an earlier schedule as the baseline while respecting today's inputs. */
  function replanFromHistory(plan) {
    return run("history", async () => {
      const preview = await requestJson(
        `/api/scheduling/versions/${encodeURIComponent(plan.version)}/replan`,
        json({
          start_date: start,
          timezone: tz,
          triage: Boolean(plan.shortfalls?.length),
        }),
      );
      if (!preview.version_id)
        throw new Error(
          preview.explanation || "This schedule could not be restored.",
        );
      showAgentPlan(preview);
      setTab("plan");
      closeSettings();
    });
  }

  /** A draft made in the plan panel replaces any assistant draft. */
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
        mergeSummary(result, "from the assistant to check") ||
        "The assistant’s assignments are already in your list to check.",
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

  /** Start a blank assignment in the review list and focus its title. */
  function addByHand() {
    const draft = blankDraft();
    setDrafts((ds) => (ds.length >= MAX_REVIEW ? ds : [...ds, draft]));
    setAddOpen(false);
    requestAnimationFrame(() =>
      document.getElementById(draftFieldId(draft, "title"))?.focus(),
    );
  }

  /**
   * Reopen Add work, focusing the document field, or the calendar picker
   * when `toCalendar` is set.
   */
  function openAdd(toCalendar = false) {
    setAddOpen(true);
    setTab("plan");
    // Wait for the form to render before focusing it.
    requestAnimationFrame(() => {
      const target = toCalendar
        ? document.querySelector(".calendar-import input[type=file]")
        : extractField.current;
      target?.focus();
    });
  }

  function goTo(ref) {
    setTab("plan");
    requestAnimationFrame(() => {
      ref.current?.scrollIntoView?.({ block: "start", behavior: "smooth" });
      ref.current?.focus({ preventScroll: true });
    });
  }

  function makePlan() {
    planControls.current?.generate();
    goTo(headings.plan);
  }

  function ask(text) {
    setPrefill({ text, nonce: Date.now() });
    setTab("assistant");
  }

  function openAssistantSettings() {
    setSettingsOpen(true);
    setAssistantFocus((n) => n + 1);
  }

  function openRestSettings() {
    setSettingsOpen(true);
    setRestFocus((n) => n + 1);
  }

  function closeSettings() {
    setSettingsOpen(false);
    // Return focus to the opener only if nothing else took it meanwhile;
    // otherwise this deferred focus lands in the middle of the next thing the
    // student does (typing a space there would reopen Settings).
    requestAnimationFrame(() => {
      if (document.activeElement === document.body)
        settingsButton.current?.focus();
    });
  }

  const time = (value) => formatInstant(value, tz);
  const tasks = saved.tasks;
  const calendars = new Set(saved.busy.map((b) => b.source)).size;
  const showAdd = ready && ((!tasks.length && !drafts.length) || addOpen);
  const step = drafts.length ? 1 : tasks.length ? 2 : 0;
  const approved = planState.phase === "approved";
  const showPlan = ready && (tasks.length > 0 || Boolean(previousVersion));
  return (
    <>
      <div inert={settingsOpen || undefined}>
        <header className="page-header">
          <span className="brand">Deadline Rescue</span>
          <button
            type="button"
            className="secondary"
            ref={settingsButton}
            aria-haspopup="dialog"
            onClick={() => setSettingsOpen(true)}
          >
            Settings
          </button>
        </header>
        <main>
          <Hero
            ready={ready}
            tasks={tasks}
            drafts={drafts}
            planState={planState}
            timeZone={tz}
            canPlan={!busy}
            onPlan={makePlan}
            onAdd={() => openAdd()}
            onReview={() => goTo(headings.review)}
            addVisible={showAdd}
          />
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
          <ol className="steps" aria-label="Steps">
            {STEPS.map((name, i) => {
              const done = i < step || (i === 2 && approved);
              return (
                <li key={name} className={done ? "done" : undefined}>
                  <button
                    type="button"
                    aria-current={i === step ? "step" : undefined}
                    onClick={() =>
                      i === 0
                        ? openAdd()
                        : goTo(i === 1 ? headings.review : headings.plan)
                    }
                    disabled={
                      (i === 1 && !drafts.length) || (i === 2 && !showPlan)
                    }
                  >
                    <span className="dot" aria-hidden="true">
                      {done ? "✓" : i + 1}
                    </span>
                    <span className="label">{name}</span>
                    {done && <span className="visually-hidden"> (done)</span>}
                  </button>
                </li>
              );
            })}
          </ol>
          <div className="workspace" data-tab={tab}>
            <div className="flow">
              <ErrorBoundary name="assignment intake">
                <fieldset disabled={busy || !ready} className="intake">
                  <legend className="visually-hidden">Assignment intake</legend>
                  {/* The checklist is gone once it is empty, so its result
                      (e.g. after "Clear finished") shows here, whichever of
                      Add work or its summary is displayed. */}
                  {ready && tasks.length === 0 && (
                    <SectionStatus section="checklist" feedback={feedback} />
                  )}
                  {showAdd ? (
                    <section aria-labelledby="add-title" className="panel">
                      <div className="panel-head">
                        <h2 id="add-title" ref={headings.add} tabIndex={-1}>
                          Add work
                        </h2>
                        {tasks.length > 0 && (
                          <button
                            type="button"
                            className="link"
                            onClick={() => setAddOpen(false)}
                          >
                            Done adding
                          </button>
                        )}
                      </div>
                      <AddAssignments
                        onExtract={extract}
                        feedback={feedback}
                        fieldRef={extractField}
                      />
                      <p className="hint by-hand">
                        No document?{" "}
                        <button
                          type="button"
                          className="link"
                          onClick={addByHand}
                        >
                          Type one in by hand
                        </button>
                      </p>
                      <CalendarImport
                        startDate={start}
                        timeZone={tz}
                        onImport={importCalendar}
                        feedback={feedback}
                        calendars={calendars}
                      />
                    </section>
                  ) : (
                    ready && (
                      <div className="step-summary">
                        <span>
                          <strong>Add work</strong>
                          {", "}
                          {tasks.length
                            ? `${tasks.length} assignment${tasks.length === 1 ? "" : "s"} saved`
                            : `${drafts.length} found so far`}
                          {calendars
                            ? `, ${calendars} calendar${calendars === 1 ? "" : "s"}`
                            : ""}
                          .
                        </span>
                        <button
                          type="button"
                          className="secondary"
                          onClick={() => openAdd()}
                        >
                          Add more
                        </button>
                        <button
                          type="button"
                          className="secondary"
                          onClick={() => openAdd(true)}
                        >
                          Add a calendar
                        </button>
                      </div>
                    )
                  )}
                  {drafts.length > 0 && (
                    <section aria-labelledby="review-title" className="panel">
                      <div className="panel-head">
                        <h2
                          id="review-title"
                          ref={headings.review}
                          tabIndex={-1}
                        >
                          Check details
                        </h2>
                        <p>Fix anything that looks off, then save.</p>
                      </div>
                      {!showAdd && (
                        <SectionStatus section="extract" feedback={feedback} />
                      )}
                      <SectionStatus section="review" feedback={feedback} />
                      <ReviewDrafts
                        drafts={drafts}
                        onEdit={edit}
                        onDiscard={(id) =>
                          setDrafts((ds) => ds.filter((v) => v.id !== id))
                        }
                        onAdd={() =>
                          setDrafts((ds) =>
                            ds.length >= MAX_REVIEW
                              ? ds
                              : [...ds, blankDraft()],
                          )
                        }
                        onConfirm={confirm}
                        whatIf={{
                          startDate: start,
                          timeZone: tz,
                          disabled: busy || !ready,
                          onSave: () => confirm({ replan: true }),
                        }}
                      />
                    </section>
                  )}
                </fieldset>
              </ErrorBoundary>
              {showPlan && (
                <ErrorBoundary name="the schedule">
                  <section aria-labelledby="plan-title" className="panel plan">
                    <div className="panel-head">
                      <h2 id="plan-title" ref={headings.plan} tabIndex={-1}>
                        Your plan
                      </h2>
                    </div>
                    {!drafts.length && planState.phase === "none" && (
                      <SectionStatus section="review" feedback={feedback} />
                    )}
                    {planNotice && <p className="attention">{planNotice}</p>}
                    <ScheduleDraft
                      key={`${generation}:${workspaceRevision}:${start}:${tz}:${agentDraft?.version_id ?? ""}`}
                      startDate={start}
                      timeZone={tz}
                      tasks={tasks}
                      busy={saved.busy}
                      disabled={working || assistantBusy || offline}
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
                      onState={setPlanState}
                      triageWanted={triageWanted}
                      onTriage={setTriageWanted}
                      controlsRef={planControls}
                      onAsk={ask}
                      checkIns={checkIns}
                      onCheckedIn={recordCheckIn}
                      onOpenRest={openRestSettings}
                    />
                  </section>
                </ErrorBoundary>
              )}
              {ready && tasks.length > 0 && (
                <ErrorBoundary name="your assignments">
                  <PaceSuggestions
                    suggestions={paceSuggestions}
                    disabled={busy || !ready}
                    onApply={applyPace}
                    startDate={start}
                    timeZone={tz}
                    onStale={refresh}
                    feedback={feedback}
                  />
                  <Checklist
                    tasks={tasks}
                    timeZone={tz}
                    disabled={busy || !ready}
                    onLog={logWork}
                    onFinishEarly={finishEarly}
                    onRemove={removable.task ? removeTask : null}
                    onClearFinished={clearable ? clearFinished : null}
                    onPriority={setPriority}
                    onKind={setKind}
                    onAddStage={addStage}
                    onMoveStages={moveStages}
                    shortfalls={planState.shortfalls ?? []}
                    startDate={start}
                    versionId={planState.version ?? null}
                    feedback={feedback}
                    headingRef={headings.checklist}
                  />
                </ErrorBoundary>
              )}
            </div>
            <div className="assistant-column">
              {ready && (
                <ErrorBoundary name="the planning assistant">
                  <AgentChat
                    key={generation}
                    startDate={start}
                    timeZone={tz}
                    disabled={working || scheduleBusy || offline}
                    onPlan={showAgentPlan}
                    onCandidates={stageCandidates}
                    onWorkspaceChange={refresh}
                    onBusy={setAssistantBusy}
                    prefill={prefill}
                    onOpenAssistantSettings={openAssistantSettings}
                  />
                </ErrorBoundary>
              )}
            </div>
          </div>
        </main>
        <nav className="mobile-tabs" aria-label="Sections">
          <button
            type="button"
            aria-pressed={tab === "plan"}
            onClick={() => setTab("plan")}
          >
            Plan
          </button>
          <button
            type="button"
            aria-pressed={tab === "assistant"}
            onClick={() => setTab("assistant")}
          >
            Assistant
          </button>
        </nav>
      </div>
      <SettingsDrawer open={settingsOpen} onClose={closeSettings}>
        <ErrorBoundary name="settings">
          <section aria-labelledby="window-title" className="panel">
            <h2 id="window-title" className="visually-hidden">
              Planning dates
            </h2>
            <PlanningWindow
              timeZone={tz}
              startDate={start}
              onTimeZone={(zone) => changeWindow(start, zone)}
              onStartDate={(date) => changeWindow(date, tz)}
              disabled={busy}
            />
          </section>
          <AppearanceSettings />
          <LanguageSettings />
          <AssistantSettings focusNonce={assistantFocus} />
          {ready && (
            <StudyLimits
              key={generation}
              timeZone={tz}
              disabled={busy}
              run={run}
              onSaved={refresh}
              feedback={feedback}
              restFocus={restFocus}
              startDate={start}
              onReplan={replanAfterSave}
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
          <SavedDocuments key={generation} disabled={busy} />
          <CalendarReminders key={generation} />
          <CalendarFeed key={generation} />
          <section aria-labelledby="history-title" className="panel">
            <h2 id="history-title">Plan history</h2>
            <SectionStatus section="history" feedback={feedback} />
            {saved.plans.length ? (
              saved.plans.map((plan, i) => (
                <details key={plan.version}>
                  <summary>
                    {i === 0 ? "Latest plan" : `Plan ${saved.plans.length - i}`}
                    , made {time(plan.recorded)}
                  </summary>
                  <ol>
                    {(plan.sessions ?? []).map((slot, j) => (
                      <li key={j}>
                        {slot.title}: {time(slot.start)} to {time(slot.end)}
                      </li>
                    ))}
                  </ol>
                  {plan.start_date && (
                    <button
                      type="button"
                      className="secondary"
                      disabled={busy || !ready}
                      onClick={() => replanFromHistory(plan)}
                    >
                      Make a new draft from this plan
                    </button>
                  )}
                </details>
              ))
            ) : (
              <p className="hint">No plans yet.</p>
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
      </SettingsDrawer>
    </>
  );
}
