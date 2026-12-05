// @vitest-environment jsdom
/** Component tests for the "Draft an email asking for more time" dialog. */
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { EXTENSION_DRAFT, mailtoHref, SEND_NOTE } from "./emailDraft.js";
import Checklist from "./Checklist.jsx";
import ExtensionEmailButton from "./ExtensionEmail.jsx";
import InfeasibleHelp from "./InfeasibleHelp.jsx";
import { saveModelKey } from "./modelKey.js";

const DRAFT = {
  subject: "Request for an extension: Quiz (CHEM 101)",
  body: "Dear [Instructor name],\n\nI am writing about Quiz & more.\n\nThank you,\n[Your name]",
  source: "template",
  reason: "no_key",
  new_deadline: "Thu, Nov 26, 2026 at 10:30 AM EST",
};

function reply(status, body) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function stub(...responses) {
  const fetchMock = vi.fn(() => {
    const next = responses.length > 1 ? responses.shift() : responses[0];
    return Promise.resolve(next.clone());
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function renderButton(props = {}) {
  render(
    <>
      <button type="button">Elsewhere</button>
      <ExtensionEmailButton
        taskId="quiz-1"
        versionId="v1"
        startDate="2026-11-25"
        timeZone="America/New_York"
        {...props}
      />
    </>,
  );
  return screen.getByRole("button", {
    name: "Draft an email asking for more time",
  });
}

async function open(user) {
  await user.click(renderButton());
  return screen.findByRole("dialog", { name: "Ask for more time" });
}

beforeEach(() => {
  sessionStorage.clear();
  localStorage.clear();
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("ExtensionEmailButton", () => {
  it("sends only identifiers, with the CSRF header and no key when none is saved", async () => {
    const fetchMock = stub(reply(200, DRAFT));
    await open(userEvent.setup());
    const [path, options] = fetchMock.mock.calls[0];
    expect(path).toBe(EXTENSION_DRAFT);
    expect(JSON.parse(options.body)).toEqual({
      task_id: "quiz-1",
      version_id: "v1",
      start_date: "2026-11-25",
      timezone: "America/New_York",
    });
    expect(options.headers["X-Requested-With"]).toBe("deadline-rescue");
    expect(options.headers["X-Model-Key"]).toBeUndefined();
  });

  it("sends the saved key in headers only", async () => {
    saveModelKey({
      provider: "gemini",
      model: "gemini-3-flash-preview",
      key: "SENTINEL-ui-key-0000",
    });
    const fetchMock = stub(reply(200, { ...DRAFT, source: "assistant" }));
    await open(userEvent.setup());
    const [, options] = fetchMock.mock.calls[0];
    expect(options.headers["X-Model-Key"]).toBe("SENTINEL-ui-key-0000");
    expect(options.body).not.toContain("SENTINEL");
  });

  it("shows an editable subject and body and says the student sends it", async () => {
    stub(reply(200, DRAFT));
    const user = userEvent.setup();
    const dialog = await open(user);
    expect(dialog.getAttribute("aria-modal")).toBe("true");
    expect(dialog.textContent).toContain(SEND_NOTE);
    const subject = await screen.findByRole("textbox", { name: "Subject" });
    const email = screen.getByRole("textbox", { name: "Email" });
    expect(subject.value).toBe(DRAFT.subject);
    expect(email.value).toBe(DRAFT.body);
    await user.clear(subject);
    await user.type(subject, "Extension?");
    expect(subject.value).toBe("Extension?");
    expect(dialog.textContent).toContain("Add your own key in Settings");
  });

  it("copies the edited email", async () => {
    stub(reply(200, DRAFT));
    const user = userEvent.setup();
    await open(user);
    const writeText = vi
      .spyOn(navigator.clipboard, "writeText")
      .mockResolvedValue(undefined);
    const subject = await screen.findByRole("textbox", { name: "Subject" });
    await user.clear(subject);
    await user.type(subject, "Extension?");
    await user.click(screen.getByRole("button", { name: "Copy" }));
    expect(writeText).toHaveBeenCalledWith(
      `Subject: Extension?\n\n${DRAFT.body}`,
    );
    expect(await screen.findByText(/^Copied\./)).toBeTruthy();
  });

  it("says so when copying is not allowed", async () => {
    stub(reply(200, DRAFT));
    const user = userEvent.setup();
    await open(user);
    vi.spyOn(navigator.clipboard, "writeText").mockRejectedValue(Error("no"));
    await screen.findByRole("textbox", { name: "Email" });
    await user.click(screen.getByRole("button", { name: "Copy" }));
    expect(await screen.findByText(/Couldn’t copy automatically/)).toBeTruthy();
  });

  it("links to the student's email app with the edited text", async () => {
    stub(reply(200, DRAFT));
    const user = userEvent.setup();
    await open(user);
    const link = await screen.findByRole("link", {
      name: "Open in email app",
    });
    expect(link.getAttribute("href")).toBe(
      mailtoHref(DRAFT.subject, DRAFT.body),
    );
    expect(link.getAttribute("href")).toMatch(/^mailto:\?subject=/);
    expect(link.getAttribute("href")).toContain("%26"); // "&" is encoded
    expect(link.getAttribute("href")).toContain("%0D%0A"); // CRLF newlines
    const email = screen.getByRole("textbox", { name: "Email" });
    await user.type(email, "!");
    expect(link.getAttribute("href")).toContain(encodeURIComponent("!"));
  });

  it("closes on Escape and returns focus to the button", async () => {
    stub(reply(200, DRAFT));
    const user = userEvent.setup();
    const opener = renderButton();
    await user.click(opener);
    await screen.findByRole("dialog");
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.activeElement).toBe(opener);
  });

  it("moves focus into the dialog and keeps Tab inside it", async () => {
    stub(reply(200, DRAFT));
    const user = userEvent.setup();
    const dialog = await open(user);
    await screen.findByRole("textbox", { name: "Email" });
    expect(document.activeElement).toBe(
      screen.getByRole("heading", { name: "Ask for more time" }),
    );
    for (let i = 0; i < 8; i++) {
      await user.tab();
      expect(dialog.contains(document.activeElement)).toBe(true);
    }
    await user.tab({ shift: true });
    expect(dialog.contains(document.activeElement)).toBe(true);
  });

  it("reports a failure and can try again", async () => {
    const fetchMock = stub(
      reply(502, { detail: "The draft could not be written just now." }),
      reply(200, DRAFT),
    );
    const user = userEvent.setup();
    await open(user);
    expect((await screen.findByRole("alert")).textContent).toContain(
      "The draft could not be written just now.",
    );
    await user.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() =>
      expect(screen.getByRole("textbox", { name: "Email" })).toBeTruthy(),
    );
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("treats an assignment that already fits as good news, not an error", async () => {
    stub(
      reply(409, {
        detail:
          "That assignment fits in your plan, so there is nothing to ask for.",
      }),
    );
    await open(userEvent.setup());
    const note = await screen.findByText(
      "That assignment fits in your plan, so there is nothing to ask for.",
    );
    expect(note.closest(".calm-note")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
    expect(screen.getByText(/pick that one instead/i)).toBeTruthy();
  });

  it("keeps a retryable conflict as an error with Try again", async () => {
    stub(
      reply(409, {
        detail: "The plan could not be worked out just now. Try again.",
      }),
    );
    await open(userEvent.setup());
    expect((await screen.findByRole("alert")).textContent).toContain(
      "could not be worked out",
    );
    expect(screen.getByRole("button", { name: "Try again" })).toBeTruthy();
  });
});

const TASKS = [
  {
    id: "essay-1",
    title: "Essay",
    course: "ENG 101",
    due: "2026-11-30T15:00:00Z",
    minutes: 60,
    estimated_minutes: 60,
    completed_minutes: 0,
    priority: "high",
  },
  {
    id: "quiz-1",
    title: "Quiz",
    course: "CHEM 101",
    due: "2026-11-25T15:30:00Z",
    minutes: 120,
    estimated_minutes: 120,
    completed_minutes: 0,
    priority: "low",
  },
];

describe("where the action appears", () => {
  it("is offered on an assignment the plan cuts short, with the plan's version", async () => {
    const fetchMock = stub(reply(200, DRAFT));
    const user = userEvent.setup();
    render(
      <Checklist
        tasks={TASKS}
        timeZone="America/New_York"
        disabled={false}
        onLog={() => {}}
        onRemove={null}
        shortfalls={[
          { task_id: "quiz-1", planned_minutes: 60, remaining_minutes: 120 },
        ]}
        startDate="2026-11-25"
        versionId="v7"
        feedback={{ section: "", message: "" }}
        headingRef={{ current: null }}
      />,
    );
    expect(screen.getByText("Gets 1 h of 2 h in this plan")).toBeTruthy();
    const buttons = screen.getAllByRole("button", {
      name: "Draft an email asking for more time",
    });
    expect(buttons).toHaveLength(1);
    await user.click(buttons[0]);
    await screen.findByRole("dialog");
    expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toMatchObject({
      task_id: "quiz-1",
      version_id: "v7",
    });
  });

  it("is offered in the over-full panel, for the assignment the student picks", async () => {
    const fetchMock = vi.fn((path) =>
      Promise.resolve(
        path === EXTENSION_DRAFT ? reply(200, DRAFT) : reply(200, {}),
      ),
    );
    vi.stubGlobal("fetch", fetchMock);
    const user = userEvent.setup();
    render(
      <InfeasibleHelp
        disabled={false}
        onFixed={() => {}}
        onTriage={() => {}}
        tasks={TASKS}
        startDate="2026-11-25"
        timeZone="America/New_York"
      />,
    );
    const pick = await screen.findByRole("combobox", {
      name: "Which assignment?",
    });
    expect(pick.value).toBe("quiz-1"); // the earliest due date comes first
    await user.selectOptions(pick, "essay-1");
    await user.click(
      screen.getByRole("button", {
        name: "Draft an email asking for more time",
      }),
    );
    await screen.findByRole("dialog");
    const call = fetchMock.mock.calls.find(([p]) => p === EXTENSION_DRAFT);
    expect(JSON.parse(call[1].body)).toEqual({
      task_id: "essay-1",
      start_date: "2026-11-25",
      timezone: "America/New_York",
    });
  });

  it("starts on the assignment at risk, and lets the student change it", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(() => Promise.resolve(reply(200, {}))),
    );
    const user = userEvent.setup();
    render(
      <InfeasibleHelp
        disabled={false}
        onFixed={() => {}}
        onTriage={() => {}}
        tasks={TASKS}
        atRisk={["essay-1", "quiz-1"]}
        startDate="2026-11-25"
        timeZone="America/New_York"
      />,
    );
    const pick = await screen.findByRole("combobox", {
      name: "Which assignment?",
    });
    expect(pick.value).toBe("essay-1"); // the worst at-risk task, not the earliest due
    await user.selectOptions(pick, "quiz-1");
    expect(pick.value).toBe("quiz-1");
  });

  it("skips at-risk ids that are not saved assignments", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(() => Promise.resolve(reply(200, {}))),
    );
    render(
      <InfeasibleHelp
        disabled={false}
        onFixed={() => {}}
        onTriage={() => {}}
        tasks={TASKS}
        atRisk={["gone", "essay-1"]}
        startDate="2026-11-25"
        timeZone="America/New_York"
      />,
    );
    const pick = await screen.findByRole("combobox", {
      name: "Which assignment?",
    });
    expect(pick.value).toBe("essay-1");
  });
});
