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
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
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
/** A task still open in the real clock, for the page summary. */
const LATER = { ...TASK, due: "2099-01-06T16:00:00Z" };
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
    "GET /api/intake/documents": notFound(),
    [`GET ${CONSTRAINTS}`]: notFound(),
    "GET /api/scheduling/feed": notFound(),
    "GET /api/scheduling/reminders": notFound(),
    "GET /api/scheduling/pace": notFound(),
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

/** Open the settings drawer. */
async function openSettings() {
  await userEvent.click(screen.getByRole("button", { name: "Settings" }));
  return within(screen.getByRole("dialog", { name: "Settings" }));
}

/** Close the settings drawer. */
async function closeSettings() {
  await userEvent.click(screen.getByRole("button", { name: "Close" }));
}

/** Change the first day of the window in Settings. */
async function changeStartDay(value) {
  const settings = await openSettings();
  fireEvent.change(settings.getByLabelText("Plans start on"), {
    target: { value },
  });
  await closeSettings();
}

/** Choose a fixed planning window (the device's may differ). */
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

/** The "Your plan" panel. */
const plan = () => within(screen.getByRole("region", { name: "Your plan" }));

/** Click the plan panel's first-plan button. */
async function makePlan() {
  await userEvent.click(
    await plan().findByRole("button", { name: "Make my plan" }),
  );
}

/** Open the log form for an assignment and log the default amount. */
async function logTime(title = "Lab report") {
  const item = screen.getByRole("listitem", { name: title });
  await userEvent.click(within(item).getByRole("button", { name: "Log time" }));
  await userEvent.click(
    within(item).getByRole("button", { name: "Log completed work" }),
  );
}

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

describe("extraction time zone", () => {
  // One test per upload kind: each pays for its own page load and keystrokes
  // within the default test timeout, so a slow machine cannot tip a combined
  // test over it.
  it("sends the workspace zone with pasted text", async () => {
    const fetchMock = serve({
      [WORKSPACE]: ok({ tasks: [], busy: [] }),
      "POST /api/intake/parse/text": ok(CANDIDATES),
    });
    await open();
    await selectPlanningWindow();

    // Paste is one event; typing it key by key costs a timer per character.
    await userEvent.click(
      screen.getByLabelText("Paste assignment instructions"),
    );
    await userEvent.paste("Lab 4 due Dec 4, 2026 at 5:00 PM ET");
    await userEvent.click(
      screen.getByRole("button", { name: "Find assignments" }),
    );
    await screen.findByRole("heading", { name: "Check details" });
    const [, textOptions] = calls(fetchMock, "POST /api/intake/parse/text")[0];
    expect(JSON.parse(textOptions.body)).toEqual({
      text: "Lab 4 due Dec 4, 2026 at 5:00 PM ET",
      timezone: ZONE,
    });
  });

  it("sends the workspace zone with an uploaded PDF", async () => {
    const fetchMock = serve({
      [WORKSPACE]: ok({ tasks: [], busy: [] }),
      "POST /api/intake/parse/pdf": ok(CANDIDATES),
    });
    await open();
    await selectPlanningWindow();

    await userEvent.upload(
      screen.getByLabelText("Syllabus or assignment PDF"),
      new File(["%PDF"], "syllabus.pdf", { type: "application/pdf" }),
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Find assignments" }),
    );
    await waitFor(() =>
      expect(calls(fetchMock, "POST /api/intake/parse/pdf")).toHaveLength(1),
    );
    const [, pdfOptions] = calls(fetchMock, "POST /api/intake/parse/pdf")[0];
    expect(pdfOptions.body.get("timezone")).toBe(ZONE);
    expect(pdfOptions.body.get("file").name).toBe("syllabus.pdf");
  });
});

/** A parse reply carrying extra response headers. */
const parsed = (rows, headers) => () =>
  new Response(JSON.stringify(rows), {
    status: 200,
    headers: { "Content-Type": "application/json", ...headers },
  });

/** Paste text and press "Find assignments". */
async function findAssignments() {
  await userEvent.type(
    screen.getByLabelText("Paste assignment instructions"),
    "Lab 4 due Dec 4, 2026 at 5:00 PM ET",
  );
  await userEvent.click(
    screen.getByRole("button", { name: "Find assignments" }),
  );
  await screen.findByRole("heading", { name: "Check details" });
}

