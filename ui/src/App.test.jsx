// @vitest-environment jsdom
/** Component tests for workspace loading and scheduling drafts. */
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App from "./App.jsx";

const EMPTY = { tasks: [], busy: [] };
const START = "2026-11-25";
const ZONE = "America/New_York";
const REVISION_ID = "draft-a";
const REVISION_PATH = `/api/scheduling/versions/${REVISION_ID}`;
const LATEST_APPROVAL = "/api/scheduling/versions/latest-approved";
const LANGUAGE_SAVE = "/api/scheduling/language";
const PACE = "/api/scheduling/pace";
const RECAP = "/api/scheduling/recap";
const AGENT_HISTORY = "/api/agent/history";
const CONSTRAINTS = "/api/scheduling/constraints";
const FEED = "/api/scheduling/feed";
const DOCUMENTS = "/api/intake/documents";
const APPROVE = "Approve this plan";
const DOWNLOAD = "Download calendar (.ics)";
const REPLAN = "Replan, keeping what I can";
const DRAFT_READY = "Draft ready. Look it over, then approve it.";
/** Waits for the first workspace load (see "enables the form…"). */
const LOAD_WAIT = { timeout: 3000 };
const APPROVED = {
  version_id: REVISION_ID,
  approved_at: "2026-11-25T15:00:00Z",
};
const WORKSPACE = {
  tasks: [
    {
      id: "lab",
      title: "Lab report",
      course: "CHEM 101",
      due: "2026-11-25T16:00:00Z",
      minutes: 30,
      priority: "normal",
      source: "Manual entry",
      excerpt: "",
    },
  ],
  busy: [],
};
const DRAFT = {
  start_date: START,
  timezone: ZONE,
  version_id: REVISION_ID,
  excluded_task_ids: ["outside"],
  result: {
    status: "feasible",
    solver_status: "OPTIMAL",
    sessions: [
      {
        task_id: "lab",
        start: "2026-11-25T15:30:00Z",
        end: "2026-11-25T16:00:00Z",
      },
    ],
    violations: [],
  },
};
const MOVED_BLOCK = {
  task_id: "lab",
  start: "2026-11-25T15:00:00Z",
  end: "2026-11-25T15:30:00Z",
};
const REPLANNED = {
  ...DRAFT,
  version_id: "draft-b",
  result: { ...DRAFT.result, status: "optimal", sessions: [MOVED_BLOCK] },
  changes: {
    moved: [{ previous: DRAFT.result.sessions[0], current: MOVED_BLOCK }],
    added: [],
    removed: [],
  },
};
const SAVED_APPROVAL = {
  ...APPROVED,
  start_date: START,
  timezone: ZONE,
  sessions: DRAFT.result.sessions,
  titles: { lab: "Lab report" },
  inputs_changed: false,
};

/** Build a JSON `Response` like the API would send. */
function reply(status, body) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

/** Stub `fetch` to return the given responses in order. */
function stubFetch(...responses) {
  return stubWorkspace(null, ...responses);
}

/**
 * Answer the background reads every page load makes (approval recovery,
 * assistant history, study limits), or return null for test requests.
 * Without overrides the server behaves like one with no agent and no
 * constraints routes.
 */
function background(path, options, plan, extra = {}) {
  if (path === LATEST_APPROVAL) return reply(200, { plan });
  // The page tells the server its language once loaded (for the calendar feed).
  if (path === LANGUAGE_SAVE) return reply(200, { language: "en" });
  if (!options?.method || options.method === "GET") {
    if (path in extra) return extra[path]();
    if (
      path === AGENT_HISTORY ||
      path === CONSTRAINTS ||
      path === FEED ||
      path === "/api/scheduling/reminders" ||
      path === DOCUMENTS ||
      path === PACE ||
      path.startsWith(RECAP)
    )
      return reply(404, { detail: "Not Found" });
  }
  return null;
}

/** Serve approval recovery separately from the requests made by each test. */
function stubWorkspace(plan, ...responses) {
  const fetchMock = vi.fn();
  for (const r of responses) fetchMock.mockResolvedValueOnce(r);
  vi.stubGlobal("fetch", (path, options) => {
    const answer = background(path, options, plan);
    if (answer) return Promise.resolve(answer);
    return fetchMock(path, options);
  });
  return fetchMock;
}

