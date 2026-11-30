/**
 * Planning assistant: chat, proposals, and a visible action log.
 *
 * Students describe changes in plain language. The server-side agent calls
 * tools and returns one of four outcomes: a plan, a clarification question, a
 * blocker, or an answer. Changes to confirmed records come back as proposals
 * that only take effect when the student selects Apply. The assistant cannot
 * approve a plan; drafts it creates appear in the calendar for review.
 */
import React, { useEffect, useId, useRef, useState } from "react";
import { json, requestJson } from "./api.js";

export const AGENT = "/api/agent";
const OUTCOME_LABELS = {
  clarification: "Needs your answer",
  blocker: "Blocked",
};
const STATUS_LABELS = {
  ok: "Done",
  error: "Failed",
  flagged: "Flagged",
  applied: "Applied",
  dismissed: "Dismissed",
  rejected: "Rejected",
};

/**
 * @param {object} props
 * @param {string} props.startDate First day of the planning window.
 * @param {string} props.timeZone IANA zone for the planning window.
 * @param {boolean} props.disabled Disable sending while the page is busy.
 * @param {(preview: object) => void} props.onPlan Show a new validated draft.
 * @param {(candidates: object[]) => void} props.onCandidates Stage parsed drafts.
 * @param {() => Promise<void>} props.onWorkspaceChange Reload saved inputs.
 */