describe("grounded reading", () => {
  it("sends the saved key only in headers, never in the URL or body", async () => {
    const fetchMock = serve({
      [WORKSPACE]: ok({ tasks: [], busy: [] }),
      "POST /api/intake/parse/text": ok(CANDIDATES),
    });
    await open();
    await selectPlanningWindow();
    await findAssignments();
    const [[path, options]] = calls(fetchMock, "POST /api/intake/parse/text");
    expect(path).not.toContain("SENTINEL");
    expect(options.body).not.toContain("SENTINEL");
    expect(options.headers).toMatchObject({
      "Content-Type": "application/json",
      "X-Model-Provider": "gemini",
      "X-Model-Name": "gemini-3-flash-preview",
      "X-Model-Key": "SENTINEL-ui-key-0000",
      ...CSRF,
    });
  });

  it("says reading can take a minute or two while the model works", async () => {
    let finish = () => {};
    const slow = () =>
      new Promise((resolve) => {
        finish = () => resolve(reply(200, CANDIDATES));
      });
    serve({
      [WORKSPACE]: ok({ tasks: [], busy: [] }),
      "POST /api/intake/parse/text": slow,
    });
    await open();
    await selectPlanningWindow();
    await userEvent.type(
      screen.getByLabelText("Paste assignment instructions"),
      "Lab 4 due Dec 4, 2026 at 5:00 PM ET",
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Find assignments" }),
    );
    await screen.findByText(
      "Reading your syllabus… this can take a minute or two",
    );
    finish();
    await screen.findByRole("heading", { name: "Check details" });
  });

  it("sends the key with PDFs and no Content-Type", async () => {
    const fetchMock = serve({
      [WORKSPACE]: ok({ tasks: [], busy: [] }),
      "POST /api/intake/parse/pdf": ok(CANDIDATES),
    });
    await open();
    await selectPlanningWindow();
    await userEvent.upload(
      screen.getByLabelText("Syllabus or assignment PDF"),
      new File(["%PDF"], "syllabus.pdf", { type: "application/pdf" }),
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Find assignments" }),
    );
    await screen.findByRole("heading", { name: "Check details" });
    const [[, options]] = calls(fetchMock, "POST /api/intake/parse/pdf");
    expect(options.headers["X-Model-Key"]).toBe("SENTINEL-ui-key-0000");
    expect(options.headers["Content-Type"]).toBeUndefined();
  });

  it("sends no model headers when no key is saved", async () => {
    sessionStorage.clear();
    const fetchMock = serve({
      [WORKSPACE]: ok({ tasks: [], busy: [] }),
      "POST /api/intake/parse/text": ok(CANDIDATES),
    });
    await open();
    await selectPlanningWindow();
    await findAssignments();
    const [[, options]] = calls(fetchMock, "POST /api/intake/parse/text");
    expect(Object.keys(options.headers)).not.toContain("X-Model-Key");
    expect(options.headers).toMatchObject(CSRF);
  });

  it("explains a fallback and instruction-like text beside the result", async () => {
    serve({
      [WORKSPACE]: ok({ tasks: [], busy: [] }),
      "POST /api/intake/parse/text": parsed(CANDIDATES, {
        "X-Intake-Fallback": "rate_limited",
        "X-Intake-Flags": "instruction_like",
      }),
    });
    await open();
    await selectPlanningWindow();
    await findAssignments();
    const status = screen.getAllByRole("status").map((el) => el.textContent);
    const text = status.join(" ");
    expect(text).toContain("2 assignments found. Check the details below");
    expect(text).toContain(
      "The assistant couldn't read this, so the built-in reader was used. The assistant is busy right now.",
    );
    expect(text).toContain(
      "Parts of this document read like instructions; they were treated as text only.",
    );
  });

  it("offers a suggested date, applies it only on click, and does not send it", async () => {
    const fetchMock = serve({
      [WORKSPACE]: [
        ok({ tasks: [], busy: [] }),
        ok({ tasks: [TASK], busy: [] }),
      ],
      "POST /api/intake/parse/text": ok([
        { ...CANDIDATES[0], minutes: 90 },
        {
          ...CANDIDATES[1],
          minutes: 90,
          suggested_due: "2026-11-29T17:00",
        },
      ]),
      "POST /api/intake/confirm": ok({ saved: 2 }),
    });
    await open();
    await selectPlanningWindow();
    await findAssignments();
    const due = screen.getAllByLabelText("Due")[1];
    expect(due.value).toBe("");
    await userEvent.click(
      screen.getByRole("button", { name: "Use this date (Nov 29, 2026)" }),
    );
    expect(due.value).toBe("2026-11-29T17:00");
    expect(screen.queryByRole("button", { name: /Use this date/ })).toBeNull();

    await userEvent.click(
      screen.getByRole("button", { name: "Save 2 assignments" }),
    );
    await screen.findByText("2 assignments saved. Next, make your plan.");
    const [[, options]] = calls(fetchMock, "POST /api/intake/confirm");
    const tasks = JSON.parse(options.body).tasks;
    expect(tasks[1].due).toBe("2026-11-29T17:00");
    for (const task of tasks) expect(task).not.toHaveProperty("suggested_due");
  });

  it("labels each draft by reader and keeps it out of the confirm body", async () => {
    const fetchMock = serve({
      [WORKSPACE]: [
        ok({ tasks: [], busy: [] }),
        ok({ tasks: [TASK], busy: [] }),
      ],
      "POST /api/intake/parse/text": ok([
        { ...CANDIDATES[0], minutes: 90, reader: "assistant" },
        {
          ...CANDIDATES[1],
          due: "2026-12-04T17:00",
          minutes: 90,
          reader: "built-in",
        },
      ]),
      "POST /api/intake/confirm": ok({ saved: 2 }),
    });
    await open();
    await selectPlanningWindow();
    await findAssignments();
    expect(screen.getByText("Read by the assistant")).toBeTruthy();
    expect(screen.getByText("Read by the built-in reader")).toBeTruthy();
    expect(screen.getAllByText("From the document")).toHaveLength(2);
    expect(
      JSON.parse(localStorage.getItem("deadline-rescue:review"))[0].reader,
    ).toBe("assistant");

    await userEvent.click(
      screen.getByRole("button", { name: "Save 2 assignments" }),
    );
    await screen.findByText("2 assignments saved. Next, make your plan.");
    const [[, options]] = calls(fetchMock, "POST /api/intake/confirm");
    for (const task of JSON.parse(options.body).tasks)
      expect(task).not.toHaveProperty("reader");
  });

  it("sends the document id back and explains when its text was not kept", async () => {
    const document = "d".repeat(64);
    const fetchMock = serve({
      [WORKSPACE]: [
        ok({ tasks: [], busy: [] }),
        ok({ tasks: [TASK], busy: [] }),
      ],
      "POST /api/intake/parse/text": ok(
        CANDIDATES.map((c) => ({
          ...c,
          due: "2026-12-04T17:00",
          minutes: 60,
          document,
        })),
      ),
      "POST /api/intake/confirm": ok({
        confirmed: 2,
        documents_kept: 0,
        documents_skipped: 1,
      }),
    });
    await open();
    await selectPlanningWindow();
    await findAssignments();
    await userEvent.click(
      screen.getByRole("button", { name: "Save 2 assignments" }),
    );
    expect(
      await screen.findByText(/only see short excerpts from one document/),
    ).toBeTruthy();
    const [[, options]] = calls(fetchMock, "POST /api/intake/confirm");
    for (const task of JSON.parse(options.body).tasks)
      expect(task.document).toBe(document);
  });

  it("shows no label for drafts without a reader", async () => {
    serve({
      [WORKSPACE]: ok({ tasks: [], busy: [] }),
      "POST /api/intake/parse/text": ok(CANDIDATES),
    });
    await open();
    await selectPlanningWindow();
    await findAssignments();
    expect(screen.queryByText(/^Read by/)).toBeNull();
  });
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
    await selectPlanningWindow();

    await userEvent.type(
      screen.getByLabelText("Paste assignment instructions"),
      "Problem Set 3 due November 29",
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Find assignments" }),
    );

    // The add form folds away; the status and focus move to the review.
    const review = await screen.findByRole("heading", {
      name: "Check details",
    });
    await waitFor(() => expect(document.activeElement).toBe(review));
    const reviewPanel = review.closest("section");
    expect(within(reviewPanel).getAllByRole("status")[0].textContent).toBe(
      "2 assignments found. Check the details below.",
    );
    expect(
      screen.getByText("The text didn’t say clearly. When is it due?"),
    ).toBeTruthy();
    // Unsaved drafts are kept in case the page reloads.
    expect(
      JSON.parse(localStorage.getItem("deadline-rescue:review")),
    ).toHaveLength(2);

    // Fix the relative date, then try a quick estimate and exact hours.
    const due = screen.getAllByLabelText("Due")[1];
    fireEvent.change(due, { target: { value: "2026-12-04T17:00" } });
    await userEvent.click(
      within(
        screen.getByRole("group", { name: "Quick estimates for assignment 1" }),
      ).getByRole("button", { name: "2 hours" }),
    );
    for (const effort of screen.getAllByLabelText("Time needed (hours)"))
      fireEvent.change(effort, { target: { value: "1.5" } });
    await userEvent.click(
      screen.getByRole("button", { name: "Add one by hand" }),
    );
    expect(screen.getByRole("heading", { name: "Assignment 3" })).toBeTruthy();
    await userEvent.click(
      screen.getByRole("button", { name: "Discard assignment 3" }),
    );
    expect(screen.queryByRole("heading", { name: "Assignment 3" })).toBeNull();

    await userEvent.click(
      screen.getByRole("button", { name: "Save 2 assignments" }),
    );
    await screen.findByText("2 assignments saved. Next, make your plan.");
    const [[, options]] = calls(fetchMock, "POST /api/intake/confirm");
    expect(options.headers).toMatchObject(CSRF);
    const body = JSON.parse(options.body);
    expect(body.timezone).toBe(ZONE);
    expect(body.tasks.map((t) => [t.id, t.due, t.minutes])).toEqual([
      ["c1", "2026-11-29T17:00", "90"],
      ["c2", "2026-12-04T17:00", "90"],
    ]);
    expect(screen.queryByRole("heading", { name: "Assignment 1" })).toBeNull();
    expect(localStorage.getItem("deadline-rescue:review")).toBeNull();
    expect(
      within(
        screen
          .getByRole("heading", { name: "Your assignments" })
          .closest("section"),
      ).getByRole("heading", { name: "Lab report" }),
    ).toBeTruthy();
    await waitFor(() =>
      expect(document.activeElement).toBe(
        screen.getByRole("heading", { name: "Your plan" }),
      ),
    );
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
      screen.getByLabelText("Paste assignment instructions"),
      "Problem Set 3",
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Find assignments" }),
    );
    await screen.findByRole("heading", { name: "Assignment 2" });
    const due = screen.getAllByLabelText("Due")[1];
    fireEvent.change(due, { target: { value: "2026-12-04T17:00" } });
    for (const effort of screen.getAllByLabelText("Time needed (hours)"))
      fireEvent.change(effort, { target: { value: "0.5" } });
    await userEvent.click(
      screen.getByRole("button", { name: "Save 2 assignments" }),
    );

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toBe(
      "Due date (task 2): Input should be a valid datetime.",
    );
    // The error sits in the review section, not at the top of the page.
    expect(
      screen
        .getByRole("heading", { name: "Check details" })
        .closest("section")
        .contains(alert),
    ).toBe(true);
    await waitFor(() => expect(document.activeElement).toBe(due));
    expect(screen.getByRole("heading", { name: "Assignment 2" })).toBeTruthy();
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
    await userEvent.type(
      screen.getByLabelText("Paste assignment instructions"),
      "readings",
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Find assignments" }),
    );
    await screen.findByRole("heading", { name: "Assignment 29" });
    // The add form folded away; open it again to extract more.
    await userEvent.click(screen.getByRole("button", { name: "Add more" }));
    await userEvent.type(
      screen.getByLabelText("Paste assignment instructions"),
      "more",
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Find assignments" }),
    );

    const review = screen
      .getByRole("heading", { name: "Check details" })
      .closest("section");
    await waitFor(() =>
      expect(within(review).getAllByRole("status")[0].textContent).toBe(
        "1 assignment found. Check the details below. Review holds at most " +
          "30 assignments at a time, so 1 was not added. Save these first, " +
          "then add the rest.",
      ),
    );
    expect(screen.getByRole("heading", { name: "Assignment 30" })).toBeTruthy();
    expect(
      screen.getByRole("button", { name: "Add one by hand" }).disabled,
    ).toBe(true);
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
    for (let i = 0; i < 2; i += 1) {
      if (i)
        await userEvent.click(screen.getByRole("button", { name: "Add more" }));
      await userEvent.type(
        screen.getByLabelText("Paste assignment instructions"),
        "same text",
      );
      await userEvent.click(
        screen.getByRole("button", { name: "Find assignments" }),
      );
      await screen.findByRole("heading", { name: "Assignment 2" });
    }
    await screen.findByText("2 already in your review list were skipped.");
    expect(screen.queryByRole("heading", { name: "Assignment 3" })).toBeNull();
  });
});

