// @vitest-environment jsdom
/**
 * Staged subtasks in "Your assignments": stages grouped under their parent
 * in order, the "Break into steps" form, and Move up / Move down.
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

const WORKSPACE = "GET /api/intake/workspace";
const BASE = {
  course: "ENGL 101",
  due: "2099-01-06T16:00:00Z",
  timezone: "America/New_York",
  minutes: 60,
  estimated_minutes: 60,
  completed_minutes: 0,
  priority: "normal",
  source: "Manual entry",
  excerpt: "",
  revision: 3,
  prerequisites: [],
  parent: null,
  stage: null,
};
const PAPER = { ...BASE, id: "paper", title: "Research paper" };
const OUTLINE = {
  ...BASE,
  id: "s2",
  title: "Outline",
  parent: "paper",
  stage: 2,
};
const TOPIC = {
  ...BASE,
  id: "s1",
  title: "Pick topic",
  parent: "paper",
  stage: 1,
};

const reply = (status, body) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
const ok = (body) => () => reply(200, body);

/** Route requests by "METHOD /path"; a list is a queue (last repeats). */
function serve(routes) {
  const missing = () => reply(404, { detail: "Not Found" });
  const table = {
    "GET /api/scheduling/versions/latest-approved": ok({ plan: null }),
    "GET /api/agent/history": missing,
    "GET /api/intake/documents": missing,
    "GET /api/scheduling/constraints": missing,
    "GET /api/scheduling/feed": missing,
    "GET /api/scheduling/reminders": missing,
    "GET /api/scheduling/pace": missing,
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

const calls = (fetchMock, key) =>
  fetchMock.mock.calls.filter(
    ([path, options]) => `${options?.method ?? "GET"} ${path}` === key,
  );

async function open() {
  render(<App />);
  await screen.findByRole("heading", { name: "Your assignments" });
}

/** The list item for a task heading. */
const item = (title) =>
  screen.getByRole("heading", { name: title }).closest("li");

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
});

async function fillStep(title, hours, due) {
  const form = within(item("Research paper"));
  await userEvent.click(form.getByText("Break into steps"));
  await userEvent.type(form.getByLabelText("Step name"), title);
  fireEvent.change(form.getByLabelText("Time needed (hours)"), {
    target: { value: hours },
  });
  if (due)
    fireEvent.change(form.getByLabelText(/^Finish by/), {
      target: { value: due },
    });
  await userEvent.click(form.getByRole("button", { name: "Add step" }));
}

