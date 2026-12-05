// @vitest-environment jsdom
/** Tests for bring-your-own-key: Settings → Assistant and the chat prompt. */
import {
  cleanup,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import AgentChat from "./AgentChat.jsx";
import App from "./App.jsx";
import AssistantSettings from "./AssistantSettings.jsx";
import { requestLanguage } from "./i18n/language.js";
import { loadModelKey, STORAGE_KEY } from "./modelKey.js";

const SENTINEL = "SENTINEL-ui-key-0000";
const TEST_URL = "/api/agent/key/test";
const HISTORY = { messages: [], actions: [], proposals: [] };

function reply(status, body, headers = {}) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json", ...headers },
  });
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  sessionStorage.clear();
  localStorage.clear();
});

/** Stub fetch: history, key test (queued answers), chat (queued turns). */
function serve({ tests = [], chats = [] } = {}) {
  const mock = vi.fn((path, options) => {
    if (path === "/api/intake/workspace")
      return Promise.resolve(reply(200, { tasks: [], busy: [], plans: [] }));
    if (path === "/api/scheduling/versions/latest-approved")
      return Promise.resolve(reply(200, { plan: null }));
    if (path === "/api/agent/history")
      return Promise.resolve(reply(200, HISTORY));
    if (path === TEST_URL) return Promise.resolve(tests.shift());
    if (path === "/api/agent/chat") return Promise.resolve(chats.shift());
    throw Error(`Unexpected request ${path} ${options?.method}`);
  });
  vi.stubGlobal("fetch", mock);
  return mock;
}

/**
 * The page markup with the key input's value removed: the key may be the
 * value of that one input and must appear nowhere else.
 */
function markupWithoutKeyInput() {
  const copy = document.body.cloneNode(true);
  for (const input of copy.querySelectorAll("input[type=password]"))
    input.removeAttribute("value");
  return copy.innerHTML;
}

const posts = (mock, path) => mock.mock.calls.filter(([p]) => p === path);

async function fillKey() {
  await userEvent.type(screen.getByLabelText("Key"), SENTINEL);
}

describe("Settings → Assistant", () => {
  it("offers only the two providers with their default models", async () => {
    render(<AssistantSettings />);
    const select = screen.getByLabelText("Provider");
    expect([...select.options].map((o) => o.value)).toEqual([
      "gemini",
      "openrouter",
    ]);
    expect(screen.getByLabelText("Model").value).toBe("gemini-3-flash-preview");
    await userEvent.selectOptions(select, "openrouter");
    expect(screen.getByLabelText("Model").value).toBe(
      "nvidia/nemotron-3-ultra-550b-a55b:free",
    );
    expect(
      screen
        .getByRole("link", { name: /Get a OpenRouter key/ })
        .getAttribute("href"),
    ).toBe("https://openrouter.ai/keys");
    // A custom model survives a provider switch.
    await userEvent.clear(screen.getByLabelText("Model"));
    await userEvent.type(screen.getByLabelText("Model"), "my/model");
    await userEvent.selectOptions(select, "gemini");
    expect(screen.getByLabelText("Model").value).toBe("my/model");
  });

  it("hides the key until asked and saves to this tab only", async () => {
    render(<AssistantSettings />);
    await fillKey();
    const input = screen.getByLabelText("Key");
    expect(input.type).toBe("password");
    expect(input.autocomplete).toBe("off");
    await userEvent.click(screen.getByRole("button", { name: "Show" }));
    expect(input.type).toBe("text");
    expect(
      screen.getByRole("button", { name: "Hide" }).getAttribute("aria-pressed"),
    ).toBe("true");
    await userEvent.click(screen.getByRole("button", { name: "Hide" }));
    expect(input.type).toBe("password");

    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(loadModelKey()).toEqual({
      provider: "gemini",
      model: "gemini-3-flash-preview",
      key: SENTINEL,
    });
    expect(localStorage.getItem(STORAGE_KEY)).toBeNull();
    expect(markupWithoutKeyInput()).not.toContain(SENTINEL);
  });

  it("remembers on this device when asked, and forgets everywhere", async () => {
    render(<AssistantSettings />);
    await fillKey();
    await userEvent.click(screen.getByLabelText("Remember on this device"));
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(localStorage.getItem(STORAGE_KEY)).toContain(SENTINEL);
    expect(sessionStorage.getItem(STORAGE_KEY)).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Forget key" }));
    expect(loadModelKey()).toBeNull();
    expect(screen.getByLabelText("Key").value).toBe("");
  });

  it.each([
    ["ok", "That key works."],
    ["rejected", "Your Gemini key was rejected."],
    ["rate_limited", "Your key hit its rate limit; try again in a minute."],
  ])("shows the %s test result", async (status, message) => {
    const mock = serve({ tests: [reply(200, { status, message })] });
    render(<AssistantSettings />);
    await fillKey();
    await userEvent.click(screen.getByRole("button", { name: "Test key" }));
    const live = await screen.findByText(message);
    expect(live.closest("[aria-live]")).toBe(live);
    const [[path, options]] = posts(mock, TEST_URL);
    expect(path).toBe(TEST_URL);
    expect(options.method).toBe("POST");
    expect(options.body).toBeUndefined();
    expect(options.headers).toEqual({
      "X-Requested-With": "deadline-rescue",
      "X-Model-Provider": "gemini",
      "X-Model-Name": "gemini-3-flash-preview",
      "X-Model-Key": SENTINEL,
      "X-Chat-Language": requestLanguage(),
    });
    expect(markupWithoutKeyInput()).not.toContain(SENTINEL);
  });

  it("shows the server's detail when testing is refused", async () => {
    serve({
      tests: [
        reply(
          429,
          { detail: "Too many tests. Wait a moment." },
          { "Retry-After": "30" },
        ),
      ],
    });
    render(<AssistantSettings />);
    await fillKey();
    await userEvent.click(screen.getByRole("button", { name: "Test key" }));
    expect(
      await screen.findByText("Too many tests. Wait a moment."),
    ).toBeTruthy();
  });
});

