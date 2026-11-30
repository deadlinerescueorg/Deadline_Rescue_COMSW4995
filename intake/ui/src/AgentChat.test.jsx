// @vitest-environment jsdom
/** Component tests for the planning assistant panel. */
import React from "react";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import AgentChat from "./AgentChat.jsx";

const START = "2026-11-25";
const ZONE = "America/New_York";
const EMPTY_HISTORY = {
  messages: [],
  actions: [],
  proposals: [],
  configured: true,
};
const PLAN = {
  start_date: START,
  timezone: ZONE,
  version_id: "draft-a",
  excluded_task_ids: [],
  result: { status: "feasible", sessions: [] },
};
const PROPOSAL = {
  id: "p1",
  turn: "t1",
  kind: "set_constraints",
  summary: "Change limits: block Thu Nov 26 18:00–Thu Nov 26 22:00.",
  payload: {},
  status: "pending",
  created: "2026-11-25T14:00:00Z",
};

function reply(status, body) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function turn(overrides) {
  return {
    turn: "t1",
    outcome: "answer",
    reply: "Okay.",
    blocked_step: null,
    plan: null,
    explanation: null,
    proposals: [],
    candidates: [],
    download_url: null,
    actions: [],
    ...overrides,
  };
}

/** Stub fetch with history first, then the given responses in order. */
function stub(history, ...responses) {
  const fetchMock = vi.fn().mockResolvedValueOnce(history);
  for (const r of responses) fetchMock.mockResolvedValueOnce(r);
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function renderChat(props = {}) {
  const handlers = {
    onPlan: vi.fn(),
    onCandidates: vi.fn(),
    onWorkspaceChange: vi.fn().mockResolvedValue(undefined),
  };
  render(
    <AgentChat
      startDate={START}
      timeZone={ZONE}
      disabled={false}
      {...handlers}
      {...props}
    />,
  );
  return handlers;
}

async function sendMessage(text) {
  const box = await screen.findByRole("textbox", { name: "Message" });
  await waitFor(() => expect(box.disabled).toBe(false));
  await userEvent.type(box, text);
  await userEvent.click(screen.getByRole("button", { name: "Send" }));
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("AgentChat", () => {
  it("stays hidden when the server has no agent", async () => {
    const fetchMock = stub(reply(404, { detail: "Not Found" }));
    renderChat();
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    await waitFor(() =>
      expect(
        screen.queryByRole("heading", { name: "Planning assistant" }),
      ).toBeNull(),
    );
  });

  it("restores the conversation, log and configuration state", async () => {
    stub(
      reply(200, {
        messages: [
          { turn: "t", role: "user", content: "Plan my week", created: "x" },
          { turn: "t", role: "assistant", content: "Drafted.", created: "x" },
        ],
        actions: [
          {
            turn: "t",
            kind: "guardrail",
            name: "untrusted_data",
            status: "flagged",
            summary: "lab.pdf contains instruction-like text.",
            created: "x",
          },
        ],
        proposals: [PROPOSAL],
        configured: false,
      }),
    );
    renderChat();
    expect(await screen.findByText("Drafted.")).toBeTruthy();
    expect(screen.getByText(/not configured on this server/)).toBeTruthy();
    expect(screen.getByText("Action log (1)")).toBeTruthy();
    expect(screen.getByText(/instruction-like text/)).toBeTruthy();
    expect(screen.getByText(PROPOSAL.summary)).toBeTruthy();
  });

  it("reports history failures but stays usable", async () => {
    stub(reply(500, { detail: "Database busy." }));
    renderChat();
    expect((await screen.findByRole("alert")).textContent).toBe(
      "Could not load the conversation. Database busy.",
    );
    expect(screen.getByRole("textbox", { name: "Message" })).toBeTruthy();
  });

  it("sends the message with the planning window and shows the plan", async () => {
    const fetchMock = stub(
      reply(200, EMPTY_HISTORY),
      reply(
        200,
        turn({
          outcome: "plan",
          reply: "Your draft is ready.",
          plan: PLAN,
          explanation:
            "Lab: moved because its old time now overlaps busy time.",
          actions: [
            {
              turn: "t1",
              kind: "tool",
              name: "replan",
              status: "ok",
              summary: "replan: Replanned",
              created: "x",
            },
          ],
        }),
      ),
    );
    const handlers = renderChat();
    await sendMessage("I lost this morning");
    expect(await screen.findByText("Your draft is ready.")).toBeTruthy();
    expect(screen.getByText(/overlaps busy time/)).toBeTruthy();
    const [path, options] = fetchMock.mock.calls[1];
    expect(path).toBe("/api/agent/chat");
    expect(options.body.get("message")).toBe("I lost this morning");
    expect(options.body.get("start_date")).toBe(START);
    expect(options.body.get("timezone")).toBe(ZONE);
    expect(options.body.get("file")).toBeNull();
    expect(handlers.onPlan).toHaveBeenCalledWith(PLAN);
    expect(handlers.onWorkspaceChange).not.toHaveBeenCalled();
    expect(screen.getByRole("textbox", { name: "Message" }).value).toBe("");
    expect(screen.getByText("Action log (1)")).toBeTruthy();
  });

  it("labels clarifications and blockers, and links approved downloads", async () => {
    stub(
      reply(200, EMPTY_HISTORY),
      reply(200, turn({ outcome: "clarification", reply: "Dec 3 or Dec 4?" })),
      reply(
        200,
        turn({
          reply: "Here is your calendar.",
          download_url: "/api/scheduling/versions/v1/calendar.ics",
        }),
      ),
      reply(
        200,
        turn({
          outcome: "blocker",
          reply: "The model did not answer in time.",
        }),
      ),
    );
    renderChat();
    await sendMessage("Add my essay");
    expect(await screen.findByText("Needs your answer")).toBeTruthy();
    await sendMessage("Export it");
    const link = await screen.findByRole("link", {
      name: "Download approved calendar",
    });
    expect(link.getAttribute("href")).toBe(
      "/api/scheduling/versions/v1/calendar.ics",
    );
    await sendMessage("Again");
    expect(await screen.findByText("Blocked")).toBeTruthy();
  });

  it("stages parsed candidates and refreshes after a calendar import", async () => {
    const candidate = { id: "c1", title: "Essay 2", due: "2026-12-04T17:00" };
    const fetchMock = stub(
      reply(200, EMPTY_HISTORY),
      reply(
        200,
        turn({
          candidates: [candidate],
          plan: PLAN,
          actions: [
            {
              turn: "t1",
              kind: "tool",
              name: "import_calendar_attachment",
              status: "ok",
              summary: "Imported 3",
              created: "x",
            },
          ],
        }),
      ),
    );
    const handlers = renderChat();
    const input = await screen.findByLabelText(/Attach a syllabus PDF/);
    const file = new File(["BEGIN:VCALENDAR"], "classes.ics", {
      type: "text/calendar",
    });
    await userEvent.upload(input, file);
    await sendMessage("Here are my classes");
    await waitFor(() => expect(handlers.onPlan).toHaveBeenCalled());
    expect(fetchMock.mock.calls[1][1].body.get("file").name).toBe(
      "classes.ics",
    );
    expect(handlers.onCandidates).toHaveBeenCalledWith([candidate]);
    expect(handlers.onWorkspaceChange.mock.invocationCallOrder[0]).toBeLessThan(
      handlers.onPlan.mock.invocationCallOrder[0],
    );
  });

  it("applies a proposal, refreshes inputs and shows the replanned draft", async () => {
    const fetchMock = stub(
      reply(200, { ...EMPTY_HISTORY, proposals: [PROPOSAL] }),
      reply(200, {
        proposal: { ...PROPOSAL, status: "applied" },
        plan: { ...PLAN, version_id: "draft-b", result: { status: "optimal" } },
        explanation: "Lab: moved because its old time now overlaps busy time.",
        plan_error: null,
      }),
    );
    const handlers = renderChat();
    await userEvent.click(await screen.findByRole("button", { name: "Apply" }));
    expect(await screen.findByText(/Replanning result: optimal/)).toBeTruthy();
    const [path, options] = fetchMock.mock.calls[1];
    expect(path).toBe("/api/agent/proposals/p1/apply");
    expect(JSON.parse(options.body)).toEqual({
      start_date: START,
      timezone: ZONE,
    });
    expect(handlers.onWorkspaceChange).toHaveBeenCalledTimes(1);
    expect(handlers.onPlan).toHaveBeenCalledWith(
      expect.objectContaining({ version_id: "draft-b" }),
    );
    expect(screen.queryByRole("list", { name: "Proposed changes" })).toBeNull();
  });

  it("explains when an applied change could not be replanned", async () => {
    stub(
      reply(200, { ...EMPTY_HISTORY, proposals: [PROPOSAL] }),
      reply(200, {
        proposal: { ...PROPOSAL, status: "applied" },
        plan: null,
        explanation: null,
        plan_error: "Reimport these calendars: classes.ics",
      }),
    );
    const handlers = renderChat();
    await userEvent.click(await screen.findByRole("button", { name: "Apply" }));
    expect(
      await screen.findByText(/The plan was not updated: Reimport/),
    ).toBeTruthy();
    expect(handlers.onPlan).not.toHaveBeenCalled();
  });

  it("dismisses proposals without touching the workspace", async () => {
    const fetchMock = stub(
      reply(200, { ...EMPTY_HISTORY, proposals: [PROPOSAL] }),
      reply(200, { ...PROPOSAL, status: "dismissed" }),
    );
    const handlers = renderChat();
    await userEvent.click(
      await screen.findByRole("button", { name: "Dismiss" }),
    );
    await waitFor(() =>
      expect(screen.queryByRole("button", { name: "Apply" })).toBeNull(),
    );
    expect(fetchMock.mock.calls[1][0]).toBe("/api/agent/proposals/p1/dismiss");
    expect(handlers.onWorkspaceChange).not.toHaveBeenCalled();
    expect(screen.getByText("Action log (1)")).toBeTruthy();
  });

  it("shows request failures and keeps the draft message", async () => {
    stub(
      reply(200, EMPTY_HISTORY),
      reply(422, { detail: "Choose a supported time zone." }),
    );
    renderChat();
    await sendMessage("Plan");
    expect((await screen.findByRole("alert")).textContent).toBe(
      "Choose a supported time zone.",
    );
    expect(screen.getByRole("textbox", { name: "Message" }).value).toBe("Plan");
  });

  it("clears the conversation", async () => {
    const fetchMock = stub(
      reply(200, {
        ...EMPTY_HISTORY,
        messages: [{ turn: "t", role: "user", content: "hello", created: "x" }],
      }),
      new Response(null, { status: 204 }),
    );
    renderChat();
    await userEvent.click(
      await screen.findByRole("button", { name: "Clear conversation" }),
    );
    await waitFor(() => expect(screen.queryByText("hello")).toBeNull());
    expect(fetchMock.mock.calls[1]).toEqual([
      "/api/agent/history",
      { method: "DELETE" },
    ]);
  });

  it("reports a failed clear", async () => {
    stub(
      reply(200, {
        ...EMPTY_HISTORY,
        messages: [{ turn: "t", role: "user", content: "hello", created: "x" }],
      }),
      new Response(null, { status: 500 }),
    );
    renderChat();
    await userEvent.click(
      await screen.findByRole("button", { name: "Clear conversation" }),
    );
    expect((await screen.findByRole("alert")).textContent).toBe(
      "Could not clear the conversation.",
    );
    expect(screen.getByText("hello")).toBeTruthy();
  });
});
