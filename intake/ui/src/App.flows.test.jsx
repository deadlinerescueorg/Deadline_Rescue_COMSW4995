// @vitest-environment jsdom
/**
 * App-level tests for the intake path, page-wide locking, focus and feedback
 * placement, planning-window messages, removals and the study-limits editor.
 *
 * Requests go through a small router: each `"METHOD /path"` key maps to a
 * response factory (or a queue of them; the last one repeats). Background
 * reads that every page load makes have defaults, so each test only lists
 * the routes it cares about.
 */
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import App from "./App.jsx";

const START = "2026-11-25";
const ZONE = "America/New_York";
const WORKSPACE = "GET /api/intake/workspace";
const CONSTRAINTS = "/api/scheduling/constraints";
const CSRF = { "X-Requested-With": "deadline-rescue" };
const TASK = {
  id: "lab",
  title: "Lab report",
  course: "CHEM 101",
  due: "2026-11-27T16:00:00Z",
  minutes: 60,
  estimated_minutes: 60,
  completed_minutes: 0,
  priority: "normal",
  source: "Manual entry",
  excerpt: "",
};
const DRAFT = {
  start_date: START,
  timezone: ZONE,
  version_id: "draft-a",
  excluded_task_ids: [],
  result: {
    status: "feasible",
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
const CANDIDATES = [
  {
    id: "c1",
    title: "Problem Set 3",
    course: "COMS W4111",
    due: "2026-11-29T17:00",
    minutes: null,
    priority: "normal",
    source: "Pasted text",
    page: 1,
    excerpt: "Problem Set 3 due November 29, 2026 at 5:00 PM",
    note: "",
  },
  {
    id: "c2",
    title: "Checkpoint",
    course: "COMS W4111",
    due: "",
    minutes: null,
    priority: "normal",
    source: "Pasted text",
    page: 1,
    excerpt: "Checkpoint due next Friday",
    note: "Relative date.",
    needs_date_review: true,
  },
];

/** Build a JSON `Response` like the API would send. */
function reply(status, body) {
  return new Response(body === undefined ? null : JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const ok = (body) => () => reply(200, body);
const noContent = () => () => new Response(null, { status: 204 });
const notFound = () => () => reply(404, { detail: "Not Found" });

/**
 * Route requests by method and path.
 *
 * @param {Record<string, Function|Function[]>} routes Response factories.
 * @returns {import("vitest").Mock} Records every request.
 */
function serve(routes) {
  const table = {
    "GET /api/scheduling/versions/latest-approved": ok({ plan: null }),
    "GET /api/agent/history": notFound(),
    [`GET ${CONSTRAINTS}`]: notFound(),
    ...routes,
  };
  const fetchMock = vi.fn(async (path, options = {}) => {
    const key = `${options.method ?? "GET"} ${path}`;
    let handler = table[key];
    if (Array.isArray(handler))
      handler = handler.length > 1 ? handler.shift() : handler[0];
    if (!handler) throw Error(`Unexpected request ${key}`);
    return handler(options);
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

/** Requests matching `key` ("METHOD /path"), as [path, options] pairs. */
const calls = (fetchMock, key) =>
  fetchMock.mock.calls.filter(
    ([path, options]) => `${options?.method ?? "GET"} ${path}` === key,
  );

const intake = () => screen.getByRole("group", { name: "Assignment intake" });

/** Render the app and wait for the workspace to load. */
async function open() {
  render(<App />);
  await waitFor(() => expect(intake().disabled).toBe(false), {
    timeout: 3000,
  });
}

/** Choose a fixed planning window (the device's may differ). */
function selectPlanningWindow() {
  fireEvent.change(screen.getByLabelText("Workspace time zone"), {
    target: { value: ZONE },
  });
  fireEvent.change(screen.getByLabelText("First day of the 14-day window"), {
    target: { value: START },
  });
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("intake path", () => {
  it("extracts, edits, discards, adds manually and confirms", async () => {
    const fetchMock = serve({
      [WORKSPACE]: [
        ok({ tasks: [], busy: [] }),
        ok({ tasks: [TASK], busy: [] }),
      ],
      "POST /api/intake/parse/text": ok(CANDIDATES),
      "POST /api/intake/confirm": ok({ saved: 2 }),
    });
    await open();
    selectPlanningWindow();

    await userEvent.type(
      screen.getByLabelText("Assignment instructions"),
      "Problem Set 3 due November 29",
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Extract assignments" }),
    );

    // The status sits beside the extraction form; focus moves to the review.
    const review = screen.getByRole("heading", { name: "Review assignments" });
    await waitFor(() => expect(document.activeElement).toBe(review));
    const add = screen
      .getByRole("heading", { name: "Add assignments" })
      .closest("section");
    expect(within(add).getByRole("status").textContent).toBe(
      "2 candidate(s) ready for review.",
    );
    expect(screen.getByText("Deadline needs clarification.")).toBeTruthy();

    // Fix the relative date, discard nothing yet, add a manual entry.
    const due = screen.getAllByLabelText("Deadline (local)")[1];
    fireEvent.change(due, { target: { value: "2026-12-04T17:00" } });
    for (const effort of screen.getAllByLabelText("Remaining effort (minutes)"))
      fireEvent.change(effort, { target: { value: "90" } });
    await userEvent.click(screen.getByRole("button", { name: "Add manually" }));
    expect(screen.getByRole("heading", { name: "Candidate 3" })).toBeTruthy();
    await userEvent.click(
      screen.getByRole("button", { name: "Discard candidate 3" }),
    );
    expect(screen.queryByRole("heading", { name: "Candidate 3" })).toBeNull();

    await userEvent.click(
      screen.getByRole("button", { name: "Confirm and save 2 assignments" }),
    );
    await screen.findByText(
      "2 assignments confirmed and saved to your checklist.",
    );
    const [[, options]] = calls(fetchMock, "POST /api/intake/confirm");
    expect(options.headers).toMatchObject(CSRF);
    const body = JSON.parse(options.body);
    expect(body.timezone).toBe(ZONE);
    expect(body.tasks.map((t) => [t.id, t.due, t.minutes])).toEqual([
      ["c1", "2026-11-29T17:00", "90"],
      ["c2", "2026-12-04T17:00", "90"],
    ]);
    expect(screen.queryByRole("heading", { name: "Candidate 1" })).toBeNull();
    expect(
      within(
        screen
          .getByRole("heading", { name: /Remaining-work checklist/ })
          .closest("section"),
      ).getByRole("heading", { name: "Lab report" }),
    ).toBeTruthy();
    await waitFor(() => expect(document.activeElement).toBe(review));
  });

  it("names and focuses the field the server rejected", async () => {
    serve({
      [WORKSPACE]: ok({ tasks: [], busy: [] }),
      "POST /api/intake/parse/text": ok(CANDIDATES),
      "POST /api/intake/confirm": () =>
        reply(422, {
          detail: [
            {
              loc: ["body", "tasks", 1, "due"],
              msg: "Input should be a valid datetime",
              type: "datetime_parsing",
            },
          ],
        }),
    });
    await open();
    await userEvent.type(
      screen.getByLabelText("Assignment instructions"),
      "Problem Set 3",
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Extract assignments" }),
    );
    await screen.findByRole("heading", { name: "Candidate 2" });
    const due = screen.getAllByLabelText("Deadline (local)")[1];
    fireEvent.change(due, { target: { value: "2026-12-04T17:00" } });
    for (const effort of screen.getAllByLabelText("Remaining effort (minutes)"))
      fireEvent.change(effort, { target: { value: "30" } });
    await userEvent.click(
      screen.getByRole("button", { name: "Confirm and save 2 assignments" }),
    );

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toBe(
      "Deadline (task 2): Input should be a valid datetime.",
    );
    // The error sits in the review section, not at the top of the page.
    expect(
      screen
        .getByRole("heading", { name: "Review assignments" })
        .closest("section")
        .contains(alert),
    ).toBe(true);
    await waitFor(() => expect(document.activeElement).toBe(due));
    expect(screen.getByRole("heading", { name: "Candidate 2" })).toBeTruthy();
  });

  it("skips duplicates on re-extract and stops at 30 drafts", async () => {
    const many = Array.from({ length: 29 }, (_, i) => ({
      ...CANDIDATES[0],
      id: `m${i}`,
      title: `Reading ${i + 1}`,
    }));
    serve({
      [WORKSPACE]: ok({ tasks: [], busy: [] }),
      "POST /api/intake/parse/text": [ok(many), ok(CANDIDATES)],
    });
    await open();
    const text = screen.getByLabelText("Assignment instructions");
    await userEvent.type(text, "readings");
    const extract = screen.getByRole("button", { name: "Extract assignments" });
    await userEvent.click(extract);
    await screen.findByRole("heading", { name: "Candidate 29" });
    await userEvent.click(extract);

    const add = screen
      .getByRole("heading", { name: "Add assignments" })
      .closest("section");
    await waitFor(() =>
      expect(within(add).getByRole("status").textContent).toBe(
        "1 candidate(s) ready for review. Review holds at most 30 " +
          "assignments at a time, so 1 was not added. Confirm these first, " +
          "then add the rest.",
      ),
    );
    expect(screen.getByRole("heading", { name: "Candidate 30" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Add manually" }).disabled).toBe(
      true,
    );
    expect(
      screen.getByText(/Review holds at most 30 assignments/, {
        selector: ".hint",
      }),
    ).toBeTruthy();
  });

  it("does not stack identical drafts when the same text is extracted twice", async () => {
    serve({
      [WORKSPACE]: ok({ tasks: [], busy: [] }),
      "POST /api/intake/parse/text": ok(CANDIDATES),
    });
    await open();
    await userEvent.type(
      screen.getByLabelText("Assignment instructions"),
      "same text",
    );
    const extract = screen.getByRole("button", { name: "Extract assignments" });
    await userEvent.click(extract);
    await screen.findByRole("heading", { name: "Candidate 2" });
    await userEvent.click(extract);
    await screen.findByText("2 already in your review list were skipped.");
    expect(screen.queryByRole("heading", { name: "Candidate 3" })).toBeNull();
  });
});

describe("planning messages", () => {
  it("explains why the calendar disappeared when the window changes", async () => {
    serve({
      [WORKSPACE]: ok({ tasks: [TASK], busy: [] }),
      "POST /api/scheduling/preview": ok(DRAFT),
    });
    await open();
    selectPlanningWindow();
    await userEvent.click(
      screen.getByRole("button", { name: "Generate draft" }),
    );
    await screen.findByRole("region", { name: "Weekly schedule" });

    fireEvent.change(screen.getByLabelText("First day of the 14-day window"), {
      target: { value: "2026-11-26" },
    });
    expect(
      screen.getByText(
        "The planning window changed. Generate a draft for the new window.",
      ),
    ).toBeTruthy();
    await userEvent.click(
      screen.getByRole("button", { name: "Generate draft" }),
    );
    await screen.findByRole("region", { name: "Weekly schedule" });
    expect(screen.queryByText(/The planning window changed/)).toBeNull();
  });

  it("keeps the draft while a time zone is half typed", async () => {
    serve({
      [WORKSPACE]: ok({ tasks: [TASK], busy: [] }),
      "POST /api/scheduling/preview": ok(DRAFT),
    });
    await open();
    selectPlanningWindow();
    await userEvent.click(
      screen.getByRole("button", { name: "Generate draft" }),
    );
    await screen.findByRole("region", { name: "Weekly schedule" });

    const zone = screen.getByLabelText("Workspace time zone");
    await userEvent.clear(zone);
    await userEvent.type(zone, "Europe/Ro");
    expect(
      screen.getByRole("region", { name: "Weekly schedule" }),
    ).toBeTruthy();
    // Leaving an unknown zone keeps the old one and says so.
    await userEvent.tab();
    expect(zone.getAttribute("aria-invalid")).toBe("true");
    expect(
      screen.getByText(/is not a time zone this browser knows/),
    ).toBeTruthy();
    expect(
      screen.getByRole("region", { name: "Weekly schedule" }),
    ).toBeTruthy();
    // Finishing a real zone commits it (and clears the old draft).
    await userEvent.type(zone, "me");
    expect(
      screen.queryByRole("region", { name: "Weekly schedule" }),
    ).toBeNull();
    expect(
      document
        .querySelector(".planning-window .hint")
        .textContent.includes("Europe/Rome"),
    ).toBeTruthy();
  });

  it("says the calendar was cleared because saved inputs changed", async () => {
    serve({
      [WORKSPACE]: ok({ tasks: [TASK], busy: [] }),
      "POST /api/scheduling/preview": ok(DRAFT),
      "POST /api/intake/tasks/lab/work": ok({ logged_minutes: 30 }),
    });
    await open();
    selectPlanningWindow();
    await userEvent.click(
      screen.getByRole("button", { name: "Generate draft" }),
    );
    await screen.findByRole("region", { name: "Weekly schedule" });
    await userEvent.click(
      screen.getByRole("button", { name: "Log completed work" }),
    );
    expect(await screen.findByText(/Your saved inputs changed/)).toBeTruthy();
    expect(
      screen.queryByRole("region", { name: "Weekly schedule" }),
    ).toBeNull();
    // Progress feedback sits with the assignment, focus on its heading.
    const article = screen
      .getByRole("heading", { name: "Lab report" })
      .closest("article");
    expect(within(article).getByRole("status").textContent).toBe(
      "Progress saved.",
    );
    await waitFor(() =>
      expect(document.activeElement).toBe(
        within(article).getByRole("heading", { name: "Lab report" }),
      ),
    );
  });

  it("shows the server's explanation and added or removed sessions", async () => {
    const replanned = {
      ...DRAFT,
      version_id: "draft-b",
      explanation: "Lab report: moved because Thursday evening is blocked.",
      changes: {
        moved: [],
        added: [],
        removed: DRAFT.result.sessions,
      },
      result: { ...DRAFT.result, sessions: [] },
    };
    serve({
      [WORKSPACE]: ok({ tasks: [TASK], busy: [] }),
      "POST /api/scheduling/preview": ok(DRAFT),
      "POST /api/scheduling/versions/draft-a/replan": ok(replanned),
    });
    await open();
    selectPlanningWindow();
    await userEvent.click(
      screen.getByRole("button", { name: "Generate draft" }),
    );
    await userEvent.click(
      await screen.findByRole("button", { name: "Replan schedule" }),
    );
    expect(
      await screen.findByText(
        "Lab report: moved because Thursday evening is blocked.",
      ),
    ).toBeTruthy();
    expect(screen.getByText("Removed:").closest("li").textContent).toMatch(
      /^Removed: Lab report · Wed, Nov 25, 10:30 EST$/,
    );
  });

  it("explains why the work cannot fit", async () => {
    serve({
      [WORKSPACE]: ok({ tasks: [TASK], busy: [] }),
      "POST /api/scheduling/preview": ok({
        ...DRAFT,
        version_id: null,
        explanation: "Lab report needs 60 minutes but only 30 are free.",
        result: { status: "infeasible", sessions: [], violations: [] },
      }),
    });
    await open();
    selectPlanningWindow();
    await userEvent.click(
      screen.getByRole("button", { name: "Generate draft" }),
    );
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain(
      "The confirmed work cannot fit within this planning window.",
    );
    expect(alert.textContent).toContain(
      "Lab report needs 60 minutes but only 30 are free.",
    );
  });

  it("announces approval and moves focus to the separate download button", async () => {
    const fetchMock = serve({
      [WORKSPACE]: ok({ tasks: [TASK], busy: [] }),
      "POST /api/scheduling/preview": ok(DRAFT),
      "POST /api/scheduling/versions/draft-a/approve": ok({
        version_id: "draft-a",
        approved_at: "2026-11-25T15:00:00Z",
      }),
    });
    await open();
    selectPlanningWindow();
    await userEvent.click(
      screen.getByRole("button", { name: "Generate draft" }),
    );
    const status = () =>
      screen
        .getByRole("heading", { name: "Plan study time" })
        .closest("section")
        .querySelector(".status-line");
    await waitFor(() =>
      expect(status().textContent).toBe("Draft ready for review."),
    );
    const approve = screen.getByRole("button", {
      name: /^Approve draft from \d{1,2}:\d{2}/,
    });
    await userEvent.click(approve);
    const download = await screen.findByRole("button", {
      name: "Download .ics",
    });
    expect(status().textContent).toBe("Plan approved.");
    await waitFor(() => expect(document.activeElement).toBe(download));
    // Scheduling writes carry the CSRF header like every other write.
    for (const key of [
      "POST /api/scheduling/preview",
      "POST /api/scheduling/versions/draft-a/approve",
    ]) {
      const [[, options]] = calls(fetchMock, key);
      expect(options.headers).toMatchObject(CSRF);
    }
  });

  it("labels a restored approval whose inputs changed", async () => {
    serve({
      [WORKSPACE]: ok({ tasks: [TASK], busy: [] }),
      "GET /api/scheduling/versions/latest-approved": ok({
        plan: {
          version_id: "draft-a",
          approved_at: "2026-11-25T15:00:00Z",
          start_date: START,
          timezone: ZONE,
          sessions: DRAFT.result.sessions,
          titles: null,
          inputs_changed: true,
        },
      }),
    });
    await open();
    expect(await screen.findByText("Approved, now out of date.")).toBeTruthy();
    // Missing titles must not crash the calendar.
    expect(
      screen.getByRole("region", { name: "Weekly schedule" }),
    ).toBeTruthy();
  });

  it("keeps the rest of the page working when the schedule panel crashes", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    serve({
      [WORKSPACE]: ok({ tasks: [TASK], busy: [] }),
      "POST /api/scheduling/preview": ok({
        ...DRAFT,
        result: {
          ...DRAFT.result,
          sessions: [{ task_id: "lab", start: "garbage", end: "garbage" }],
        },
      }),
    });
    await open();
    selectPlanningWindow();
    await userEvent.click(
      screen.getByRole("button", { name: "Generate draft" }),
    );
    expect(
      (await screen.findByText(/Something went wrong in the schedule/))
        .textContent,
    ).toBeTruthy();
    expect(screen.getByRole("button", { name: "Reload page" })).toBeTruthy();
    expect(intake().disabled).toBe(false);
    expect(screen.getByLabelText("Assignment instructions")).toBeTruthy();
  });
});

describe("page-wide busy lock", () => {
  it("disables progress logging while the assistant is mid-turn", async () => {
    let finish;
    serve({
      [WORKSPACE]: ok({ tasks: [TASK], busy: [] }),
      "GET /api/agent/history": ok({
        messages: [],
        actions: [],
        proposals: [],
        configured: true,
      }),
      "POST /api/agent/chat": () => new Promise((r) => (finish = r)),
    });
    await open();
    const box = await screen.findByRole("textbox", { name: "Message" });
    await waitFor(() => expect(box.disabled).toBe(false));
    await userEvent.type(box, "Plan my week");
    await userEvent.click(screen.getByRole("button", { name: "Send" }));

    const log = screen.getByRole("button", { name: "Log completed work" });
    await waitFor(() =>
      expect(log.closest("fieldset[disabled]") !== null).toBe(true),
    );
    expect(
      screen
        .getByLabelText("Minutes worked on Lab report")
        .closest("fieldset[disabled]") !== null,
    ).toBe(true);
    expect(
      screen.getByRole("button", { name: "Remove Lab report" }).disabled,
    ).toBe(true);
    expect(
      screen.getByRole("button", { name: "Generate draft" }).disabled,
    ).toBe(true);
    finish(
      reply(200, {
        turn: "t",
        outcome: "answer",
        reply: "Done.",
        proposals: [],
        candidates: [],
        actions: [],
      }),
    );
    await waitFor(() =>
      expect(log.closest("fieldset[disabled]") !== null).toBe(false),
    );
  });

  it("disables progress logging and the assistant while a draft is generating", async () => {
    let finish;
    serve({
      [WORKSPACE]: ok({ tasks: [TASK], busy: [] }),
      "GET /api/agent/history": ok({
        messages: [],
        actions: [],
        proposals: [],
        configured: true,
      }),
      "POST /api/scheduling/preview": () => new Promise((r) => (finish = r)),
    });
    await open();
    selectPlanningWindow();
    const box = await screen.findByRole("textbox", { name: "Message" });
    await waitFor(() => expect(box.disabled).toBe(false));
    await userEvent.click(
      screen.getByRole("button", { name: "Generate draft" }),
    );

    const log = screen.getByRole("button", { name: "Log completed work" });
    await waitFor(() =>
      expect(log.closest("fieldset[disabled]") !== null).toBe(true),
    );
    expect(box.disabled).toBe(true);
    expect(intake().disabled).toBe(true);
    finish(reply(200, DRAFT));
    await waitFor(() =>
      expect(log.closest("fieldset[disabled]") !== null).toBe(false),
    );
    expect(box.disabled).toBe(false);
    expect(intake().disabled).toBe(false);
  });
});

describe("removing data", () => {
  it("removes an assignment after confirmation and refreshes", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const fetchMock = serve({
      [WORKSPACE]: [
        ok({ tasks: [TASK], busy: [] }),
        ok({ tasks: [], busy: [] }),
      ],
      "DELETE /api/intake/tasks/lab": noContent(),
    });
    await open();
    await userEvent.click(
      screen.getByRole("button", { name: "Remove Lab report" }),
    );
    await screen.findByText("Removed “Lab report”.");
    expect(screen.getByText("No assignments saved yet.")).toBeTruthy();
    const removals = calls(fetchMock, "DELETE /api/intake/tasks/lab");
    expect(removals).toHaveLength(1);
    expect(removals[0][1].headers).toMatchObject(CSRF);
    await waitFor(() =>
      expect(document.activeElement).toBe(
        screen.getByRole("heading", { name: /Remaining-work checklist/ }),
      ),
    );
  });

  it("hides removal when the server has no delete route", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    serve({
      [WORKSPACE]: ok({ tasks: [TASK], busy: [] }),
      "DELETE /api/intake/tasks/lab": () =>
        reply(405, { detail: "Method Not Allowed" }),
    });
    await open();
    await userEvent.click(
      screen.getByRole("button", { name: "Remove Lab report" }),
    );
    expect((await screen.findByRole("alert")).textContent).toBe(
      "Removing assignments is not available on this server.",
    );
    expect(
      screen.queryByRole("button", { name: "Remove Lab report" }),
    ).toBeNull();
  });

  it("removes one calendar's busy times by source", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const busy = [
      {
        source: "classes & labs.ics",
        start: "2026-11-25T15:00:00Z",
        end: "2026-11-25T16:00:00Z",
      },
      {
        source: "classes & labs.ics",
        start: "2026-11-25T15:00:00Z",
        end: "2026-11-25T16:00:00Z",
      },
    ];
    const fetchMock = serve({
      [WORKSPACE]: [ok({ tasks: [], busy }), ok({ tasks: [], busy: [] })],
      "DELETE /api/intake/calendars/classes%20%26%20labs.ics": noContent(),
    });
    await open();
    await userEvent.click(
      screen.getByRole("button", {
        name: "Remove calendar classes & labs.ics",
      }),
    );
    await screen.findByText("Removed the busy times from classes & labs.ics.");
    expect(screen.getByText("No busy intervals saved yet.")).toBeTruthy();
    expect(
      calls(fetchMock, "DELETE /api/intake/calendars/classes%20%26%20labs.ics"),
    ).toHaveLength(1);
  });

  it("treats a calendar removed elsewhere as already removed", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const busy = [
      {
        source: "classes.ics",
        start: "2026-11-25T15:00:00Z",
        end: "2026-11-25T16:00:00Z",
      },
    ];
    serve({
      [WORKSPACE]: [ok({ tasks: [], busy }), ok({ tasks: [], busy: [] })],
      "DELETE /api/intake/calendars/classes.ics": () =>
        reply(404, { detail: "Calendar not found." }),
    });
    await open();
    await userEvent.click(
      screen.getByRole("button", { name: "Remove calendar classes.ics" }),
    );
    await screen.findByText(
      "The busy times from classes.ics were already removed.",
    );
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByText("No busy intervals saved yet.")).toBeTruthy();
    // The route exists, so removal stays available.
    expect(screen.queryByText(/not available on this server/)).toBeNull();
  });

  it("lists what is deleted and starts over after deleting everything", async () => {
    const fetchMock = serve({
      [WORKSPACE]: [
        ok({ tasks: [TASK], busy: [] }),
        ok({ tasks: [], busy: [] }),
      ],
      "DELETE /api/intake/workspace": noContent(),
    });
    await open();
    const opener = screen.getByRole("button", { name: "Delete all my data" });
    await userEvent.click(opener);
    const dialog = screen.getByRole("alertdialog", {
      name: "Delete all your data?",
    });
    expect(within(dialog).getAllByRole("listitem").length).toBeGreaterThan(3);
    expect(document.activeElement).toBe(
      within(dialog).getByRole("button", { name: "Cancel" }),
    );
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(document.activeElement).toBe(
      screen.getByRole("button", { name: "Delete all my data" }),
    );
    expect(calls(fetchMock, "DELETE /api/intake/workspace")).toHaveLength(0);

    await userEvent.click(
      screen.getByRole("button", { name: "Delete all my data" }),
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Delete everything" }),
    );
    await screen.findByText(
      "All your data was deleted. This page now shows an empty workspace.",
    );
    expect(screen.getByText("No assignments saved yet.")).toBeTruthy();
    expect(calls(fetchMock, "DELETE /api/intake/workspace")).toHaveLength(1);
  });
  it("locks the delete confirmation while another action is running", async () => {
    let finish;
    const fetchMock = serve({
      [WORKSPACE]: ok({ tasks: [TASK], busy: [] }),
      "POST /api/scheduling/preview": () =>
        new Promise((resolve) => (finish = () => resolve(reply(200, DRAFT)))),
      "DELETE /api/intake/workspace": noContent(),
    });
    await open();
    selectPlanningWindow();
    await userEvent.click(
      screen.getByRole("button", { name: "Delete all my data" }),
    );
    const confirm = screen.getByRole("button", { name: "Delete everything" });
    expect(confirm.disabled).toBe(false);
    // A draft request started while the dialog is open makes the page busy.
    await userEvent.click(
      screen.getByRole("button", { name: "Generate draft" }),
    );
    await waitFor(() => expect(confirm.disabled).toBe(true));
    fireEvent.click(confirm);
    expect(calls(fetchMock, "DELETE /api/intake/workspace")).toHaveLength(0);
    finish();
    await waitFor(() => expect(confirm.disabled).toBe(false));
  });
});

describe("study limits", () => {
  it("stays hidden when the server has no constraints route", async () => {
    serve({ [WORKSPACE]: ok({ tasks: [], busy: [] }) });
    await open();
    await waitFor(() =>
      expect(
        screen.queryByRole("heading", { name: "Study limits" }),
      ).toBeNull(),
    );
  });

  it("edits the daily limit and blocked periods in the planning zone", async () => {
    const saved = {
      daily_max_minutes: 120,
      blocked: [
        {
          start: "2026-11-26T23:00:00Z",
          end: "2026-11-27T02:00:00Z",
          label: "Club",
        },
      ],
    };
    const fetchMock = serve({
      [WORKSPACE]: ok({ tasks: [TASK], busy: [] }),
      [`GET ${CONSTRAINTS}`]: ok(saved),
      [`PUT ${CONSTRAINTS}`]: (options) => reply(200, JSON.parse(options.body)),
    });
    await open();
    selectPlanningWindow();
    const section = (
      await screen.findByRole("heading", { name: "Study limits" })
    ).closest("section");
    const limits = within(section);
    await waitFor(() =>
      expect(limits.getByLabelText("Most study time per day").value).toBe(
        "120",
      ),
    );
    // Shown as local wall time in the planning zone.
    expect(limits.getAllByLabelText("Starts")[0].value).toBe(
      "2026-11-26T18:00",
    );
    expect(limits.queryByLabelText("Study hours start")).toBeNull();

    await userEvent.selectOptions(
      limits.getByLabelText("Most study time per day"),
      "90",
    );
    await userEvent.click(
      limits.getByRole("button", { name: "Add blocked period" }),
    );
    fireEvent.change(limits.getAllByLabelText("Starts")[1], {
      target: { value: "2026-11-28T09:00" },
    });
    fireEvent.change(limits.getAllByLabelText("Ends")[1], {
      target: { value: "2026-11-28T12:30" },
    });
    await userEvent.click(limits.getByRole("button", { name: "Save limits" }));

    expect(
      await limits.findByText(/Study limits saved. Replan the schedule/),
    ).toBeTruthy();
    const [[, options]] = calls(fetchMock, `PUT ${CONSTRAINTS}`);
    expect(JSON.parse(options.body)).toEqual({
      daily_max_minutes: 90,
      blocked: [
        saved.blocked[0],
        {
          start: "2026-11-28T09:00:00-05:00",
          end: "2026-11-28T12:30:00-05:00",
          label: "",
        },
      ],
    });
  });

  it("offers study hours only when the server reports them", async () => {
    const fetchMock = serve({
      [WORKSPACE]: ok({ tasks: [], busy: [] }),
      [`GET ${CONSTRAINTS}`]: ok({
        daily_max_minutes: null,
        blocked: [],
        study_start: "08:00",
        study_end: null,
      }),
      [`PUT ${CONSTRAINTS}`]: (options) => reply(200, JSON.parse(options.body)),
    });
    await open();
    const end = await screen.findByLabelText("Study hours end");
    const start = screen.getByLabelText("Study hours start");
    expect(start.value).toBe("08:00");
    // The server takes 30-minute steps; the browser flags other times.
    for (const input of [start, end])
      expect(input.getAttribute("step")).toBe("1800");
    fireEvent.change(end, { target: { value: "22:00" } });
    await userEvent.click(screen.getByRole("button", { name: "Save limits" }));
    await screen.findByText(/Study limits saved/);
    const [[, options]] = calls(fetchMock, `PUT ${CONSTRAINTS}`);
    expect(JSON.parse(options.body)).toEqual({
      daily_max_minutes: null,
      blocked: [],
      study_start: "08:00",
      study_end: "22:00",
    });
  });

  it("shows a validation error beside the editor and focuses the period", async () => {
    serve({
      [WORKSPACE]: ok({ tasks: [], busy: [] }),
      [`GET ${CONSTRAINTS}`]: ok({ daily_max_minutes: null, blocked: [] }),
      [`PUT ${CONSTRAINTS}`]: () =>
        reply(422, {
          detail: [
            {
              loc: ["body", "blocked", 0],
              msg: "Value error, A blocked period must end after it starts.",
            },
          ],
        }),
    });
    await open();
    await userEvent.click(
      await screen.findByRole("button", { name: "Add blocked period" }),
    );
    const startInput = screen.getByLabelText("Starts");
    fireEvent.change(startInput, { target: { value: "2026-11-28T12:00" } });
    fireEvent.change(screen.getByLabelText("Ends"), {
      target: { value: "2026-11-28T09:00" },
    });
    await userEvent.click(screen.getByRole("button", { name: "Save limits" }));
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toBe(
      "Blocked period 1: A blocked period must end after it starts.",
    );
    await waitFor(() => expect(document.activeElement).toBe(startInput));
  });
});