describe("assistant chat key", () => {
  function renderChat(props = {}) {
    render(
      <AgentChat
        startDate="2026-11-25"
        timeZone="America/New_York"
        disabled={false}
        onPlan={vi.fn()}
        onCandidates={vi.fn()}
        onWorkspaceChange={vi.fn()}
        {...props}
      />,
    );
  }

  it("asks for a key instead of showing the composer", async () => {
    const mock = serve();
    const onOpen = vi.fn();
    renderChat({ onOpenAssistantSettings: onOpen });
    expect(
      await screen.findByText(/Add your own Gemini or OpenRouter key/),
    ).toBeTruthy();
    expect(screen.queryByRole("textbox", { name: "Message" })).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Add a key" }));
    expect(onOpen).toHaveBeenCalledTimes(1);
    expect(posts(mock, "/api/agent/chat")).toHaveLength(0);
  });

  it("opens the Assistant section of Settings from the prompt", async () => {
    serve();
    render(<App />);
    await userEvent.click(
      await screen.findByRole("button", { name: "Add a key" }),
    );
    const heading = await screen.findByRole("heading", {
      name: "Assistant",
      level: 2,
      hidden: false,
    });
    expect(heading.closest("[role=dialog]")).toBeTruthy();
    await waitFor(() => expect(document.activeElement).toBe(heading));
  });

  it("sends the key headers with a chat and keeps the key out of the page", async () => {
    sessionStorage.setItem(
      STORAGE_KEY,
      JSON.stringify({
        provider: "openrouter",
        model: "qwen/qwen3-coder:free",
        key: SENTINEL,
      }),
    );
    const mock = serve({
      chats: [
        reply(200, {
          turn: "t",
          outcome: "blocker",
          reply: "Your Gemini key was rejected — check it in Settings.",
          blocked_step: "model:key_rejected",
          actions: [],
          proposals: [],
          candidates: [],
        }),
      ],
    });
    const onOpen = vi.fn();
    renderChat({ onOpenAssistantSettings: onOpen });
    const box = await screen.findByRole("textbox", { name: "Message" });
    await waitFor(() => expect(box.disabled).toBe(false));
    await userEvent.type(box, "hello");
    await userEvent.click(screen.getByRole("button", { name: "Send" }));
    await within(screen.getByRole("list", { name: "Conversation" })).findByText(
      /key was rejected/,
    );
    const [[url, options]] = posts(mock, "/api/agent/chat");
    expect(url).not.toContain(SENTINEL);
    expect([...options.body.values()].join()).not.toContain(SENTINEL);
    expect(options.headers).toEqual({
      "X-Requested-With": "deadline-rescue",
      "X-Model-Provider": "openrouter",
      "X-Model-Name": "qwen/qwen3-coder:free",
      "X-Model-Key": SENTINEL,
      "X-Chat-Language": requestLanguage(),
    });
    await userEvent.click(
      screen.getByRole("button", { name: "Open Settings" }),
    );
    expect(onOpen).toHaveBeenCalledTimes(1);
    expect(markupWithoutKeyInput()).not.toContain(SENTINEL);
  });
});
