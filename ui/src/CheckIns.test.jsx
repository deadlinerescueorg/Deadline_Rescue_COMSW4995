// @vitest-environment jsdom
/**
 * Component tests for the "How did it go?" list: which sessions wait for a
 * check-in, what Done, Partly and Missed send, the replan offer and the
 * announcements for screen readers.
 */
import {
  cleanup,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import CheckIns from "./CheckIns.jsx";

const timeZone = "America/New_York";
const now = new Date("2026-11-26T20:00:00Z");
const tasks = [
  { id: "lab", title: "Lab report", course: "CHEM 101" },
  { id: "essay", title: "Essay outline", course: "HIST 225" },
];
// Lab: 9:00-10:00 AM ET (two blocks). Essay: 11:00-11:30 AM ET, then a
// session tomorrow that has not started.
const sessions = [
  {
    task_id: "lab",
    start: "2026-11-26T14:00:00Z",
    end: "2026-11-26T14:30:00Z",
  },
  {
    task_id: "lab",
    start: "2026-11-26T14:30:00Z",
    end: "2026-11-26T15:00:00Z",
  },
  {
    task_id: "essay",
    start: "2026-11-26T16:00:00Z",
    end: "2026-11-26T16:30:00Z",
  },
  {
    task_id: "essay",
    start: "2026-11-27T16:00:00Z",
    end: "2026-11-27T16:30:00Z",
  },
];

function receipt(overrides) {
  return {
    session_id: "lab@20261126T140000Z",
    task_id: "lab",
    start: "2026-11-26T14:00:00Z",
    end: "2026-11-26T15:00:00Z",
    outcome: "done",
    logged_minutes: 60,
    already_recorded: false,
    superseded: false,
    ...overrides,
  };
}

/** Stub fetch with one receipt; returns the mock to inspect requests. */
function serve(answer) {
  const fetchMock = vi.fn(
    async () =>
      new Response(JSON.stringify(answer), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
  );
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function setup(props = {}) {
  const onChecked = vi.fn();
  const onReplan = vi.fn();
  render(
    <CheckIns
      version="v1"
      tasks={tasks}
      sessions={sessions}
      checkIns={[]}
      timeZone={timeZone}
      now={now}
      onChecked={onChecked}
      onReplan={onReplan}
      {...props}
    />,
  );
  return { onChecked, onReplan };
}

const list = () => screen.getByRole("region", { name: "How did it go?" });
const sent = (fetchMock) => JSON.parse(fetchMock.mock.calls[0][1].body);

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("CheckIns", () => {
  it("lists only sessions that ended and have no check-in", () => {
    setup({
      checkIns: [
        { task_id: "essay", start: "2026-11-26T16:00:00Z", outcome: "missed" },
      ],
    });
    const rows = within(list()).getAllByRole("listitem");
    expect(rows).toHaveLength(1);
    expect(rows[0].textContent).toContain("Lab report");
    // The two lab blocks are one session, 9:00 to 10:00.
    expect(rows[0].textContent).toMatch(/9:00.*10:00/);
  });

  it("renders nothing when no session is waiting", () => {
    setup({ now: new Date("2026-11-26T13:00:00Z") });
    expect(screen.queryByRole("region")).toBeNull();
  });

  it("Done logs the session and says so", async () => {
    const fetchMock = serve(receipt({ outcome: "done", logged_minutes: 60 }));
    const { onChecked, onReplan } = setup();
    await userEvent.click(screen.getAllByRole("button", { name: /^Done/ })[0]);
    expect(fetchMock.mock.calls[0][0]).toBe(
      "/api/scheduling/versions/v1/checkins",
    );
    expect(sent(fetchMock)).toEqual({
      task_id: "lab",
      start: "2026-11-26T14:00:00Z",
      outcome: "done",
    });
    await waitFor(() =>
      expect(screen.getByRole("status").textContent).toContain("1 hour logged"),
    );
    await waitFor(() =>
      expect(onChecked).toHaveBeenCalledWith(
        expect.objectContaining({ outcome: "done" }),
      ),
    );
    // The lab row is gone; the essay session is still waiting.
    expect(within(list()).getAllByRole("listitem")).toHaveLength(1);
    // More sessions are still ahead, so Done offers no replan.
    expect(
      screen.queryByRole("button", { name: "Fit the rest into my week" }),
    ).toBeNull();
    expect(onReplan).not.toHaveBeenCalled();
  });

  it("Partly offers 15, 30 and 45 within the session length, then logs the pick", async () => {
    const fetchMock = serve(receipt({ outcome: "partly", logged_minutes: 45 }));
    setup();
    await userEvent.click(
      screen.getAllByRole("button", { name: /^Partly/ })[0],
    );
    const choices = screen.getByRole("group", { name: /How many minutes/ });
    // The lab session is 60 minutes long.
    expect(
      within(choices)
        .getAllByRole("button")
        .map((b) => b.textContent),
    ).toEqual(expect.arrayContaining(["15 min", "30 min", "45 min"]));
    await userEvent.click(
      within(choices).getByRole("button", { name: "45 min" }),
    );
    expect(sent(fetchMock)).toEqual({
      task_id: "lab",
      start: "2026-11-26T14:00:00Z",
      outcome: "partly",
      minutes: 45,
    });
    expect(
      await screen.findByRole("button", { name: "Fit the rest into my week" }),
    ).toBeTruthy();
  });

  it("hides choices longer than a 30 minute session and caps the custom value", async () => {
    setup();
    // The essay session is the second row: 30 minutes.
    await userEvent.click(
      screen.getAllByRole("button", { name: /^Partly/ })[1],
    );
    const choices = screen.getByRole("group", { name: /How many minutes/ });
    expect(
      within(choices).queryByRole("button", { name: "45 min" }),
    ).toBeNull();
    const custom = within(choices).getByLabelText("Other minutes");
    expect(custom.max).toBe("30");
    await userEvent.type(custom, "45");
    await userEvent.click(
      within(choices).getByRole("button", { name: "Log minutes" }),
    );
    expect(within(choices).getByText(/between 1 and 30/i)).toBeTruthy();
  });

  it("Partly accepts a custom number of minutes", async () => {
    const fetchMock = serve(receipt({ outcome: "partly", logged_minutes: 20 }));
    setup();
    await userEvent.click(
      screen.getAllByRole("button", { name: /^Partly/ })[0],
    );
    await userEvent.type(screen.getByLabelText("Other minutes"), "20");
    await userEvent.click(screen.getByRole("button", { name: "Log minutes" }));
    expect(sent(fetchMock).minutes).toBe(20);
  });

  it("Missed sends no minutes and offers to replan", async () => {
    const fetchMock = serve(receipt({ outcome: "missed", logged_minutes: 0 }));
    const { onReplan } = setup();
    await userEvent.click(
      screen.getAllByRole("button", { name: /^Missed/ })[0],
    );
    expect(sent(fetchMock)).toEqual({
      task_id: "lab",
      start: "2026-11-26T14:00:00Z",
      outcome: "missed",
    });
    await waitFor(() =>
      expect(screen.getByRole("status").textContent).toMatch(/no problem/i),
    );
    // One calm message and one action, with no jargon repeated.
    expect(screen.getByRole("status").textContent).not.toMatch(/replan|\?/i);
    const region = screen.getByRole("region", { name: "How did it go?" });
    expect(region.textContent).not.toMatch(/replan/i);
    expect(
      within(region).getAllByRole("button", { name: /week/ }),
    ).toHaveLength(1);
    await userEvent.click(
      await screen.findByRole("button", { name: "Fit the rest into my week" }),
    );
    expect(onReplan).toHaveBeenCalledTimes(1);
  });

  it("Done offers a replan when it was the last session of the plan", async () => {
    serve(receipt({ outcome: "done", task_id: "essay", logged_minutes: 30 }));
    setup({ sessions: sessions.slice(0, 3) });
    await userEvent.click(screen.getAllByRole("button", { name: /^Done/ })[1]);
    expect(
      await screen.findByRole("button", { name: "Fit the rest into my week" }),
    ).toBeTruthy();
  });

  it("does not offer a replan from a superseded plan", async () => {
    serve(receipt({ outcome: "missed", logged_minutes: 0, superseded: true }));
    setup();
    await userEvent.click(
      screen.getAllByRole("button", { name: /^Missed/ })[0],
    );
    await waitFor(() =>
      expect(screen.getByRole("status").textContent).toMatch(/no problem/i),
    );
    expect(
      screen.queryByRole("button", { name: "Fit the rest into my week" }),
    ).toBeNull();
  });

  it("shows a calm error and keeps the session waiting when saving fails", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(
        async () =>
          new Response(JSON.stringify({ detail: "Nope" }), {
            status: 409,
            headers: { "Content-Type": "application/json" },
          }),
      ),
    );
    setup();
    await userEvent.click(screen.getAllByRole("button", { name: /^Done/ })[0]);
    expect((await screen.findByRole("alert")).textContent).toMatch(/Nope/);
    expect(within(list()).getAllByRole("listitem")).toHaveLength(2);
  });
});
