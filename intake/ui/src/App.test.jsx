// @vitest-environment jsdom
/** Component tests for workspace loading and scheduling drafts. */
import React from "react";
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

const EMPTY = { tasks: [], busy: [] };
const START = "2026-11-25";
const ZONE = "America/New_York";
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

/** Build a JSON `Response` like the API would send. */
function reply(status, body) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

/** Stub `fetch` to return the given responses in order. */
function stubFetch(...responses) {
  const fetchMock = vi.fn();
  for (const r of responses) fetchMock.mockResolvedValueOnce(r);
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

/** The fieldset wrapping every input that needs a loaded workspace. */
const form = () => screen.getByRole("group");

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("App workspace loading", () => {
  it("enables the form once the workspace loads", async () => {
    stubFetch(reply(200, EMPTY));
    render(<App />);
    expect(form().disabled).toBe(true);
    await waitFor(() => expect(form().disabled).toBe(false));
    expect(screen.getByText("No assignments saved yet.")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
  });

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

    await waitFor(() => expect(form().disabled).toBe(false));
    expect(screen.queryByRole("alert")).toBeNull();
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
});

describe("App scheduling drafts", () => {
  async function generate() {
    const button = await screen.findByRole("button", {
      name: "Generate draft",
    });
    await userEvent.click(button);
  }

  function selectPlanningWindow() {
    fireEvent.change(screen.getByLabelText("Workspace time zone"), {
      target: { value: ZONE },
    });
    fireEvent.change(screen.getByLabelText("First day of the 14-day window"), {
      target: { value: START },
    });
  }

  it("sends calendar settings and displays the validated draft", async () => {
    const fetchMock = stubFetch(reply(200, WORKSPACE), reply(200, DRAFT));
    render(<App />);
    selectPlanningWindow();
    await generate();

    const calendar = await screen.findByRole("region", {
      name: "Weekly schedule",
    });
    expect(within(calendar).getByText("Lab report")).toBeTruthy();
    expect(screen.getByText("Draft ready for review.")).toBeTruthy();
    expect(
      screen.getByText("1 assignment is outside this planning window."),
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
    selectPlanningWindow();
    await generate();
    await screen.findByRole("region", { name: "Weekly schedule" });
    await generate();

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toMatch(/timed out/);
    expect(screen.getByText("Showing the previous draft.")).toBeTruthy();
    expect(
      screen.getByRole("region", { name: "Weekly schedule" }),
    ).toBeTruthy();
  });

  it("clears the draft when the selected planning window changes", async () => {
    stubFetch(reply(200, WORKSPACE), reply(200, DRAFT));
    render(<App />);
    selectPlanningWindow();
    await generate();
    await screen.findByRole("region", { name: "Weekly schedule" });
    fireEvent.change(screen.getByLabelText("First day of the 14-day window"), {
      target: { value: "2026-11-26" },
    });

    expect(
      screen.queryByRole("region", { name: "Weekly schedule" }),
    ).toBeNull();
    expect(
      screen.getByRole("button", { name: "Generate draft" }).disabled,
    ).toBe(false);
  });

  it("clears the draft after importing a new calendar", async () => {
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
    );
    render(<App />);
    selectPlanningWindow();
    await generate();
    await screen.findByRole("region", { name: "Weekly schedule" });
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

    await screen.findByText("1 busy interval(s) imported from classes.ics.");
    expect(
      screen.queryByRole("region", { name: "Weekly schedule" }),
    ).toBeNull();
  });
});