export default function AgentChat({
  startDate,
  timeZone,
  disabled,
  onPlan,
  onCandidates,
  onWorkspaceChange,
}) {
  const titleId = useId();
  const [available, setAvailable] = useState(null);
  const [configured, setConfigured] = useState(true);
  const [messages, setMessages] = useState([]);
  const [actions, setActions] = useState([]);
  const [proposals, setProposals] = useState([]);
  const [text, setText] = useState("");
  const [file, setFile] = useState(null);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const fileInput = useRef(null);

  useEffect(() => {
    let active = true;
    requestJson(`${AGENT}/history`).then(
      (history) => {
        if (!active) return;
        // Tolerate partial bodies so one bad reply cannot break the page.
        setMessages(Array.isArray(history.messages) ? history.messages : []);
        setActions(Array.isArray(history.actions) ? history.actions : []);
        setProposals(Array.isArray(history.proposals) ? history.proposals : []);
        setConfigured(history.configured !== false);
        setAvailable(true);
      },
      (e) => {
        if (!active) return;
        // Servers without the agent (intake or scheduling alone) answer 404.
        if (e.status === 404) return setAvailable(false);
        setAvailable(true);
        setError(`Could not load the conversation. ${e.message}`);
      },
    );
    return () => {
      active = false;
    };
  }, []);

  if (available === false) return null;

  async function guarded(task) {
    if (pending) return;
    setPending(true);
    setError("");
    try {
      await task();
    } catch (e) {
      setError(e.message || "The assistant request failed. Try again.");
    } finally {
      setPending(false);
    }
  }

  function send(event) {
    event.preventDefault();
    const message = text.trim();
    if (!message) return;
    return guarded(async () => {
      const body = new FormData();
      body.append("message", message);
      body.append("start_date", startDate);
      body.append("timezone", timeZone);
      if (file) body.append("file", file);
      const turn = await requestJson(`${AGENT}/chat`, {
        method: "POST",
        body,
      });
      setText("");
      setFile(null);
      if (fileInput.current) fileInput.current.value = "";
      setMessages((current) => [
        ...current,
        { role: "user", content: message },
        {
          role: "assistant",
          content: turn.reply,
          outcome: turn.outcome,
          explanation: turn.explanation,
          download: turn.download_url,
        },
      ]);
      setActions((current) => [...current, ...turn.actions]);
      setProposals((current) => [...current, ...turn.proposals]);
      if (turn.candidates.length) onCandidates(turn.candidates);
      const imported = turn.actions.some(
        (a) => a.name === "import_calendar_attachment" && a.status === "ok",
      );
      if (imported) await onWorkspaceChange();
      if (turn.plan?.version_id) onPlan(turn.plan);
    });
  }

  function settle(proposal, decision) {
    return guarded(async () => {
      const path = `${AGENT}/proposals/${encodeURIComponent(proposal.id)}`;
      const result =
        decision === "apply"
          ? await requestJson(
              `${path}/apply`,
              json({ start_date: startDate, timezone: timeZone }),
            )
          : { proposal: await requestJson(`${path}/dismiss`, json({})) };
      setProposals((current) => current.filter((p) => p.id !== proposal.id));
      setActions((current) => [
        ...current,
        {
          kind: "proposal",
          name: proposal.kind,
          status: decision === "apply" ? "applied" : "dismissed",
          summary: proposal.summary,
          created: new Date().toISOString(),
        },
      ]);
      if (decision !== "apply") return;
      await onWorkspaceChange();
      const status = result.plan?.result?.status;
      let note = `Applied: ${proposal.summary}`;
      if (result.plan_error)
        note += ` The plan was not updated: ${result.plan_error}`;
      else if (status) note += ` Replanning result: ${status}.`;
      setMessages((current) => [
        ...current,
        { role: "assistant", content: note, explanation: result.explanation },
      ]);
      if (result.plan?.version_id) onPlan(result.plan);
    });
  }

  function forget() {
    return guarded(async () => {
      const response = await fetch(`${AGENT}/history`, { method: "DELETE" });
      if (!response.ok) throw Error("Could not clear the conversation.");
      setMessages([]);
      setActions([]);
      setProposals([]);
    });
  }

  const locked = disabled || pending || available !== true;
  return (
    <section aria-labelledby={titleId} className="assistant">
      <div className="row">
        <h2 id={titleId}>Planning assistant</h2>
        {messages.length > 0 && (
          <button
            type="button"
            className="link"
            disabled={locked}
            onClick={forget}
          >
            Clear conversation
          </button>
        )}
      </div>
      <p>
        Tell the assistant what changed, for example “I lost Thursday evening”
        or “I finished an hour of the lab report”. It drafts plans and proposes
        changes; you review, apply and approve them.
      </p>
      {!configured && (
        <p className="notice">
          The assistant is not configured on this server. Everything else on the
          page still works.
        </p>
      )}
      <ol className="transcript" aria-label="Conversation" aria-live="polite">
        {messages.map((m, i) => (
          <li key={i} className={`message ${m.role}`}>
            <strong>{m.role === "user" ? "You" : "Assistant"}</strong>
            {OUTCOME_LABELS[m.outcome] && (
              <span className={`badge ${m.outcome}`}>
                {OUTCOME_LABELS[m.outcome]}
              </span>
            )}
            <p>{m.content}</p>
            {m.explanation && <p className="explanation">{m.explanation}</p>}
            {m.download && (
              <a href={m.download} download="deadline-rescue.ics">
                Download approved calendar
              </a>
            )}
          </li>
        ))}
      </ol>
      {proposals.length > 0 && (
        <ul className="proposals" aria-label="Proposed changes">
          {proposals.map((p) => (
            <li key={p.id}>
              <span>{p.summary}</span>
              <div className="row">
                <button
                  type="button"
                  disabled={locked}
                  onClick={() => settle(p, "apply")}
                >
                  Apply
                </button>
                <button
                  type="button"
                  className="secondary"
                  disabled={locked}
                  onClick={() => settle(p, "dismiss")}
                >
                  Dismiss
                </button>
              </div>
            </li>
          ))}
        </ul>
      )}
      {pending && <p role="status">Assistant is working…</p>}
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      <form onSubmit={send}>
        <label>
          Message
          <textarea
            required
            maxLength={4000}
            value={text}
            disabled={locked}
            onChange={(e) => setText(e.target.value)}
            placeholder="I lost Thursday evening to a club event. Replan my week."
          />
        </label>
        <label>
          Attach a syllabus PDF or calendar (.ics) · optional
          <input
            ref={fileInput}
            type="file"
            accept=".pdf,.ics"
            disabled={locked}
            onChange={(e) => setFile(e.target.files[0] ?? null)}
          />
        </label>
        <button disabled={locked || !text.trim()}>Send</button>
      </form>
      <details className="action-log">
        <summary>Action log ({actions.length})</summary>
        {actions.length === 0 ? (
          <p>No assistant actions yet.</p>
        ) : (
          <ol>
            {actions.map((a, i) => (
              <li key={i} className={`action ${a.kind} ${a.status}`}>
                <strong>{STATUS_LABELS[a.status] ?? a.status}</strong> ·{" "}
                {a.name} — {a.summary}
              </li>
            ))}
          </ol>
        )}
      </details>
    </section>
  );
}
