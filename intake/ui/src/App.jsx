/**
 * Assignment intake screen.
 *
 * Students paste text or upload a PDF to get draft assignments, review and
 * correct each draft against its source excerpt, then confirm the batch. A
 * calendar (.ics) import records busy times for a 14-day planning window.
 * Saved data is reloaded from the server so the page reflects what persisted.
 * The planning assistant sits beside the calendar: drafts it creates appear
 * there for review, and assignments it parses join the review list.
 */
import React, { useEffect, useRef, useState } from "react";
import { api, json, requestJson } from "./api.js";
import AgentChat from "./AgentChat.jsx";
import ScheduleDraft from "./ScheduleDraft.jsx";

const localToday = new Date().toLocaleDateString("en-CA");

export default function App() {
  const [saved, setSaved] = useState({ tasks: [], busy: [] });
  const [drafts, setDrafts] = useState([]);
  const [mode, setMode] = useState("Paste text");
  const [input, setInput] = useState("");
  const [pdf, setPdf] = useState(null);
  const [ics, setIcs] = useState(null);
  const [tz, setTz] = useState(
    Intl.DateTimeFormat().resolvedOptions().timeZone || "America/New_York",
  );
  const [start, setStart] = useState(localToday);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const [working, setWorking] = useState(false);
  const [ready, setReady] = useState(false);
  const [workspaceRevision, setWorkspaceRevision] = useState(0);
  const [previousVersion, setPreviousVersion] = useState(null);
  const [restoredPlan, setRestoredPlan] = useState(null);
  // The latest validated draft produced by the assistant, shown for review.
  const [agentDraft, setAgentDraft] = useState(null);
  // An assistant request in flight; pauses edits that would make it stale.
  const [assistantBusy, setAssistantBusy] = useState(false);
  // Incremented by "Try again" to rerun the initial workspace load.
  const [loadAttempt, setLoadAttempt] = useState(0);
  const review = useRef(null);
  /** Reload saved tasks and busy times after a successful write. */
  async function refresh() {
    setRestoredPlan(null);
    setAgentDraft(null);
    setWorkspaceRevision((current) => current + 1);
    setSaved(await api("/workspace"));
  }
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
            setError(`Could not restore the approved plan. ${e.message}`);
          }
        }
        if (!active) return;
        setSaved(data);
        if (plan) {
          setRestoredPlan(plan);
          setPreviousVersion(plan.version_id);
          setStart(plan.start_date);
          setTz(plan.timezone);
        }
        setReady(true);
      },
      (e) => active && setError(e.message),
    );
    return () => {
      active = false;
    };
  }, [loadAttempt]);
  function retryLoad() {
    setError("");
    setLoadAttempt((n) => n + 1);
  }
  async function run(fn) {
    setWorking(true);
    setError("");
    setMessage("");
    try {
      await fn();
    } catch (e) {
      setError(e.message);
    } finally {
      setWorking(false);
    }
  }
  function edit(id, field, value) {
    setDrafts((ds) =>
      ds.map((d) => (d.id === id ? { ...d, [field]: value } : d)),
    );
  }
  async function parse() {
    const data = new FormData();
    if (pdf) data.append("file", pdf);
    const rows =
      mode === "Paste text"
        ? await api("/parse/text", json({ text: input }))
        : await api("/parse/pdf", { method: "POST", body: data });
    setDrafts((ds) => [...ds, ...rows]);
    setMessage(
      rows.length
        ? rows.length + " candidate(s) ready for review."
        : "No assignments identified. Add one manually in Review.",
    );
    requestAnimationFrame(() =>
      review.current?.scrollIntoView({ behavior: "smooth" }),
    );
  }
  async function confirm() {
    await api("/confirm", json({ timezone: tz, tasks: drafts }));
    await refresh();
    setDrafts([]);
    setMessage("Assignments confirmed and saved.");
  }
  async function calendar() {
    const data = new FormData();
    data.append("file", ics);
    data.append("timezone", tz);
    data.append("start", start);
    const result = await api("/calendar", { method: "POST", body: data });
    await refresh();
    setMessage(
      result.count + " busy interval(s) imported from " + result.source + ".",
    );
  }
  /** Record a new draft version in history and make it the replan baseline. */
  function showDraftVersion(version, entry) {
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
  }
  function showAgentPlan(preview) {
    showDraftVersion(preview.version_id, preview.history_entry);
    setAgentDraft(preview);
  }
  /** A draft made in the calendar panel replaces any assistant draft. */
  function showManualDraft(version, entry) {
    showDraftVersion(version, entry);
    setAgentDraft(null);
  }
  function stageCandidates(candidates) {
    setDrafts((ds) => [...ds, ...candidates]);
    setMessage(
      candidates.length + " candidate(s) from the assistant to review.",
    );
    requestAnimationFrame(() =>
      review.current?.scrollIntoView({ behavior: "smooth" }),
    );
  }
  function manual() {
    setDrafts((ds) => [
      ...ds,
      {
        id: crypto.randomUUID(),
        title: "",
        course: "",
        due: "",
        minutes: "",
        priority: "normal",
        source: "Manual entry",
        page: 1,
        excerpt: "",
        note: "",
      },
    ]);
  }
  function time(value) {
    try {
      return new Date(value).toLocaleString(undefined, {
        timeZone: tz,
        dateStyle: "medium",
        timeStyle: "short",
      });
    } catch {
      return value;
    }
  }
  return (
    <>
      <header>
        <span className="brand">Deadline Rescue</span>
        <span>Student workspace</span>
      </header>
      <main>
        <h1>Assignment intake</h1>
        <p className="intro">
          Bring in your coursework, check each deadline, and save it for
          scheduling.
        </p>
        <label className="zone">
          Workspace time zone
          <input
            required
            value={tz}
            list="zones"
            onChange={(e) => setTz(e.target.value)}
          />
        </label>
        <datalist id="zones">
          {(Intl.supportedValuesOf?.("timeZone") || []).map((z) => (
            <option key={z}>{z}</option>
          ))}
        </datalist>
        <div className="notice" role="status">
          {working ? "Working…" : message}
        </div>
        {error && (
          <div className="error" role="alert">
            {error}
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
        <fieldset disabled={working || assistantBusy || !ready}>
          <div className="columns">
            <section>
              <h2>Add assignments</h2>
              <div className="tabs">
                {["Paste text", "Upload PDF"].map((m) => (
                  <button
                    type="button"
                    key={m}
                    aria-pressed={mode === m}
                    onClick={() => setMode(m)}
                  >
                    {m}
                  </button>
                ))}
              </div>
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  run(parse);
                }}
              >
                {mode === "Paste text" ? (
                  <label>
                    Assignment instructions
                    <textarea
                      required
                      maxLength={80000}
                      value={input}
                      onChange={(e) => setInput(e.target.value)}
                      placeholder={
                        "COMS W4111\nProblem Set 3 due November 29, 2026 at 5:00 PM"
                      }
                    />
                  </label>
                ) : (
                  <label>
                    Selectable-text PDF · up to 5 MiB
                    <input
                      type="file"
                      accept=".pdf"
                      required
                      onChange={(e) => setPdf(e.target.files[0])}
                    />
                  </label>
                )}
                <button>Extract assignments</button>
              </form>
            </section>
            <section>
              <h2>Import busy times</h2>
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  run(calendar);
                }}
              >
                <label>
                  Calendar file (.ics)
                  <input
                    required
                    type="file"
                    accept=".ics"
                    onChange={(e) => setIcs(e.target.files[0])}
                  />
                </label>
                <label>
                  First day of the 14-day window
                  <input
                    required
                    type="date"
                    value={start}
                    onChange={(e) => setStart(e.target.value)}
                  />
                </label>
                <button>Import calendar</button>
              </form>
            </section>
          </div>
          <section ref={review}>
            <div className="row">
              <h2>Review assignments</h2>
              <button type="button" className="secondary" onClick={manual}>
                Add manually
              </button>
            </div>
            {!drafts.length && (
              <p>
                Extract assignments or add one manually to start your review.
              </p>
            )}
            <form
              onSubmit={(e) => {
                e.preventDefault();
                run(confirm);
              }}
            >
              {drafts.map((d, i) => (
                <article key={d.id}>
                  <div className="row">
                    <h3>Candidate {i + 1}</h3>
                    <button
                      type="button"
                      className="link"
                      onClick={() =>
                        setDrafts((ds) => ds.filter((v) => v.id !== d.id))
                      }
                    >
                      Discard
                    </button>
                  </div>
                  <div className="fields">
                    {[
                      ["title", "Assignment", "text"],
                      ["course", "Course", "text"],
                      ["due", "Deadline (local)", "datetime-local"],
                      ["minutes", "Remaining effort (minutes)", "number"],
                    ].map(([key, name, type]) => (
                      <label key={key}>
                        {name}
                        <input
                          type={type}
                          required
                          min={key === "minutes" ? 1 : undefined}
                          max={key === "minutes" ? 20160 : undefined}
                          maxLength={200}
                          value={d[key] ?? ""}
                          onChange={(e) => edit(d.id, key, e.target.value)}
                        />
                      </label>
                    ))}
                    <label>
                      Priority
                      <select
                        value={d.priority}
                        onChange={(e) => edit(d.id, "priority", e.target.value)}
                      >
                        {["low", "normal", "high"].map((p) => (
                          <option key={p}>{p}</option>
                        ))}
                      </select>
                    </label>
                  </div>
                  {d.note && (
                    <p>
                      {d.needs_date_review && !d.due && (
                        <strong>Deadline needs clarification. </strong>
                      )}
                      {d.note}
                    </p>
                  )}
                  {d.excerpt && (
                    <details open>
                      <summary>
                        {d.source}
                        {d.source.endsWith(".pdf") ? " · page " + d.page : ""}
                      </summary>
                      <blockquote>{d.excerpt}</blockquote>
                    </details>
                  )}
                </article>
              ))}
              {drafts.length > 0 && (
                <button>
                  Confirm and save {drafts.length} assignment
                  {drafts.length === 1 ? "" : "s"}
                </button>
              )}
            </form>
          </section>
        </fieldset>
        <section>
          <h2>
            Remaining-work checklist <small>{saved.tasks.length}</small>
          </h2>
          {saved.tasks.length === 0 ? (
            <p>No assignments saved yet.</p>
          ) : (
            saved.tasks.map((t) => (
              <article key={t.id}>
                <strong>{t.title}</strong>
                <p>
                  {t.course} · Due {time(t.due)} · {t.minutes} min remaining ·{" "}
                  {t.priority} priority
                </p>
                <p>
                  {t.completed_minutes ?? 0} of{" "}
                  {t.estimated_minutes ?? t.minutes} minutes completed
                </p>
                {t.minutes === 0 ? (
                  <strong>✓ Complete</strong>
                ) : (
                  <form
                    key={t.minutes}
                    onSubmit={(e) => {
                      e.preventDefault();
                      const form = e.currentTarget;
                      const minutes = Number(new FormData(form).get("minutes"));
                      const key = String(minutes);
                      if (form.dataset.amount !== key) {
                        form.dataset.entry = crypto.randomUUID();
                        form.dataset.amount = key;
                      }
                      run(async () => {
                        await api(
                          "/tasks/" + t.id + "/work",
                          json({ entry_id: form.dataset.entry, minutes }),
                        );
                        await refresh();
                        setMessage("Progress saved.");
                      });
                    }}
                  >
                    <label>
                      Minutes worked on {t.title}
                      <input
                        name="minutes"
                        required
                        type="number"
                        min="1"
                        max={t.minutes}
                        defaultValue={Math.min(30, t.minutes)}
                      />
                    </label>
                    <button disabled={working}>Log completed work</button>
                  </form>
                )}
                <details>
                  <summary>
                    {t.source}
                    {t.source.endsWith(".pdf") ? " · page " + t.page : ""}
                  </summary>
                  <blockquote>{t.excerpt}</blockquote>
                </details>
              </article>
            ))
          )}
        </section>
        <section>
          <h2>Plan history</h2>
          {saved.plans?.length ? (
            saved.plans.map((plan) => (
              <details key={plan.version}>
                <summary>
                  Version {String(plan.version).slice(0, 8)} ·{" "}
                  {time(plan.recorded)}
                </summary>
                <ol>
                  {plan.sessions.map((slot, i) => (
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
        <section>
          <h2>
            Saved busy times <small>{saved.busy.length}</small>
          </h2>
          {saved.busy.length === 0 ? (
            <p>No busy intervals saved yet.</p>
          ) : (
            <ul>
              {saved.busy.map((b) => (
                <li key={b.source + b.start}>
                  {time(b.start)} – {time(b.end)} · {b.source}
                </li>
              ))}
            </ul>
          )}
        </section>
        {ready && (
          <AgentChat
            startDate={start}
            timeZone={tz}
            disabled={working}
            onPlan={showAgentPlan}
            onCandidates={stageCandidates}
            onWorkspaceChange={refresh}
            onBusy={setAssistantBusy}
          />
        )}
        {ready && (saved.tasks.length > 0 || previousVersion) && (
          <ScheduleDraft
            key={`${workspaceRevision}:${start}:${tz}:${agentDraft?.version_id ?? ""}`}
            startDate={start}
            timeZone={tz}
            tasks={saved.tasks}
            disabled={working || assistantBusy}
            previousVersion={previousVersion}
            initialDraft={
              agentDraft?.start_date === start && agentDraft.timezone === tz
                ? agentDraft
                : null
            }
            restoredPlan={
              restoredPlan?.start_date === start && restoredPlan.timezone === tz
                ? restoredPlan
                : null
            }
            onDraftVersion={showManualDraft}
          />
        )}
      </main>
    </>
  );
}
