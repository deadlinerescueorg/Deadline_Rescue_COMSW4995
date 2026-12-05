/**
 * Planning assistant: chat, proposals, and a visible action log.
 *
 * Students describe changes in plain language. The server-side agent calls
 * tools and returns one of four outcomes: a plan, a clarification question, a
 * blocker, or an answer. Changes to confirmed records come back as proposals
 * that only take effect when the student selects Apply. The assistant cannot
 * approve a plan; drafts it creates appear in the calendar for review.
 *
 * The server is the source of truth for proposals and the action log, so the
 * panel reloads both after settling a proposal or when a settle is rejected.
 *
 * Assistant replies are Markdown (lists, tables, emphasis) and are rendered
 * as such, without raw HTML or images. A failed model call is retried by the
 * server; the action log groups identical consecutive entries ("×3") and
 * never shows the model's id, so one slow provider does not fill the panel
 * with red lines.
 */
import { useEffect, useId, useRef, useState } from "react";
import Citations from "./Citations.jsx";
import { citationList } from "./citations.js";
import {
  json,
  modelHeaders,
  requestCalendar,
  requestJson,
  requestNoContent,
  saveCalendar,
} from "./api.js";
import { groupActions } from "./chatLog.js";
import { useModelKey } from "./modelKey.js";
import MessageBody from "./MessageBody.jsx";

/**
 * Add the browser language to a request's headers, so the server writes its
 * own fixed text (not-found replies, blockers, stale-proposal errors) in the
 * student's language.
 *
 * @param {RequestInit} [options]
 * @returns {RequestInit}
 */
function withLanguage(options = {}) {
  if (!navigator.language) return options;
  return {
    ...options,
    headers: { ...options.headers, "X-Chat-Language": navigator.language },
  };
}

export const AGENT = "/api/agent";
const OUTCOME_LABELS = {
  clarification: "Needs your answer",
  blocker: "Couldn’t finish",
};
const STATUS_LABELS = {
  ok: "Done",
  error: "Failed",
  flagged: "Flagged",
  applied: "Applied",
  dismissed: "Dismissed",
  rejected: "Rejected",
};
// Student-facing names for tool and log entries.
const ACTION_NAMES = {
  get_workspace: "Read your workspace",
  search_memory: "Searched saved assignments",
  parse_instructions: "Read pasted instructions",
  parse_attachment: "Read attached PDF",
  import_calendar_attachment: "Imported attached calendar",
  generate_plan: "Drafted a plan",
  replan: "Replanned",
  validate_plan: "Checked a plan",
  export_calendar: "Prepared calendar download",
  propose_progress: "Proposed logging progress",
  propose_task_update: "Proposed an assignment change",
  propose_constraints: "Proposed new limits",
  ask_student: "Asked you a question",
  log_progress: "Log progress",
  update_task: "Assignment change",
  set_constraints: "Limit change",
  untrusted_data: "Document instructions ignored",
  model: "Assistant",
};
/** Log entries whose name is a model id are shown under this label. */
const MODEL_LABEL = "Assistant";
/** `blocked_step` of a turn whose model key the provider refused. */
const KEY_REJECTED = "model:key_rejected";
const STATUS_NAMES = {
  feasible: "ready",
  optimal: "ready",
  triage: "ready, with some work getting less time",
};
/** Starters shown in an empty conversation; a tap puts one in the box. */
const STARTERS = [
  "Plan my week around what’s due.",
  "I finished an hour of my lab report.",
  "I lost Thursday evening to a club event.",
];

/** Keep only well-formed history entries so one bad item cannot crash the page. */
function messageList(items) {
  return (Array.isArray(items) ? items : [])
    .filter(
      (m) =>
        m &&
        (m.role === "user" || m.role === "assistant") &&
        typeof m.content === "string",
    )
    .map((m) => ({ ...m, citations: citationList(m.citations) }));
}

function actionList(items) {
  return (Array.isArray(items) ? items : []).filter(
    (a) => a && typeof a.summary === "string" && typeof a.name === "string",
  );
}

function proposalList(items) {
  return (Array.isArray(items) ? items : []).filter(
    (p) => p && typeof p.id === "string" && typeof p.summary === "string",
  );
}

/**
 * Accept only same-origin API paths as calendar downloads, so a reply cannot
 * point the download button at another site or a `javascript:` URL.
 *
 * @param {unknown} url Value of the turn's `download_url`.
 * @returns {string|null}
 */