/** The fieldset wrapping every input that needs a loaded workspace. */
const form = () => screen.getByRole("group", { name: "Assignment intake" });

/** Every chat test starts with a saved key; the assistant needs one. */
beforeEach(() => {
  sessionStorage.setItem(
    "deadline-rescue:model-key",
    JSON.stringify({
      provider: "gemini",
      model: "gemini-3-flash-preview",
      key: "SENTINEL-ui-key-0000",
    }),
  );
});

afterEach(() => {
  cleanup();
  sessionStorage.clear();
  localStorage.clear();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  localStorage.clear();
});

/** Open the settings drawer and return queries scoped to it. */
async function openSettings() {
  await userEvent.click(screen.getByRole("button", { name: "Settings" }));
  return within(screen.getByRole("dialog", { name: "Settings" }));
}

async function closeSettings() {
  await userEvent.click(screen.getByRole("button", { name: "Close" }));
}

/** Change the first day of the planning window in Settings. */
async function changeStartDay(value) {
  const settings = await openSettings();
  fireEvent.change(settings.getByLabelText("Plans start on"), {
    target: { value },
  });
  await closeSettings();
}

/** Queries scoped to the "Your plan" panel. */
const plan = () => within(screen.getByRole("region", { name: "Your plan" }));

describe("App workspace loading", () => {
  it("enables the form once the workspace loads", async () => {
    stubFetch(reply(200, EMPTY));
    render(<App />);
    expect(form().disabled).toBe(true);
    // The first render in a worker also pays for module warm-up, which can
    // take most of the default 1 s under a parallel run; allow more.
    await waitFor(() => expect(form().disabled).toBe(false), LOAD_WAIT);
    // An empty workspace opens on one calm first step.
    expect(
      screen.getByRole("heading", { level: 1, name: "Let’s get you a plan." }),
    ).toBeTruthy();
    expect(screen.getByLabelText("Paste assignment instructions")).toBeTruthy();
    expect(screen.queryByRole("region", { name: "Your plan" })).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it.each([
    { status: 404, detail: "Not Found", alert: null },
    {
      status: 503,
      detail: "Service temporarily unavailable.",
      alert:
        "Could not restore the approved plan. Service temporarily unavailable.",
    },
  ])(
    "keeps intake usable when approval recovery returns $status",
    async ({ status, detail, alert }) => {
      const fetchMock = vi.fn(async (path) =>
        path === LATEST_APPROVAL
          ? reply(status, { detail })
          : reply(200, WORKSPACE),
      );
      vi.stubGlobal("fetch", fetchMock);
      render(<App />);

      expect(await screen.findByText("Lab report")).toBeTruthy();
      await userEvent.click(screen.getByRole("button", { name: "Add more" }));
      await userEvent.click(
        screen.getByRole("button", { name: "Type one in by hand" }),
      );
      expect(
        screen.getByRole("heading", { name: "Assignment 1" }),
      ).toBeTruthy();
      // Every request names the interface language (api.js).
      expect(fetchMock).toHaveBeenCalledWith(LATEST_APPROVAL, {
        headers: { "X-Chat-Language": "en-US" },
      });
      expect(screen.queryByRole("alert")?.textContent ?? null).toBe(alert);
    },
  );

  it("offers a retry when the first load fails", async () => {
    const fetchMock = stubFetch(
      reply(503, { detail: "Service temporarily unavailable." }),
      reply(200, EMPTY),
    );
    render(<App />);

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Service temporarily unavailable.");
    expect(form().disabled).toBe(true);

    await userEvent.click(screen.getByRole("button", { name: "Try again" }));

    await waitFor(() => expect(form().disabled).toBe(false), LOAD_WAIT);
    expect(screen.queryByRole("alert")).toBeNull();
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
});

it("logs partial progress and shows the refreshed checklist and historical session", async () => {
  const task = {
    id: "abc",
    title: "Field report",
    due: "2026-12-02T14:00:00Z",
    source: "Field.pdf",
    course: "COMS W4995",
    minutes: 45,
    estimated_minutes: 45,
    completed_minutes: 0,
  };
  const plan = {
    version: 1,
    recorded: task.due,
    sessions: [
      {
        title: "Prepare notes",
        start: "2026-12-01T10:00:00Z",
        end: "2026-12-01T10:30:00Z",
      },
    ],
  };
  const mock = stubFetch(
    reply(200, { tasks: [task], busy: [], plans: [plan] }),
    reply(200, { logged_minutes: 30 }),
    reply(200, {
      tasks: [{ ...task, minutes: 15, completed_minutes: 30 }],
      busy: [],
      plans: [plan],
    }),
  );
  render(<App />);
  await screen.findByText("Field report");
  expect(screen.getByText("45 min to go")).toBeTruthy();
  await userEvent.click(screen.getByRole("button", { name: "Log time" }));
  await userEvent.click(
    screen.getByRole("button", { name: "Log completed work" }),
  );
  await screen.findByText("30 min done, 15 min to go");
  expect(
    screen
      .getByRole("progressbar", { name: "Progress on Field report" })
      .getAttribute("aria-valuenow"),
  ).toBe("67");
  expect(JSON.parse(mock.mock.calls[1][1].body).minutes).toBe(30);
  const settings = await openSettings();
  expect(settings.getByText(/Prepare notes/)).toBeTruthy();
});

describe("App scheduling drafts", () => {
  /** Make a plan: the first one, or a new draft once one is showing. */
  async function generate() {
    const button = await plan().findByRole("button", {
      name: /^(Make my plan|Make a new draft)$/,
    });
    await userEvent.click(button);
  }

  async function selectPlanningWindow() {
    const settings = await openSettings();
    fireEvent.change(settings.getByLabelText("Time zone"), {
      target: { value: ZONE },
    });
    fireEvent.change(settings.getByLabelText("Plans start on"), {
      target: { value: START },
    });
    await closeSettings();
  }

  it("restores the approved version and planning settings when the page opens", async () => {
    stubWorkspace(SAVED_APPROVAL, reply(200, WORKSPACE));
    render(<App />);

    const calendar = await screen.findByRole("region", {
      name: "Weekly schedule",
    });
    expect(within(calendar).getByText("Lab report")).toBeTruthy();
    expect(screen.getByText("Plan approved.")).toBeTruthy();
    expect(screen.getByRole("button", { name: DOWNLOAD })).toBeTruthy();
    expect(screen.queryByRole("button", { name: APPROVE })).toBeNull();
    const settings = await openSettings();
    expect(settings.getByLabelText("Time zone").value).toBe(ZONE);
    expect(settings.getByLabelText("Plans start on").value).toBe(START);
  });

  it("shows each new draft in plan history before a reload", async () => {
    const entry = {
      version: DRAFT.version_id,
      recorded: DRAFT.result.sessions[0].start,
      sessions: [{ ...DRAFT.result.sessions[0], title: "Lab report" }],
    };
    stubFetch(
      reply(200, WORKSPACE),
      reply(200, { ...DRAFT, history_entry: entry }),
    );
    render(<App />);
    await screen.findByRole("region", { name: "Your plan" });
    await selectPlanningWindow();
    await generate();
    await plan().findByRole("button", { name: APPROVE });
    const settings = await openSettings();
    expect(settings.getByText(/^Latest plan, made /)).toBeTruthy();
    expect(settings.queryByText("No plans yet.")).toBeNull();
  });

  it("uses a stale snapshot as a replan baseline with download unavailable", async () => {
    const fetchMock = stubWorkspace(
      { ...SAVED_APPROVAL, inputs_changed: true },
      reply(200, EMPTY),
      reply(200, REPLANNED),
    );
    render(<App />);

    const calendar = await screen.findByRole("region", {
      name: "Weekly schedule",
    });
    expect(within(calendar).getByText("Lab report")).toBeTruthy();
    expect(
      screen.getByText(/Your details changed since you approved this plan/),
    ).toBeTruthy();
    expect(screen.queryByRole("button", { name: DOWNLOAD })).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: REPLAN }));
    await screen.findByRole("button", { name: APPROVE });
    expect(fetchMock.mock.calls[1][0]).toBe(`${REVISION_PATH}/replan`);
    expect(
      screen.queryByText(/Your details changed since you approved this plan/),
    ).toBeNull();
  });

  it("restores an approved empty schedule in an empty workspace", async () => {
    stubWorkspace({ ...SAVED_APPROVAL, sessions: [] }, reply(200, EMPTY));
    render(<App />);

    await screen.findByText("Plan approved.");
    expect(
      screen.getByText("No study sessions left in these two weeks."),
    ).toBeTruthy();
    expect(screen.getByRole("button", { name: REPLAN })).toBeTruthy();
    expect(screen.queryByRole("button", { name: DOWNLOAD })).toBeNull();
  });

  it("sends calendar settings and displays the validated draft", async () => {
    const fetchMock = stubFetch(reply(200, WORKSPACE), reply(200, DRAFT));
    render(<App />);
    await selectPlanningWindow();
    await generate();

    const calendar = await screen.findByRole("region", {
      name: "Weekly schedule",
    });
    expect(within(calendar).getByText("Lab report")).toBeTruthy();
    expect(screen.getByText(DRAFT_READY)).toBeTruthy();
    expect(
      screen.getByText(
        "1 assignment falls outside these two weeks, so it isn’t in this plan.",
      ),
    ).toBeTruthy();
    const [path, options] = fetchMock.mock.calls[1];
    expect(path).toBe("/api/scheduling/preview");
    expect(options.method).toBe("POST");
    expect(JSON.parse(options.body)).toEqual({
      start_date: START,
      timezone: ZONE,
    });
  });

  it("reports an unresolved search and keeps the previous draft visible", async () => {
    const unresolved = {
      ...DRAFT,
      result: {
        status: "unresolved",
        solver_status: "UNKNOWN",
        sessions: [],
        violations: [],
      },
    };
    stubFetch(reply(200, WORKSPACE), reply(200, DRAFT), reply(200, unresolved));
    render(<App />);
    await selectPlanningWindow();
    await generate();
    await screen.findByRole("region", { name: "Weekly schedule" });
    await generate();

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toMatch(/took too long/);
    expect(screen.getByText("Showing the previous draft.")).toBeTruthy();
    expect(
      screen.getByRole("region", { name: "Weekly schedule" }),
    ).toBeTruthy();
  });

  it("clears the draft when the selected planning window changes", async () => {
    stubFetch(reply(200, WORKSPACE), reply(200, DRAFT));
    render(<App />);
    await selectPlanningWindow();
    await generate();
    await screen.findByRole("region", { name: "Weekly schedule" });
    await changeStartDay("2026-11-26");

    expect(
      screen.queryByRole("region", { name: "Weekly schedule" }),
    ).toBeNull();
    expect(plan().getByRole("button", { name: "Start fresh" }).disabled).toBe(
      false,
    );
  });

  it("replans from the previous version after importing a new calendar", async () => {
    const fetchMock = stubFetch(
      reply(200, WORKSPACE),
      reply(200, DRAFT),
      reply(200, { count: 1, source: "classes.ics" }),
      reply(200, {
        ...WORKSPACE,
        busy: [
          {
            source: "classes.ics",
            start: "2026-11-25T15:30:00Z",
            end: "2026-11-25T16:00:00Z",
          },
        ],
      }),
      reply(200, REPLANNED),
    );
    render(<App />);
    await selectPlanningWindow();
    await generate();
    await screen.findByRole("region", { name: "Weekly schedule" });
    await userEvent.click(screen.getByRole("button", { name: "Add more" }));
    const fileInput = screen.getByLabelText("Calendar file (.ics)");
    await userEvent.upload(
      fileInput,
      new File(["calendar"], "classes.ics", { type: "text/calendar" }),
    );
    expect(fileInput.files).toHaveLength(1);
    fireEvent.submit(fileInput.form);
    expect(fetchMock.mock.calls.map(([path]) => path)).toContain(
      "/api/intake/calendar",
    );

    await screen.findByText(
      "Added classes.ics: 1 busy time. Plans will work around them.",
    );
    expect(
      screen.queryByRole("region", { name: "Weekly schedule" }),
    ).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: REPLAN }));
    const calendar = await screen.findByRole("region", {
      name: "Weekly schedule",
    });
    expect(within(calendar).getByText(/Moved from/).textContent).toBe(
      "Moved from Wed, Nov 25, 10:30 AM",
    );
    expect(screen.getByRole("button", { name: APPROVE })).toBeTruthy();
    expect(fetchMock.mock.calls[4][0]).toBe(`${REVISION_PATH}/replan`);
    expect(JSON.parse(fetchMock.mock.calls[4][1].body)).toEqual({
      start_date: START,
      timezone: ZONE,
    });
  });

  it("preserves the approved plan when a replan is unresolved", async () => {
    const unresolved = {
      ...DRAFT,
      result: {
        status: "unresolved",
        solver_status: "UNKNOWN",
        sessions: [],
        violations: [],
      },
      changes: null,
      version_id: null,
    };
    stubFetch(
      reply(200, WORKSPACE),
      reply(200, DRAFT),
      reply(200, APPROVED),
      reply(200, unresolved),
    );
    render(<App />);
    await selectPlanningWindow();
    await generate();
    await userEvent.click(await screen.findByRole("button", { name: APPROVE }));
    await screen.findByRole("button", { name: DOWNLOAD });
    await userEvent.click(screen.getByRole("button", { name: REPLAN }));

    expect((await screen.findByRole("alert")).textContent).toMatch(
      /took too long/,
    );
    expect(
      screen.getByText("Showing the previous approved plan."),
    ).toBeTruthy();
    expect(screen.getByRole("button", { name: DOWNLOAD })).toBeTruthy();
  });

  it("approves an empty replan and offers no calendar download", async () => {
    const empty = {
      ...REPLANNED,
      result: { ...DRAFT.result, sessions: [] },
      changes: { moved: [], added: [], removed: DRAFT.result.sessions },
    };
    const fetchMock = stubFetch(
      reply(200, WORKSPACE),
      reply(200, DRAFT),
      reply(200, APPROVED),
      reply(200, empty),
      reply(200, { ...APPROVED, version_id: empty.version_id }),
    );
    render(<App />);
    await selectPlanningWindow();
    await generate();
    await userEvent.click(await screen.findByRole("button", { name: APPROVE }));
    // Once a plan is approved, replanning keeps what still fits.
    await userEvent.click(await screen.findByRole("button", { name: REPLAN }));
    await screen.findByText("No study sessions left in these two weeks.");
    await userEvent.click(screen.getByRole("button", { name: APPROVE }));

    await screen.findByText("Plan approved.");
    expect(fetchMock.mock.calls[4][0]).toBe(
      `/api/scheduling/versions/${empty.version_id}/approve`,
    );
    expect(screen.queryByRole("button", { name: DOWNLOAD })).toBeNull();
  });

  it("discards a late draft reply after the planning inputs change", async () => {
    let finish;
    const response = new Promise((resolve) => {
      finish = resolve;
    });
    const fetchMock = stubFetch(reply(200, WORKSPACE), response);
    render(<App />);
    await selectPlanningWindow();
    await generate();

    // Settings opens over the running request; changing the day cancels it.
    const settings = await openSettings();
    fireEvent.change(settings.getByLabelText("Plans start on"), {
      target: { value: "2026-11-26" },
    });
    expect(fetchMock.mock.calls[1][1].signal.aborted).toBe(true);
    await closeSettings();
    await act(async () => {
      finish(reply(200, DRAFT));
    });

    expect(
      screen.queryByRole("region", { name: "Weekly schedule" }),
    ).toBeNull();
    expect(screen.queryByRole("button", { name: REPLAN })).toBeNull();
  });

  it("downloads a calendar for the exact version the user approved", async () => {
    const calendar = "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nEND:VCALENDAR\r\n";
    const fetchMock = stubFetch(
      reply(200, WORKSPACE),
      reply(200, DRAFT),
      reply(200, APPROVED),
      new Response(calendar, {
        headers: { "Content-Type": "text/calendar; charset=utf-8" },
      }),
    );
    const createObjectURL = vi.fn(() => "blob:calendar");
    const revokeObjectURL = vi.fn();
    vi.stubGlobal(
      "URL",
      Object.assign(class extends URL {}, { createObjectURL, revokeObjectURL }),
    );
    const save = vi
      .spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(() => {});
    render(<App />);
    await selectPlanningWindow();
    await generate();

    const approve = await screen.findByRole("button", { name: APPROVE });
    expect(screen.queryByRole("button", { name: DOWNLOAD })).toBeNull();
    await userEvent.click(approve);
    const download = await screen.findByRole("button", {
      name: DOWNLOAD,
    });
    expect(screen.getByText("Plan approved.")).toBeTruthy();
    expect(fetchMock.mock.calls[2][0]).toBe(`${REVISION_PATH}/approve`);
    expect(fetchMock.mock.calls[2][1]).toMatchObject({ method: "POST" });
    await userEvent.click(download);

    await waitFor(() => expect(save).toHaveBeenCalledTimes(1));
    expect(fetchMock.mock.calls[3][0]).toBe(`${REVISION_PATH}/calendar.ics`);
    expect(save.mock.contexts[0].download).toBe("deadline-rescue.ics");
    expect(await createObjectURL.mock.calls[0][0].text()).toBe(calendar);
    await waitFor(() =>
      expect(revokeObjectURL).toHaveBeenCalledWith("blob:calendar"),
    );
  });

  it("gives a later draft its own approval action", async () => {
    stubFetch(
      reply(200, WORKSPACE),
      reply(200, DRAFT),
      reply(200, APPROVED),
      reply(200, { ...DRAFT, version_id: "draft-b" }),
    );
    render(<App />);
    await selectPlanningWindow();
    await generate();
    await userEvent.click(await screen.findByRole("button", { name: APPROVE }));
    await screen.findByRole("button", { name: DOWNLOAD });
    await generate();

    await screen.findByRole("button", { name: APPROVE });
    expect(screen.queryByRole("button", { name: DOWNLOAD })).toBeNull();
  });

  it("keeps a denied approval as a draft", async () => {
    const detail = "Workspace inputs changed. Generate a new draft.";
    stubFetch(reply(200, WORKSPACE), reply(200, DRAFT), reply(409, { detail }));
    render(<App />);
    await selectPlanningWindow();
    await generate();
    await userEvent.click(await screen.findByRole("button", { name: APPROVE }));

    expect((await screen.findByRole("alert")).textContent).toBe(detail);
    expect(screen.getByText(DRAFT_READY)).toBeTruthy();
    expect(screen.queryByRole("button", { name: DOWNLOAD })).toBeNull();
  });

  it("keeps export locked if the approval receipt names another version", async () => {
    stubFetch(
      reply(200, WORKSPACE),
      reply(200, DRAFT),
      reply(200, { ...APPROVED, version_id: "draft-b" }),
    );
    render(<App />);
    await selectPlanningWindow();
    await generate();
    await userEvent.click(await screen.findByRole("button", { name: APPROVE }));

    expect((await screen.findByRole("alert")).textContent).toBe(
      "The server did not confirm approval for this version.",
    );
    expect(screen.queryByRole("button", { name: DOWNLOAD })).toBeNull();
  });

  it("shows a blocked download response alongside the approved plan", async () => {
    const detail = "Download the latest approved version.";
    stubFetch(
      reply(200, WORKSPACE),
      reply(200, DRAFT),
      reply(200, APPROVED),
      reply(409, { detail }),
    );
    const save = vi
      .spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(() => {});
    render(<App />);
    await selectPlanningWindow();
    await generate();
    await userEvent.click(await screen.findByRole("button", { name: APPROVE }));
    await userEvent.click(
      await screen.findByRole("button", { name: DOWNLOAD }),
    );

    expect((await screen.findByRole("alert")).textContent).toBe(detail);
    expect(
      screen.getByRole("region", { name: "Weekly schedule" }),
    ).toBeTruthy();
    expect(save).not.toHaveBeenCalled();
  });
});