describe("planning messages", () => {
  it("explains why the calendar disappeared when the window changes", async () => {
    serve({
      [WORKSPACE]: ok({ tasks: [TASK], busy: [] }),
      "POST /api/scheduling/preview": ok(DRAFT),
    });
    await open();
    await selectPlanningWindow();
    await makePlan();
    await screen.findByRole("region", { name: "Weekly schedule" });

    await changeStartDay("2026-11-26");
    expect(
      screen.getByText(
        "The planning dates changed. Make a plan for the new dates.",
      ),
    ).toBeTruthy();
    // The old draft is still the replan baseline, so starting over is the
    // quieter option next to "Replan".
    await userEvent.click(plan().getByRole("button", { name: "Start fresh" }));
    await screen.findByRole("region", { name: "Weekly schedule" });
    expect(screen.queryByText(/The planning dates changed/)).toBeNull();
  });

  it("keeps the draft while a time zone is half typed", async () => {
    serve({
      [WORKSPACE]: ok({ tasks: [TASK], busy: [] }),
      "POST /api/scheduling/preview": ok(DRAFT),
    });
    await open();
    await selectPlanningWindow();
    await makePlan();
    await screen.findByRole("region", { name: "Weekly schedule" });

    const settings = await openSettings();
    const zone = settings.getByLabelText("Time zone");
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
        .textContent.includes("Central European Time"),
    ).toBeTruthy();
  });

  it("says the calendar was cleared because saved inputs changed", async () => {
    serve({
      [WORKSPACE]: ok({ tasks: [TASK], busy: [] }),
      "POST /api/scheduling/preview": ok(DRAFT),
      "POST /api/intake/tasks/lab/work": ok({ logged_minutes: 30 }),
    });
    await open();
    await selectPlanningWindow();
    await makePlan();
    await screen.findByRole("region", { name: "Weekly schedule" });
    await logTime();
    expect(await screen.findByText(/Your details changed/)).toBeTruthy();
    expect(
      screen.queryByRole("region", { name: "Weekly schedule" }),
    ).toBeNull();
    // Progress feedback sits with the assignment, focus on its heading.
    const article = screen.getByRole("listitem", { name: "Lab report" });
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
      "POST /api/intake/tasks/lab/work": ok({ logged_minutes: 30 }),
    });
    await open();
    await selectPlanningWindow();
    await makePlan();
    await plan().findByRole("button", { name: "Approve this plan" });
    // A draft that was just made has nothing to keep, so no replan yet.
    expect(
      plan().queryByRole("button", { name: "Replan, keeping what I can" }),
    ).toBeNull();
    // Logging time changes the inputs; replanning keeps what still fits.
    await logTime();
    await userEvent.click(
      await plan().findByRole("button", { name: "Replan, keeping what I can" }),
    );
    expect(
      await screen.findByText(
        "Lab report: moved because Thursday evening is blocked.",
      ),
    ).toBeTruthy();
    expect(screen.getByText("Removed:").closest("li").textContent).toBe(
      "Removed: Lab report, Wed, Nov 25, 10:30 AM",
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
    await selectPlanningWindow();
    await makePlan();
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain(
      "The work doesn’t fit in these two weeks as things stand.",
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
    await selectPlanningWindow();
    await makePlan();
    const status = () =>
      screen
        .getByRole("heading", { name: "Your plan" })
        .closest("section")
        .querySelector(".status-line");
    await waitFor(() =>
      expect(status().textContent).toBe(
        "Draft ready. Look it over, then approve it.",
      ),
    );
    const approve = screen.getByRole("button", { name: "Approve this plan" });
    await userEvent.click(approve);
    const download = await screen.findByRole("button", {
      name: "Download calendar (.ics)",
    });
    // The sessions are in the past by now, so nothing is left to summarise.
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
    expect(
      await screen.findByText(
        "Approved earlier, but your details changed since.",
      ),
    ).toBeTruthy();
    // The headline follows the plan panel's state one render later (the panel
    // reports it from an effect), so wait for it instead of reading it at once.
    expect(
      await screen.findByRole("heading", {
        level: 1,
        name: "Your plan needs a quick refresh.",
      }),
    ).toBeTruthy();
    // Missing titles must not crash the calendar.
    expect(
      screen.getByRole("region", { name: "Weekly schedule" }),
    ).toBeTruthy();
  });

  it("calmly asks for a replan when the restored approval no longer fits", async () => {
    serve({
      [WORKSPACE]: ok({ tasks: [TASK], busy: [] }),
      "GET /api/scheduling/versions/latest-approved": ok({
        plan: {
          version_id: "draft-a",
          approved_at: "2026-11-25T15:00:00Z",
          start_date: START,
          timezone: ZONE,
          sessions: DRAFT.result.sessions,
          titles: { lab: "Lab report" },
          inputs_changed: true,
          valid: false,
          invalid_reason: "This approved plan no longer fits.",
        },
      }),
    });
    await open();
    expect(
      await screen.findByText("This approved plan no longer fits; replan."),
    ).toBeTruthy();
    expect(
      screen.getByText(
        "This approved plan no longer fits. Replan to fit your details.",
      ),
    ).toBeTruthy();
    expect(screen.queryByText(/Could not restore/)).toBeNull();
  });

  it("checks in on a finished session, then replans the rest of the week", async () => {
    const approved = {
      version_id: "draft-a",
      approved_at: "2026-11-25T15:00:00Z",
      start_date: START,
      timezone: ZONE,
      sessions: DRAFT.result.sessions,
      titles: { lab: "Lab report" },
      inputs_changed: false,
      checkins: [],
    };
    const fetchMock = serve({
      [WORKSPACE]: ok({ tasks: [TASK], busy: [] }),
      "GET /api/scheduling/versions/latest-approved": ok({ plan: approved }),
      "POST /api/scheduling/versions/draft-a/checkins": ok({
        session_id: "lab@20261125T153000Z",
        task_id: "lab",
        start: "2026-11-25T15:30:00Z",
        end: "2026-11-25T16:00:00Z",
        outcome: "missed",
        logged_minutes: 0,
        already_recorded: false,
        superseded: false,
      }),
      "POST /api/scheduling/versions/draft-a/replan": ok({
        ...DRAFT,
        version_id: "draft-b",
        explanation: "Lab report: added Thu Nov 26 at 10:00 AM",
      }),
    });
    await open();
    // The finished session shows a gentle prompt in the plan area.
    const region = await screen.findByRole("region", {
      name: "How did it go?",
    });
    await userEvent.click(
      within(region).getByRole("button", { name: /^Missed/ }),
    );
    await userEvent.click(
      await screen.findByRole("button", { name: "Fit the rest into my week" }),
    );
    expect(
      calls(fetchMock, "POST /api/scheduling/versions/draft-a/replan"),
    ).toHaveLength(1);
    expect(await screen.findByText("About this plan")).toBeTruthy();
    // The check-in is recorded once and the prompt does not return.
    expect(
      calls(fetchMock, "POST /api/scheduling/versions/draft-a/checkins"),
    ).toHaveLength(1);
    expect(screen.queryByRole("region", { name: "How did it go?" })).toBeNull();
  });

  it("does not prompt again for a session that already has a check-in", async () => {
    serve({
      [WORKSPACE]: ok({ tasks: [TASK], busy: [] }),
      "GET /api/scheduling/versions/latest-approved": ok({
        plan: {
          version_id: "draft-a",
          approved_at: "2026-11-25T15:00:00Z",
          start_date: START,
          timezone: ZONE,
          sessions: DRAFT.result.sessions,
          titles: { lab: "Lab report" },
          inputs_changed: false,
          checkins: [
            {
              session_id: "lab@20261125T153000Z",
              task_id: "lab",
              start: "2026-11-25T15:30:00+00:00",
              end: "2026-11-25T16:00:00+00:00",
              outcome: "done",
              logged_minutes: 30,
            },
          ],
        },
      }),
    });
    await open();
    await screen.findByRole("region", { name: "Weekly schedule" });
    expect(screen.queryByRole("region", { name: "How did it go?" })).toBeNull();
  });

  it("keeps the rest of the page working when the schedule panel crashes", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    serve({
      [WORKSPACE]: ok({ tasks: [TASK], busy: [] }),
      // A malformed change list makes the calendar throw while rendering.
      "POST /api/scheduling/preview": ok({
        ...DRAFT,
        changes: { moved: "not a list" },
      }),
    });
    await open();
    await selectPlanningWindow();
    await makePlan();
    expect(
      (await screen.findByText(/Something went wrong in the schedule/))
        .textContent,
    ).toBeTruthy();
    expect(screen.getByRole("button", { name: "Reload page" })).toBeTruthy();
    expect(intake().disabled).toBe(false);
    await userEvent.click(screen.getByRole("button", { name: "Add more" }));
    expect(screen.getByLabelText("Paste assignment instructions")).toBeTruthy();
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
      }),
      "POST /api/agent/chat": () => new Promise((r) => (finish = r)),
    });
    await open();
    const box = await screen.findByRole("textbox", { name: "Message" });
    await waitFor(() => expect(box.disabled).toBe(false));
    await userEvent.click(screen.getByRole("button", { name: "Log time" }));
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
    expect(plan().getByRole("button", { name: "Make my plan" }).disabled).toBe(
      true,
    );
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
      }),
      "POST /api/scheduling/preview": () => new Promise((r) => (finish = r)),
    });
    await open();
    await selectPlanningWindow();
    const box = await screen.findByRole("textbox", { name: "Message" });
    await waitFor(() => expect(box.disabled).toBe(false));
    await userEvent.click(screen.getByRole("button", { name: "Log time" }));
    await makePlan();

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
    // The last assignment is gone, so the page starts over from the top.
    await screen.findByRole("heading", { name: "Let’s get you a plan." });
    expect(
      screen.queryByRole("heading", { name: "Your assignments" }),
    ).toBeNull();
    const removals = calls(fetchMock, "DELETE /api/intake/tasks/lab");
    expect(removals).toHaveLength(1);
    expect(removals[0][1].headers).toMatchObject(CSRF);
  });

  it("clears every finished assignment with one request", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const done = { ...TASK, id: "done", title: "Old essay", minutes: 0 };
    const fetchMock = serve({
      [WORKSPACE]: [
        ok({ tasks: [TASK, done], busy: [] }),
        ok({ tasks: [TASK], busy: [] }),
      ],
      "POST /api/intake/tasks/clear-finished": ok({ removed: 1 }),
    });
    await open();
    await userEvent.click(
      screen.getByRole("button", { name: "Clear finished (1)" }),
    );
    await screen.findByText("Removed 1 finished assignment.");
    const posts = calls(fetchMock, "POST /api/intake/tasks/clear-finished");
    expect(posts).toHaveLength(1);
    expect(posts[0][1].headers).toMatchObject(CSRF);
    expect(screen.queryByRole("button", { name: /Clear finished/ })).toBeNull();
  });

  it("marks a task done early at the time it took, calmly", async () => {
    const started = {
      ...TASK,
      minutes: 20,
      completed_minutes: 40,
      revision: 3,
    };
    const finished = { ...started, minutes: 0, estimated_minutes: 40 };
    const fetchMock = serve({
      [WORKSPACE]: [
        ok({ tasks: [started], busy: [] }),
        ok({ tasks: [finished], busy: [] }),
      ],
      "POST /api/intake/tasks/lab/finish": ok({
        estimated_minutes: 40,
        completed_minutes: 40,
      }),
    });
    await open();
    const item = screen.getByRole("listitem", { name: "Lab report" });
    await userEvent.click(
      within(item).getByRole("button", { name: "Mark Lab report done early" }),
    );
    expect(
      await screen.findByText(
        "Done early — nice. We’ll remember you’re quicker at these.",
      ),
    ).toBeTruthy();
    const posts = calls(fetchMock, "POST /api/intake/tasks/lab/finish");
    expect(posts).toHaveLength(1);
    expect(JSON.parse(posts[0][1].body)).toEqual({ revision: 3 });
    expect(posts[0][1].headers).toMatchObject(CSRF);
    expect(screen.queryByRole("button", { name: /done early/ })).toBeNull();
    expect(
      screen.getByRole("button", { name: "Clear finished (1)" }),
    ).toBeTruthy();
  });

  it("offers Done early only once some time is logged", async () => {
    serve({ [WORKSPACE]: ok({ tasks: [TASK], busy: [] }) });
    await open();
    expect(screen.queryByRole("button", { name: /done early/ })).toBeNull();
  });

  it("says so when clearing finished assignments empties the checklist", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const done = { ...TASK, minutes: 0 };
    serve({
      [WORKSPACE]: [
        ok({ tasks: [done], busy: [] }),
        ok({ tasks: [], busy: [] }),
      ],
      "POST /api/intake/tasks/clear-finished": ok({ removed: 1 }),
    });
    await open();
    await userEvent.click(
      screen.getByRole("button", { name: "Clear finished (1)" }),
    );
    expect(
      await screen.findByText("Removed 1 finished assignment."),
    ).toBeTruthy();
  });

  it("says so when clearing the last task while a draft is open", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    serve({
      [WORKSPACE]: [
        ok({ tasks: [{ ...TASK, minutes: 0 }], busy: [] }),
        ok({ tasks: [], busy: [] }),
      ],
      "POST /api/intake/tasks/clear-finished": ok({ removed: 1 }),
    });
    await open();
    await userEvent.click(screen.getByRole("button", { name: "Add more" }));
    await userEvent.click(
      screen.getByRole("button", { name: "Type one in by hand" }),
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Clear finished (1)" }),
    );
    expect(
      await screen.findByText("Removed 1 finished assignment."),
    ).toBeTruthy();
  });

  it("keeps single removal when only the bulk route is missing", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const done = { ...TASK, id: "done", title: "Old essay", minutes: 0 };
    serve({
      [WORKSPACE]: ok({ tasks: [TASK, done], busy: [] }),
      "POST /api/intake/tasks/clear-finished": () =>
        reply(405, { detail: "Method Not Allowed" }),
    });
    await open();
    await userEvent.click(
      screen.getByRole("button", { name: "Clear finished (1)" }),
    );
    expect((await screen.findByRole("alert")).textContent).toBe(
      "Clearing finished assignments is not available on this server.",
    );
    expect(screen.queryByRole("button", { name: /Clear finished/ })).toBeNull();
    expect(
      screen.getByRole("button", { name: "Remove Lab report" }),
    ).toBeTruthy();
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
    const settings = await openSettings();
    await userEvent.click(
      settings.getByRole("button", {
        name: "Remove calendar classes & labs.ics",
      }),
    );
    await settings.findByText(
      "Removed the busy times from classes & labs.ics.",
    );
    expect(settings.getByText(/No calendars yet/)).toBeTruthy();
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
    const settings = await openSettings();
    await userEvent.click(
      settings.getByRole("button", { name: "Remove calendar classes.ics" }),
    );
    await settings.findByText(
      "The busy times from classes.ics were already removed.",
    );
    expect(screen.queryByRole("alert")).toBeNull();
    expect(settings.getByText(/No calendars yet/)).toBeTruthy();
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
    await openSettings();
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
    // Escape closed only the confirmation, not the settings around it.
    expect(screen.getByRole("dialog", { name: "Settings" })).toBeTruthy();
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
      "All your data was deleted. You’re starting fresh.",
    );
    await closeSettings();
    expect(
      screen.getByRole("heading", { name: "Let’s get you a plan." }),
    ).toBeTruthy();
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
    await selectPlanningWindow();
    await openSettings();
    await userEvent.click(
      screen.getByRole("button", { name: "Delete all my data" }),
    );
    const confirm = screen.getByRole("button", { name: "Delete everything" });
    expect(confirm.disabled).toBe(false);
    // Any request that starts while the confirmation is open (here a draft,
    // started behind the drawer) makes the page busy.
    await makePlan();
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
    await openSettings();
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
    await selectPlanningWindow();
    await openSettings();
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

    expect(limits.getByText("2 h a day")).toBeTruthy();
    fireEvent.change(limits.getByLabelText("Most study time per day"), {
      target: { value: "90" },
    });
    expect(limits.getByText("1 h 30 min a day")).toBeTruthy();
    await userEvent.click(
      limits.getByRole("button", { name: "Add a time I can’t study" }),
    );
    fireEvent.change(limits.getAllByLabelText("Starts")[1], {
      target: { value: "2026-11-28T09:00" },
    });
    fireEvent.change(limits.getAllByLabelText("Ends")[1], {
      target: { value: "2026-11-28T12:30" },
    });
    await userEvent.click(limits.getByRole("button", { name: "Save limits" }));

    expect(
      await limits.findByText("Limits saved. Your next plan will follow them."),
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
    await openSettings();
    // No daily limit is set, so the slider stays hidden until switched on.
    const limit = await screen.findByLabelText(
      "Limit how much I study each day",
    );
    expect(limit.checked).toBe(false);
    expect(screen.queryByLabelText("Most study time per day")).toBeNull();
    const end = await screen.findByLabelText("Study hours end");
    const start = screen.getByLabelText("Study hours start");
    expect(start.value).toBe("08:00");
    // The server takes 30-minute steps; the browser flags other times.
    for (const input of [start, end])
      expect(input.getAttribute("step")).toBe("1800");
    fireEvent.change(end, { target: { value: "22:00" } });
    await userEvent.click(screen.getByRole("button", { name: "Save limits" }));
    await screen.findByText(/Limits saved/);
    const [[, options]] = calls(fetchMock, `PUT ${CONSTRAINTS}`);
    expect(JSON.parse(options.body)).toEqual({
      daily_max_minutes: null,
      blocked: [],
      study_start: "08:00",
      study_end: "22:00",
    });
  });

  it("reloads the latest limits when another tab saved first", async () => {
    const fetchMock = serve({
      [WORKSPACE]: ok({ tasks: [], busy: [] }),
      [`GET ${CONSTRAINTS}`]: [
        ok({ daily_max_minutes: 120, blocked: [], revision: 1 }),
        ok({ daily_max_minutes: 90, blocked: [], revision: 2 }),
      ],
      [`PUT ${CONSTRAINTS}`]: () =>
        reply(409, {
          detail: "Your limits changed in another tab. Here are the latest.",
        }),
    });
    await open();
    await openSettings();
    const slider = await screen.findByLabelText("Most study time per day");
    expect(slider.value).toBe("120");
    fireEvent.change(slider, { target: { value: "180" } });
    await userEvent.click(screen.getByRole("button", { name: "Save limits" }));
    const [[, put]] = calls(fetchMock, `PUT ${CONSTRAINTS}`);
    expect(JSON.parse(put.body).revision).toBe(1);
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toMatch(/limits changed in another tab/);
    expect(alert.textContent).toMatch(/here’s the latest/);
    expect(screen.getByLabelText("Most study time per day").value).toBe("90");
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
    await openSettings();
    await userEvent.click(
      await screen.findByRole("button", { name: "Add a time I can’t study" }),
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

describe("calm defaults", () => {
  it("keeps found assignments when the page reloads", async () => {
    serve({
      [WORKSPACE]: ok({ tasks: [], busy: [] }),
      "POST /api/intake/parse/text": ok(CANDIDATES),
    });
    await open();
    await userEvent.type(
      screen.getByLabelText("Paste assignment instructions"),
      "Problem Set 3",
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Find assignments" }),
    );
    await screen.findByRole("heading", { name: "Assignment 2" });
    cleanup();

    await open();
    expect(screen.getByRole("heading", { name: "Assignment 2" })).toBeTruthy();
    expect(screen.getByDisplayValue("Problem Set 3")).toBeTruthy();
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe(
      "Check these 2 assignments, then we’ll plan.",
    );
  });

  it("brings back the latest unapproved draft after a reload", async () => {
    const later = {
      task_id: "lab",
      start: "2099-01-05T15:00:00Z",
      end: "2099-01-05T16:00:00Z",
      title: "Lab report",
    };
    const fetchMock = serve({
      [WORKSPACE]: ok({
        tasks: [{ ...TASK, due: "2099-01-06T16:00:00Z" }],
        busy: [],
        plans: [
          {
            version: "draft-z",
            recorded: "2098-12-31T12:00:00Z",
            sessions: [later],
          },
        ],
      }),
      "POST /api/scheduling/versions/draft-z/approve": ok({
        version_id: "draft-z",
        approved_at: "2098-12-31T12:05:00Z",
      }),
    });
    await open();
    expect(
      await plan().findByText("Your last draft, waiting for approval."),
    ).toBeTruthy();
    await userEvent.click(
      plan().getByRole("button", { name: "Approve this plan" }),
    );
    await plan().findByRole("button", { name: "Download calendar (.ics)" });
    expect(
      calls(fetchMock, "POST /api/scheduling/versions/draft-z/approve"),
    ).toHaveLength(1);
  });

  it("keeps triage shortfalls on reload and can replan from history", async () => {
    const history = {
      version: "partial-a",
      recorded: "2099-01-04T14:00:00Z",
      start_date: "2099-01-05",
      timezone: ZONE,
      sessions: [
        {
          task_id: "lab",
          title: "Lab report",
          start: "2099-01-05T15:00:00Z",
          end: "2099-01-05T15:30:00Z",
        },
      ],
      shortfalls: [
        { task_id: "lab", remaining_minutes: 60, planned_minutes: 30 },
      ],
      explanation: "The lab still needs 30 minutes.",
    };
    const route = "POST /api/scheduling/versions/partial-a/replan";
    const fetchMock = serve({
      [WORKSPACE]: ok({ tasks: [LATER], busy: [], plans: [history] }),
      [route]: ok({
        ...DRAFT,
        version_id: "recovered",
        start_date: history.start_date,
      }),
    });
    await open();
    expect(
      await screen.findByText(/Gets 30 min of 1 h in this plan/i),
    ).toBeTruthy();
    const settings = await openSettings();
    await userEvent.click(settings.getByText(/Latest plan, made/));
    await userEvent.click(
      settings.getByRole("button", { name: "Make a new draft from this plan" }),
    );
    await waitFor(() => expect(calls(fetchMock, route)).toHaveLength(1));
    expect(JSON.parse(calls(fetchMock, route)[0][1].body)).toEqual({
      start_date: history.start_date,
      timezone: ZONE,
      triage: true,
    });
    expect(
      await plan().findByRole("button", { name: "Approve this plan" }),
    ).toBeTruthy();
  });

  it("does not restore a draft whose sessions already started", async () => {
    serve({
      [WORKSPACE]: ok({
        tasks: [TASK],
        busy: [],
        plans: [
          {
            version: "draft-old",
            recorded: "2026-11-20T12:00:00Z",
            sessions: [{ ...DRAFT.result.sessions[0], title: "Lab report" }],
          },
        ],
      }),
    });
    await open();
    expect(plan().getByRole("button", { name: "Make my plan" })).toBeTruthy();
    expect(
      plan().queryByRole("button", { name: "Approve this plan" }),
    ).toBeNull();
  });

  it("starts a plan from the summary at the top", async () => {
    const fetchMock = serve({
      [WORKSPACE]: ok({
        tasks: [{ ...TASK, due: "2099-01-06T16:00:00Z" }],
        busy: [],
      }),
      "POST /api/scheduling/preview": ok(DRAFT),
    });
    await open();
    const hero = screen.getByRole("heading", { level: 1 }).closest(".hero");
    expect(hero.querySelector("h1").textContent).toBe(
      "You have 1 hour of work before Tue, Jan 6.",
    );
    await userEvent.click(
      within(hero).getByRole("button", { name: "Make my plan" }),
    );
    await screen.findByRole("region", { name: "Weekly schedule" });
    expect(calls(fetchMock, "POST /api/scheduling/preview")).toHaveLength(1);
  });

  it("offers one-click ways to make an over-full plan fit", async () => {
    const infeasible = {
      ...DRAFT,
      version_id: null,
      explanation: "Lab report needs 60 minutes but only 30 are free.",
      result: { status: "infeasible", sessions: [], violations: [] },
    };
    const fetchMock = serve({
      [WORKSPACE]: ok({ tasks: [TASK], busy: [] }),
      "GET /api/agent/history": ok({
        messages: [],
        actions: [],
        proposals: [],
      }),
      [`GET ${CONSTRAINTS}`]: ok({
        daily_max_minutes: 120,
        blocked: [],
        study_start: "09:00",
        study_end: "17:00",
      }),
      [`PUT ${CONSTRAINTS}`]: (options) => reply(200, JSON.parse(options.body)),
      "POST /api/scheduling/preview": [ok(infeasible), ok(DRAFT)],
    });
    await open();
    await selectPlanningWindow();
    await makePlan();
    expect(
      await screen.findByRole("heading", { name: "Ways to make it fit" }),
    ).toBeTruthy();
    // The headline follows the plan panel's state one render later (the panel
    // reports it from an effect), so wait for it instead of reading it at once.
    expect(
      await screen.findByRole("heading", {
        level: 1,
        name: "This stretch is tight, but there are options.",
      }),
    ).toBeTruthy();
    expect(
      screen.getByRole("button", { name: "Study from 7 AM to 11 PM" }),
    ).toBeTruthy();
    // Times read like the rest of the page, not as raw "09:00".
    expect(
      screen.getByText("Your study hours are 9 AM to 5 PM now."),
    ).toBeTruthy();

    // Asking the assistant only fills in the question; nothing is sent.
    await userEvent.click(
      screen.getByRole("button", { name: "Ask the assistant what to change" }),
    );
    expect(screen.getByRole("textbox", { name: "Message" }).value).toMatch(
      /^My plan doesn’t fit/,
    );
    expect(calls(fetchMock, "POST /api/agent/chat")).toHaveLength(0);

    await userEvent.click(
      screen.getByRole("button", { name: "Allow up to 4 h a day" }),
    );
    await screen.findByRole("region", { name: "Weekly schedule" });
    const [[, options]] = calls(fetchMock, `PUT ${CONSTRAINTS}`);
    expect(JSON.parse(options.body)).toEqual({
      daily_max_minutes: 240,
      blocked: [],
      study_start: "09:00",
      study_end: "17:00",
    });
    expect(options.headers).toMatchObject(CSRF);
    expect(calls(fetchMock, "POST /api/scheduling/preview")).toHaveLength(2);
  });

  it("offers rest time just this once when rest is why it doesn't fit", async () => {
    const infeasible = {
      ...DRAFT,
      version_id: null,
      rest_conflict: true,
      explanation:
        "Work due by Fri, Nov 27, 1:00 PM (Lab report) needs 2 hours, but only 1 hour of study time is free before then once your rest is kept (Sundays off). About 1 hour of rest time would make it fit.",
      result: { status: "infeasible", sessions: [], violations: [] },
    };
    const fetchMock = serve({
      [WORKSPACE]: ok({ tasks: [TASK], busy: [] }),
      "GET /api/agent/history": ok({
        messages: [],
        actions: [],
        proposals: [],
      }),
      [`GET ${CONSTRAINTS}`]: ok({
        daily_max_minutes: null,
        blocked: [],
        study_start: null,
        study_end: null,
        rest: {
          days_off: ["sunday"],
          meals: [],
          no_study_after: null,
          no_study_before: null,
        },
        revision: 1,
      }),
      "POST /api/scheduling/preview": [ok(infeasible), ok(DRAFT), ok(DRAFT)],
    });
    await open();
    await selectPlanningWindow();
    await makePlan();
    expect(await screen.findByText(/once your rest is kept/)).toBeTruthy();

    // The pointer opens Settings right at Rest.
    await userEvent.click(
      screen.getByRole("button", { name: "Change my rest rules" }),
    );
    const rest = await screen.findByRole("heading", { name: "Rest" });
    await waitFor(() => expect(document.activeElement).toBe(rest));
    expect(screen.getByRole("checkbox", { name: "Sunday" }).checked).toBe(true);
    await userEvent.keyboard("{Escape}");

    // One tap plans with rest allowed once, and says so.
    await userEvent.click(
      await screen.findByRole("button", {
        name: "Use some rest time, just this once",
      }),
    );
    await screen.findByRole("region", { name: "Weekly schedule" });
    const plans = calls(fetchMock, "POST /api/scheduling/preview");
    expect(JSON.parse(plans[1][1].body)).toMatchObject({
      allow_rest_once: true,
    });
    expect(
      screen.getByText(/This plan uses some of your rest time, just this once/),
    ).toBeTruthy();

    // The next plan keeps the rules again.
    await userEvent.click(
      screen.getByRole("button", { name: "Make a new draft" }),
    );
    await waitFor(() =>
      expect(calls(fetchMock, "POST /api/scheduling/preview")).toHaveLength(3),
    );
    const [, , third] = calls(fetchMock, "POST /api/scheduling/preview");
    expect(JSON.parse(third[1].body).allow_rest_once).toBeUndefined();
  });

  it("makes the best plan anyway and never claims full coverage", async () => {
    const infeasible = {
      ...DRAFT,
      version_id: null,
      explanation: "Lab report needs 60 minutes but only 30 are free.",
      result: { status: "infeasible", sessions: [], violations: [] },
    };
    const triage = {
      ...DRAFT,
      version_id: "triage-a",
      explanation:
        "Everything important fits. Lab report gets 30 min of its 1 h. Here’s why: time ran out.",
      result: {
        ...DRAFT.result,
        status: "triage",
        sessions: [
          {
            task_id: "lab",
            start: "2099-01-05T15:30:00Z",
            end: "2099-01-05T16:00:00Z",
          },
        ],
        shortfalls: [
          {
            task_id: "lab",
            importance: "normal",
            remaining_minutes: 60,
            planned_minutes: 30,
            missing_blocks: 1,
          },
        ],
      },
    };
    const fetchMock = serve({
      [WORKSPACE]: ok({ tasks: [LATER], busy: [] }),
      [`GET ${CONSTRAINTS}`]: ok({
        daily_max_minutes: 120,
        blocked: [],
        study_start: "09:00",
        study_end: "17:00",
      }),
      "POST /api/scheduling/preview": [ok(infeasible), ok(triage)],
      "POST /api/scheduling/versions/triage-a/approve": ok({
        version_id: "triage-a",
        approved_at: "2026-11-25T12:00:00Z",
      }),
    });
    await open();
    await selectPlanningWindow();
    await makePlan();
    await userEvent.click(
      await screen.findByRole("button", { name: "Make the best plan anyway" }),
    );
    await screen.findByRole("region", { name: "Weekly schedule" });
    const [first, second] = calls(fetchMock, "POST /api/scheduling/preview");
    expect(JSON.parse(first[1].body).triage).toBeUndefined();
    expect(JSON.parse(second[1].body)).toEqual({
      start_date: START,
      timezone: ZONE,
      triage: true,
    });
    // The headline follows the plan panel's state one render later (the panel
    // reports it from an effect), so wait for it instead of reading it at once.
    expect(
      await screen.findByRole("heading", {
        level: 1,
        name: "Here’s the best plan that fits.",
      }),
    ).toBeTruthy();
    expect(plan().getByText(/Lab report gets 30 min of its 1 h/)).toBeTruthy();
    expect(screen.getByText("Gets 30 min of 1 h in this plan")).toBeTruthy();
    expect(screen.queryByText(/Every deadline/)).toBeNull();

    await userEvent.click(
      plan().getByRole("button", { name: "Approve this plan" }),
    );
    await screen.findByText(/Plan approved: .*most important work comes first/);
    expect(screen.queryByText(/Every deadline/)).toBeNull();
  });

  it("saves a priority from the checklist and asks for triage again", async () => {
    const triage = {
      ...DRAFT,
      version_id: "triage-a",
      explanation: "Everything important fits. Lab report is skipped.",
      result: {
        ...DRAFT.result,
        status: "triage",
        shortfalls: [
          {
            task_id: "lab",
            importance: "normal",
            remaining_minutes: 60,
            planned_minutes: 0,
            missing_blocks: 2,
          },
        ],
      },
    };
    const fetchMock = serve({
      [WORKSPACE]: [
        ok({ tasks: [LATER], busy: [] }),
        ok({ tasks: [{ ...LATER, priority: "high" }], busy: [] }),
      ],
      "PATCH /api/intake/tasks/lab": ok({ priority: "high" }),
      "POST /api/scheduling/preview": ok(triage),
      "POST /api/scheduling/versions/triage-a/replan": ok(triage),
    });
    await open();
    await selectPlanningWindow();
    await makePlan();
    await screen.findByText("Not in this plan");

    await userEvent.selectOptions(
      screen.getByLabelText("Priority for Lab report"),
      "high",
    );
    const [[, patch]] = calls(fetchMock, "PATCH /api/intake/tasks/lab");
    expect(JSON.parse(patch.body)).toEqual({ priority: "high" });
    expect(patch.headers).toMatchObject(CSRF);
    await screen.findByText("Priority saved. Make the plan again to use it.");
    expect(screen.queryByText("Not in this plan")).toBeNull();
    expect(screen.getByLabelText("Priority for Lab report").value).toBe("high");

    await userEvent.click(
      plan().getByRole("button", { name: "Replan, keeping what I can" }),
    );
    await waitFor(() =>
      expect(
        calls(fetchMock, "POST /api/scheduling/versions/triage-a/replan"),
      ).toHaveLength(1),
    );
    const sent = calls(
      fetchMock,
      "POST /api/scheduling/versions/triage-a/replan",
    ).map(([, o]) => JSON.parse(o.body));
    expect(sent.at(-1).triage).toBe(true);
  });

  it("reloads the checklist when a priority edit meets a newer revision", async () => {
    const fetchMock = serve({
      [WORKSPACE]: [
        ok({ tasks: [{ ...LATER, revision: 1 }], busy: [] }),
        ok({ tasks: [{ ...LATER, revision: 2, minutes: 90 }], busy: [] }),
      ],
      "PATCH /api/intake/tasks/lab": () =>
        reply(409, {
          detail:
            "This task changed since you looked. Here is the latest version.",
        }),
    });
    await open();
    await userEvent.selectOptions(
      screen.getByLabelText("Priority for Lab report"),
      "high",
    );
    const [[, patch]] = calls(fetchMock, "PATCH /api/intake/tasks/lab");
    expect(JSON.parse(patch.body)).toEqual({ priority: "high", revision: 1 });
    await screen.findByText(/This task changed since you looked/);
    expect(screen.getByLabelText("Priority for Lab report").value).toBe(
      "normal",
    );
  });

  it("marks an assignment as an exam from the checklist", async () => {
    const fetchMock = serve({
      [WORKSPACE]: [
        ok({ tasks: [{ ...LATER, revision: 1 }], busy: [] }),
        ok({ tasks: [{ ...LATER, revision: 2, kind: "exam" }], busy: [] }),
      ],
      "PATCH /api/intake/tasks/lab": ok({
        priority: "normal",
        kind: "exam",
        prerequisites: [],
      }),
    });
    await open();
    const box = await screen.findByRole("checkbox", { name: "Exam or quiz" });
    expect(box.checked).toBe(false);
    await userEvent.click(box);
    const [[, patch]] = calls(fetchMock, "PATCH /api/intake/tasks/lab");
    expect(JSON.parse(patch.body)).toEqual({ kind: "exam", revision: 1 });
    await screen.findByText("Saved. Make the plan again to spread its review.");
    expect(screen.getByRole("checkbox", { name: "Exam or quiz" }).checked).toBe(
      true,
    );
  });

  it("reloads the checklist when an exam edit meets a newer revision", async () => {
    const fetchMock = serve({
      [WORKSPACE]: [
        ok({ tasks: [{ ...LATER, revision: 1 }], busy: [] }),
        ok({ tasks: [{ ...LATER, revision: 2 }], busy: [] }),
      ],
      "PATCH /api/intake/tasks/lab": () =>
        reply(409, {
          detail:
            "This task changed since you looked. Here is the latest version.",
        }),
    });
    await open();
    await userEvent.click(
      await screen.findByRole("checkbox", { name: "Exam or quiz" }),
    );
    const [[, patch]] = calls(fetchMock, "PATCH /api/intake/tasks/lab");
    expect(JSON.parse(patch.body)).toEqual({ kind: "exam", revision: 1 });
    await screen.findByText(/This task changed since you looked/);
    expect(screen.getByRole("checkbox", { name: "Exam or quiz" }).checked).toBe(
      false,
    );
  });

  it("keeps asking for triage after a restored triage plan and a priority edit", async () => {
    const restored = {
      version_id: "triage-a",
      approved_at: "2026-11-25T15:00:00Z",
      start_date: START,
      timezone: ZONE,
      sessions: [],
      titles: { lab: "Lab report" },
      shortfalls: [
        {
          task_id: "lab",
          importance: "normal",
          remaining_minutes: 60,
          planned_minutes: 0,
          missing_blocks: 2,
        },
      ],
      explanation: "Everything important fits. Lab report is skipped.",
    };
    const fetchMock = serve({
      [WORKSPACE]: [
        ok({ tasks: [LATER], busy: [] }),
        ok({ tasks: [{ ...LATER, priority: "high" }], busy: [] }),
      ],
      "GET /api/scheduling/versions/latest-approved": [
        ok({ plan: { ...restored, inputs_changed: false } }),
        ok({ plan: { ...restored, inputs_changed: true } }),
      ],
      "PATCH /api/intake/tasks/lab": ok({ priority: "high" }),
      "POST /api/scheduling/versions/triage-a/replan": ok({
        ...DRAFT,
        version_id: "triage-b",
      }),
    });
    await open();
    await screen.findByText("Not in this plan");
    await userEvent.selectOptions(
      screen.getByLabelText("Priority for Lab report"),
      "high",
    );
    await screen.findByText("Priority saved. Make the plan again to use it.");
    await userEvent.click(
      await plan().findByRole("button", { name: "Replan, keeping what I can" }),
    );
    await waitFor(() =>
      expect(
        calls(fetchMock, "POST /api/scheduling/versions/triage-a/replan"),
      ).toHaveLength(1),
    );
    const [[, options]] = calls(
      fetchMock,
      "POST /api/scheduling/versions/triage-a/replan",
    );
    expect(JSON.parse(options.body).triage).toBe(true);
  });

  it("clears the saved-assignments status once a plan exists", async () => {
    const infeasible = {
      ...DRAFT,
      version_id: null,
      result: { status: "infeasible", sessions: [], violations: [] },
    };
    serve({
      [WORKSPACE]: [
        ok({ tasks: [], busy: [] }),
        ok({ tasks: [TASK], busy: [] }),
      ],
      "POST /api/intake/parse/text": ok(CANDIDATES.slice(0, 1)),
      "POST /api/intake/confirm": ok({}),
      "POST /api/scheduling/preview": ok(infeasible),
    });
    await open();
    await selectPlanningWindow();
    await userEvent.type(
      screen.getByLabelText("Paste assignment instructions"),
      "Problem Set 3 due Nov 29",
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Find assignments" }),
    );
    await screen.findByRole("heading", { name: "Check details" });
    fireEvent.change(screen.getByLabelText("Time needed (hours)"), {
      target: { value: "1" },
    });
    await userEvent.click(
      screen.getByRole("button", { name: "Save 1 assignment" }),
    );
    await screen.findByText("1 assignment saved. Next, make your plan.");
    await makePlan();
    await screen.findByRole("heading", { name: "Ways to make it fit" });
    expect(screen.queryByText(/Next, make your plan/)).toBeNull();
  });

  it("keeps a calendar reachable while checking and after saving", async () => {
    serve({
      [WORKSPACE]: ok({ tasks: [], busy: [] }),
      "POST /api/intake/parse/text": ok(CANDIDATES.slice(0, 1)),
    });
    await open();
    await userEvent.type(
      screen.getByLabelText("Paste assignment instructions"),
      "Problem Set 3 due Nov 29",
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Find assignments" }),
    );
    await screen.findByRole("heading", { name: "Check details" });
    expect(screen.queryByLabelText("Calendar file (.ics)")).toBeNull();
    await userEvent.click(
      screen.getByRole("button", { name: "Add a calendar" }),
    );
    await waitFor(() =>
      expect(document.activeElement).toBe(
        screen.getByLabelText("Calendar file (.ics)"),
      ),
    );
  });

  it("closes settings with Escape and returns focus to the button", async () => {
    serve({ [WORKSPACE]: ok({ tasks: [], busy: [] }) });
    await open();
    await openSettings();
    await waitFor(() =>
      expect(document.activeElement).toBe(
        screen.getByRole("heading", { name: "Settings" }),
      ),
    );
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("dialog", { name: "Settings" })).toBeNull();
    await waitFor(() =>
      expect(document.activeElement).toBe(
        screen.getByRole("button", { name: "Settings" }),
      ),
    );
  });

  it("does not pull focus back to Settings after the student moved on", async () => {
    // Hold animation frames so the deferred focus restore runs after the
    // student has already clicked into another field (a slow machine does
    // this on its own; typing a space on the Settings button reopens it).
    const frames = [];
    vi.stubGlobal("requestAnimationFrame", (callback) => frames.push(callback));
    serve({ [WORKSPACE]: ok({ tasks: [], busy: [] }) });
    await open();
    await openSettings();
    await closeSettings();
    const field = screen.getByLabelText("Paste assignment instructions");
    await userEvent.click(field);
    expect(document.activeElement).toBe(field);

    frames.splice(0).forEach((callback) => callback(0));

    expect(document.activeElement).toBe(field);
  });
});

describe("pace suggestions", () => {
  const SUGGESTION = {
    task_id: "lab",
    title: "Lab report",
    course: "CHEM 101",
    from_minutes: 60,
    to_minutes: 75,
    revision: 4,
    percent: 25,
    basis: "all",
    message:
      "You've tended to need about 25% more time than estimated on your assignments. Plan with that?",
  };

  it("applies an accepted suggestion through the server and reloads", async () => {
    let applied = false;
    const fetchMock = serve({
      [WORKSPACE]: () =>
        reply(200, {
          tasks: [
            applied ? { ...LATER, minutes: 75, estimated_minutes: 75 } : LATER,
          ],
          busy: [],
        }),
      "GET /api/scheduling/pace": () =>
        reply(200, { suggestions: applied ? [] : [SUGGESTION] }),
      "POST /api/scheduling/pace/apply": () => {
        applied = true;
        return reply(200, { applied: ["lab"] });
      },
    });
    await open();
    await userEvent.click(
      await screen.findByRole("button", { name: "Use for Lab report" }),
    );
    await screen.findByText(/Updated 1 estimate/);
    const [[, options]] = calls(fetchMock, "POST /api/scheduling/pace/apply");
    expect(JSON.parse(options.body)).toEqual({
      tasks: [
        { task_id: "lab", from_minutes: 60, to_minutes: 75, revision: 4 },
      ],
    });
    await waitFor(() =>
      expect(
        screen.queryByRole("button", { name: "Use for Lab report" }),
      ).toBeNull(),
    );
  });

  it("refreshes and re-offers when the task changed after the suggestion", async () => {
    const UPDATED = { ...SUGGESTION, to_minutes: 80, revision: 5 };
    let changed = false;
    const fetchMock = serve({
      [WORKSPACE]: () =>
        reply(200, {
          tasks: [changed ? { ...LATER, revision: 5 } : LATER],
          busy: [],
        }),
      "GET /api/scheduling/pace": () =>
        reply(200, { suggestions: [changed ? UPDATED : SUGGESTION] }),
      "POST /api/scheduling/pace/apply": () => {
        changed = true;
        return reply(409, {
          detail:
            "This task changed since you looked. Here's the updated suggestion.",
        });
      },
    });
    await open();
    await userEvent.click(
      await screen.findByRole("button", { name: "Use for Lab report" }),
    );
    await screen.findByText(/This task changed since you looked/);
    // The new suggestion is shown, and accepting it sends the new revision.
    await screen.findByText(/1 h 20 min/);
    expect(calls(fetchMock, "POST /api/scheduling/pace/apply")).toHaveLength(1);
  });

  it("changes nothing when the suggestion is dismissed", async () => {
    const fetchMock = serve({
      [WORKSPACE]: ok({ tasks: [LATER], busy: [] }),
      "GET /api/scheduling/pace": ok({ suggestions: [SUGGESTION] }),
    });
    await open();
    await userEvent.click(
      await screen.findByRole("button", { name: "Not now for Lab report" }),
    );
    expect(calls(fetchMock, "POST /api/scheduling/pace/apply")).toHaveLength(0);
  });
});