function safeDownload(url) {
  return typeof url === "string" && url.startsWith("/api/") ? url : null;
}

function actionName(entry) {
  if (entry.kind === "model") return MODEL_LABEL;
  return ACTION_NAMES[entry.name] ?? entry.name;
}

function sentence(text) {
  const trimmed = text.trim();
  return /[.!?]$/.test(trimmed) ? trimmed : `${trimmed}.`;
}

/**
 * @param {object} props
 * @param {string} props.startDate First day of the planning window.
 * @param {string} props.timeZone IANA zone for the planning window.
 * @param {boolean} props.disabled Disable sending while another part of the
 *   page (intake, schedule) has a request in flight.
 * @param {(preview: object) => void} props.onPlan Show a new validated draft.
 * @param {(candidates: object[]) => void} props.onCandidates Stage parsed drafts.
 * @param {() => Promise<void>} props.onWorkspaceChange Reload saved inputs.
 * @param {(busy: boolean) => void} [props.onBusy] Report an in-flight request.
 * @param {{text: string, nonce: number}|null} [props.prefill] Text to place in
 *   the message box (for example from "Ask the assistant what to change").
 * @param {() => void} [props.onOpenAssistantSettings] Open Settings →
 *   Assistant, where the student adds their own model key.
 */
export default function AgentChat({
  startDate,
  timeZone,
  disabled,
  onPlan,
  onCandidates,
  onWorkspaceChange,
  onBusy = () => {},
  prefill = null,
  onOpenAssistantSettings = () => {},
}) {
  const titleId = useId();
  const [available, setAvailable] = useState(null);
  const modelKey = useModelKey();
  const [messages, setMessages] = useState([]);
  const [actions, setActions] = useState([]);
  const [proposals, setProposals] = useState([]);
  const [announcement, setAnnouncement] = useState("");
  const [text, setText] = useState("");
  const [file, setFile] = useState(null);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const fileInput = useRef(null);
  const messageBox = useRef(null);
  const transcript = useRef(null);
  // Message count at the last scroll, so only new messages move the view.
  const shownCount = useRef(0);
  const hintId = useId();

  useEffect(() => {
    let active = true;
    requestJson(`${AGENT}/history`).then(
      (history) => {
        if (!active) return;
        setMessages(messageList(history?.messages));
        setActions(actionList(history?.actions));
        setProposals(proposalList(history?.proposals));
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

  // Keep the newest message in view by scrolling the transcript list itself.
  // scrollIntoView would also scroll the window and yank the page down to the
  // chat on load and after every reply. Nothing happens on mount or when the
  // count shrinks (cleared conversation).
  useEffect(() => {
    const list = transcript.current;
    if (list && messages.length > shownCount.current)
      list.scrollTop = list.scrollHeight;
    shownCount.current = messages.length;
  }, [messages.length]);

  // Put a suggested question in the box (once per request), without sending.
  const [seenPrefill, setSeenPrefill] = useState(null);
  if (prefill?.text && prefill !== seenPrefill) {
    setSeenPrefill(prefill);
    setText(prefill.text);
  }
  useEffect(() => {
    if (prefill?.text) messageBox.current?.focus();
  }, [prefill]);

  if (available === false) return null;

  async function guarded(task) {
    if (pending) return;
    setPending(true);
    onBusy(true);
    setError("");
    try {
      await task();
    } catch (e) {
      setError(e.message || "The assistant request failed. Try again.");
    } finally {
      setPending(false);
      onBusy(false);
      // Return keyboard focus to the message box after every request.
      messageBox.current?.focus();
    }
  }

  async function reloadHistory() {
    const history = await requestJson(`${AGENT}/history`);
    setActions(actionList(history?.actions));
    setProposals(proposalList(history?.proposals));
  }

  /** Reload pending proposals after a turn, saying so if the reload failed. */
  async function reloadProposals() {
    try {
      await reloadHistory();
    } catch {
      setError(
        "The proposal list could not refresh. Reload the page to see which proposals are still pending.",
      );
    }
  }

  /** Reload saved inputs, saying so if the change succeeded but reload failed. */
  async function refreshWorkspace() {
    try {
      await onWorkspaceChange();
      return true;
    } catch {
      setError(
        "The change was saved, but the page could not reload. Refresh to see it.",
      );
      return false;
    }
  }

  function addAssistant(message) {
    setMessages((current) => [...current, { role: "assistant", ...message }]);
    setAnnouncement(message.content);
  }

  /**
   * Send the typed message. It appears in the transcript at once, marked as
   * sending; if the request fails it is taken back out and the text returns
   * to the message box so nothing the student wrote is lost.
   */
  function send(event) {
    event.preventDefault();
    const message = text.trim();
    if (!message || pending || !modelKey) return;
    const sent = { role: "user", content: message, pending: true };
    setMessages((current) => [...current, sent]);
    setText("");
    return guarded(async () => {
      const body = new FormData();
      body.append("message", message);
      body.append("start_date", startDate);
      body.append("timezone", timeZone);
      if (file) body.append("file", file);
      let turn;
      try {
        turn = await requestJson(`${AGENT}/chat`, {
          method: "POST",
          body,
          // The browser language lets the server write its own fixed text
          // (not-found replies, blockers) in the student's language.
          headers: {
            ...modelHeaders(modelKey),
            ...(navigator.language && {
              "X-Chat-Language": navigator.language,
            }),
          },
        });
      } catch (e) {
        setMessages((current) => current.filter((m) => m !== sent));
        setText(message);
        throw e;
      }
      setFile(null);
      if (fileInput.current) fileInput.current.value = "";
      setMessages((current) =>
        current.map((m) =>
          m === sent ? { role: "user", content: message } : m,
        ),
      );
      addAssistant({
        content: String(turn.reply ?? ""),
        outcome: turn.outcome,
        explanation: turn.explanation,
        citations: citationList(turn.citations),
        download: safeDownload(turn.download_url),
        blockedStep: turn.blocked_step,
      });
      const turnActions = actionList(turn.actions);
      setActions((current) => [...current, ...turnActions]);
      setProposals((current) => [...current, ...proposalList(turn.proposals)]);
      if (turn.candidates?.length) onCandidates(turn.candidates);
      const imported = turnActions.some(
        (a) => a.name === "import_calendar_attachment" && a.status === "ok",
      );
      const refreshed = !imported || (await refreshWorkspace());
      if (refreshed && turn.plan?.version_id) onPlan(turn.plan);
      // A new proposal can supersede one from an earlier turn; the server's
      // pending list is then the only accurate one. This runs last so that a
      // failed reload cannot discard the turn's draft or candidates.
      const superseded = turnActions.some(
        (a) => a.kind === "proposal" && a.status === "dismissed",
      );
      if (superseded) await reloadProposals();
    });
  }

  function settle(proposal, decision) {
    return guarded(async () => {
      const path = `${AGENT}/proposals/${encodeURIComponent(proposal.id)}`;
      let result;
      try {
        result =
          decision === "apply"
            ? await requestJson(
                `${path}/apply`,
                withLanguage(
                  json({ start_date: startDate, timezone: timeZone }),
                ),
              )
            : {
                proposal: await requestJson(
                  `${path}/dismiss`,
                  withLanguage(json({})),
                ),
              };
      } catch (e) {
        // Settled elsewhere or no longer applicable: show the server's state.
        if (e.status === 404 || e.status === 409) await reloadHistory();
        throw e;
      }
      await reloadHistory();
      if (decision !== "apply") return;
      if (!(await refreshWorkspace())) return;
      const status = result.plan?.result?.status;
      let note = `Applied: ${sentence(proposal.summary)}`;
      if (result.plan_error)
        note += ` The plan was not updated: ${sentence(result.plan_error)}`;
      else if (status)
        note += ` The plan is ${STATUS_NAMES[status] ?? status}.`;
      addAssistant({ content: note, explanation: result.explanation });
      if (result.plan?.version_id) onPlan(result.plan);
    });
  }

  function download(url) {
    return guarded(async () => saveCalendar(await requestCalendar(url)));
  }

  function forget() {
    const confirmed = window.confirm(
      "Clear the conversation? This deletes the chat, the action log, pending " +
        "proposals and what the assistant remembers. Your assignments and " +
        "plans are not affected.",
    );
    if (!confirmed) return;
    return guarded(async () => {
      await requestNoContent(`${AGENT}/history`, { method: "DELETE" });
      setMessages([]);
      setActions([]);
      setProposals([]);
      setAnnouncement("");
    });
  }

  const unavailable = disabled || available !== true;
  const locked = unavailable || pending;
  // Open the log by itself only when a document tried to give instructions.
  const attention = actions.some((a) => a.status === "flagged");
  return (
    <section aria-labelledby={titleId} className="assistant panel">
      <h2 id={titleId}>Planning assistant</h2>
      <p className="hint">
        Tell it what changed, like “I lost Thursday evening” or “I finished an
        hour of the lab report.” It suggests changes; nothing happens until you
        apply or approve it.
      </p>
      {!modelKey && available === true && (
        <div className="key-prompt">
          <p>Add your own Gemini or OpenRouter key to use the assistant.</p>
          <p className="hint">Everything else on the page works without one.</p>
          <button type="button" onClick={onOpenAssistantSettings}>
            Add a key
          </button>
        </div>
      )}
      {messages.length === 0 && modelKey && available === true && (
        <div className="starters">
          <p className="hint">Try one of these:</p>
          <div className="chips">
            {STARTERS.map((starter) => (
              <button
                type="button"
                key={starter}
                disabled={locked}
                onClick={() => {
                  setText(starter);
                  messageBox.current?.focus();
                }}
              >
                {starter}
              </button>
            ))}
          </div>
        </div>
      )}
      <ol className="transcript" aria-label="Conversation" ref={transcript}>
        {messages.map((m, i) => (
          <li
            key={i}
            className={`message ${m.role}${m.pending ? " pending" : ""}`}
          >
            <strong>{m.role === "user" ? "You" : "Assistant"}</strong>
            {m.pending && <small className="sending"> · Sending…</small>}
            {OUTCOME_LABELS[m.outcome] && (
              <span className={`badge ${m.outcome}`}>
                {OUTCOME_LABELS[m.outcome]}
              </span>
            )}
            {m.role === "assistant" ? (
              <MessageBody text={m.content} />
            ) : (
              <p>{m.content}</p>
            )}
            {m.explanation && <p className="explanation">{m.explanation}</p>}
            <Citations citations={m.citations} />
            {m.blockedStep === KEY_REJECTED && (
              <button
                type="button"
                className="link"
                onClick={onOpenAssistantSettings}
              >
                Open Settings
              </button>
            )}
            {m.download && (
              <button
                type="button"
                className="link"
                disabled={locked}
                onClick={() => download(m.download)}
              >
                Download your calendar
              </button>
            )}
          </li>
        ))}
      </ol>
      {/* Only new replies are announced, not the restored history. */}
      <p className="visually-hidden" aria-live="polite">
        {announcement}
      </p>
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
      <p role="status" className="status-line">
        {pending && (
          <span className="thinking">
            <i aria-hidden="true" />
            <i aria-hidden="true" />
            <i aria-hidden="true" /> Assistant is working…
          </span>
        )}
      </p>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      {modelKey && (
        <form onSubmit={send} className="composer">
          <label>
            Message
            <textarea
              ref={messageBox}
              required
              maxLength={4000}
              value={text}
              // Read-only rather than disabled keeps keyboard focus in place.
              readOnly={pending}
              aria-busy={pending}
              aria-describedby={hintId}
              disabled={unavailable}
              onChange={(e) => setText(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) send(e);
              }}
              placeholder="I lost Thursday evening to a club event. Replan my week."
            />
          </label>
          <div className="attach">
            <label>
              {file ? `Attached: ${file.name}` : "Attach a PDF or .ics"}
              <span className="visually-hidden">
                {" "}
                (optional syllabus PDF or calendar)
              </span>
              <input
                ref={fileInput}
                type="file"
                accept=".pdf,.ics"
                disabled={locked}
                onChange={(e) => setFile(e.target.files[0] ?? null)}
              />
            </label>
            <button disabled={locked || !text.trim()}>Send</button>
          </div>
          <p id={hintId} className="hint">
            Ctrl+Enter (⌘+Enter on a Mac) sends.
          </p>
        </form>
      )}
      <div className="chat-footer">
        <details className="action-log" open={attention || undefined}>
          <summary>Action log ({actions.length})</summary>
          {actions.length === 0 ? (
            <p>No assistant actions yet.</p>
          ) : (
            <ol>
              {groupActions(actions).map(({ entry: a, count }, i) => (
                <li
                  key={i}
                  className={`action kind-${a.kind} status-${a.status}`}
                >
                  <strong>{STATUS_LABELS[a.status] ?? a.status}</strong>:{" "}
                  {actionName(a)}. {a.summary}
                  {count > 1 && <span className="hint"> (×{count})</span>}
                </li>
              ))}
            </ol>
          )}
        </details>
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
    </section>
  );
}