describe("staged subtasks", () => {
  it("groups stages under their parent in stage order", async () => {
    serve({ [WORKSPACE]: ok({ tasks: [OUTLINE, PAPER, TOPIC], busy: [] }) });
    await open();
    const parent = within(item("Research paper"));
    const names = parent
      .getAllByRole("heading", { level: 4 })
      .map((h) => h.textContent);
    expect(names).toEqual(["Step 1: Pick topic", "Step 2: Outline"]);
    // Stages are not listed as separate top-level assignments.
    expect(
      screen.getByRole("heading", { name: "Step 1: Pick topic" }).closest("ul")
        .className,
    ).toBe("stages");
    expect(screen.getByText("3 saved")).toBeTruthy();
  });

  it("shows a stage whose parent is missing as a normal item", async () => {
    serve({ [WORKSPACE]: ok({ tasks: [TOPIC], busy: [] }) });
    await open();
    expect(
      screen.getByRole("heading", { level: 3, name: /Pick topic/ }),
    ).toBeTruthy();
  });

  it("adds a step with the parent's revision and a due date", async () => {
    const fetchMock = serve({
      [WORKSPACE]: [
        ok({ tasks: [PAPER], busy: [] }),
        ok({ tasks: [PAPER, TOPIC], busy: [] }),
      ],
      "POST /api/intake/tasks/paper/stages": () =>
        reply(201, { id: "s1", moved_minutes: 120, parent_minutes: 60 }),
    });
    await open();
    await fillStep("Pick topic", "2", "2099-01-03T09:00");
    await screen.findByText(
      "Moved 2 h from Research paper’s estimate, so your total stays the same.",
    );
    const [[, post]] = calls(fetchMock, "POST /api/intake/tasks/paper/stages");
    expect(JSON.parse(post.body)).toEqual({
      title: "Pick topic",
      minutes: 120,
      due: "2099-01-03T09:00",
      revision: 3,
    });
    expect(calls(fetchMock, WORKSPACE)).toHaveLength(2);
  });

  it("says the assignment keeps time when it can't spare it all", async () => {
    serve({
      [WORKSPACE]: ok({ tasks: [PAPER], busy: [] }),
      "POST /api/intake/tasks/paper/stages": () =>
        reply(201, { id: "s1", moved_minutes: 30, parent_minutes: 30 }),
    });
    await open();
    await fillStep("Pick topic", "2");
    await screen.findByText(
      "Moved 30 min from Research paper’s estimate; it keeps 30 min for its final step.",
    );
  });

  it("clears the form once saved, even if the reload fails", async () => {
    const fetchMock = serve({
      [WORKSPACE]: [
        ok({ tasks: [PAPER], busy: [] }),
        () => reply(503, { detail: "Try again." }),
      ],
      "POST /api/intake/tasks/paper/stages": () =>
        reply(201, { id: "s1", moved_minutes: 0, parent_minutes: 60 }),
    });
    await open();
    await fillStep("Pick topic", "1");
    await waitFor(() => expect(calls(fetchMock, WORKSPACE)).toHaveLength(2));
    await waitFor(() =>
      expect(
        within(item("Research paper")).getByLabelText("Step name").value,
      ).toBe(""),
    );
  });

  it("omits the due date when left empty", async () => {
    const fetchMock = serve({
      [WORKSPACE]: ok({ tasks: [PAPER], busy: [] }),
      "POST /api/intake/tasks/paper/stages": () =>
        reply(201, { id: "s1", moved_minutes: 0, parent_minutes: 60 }),
    });
    await open();
    await fillStep("Pick topic", "0.5");
    await screen.findByText("Step added.");
    const [[, post]] = calls(fetchMock, "POST /api/intake/tasks/paper/stages");
    expect(JSON.parse(post.body)).toEqual({
      title: "Pick topic",
      minutes: 30,
      revision: 3,
    });
  });

  it("shows the server's message when a step is refused", async () => {
    serve({
      [WORKSPACE]: ok({ tasks: [PAPER], busy: [] }),
      "POST /api/intake/tasks/paper/stages": () =>
        reply(422, { detail: "A step cannot be due after the assignment." }),
    });
    await open();
    await fillStep("Pick topic", "1", "2099-02-01T09:00");
    await screen.findByText("A step cannot be due after the assignment.");
  });

  it("moves a stage down and up by sending the full order", async () => {
    const fetchMock = serve({
      [WORKSPACE]: ok({ tasks: [PAPER, TOPIC, OUTLINE], busy: [] }),
      "PUT /api/intake/tasks/paper/stages": ok({ order: ["s2", "s1"] }),
    });
    await open();
    expect(
      screen.getByRole("button", { name: "Move up Pick topic" }).disabled,
    ).toBe(true);
    expect(
      screen.getByRole("button", { name: "Move down Outline" }).disabled,
    ).toBe(true);
    await userEvent.click(
      screen.getByRole("button", { name: "Move down Pick topic" }),
    );
    await waitFor(() =>
      expect(
        calls(fetchMock, "PUT /api/intake/tasks/paper/stages"),
      ).toHaveLength(1),
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Move up Outline" }),
    );
    const puts = calls(fetchMock, "PUT /api/intake/tasks/paper/stages").map(
      ([, o]) => JSON.parse(o.body),
    );
    expect(puts[0]).toEqual({ order: ["s2", "s1"], revision: 3 });
    expect(puts[1]).toEqual({ order: ["s2", "s1"], revision: 3 });
  });

  it("reloads and explains when the order changed elsewhere", async () => {
    const fetchMock = serve({
      [WORKSPACE]: ok({ tasks: [PAPER, TOPIC, OUTLINE], busy: [] }),
      "PUT /api/intake/tasks/paper/stages": () =>
        reply(409, {
          detail: "This changed since you looked. Here is the latest.",
        }),
    });
    await open();
    await userEvent.click(
      screen.getByRole("button", { name: "Move down Pick topic" }),
    );
    await screen.findByText(/This changed since you looked/);
    expect(calls(fetchMock, WORKSPACE)).toHaveLength(2);
  });

  it("says a parent's steps go with it before removing it", async () => {
    serve({ [WORKSPACE]: ok({ tasks: [PAPER, TOPIC], busy: [] }) });
    const ask = vi.spyOn(window, "confirm").mockReturnValue(false);
    await open();
    await userEvent.click(
      screen.getByRole("button", { name: "Remove Research paper" }),
    );
    expect(ask.mock.calls[0][0]).toMatch(/Its steps go with it\./);
    await userEvent.click(
      screen.getByRole("button", { name: "Remove Pick topic" }),
    );
    expect(ask.mock.calls[1][0]).not.toMatch(/steps go with it/);
  });
});
