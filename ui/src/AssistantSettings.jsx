/**
 * Settings → Assistant: where a student adds their own model key.
 *
 * The key lives only in this browser (see `modelKey.js`) and is sent with
 * the student's own chat requests; the server never stores it. The key is
 * rendered only as the value of the password input, never in text, titles,
 * labels or messages. The section can be opened directly: when `focusNonce`
 * changes it scrolls into view and moves focus to its heading.
 */
import { useEffect, useId, useRef, useState } from "react";
import { testModelKey } from "./api.js";
import {
  forgetModelKey,
  isRemembered,
  loadModelKey,
  PROVIDERS,
  saveModelKey,
} from "./modelKey.js";

export const ASSISTANT_SECTION_ID = "assistant-settings";
const DEFAULT_PROVIDER = "gemini";

/** Plain-language results for each test outcome the server can report. */
const TEST_FALLBACK = {
  ok: "That key works.",
  rejected: "That key was rejected. Check it and try again.",
  rate_limited: "That key hit its rate limit. Try again in a minute.",
  unavailable: "The provider could not be reached. Try again soon.",
};

/**
 * @param {object} props
 * @param {number} [props.focusNonce] Changes when something asks to open
 *   this section; the heading then takes focus.
 */
export default function AssistantSettings({ focusNonce = 0 }) {
  const ids = useId();
  const heading = useRef(null);
  const [saved] = useState(loadModelKey);
  const [provider, setProvider] = useState(saved?.provider ?? DEFAULT_PROVIDER);
  const [model, setModel] = useState(
    saved?.model ?? PROVIDERS[DEFAULT_PROVIDER].defaultModel,
  );
  const [key, setKey] = useState(saved?.key ?? "");
  const [remember, setRemember] = useState(isRemembered);
  const [show, setShow] = useState(false);
  const [testing, setTesting] = useState(false);
  const [message, setMessage] = useState("");
  const [failed, setFailed] = useState(false);

  // The drawer moves focus to its own heading after mount, so wait a frame.
  useEffect(() => {
    if (!focusNonce) return;
    const frame = requestAnimationFrame(() => {
      heading.current?.scrollIntoView?.({ block: "start" });
      heading.current?.focus();
    });
    return () => cancelAnimationFrame(frame);
  }, [focusNonce]);

  function chooseProvider(next) {
    // Keep a model the student typed; swap only a default or empty one.
    const defaults = Object.values(PROVIDERS).map((p) => p.defaultModel);
    if (!model.trim() || defaults.includes(model))
      setModel(PROVIDERS[next].defaultModel);
    setProvider(next);
    setMessage("");
  }

  const ready = Boolean(key.trim() && model.trim());

  function save(event) {
    event.preventDefault();
    if (!ready) return;
    saveModelKey({ provider, model, key }, { remember });
    setFailed(false);
    setMessage(
      remember
        ? "Saved. It stays on this device until you forget it."
        : "Saved for this tab. It clears when you close the tab.",
    );
  }

  async function test() {
    setTesting(true);
    setMessage("Testing your key…");
    setFailed(false);
    try {
      const result = await testModelKey({
        provider,
        model: model.trim(),
        key: key.trim(),
      });
      setFailed(result.status !== "ok");
      setMessage(result.message || TEST_FALLBACK[result.status] || "");
    } catch (e) {
      setFailed(true);
      setMessage(e.message || "The key could not be tested. Try again.");
    } finally {
      setTesting(false);
    }
  }

  function forget() {
    forgetModelKey();
    setKey("");
    setRemember(false);
    setFailed(false);
    setMessage("Your key was removed from this browser.");
  }

  const info = PROVIDERS[provider];
  return (
    <section
      id={ASSISTANT_SECTION_ID}
      aria-labelledby={`${ids}-title`}
      className="panel"
    >
      <h2 id={`${ids}-title`} ref={heading} tabIndex={-1}>
        Assistant
      </h2>
      <p className="hint">
        The assistant needs your own key from Gemini or OpenRouter. Everything
        else works without one.
      </p>
      <form onSubmit={save} className="assistant-settings">
        <label>
          Provider
          <select
            value={provider}
            onChange={(e) => chooseProvider(e.target.value)}
          >
            {Object.entries(PROVIDERS).map(([id, p]) => (
              <option key={id} value={id}>
                {p.label}
              </option>
            ))}
          </select>
        </label>
        <p className="hint">
          <a href={info.keyUrl} target="_blank" rel="noopener noreferrer">
            Get a {providerName(provider)} key
          </a>
        </p>
        <div className="key-field">
          <label>
            Key
            <input
              type={show ? "text" : "password"}
              autoComplete="off"
              spellCheck={false}
              value={key}
              onChange={(e) => setKey(e.target.value)}
            />
          </label>
          <button
            type="button"
            className="secondary"
            aria-pressed={show}
            onClick={() => setShow((current) => !current)}
          >
            {show ? "Hide" : "Show"}
          </button>
        </div>
        <label>
          Model
          <input
            type="text"
            list={`${ids}-models`}
            autoComplete="off"
            spellCheck={false}
            value={model}
            onChange={(e) => setModel(e.target.value)}
          />
        </label>
        <datalist id={`${ids}-models`}>
          {info.models.map((name) => (
            <option key={name} value={name} />
          ))}
        </datalist>
        <label className="check">
          <input
            type="checkbox"
            checked={remember}
            onChange={(e) => setRemember(e.target.checked)}
          />
          Remember on this device
        </label>
        <p className="hint">
          Off by default: the key is cleared when the tab closes. Remembering
          keeps it in this browser’s storage, so don’t use it on a shared
          computer.
        </p>
        <div className="row">
          <button disabled={!ready}>Save</button>
          <button
            type="button"
            className="secondary"
            disabled={!ready || testing}
            onClick={test}
          >
            Test key
          </button>
          <button
            type="button"
            className="secondary"
            disabled={testing}
            onClick={forget}
          >
            Forget key
          </button>
        </div>
        <p
          role="status"
          aria-live="polite"
          className={failed ? "notice" : "hint"}
        >
          {message}
        </p>
      </form>
      <p className="hint">
        Your key stays in this browser and is sent only with your own chat
        requests; the server never stores it. Google’s unpaid tier may use
        prompts to improve its products, so don’t paste sensitive personal data.
      </p>
    </section>
  );
}

function providerName(provider) {
  return provider === "gemini" ? "Gemini" : "OpenRouter";
}