describe("App planning assistant", () => {
  /** Serve agent history and route remaining requests to the mock. */
  function stubAgent(fetchMock) {
    vi.stubGlobal("fetch", (path, options) => {
      const answer = background(path, options, null, {
        [AGENT_HISTORY]: () =>
          reply(200, {
            messages: [],
            actions: [],
            proposals: [],
          }),
      });
      if (answer) return Promise.resolve(answer);
      return fetchMock(path, options);
    });
  }

  async function ask(text) {
    const box = await screen.findByRole("textbox", { name: "Message" });
    await waitFor(() => expect(box.disabled).toBe(false));
    await userEvent.type(box, text);
    await userEvent.click(screen.getByRole("button", { name: "Send" }));
  }

  it("shows the assistant's draft in the calendar for explicit approval", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(reply(200, WORKSPACE))
      .mockImplementationOnce((_path, options) =>
        Promise.resolve(
          reply(200, {
            turn: "t",
            outcome: "plan",
            reply: "Drafted.",
            plan: {
              ...DRAFT,
              start_date: options.body.get("start_date"),
              timezone: options.body.get("timezone"),
            },
            proposals: [],
            candidates: [],
            actions: [],
          }),
        ),
      );
    stubAgent(fetchMock);
    render(<App />);
    await ask("Plan my week");
    expect(
      await screen.findByRole("region", { name: "Weekly schedule" }),
    ).toBeTruthy();
    expect(screen.getByRole("button", { name: APPROVE })).toBeTruthy();
    expect(
      plan().getByRole("button", { name: "Make a new draft" }),
    ).toBeTruthy();
    expect(screen.getByText(DRAFT_READY)).toBeTruthy();
  });

  it("adds parsed assignments to the review list", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(reply(200, EMPTY))
      .mockResolvedValueOnce(
        reply(200, {
          turn: "t",
          outcome: "answer",
          reply: "Review these.",
          plan: null,
          proposals: [],
          candidates: [
            {
              id: "c1",
              title: "Essay 2",
              course: "HIST 210",
              due: "2026-12-04T17:00",
              minutes: null,
              priority: "normal",
              source: "Chat message",
              page: 1,
              excerpt: "Essay 2 due Dec 4",
              note: "",
            },
          ],
          actions: [],
        }),
      );
    stubAgent(fetchMock);
    // jsdom does not implement scrolling; record any attempt to scroll.
    const scroll = vi.fn();
    Element.prototype.scrollIntoView = scroll;
    const scrollTo = vi.fn();
    vi.stubGlobal("scrollTo", scrollTo);
    try {
      render(<App />);
      await ask("Essay 2 due Dec 4, 2026 at 5:00 pm");
      expect(
        await screen.findByRole("heading", { name: "Assignment 1" }),
      ).toBeTruthy();
      expect(screen.getByDisplayValue("Essay 2")).toBeTruthy();
      expect(
        screen.getByText("1 assignment from the assistant to check."),
      ).toBeTruthy();
      // The student keeps typing in the chat: no page jump, no focus theft.
      await waitFor(() =>
        expect(document.activeElement).toBe(
          screen.getByRole("textbox", { name: "Message" }),
        ),
      );
      expect(scroll).not.toHaveBeenCalled();
      expect(scrollTo).not.toHaveBeenCalled();
    } finally {
      delete Element.prototype.scrollIntoView;
    }
  });

  it("pauses intake edits while the assistant is working", async () => {
    let finish;
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(reply(200, WORKSPACE))
      .mockReturnValueOnce(new Promise((resolve) => (finish = resolve)));
    stubAgent(fetchMock);
    render(<App />);
    await ask("Plan my week");
    await waitFor(() => expect(form().disabled).toBe(true));
    finish(
      reply(200, {
        turn: "t",
        outcome: "answer",
        reply: "Done.",
        plan: null,
        proposals: [],
        candidates: [],
        actions: [],
      }),
    );
    await waitFor(() => expect(form().disabled).toBe(false));
  });
});
