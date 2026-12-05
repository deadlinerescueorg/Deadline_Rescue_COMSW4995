// @vitest-environment jsdom
/**
 * Component tests for the focus view: the running clock and its controls,
 * the check-in that follows "I'm done" (pre-filled from the real minutes,
 * sent with `actual_minutes`), a calm answer when the session has not
 * started, and the "How did it go?" list sending a timed session's minutes.
 */
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import CheckIns from "./CheckIns.jsx";
import FocusSession from "./FocusSession.jsx";
import { isPaused, startTimer } from "./focusTimer.js";

const MIN = 60_000;
const timeZone = "America/New_York";
// A one-hour session, 9:00 to 10:00 AM in New York.
const block = {
  task_id: "lab",
  start: "2026-11-26T14:00:00Z",
  end: "2026-11-26T15:00:00Z",
};

/** A timer that started `minutes` ago (and finished now when `done`). */
function timed(minutes, done = false) {
  const now = Date.now();
  const timer = startTimer(
    { version: "v1", block, title: "Lab report" },
    now - minutes * MIN,
  );
  return done ? { ...timer, finishedAt: now } : timer;
}

/** Stub fetch with one answer; returns the mock to inspect requests. */
function serve(answer, status = 200) {
  const fetchMock = vi.fn(
    async () =>
      new Response(JSON.stringify(answer), {
        status,
        headers: { "Content-Type": "application/json" },
      }),
  );
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function setup(timer, props = {}) {
  const handlers = {
    onChime: vi.fn(),
    onChange: vi.fn(),
    onHide: vi.fn(),
    onDiscard: vi.fn(),
    onSaved: vi.fn(),
  };
  render(
    <FocusSession
      timer={timer}
      timeZone={timeZone}
      chime={false}
      {...handlers}
      {...props}
    />,
  );
  return handlers;
}

const sent = (fetchMock) => JSON.parse(fetchMock.mock.calls[0][1].body);

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("FocusSession while running", () => {
  it("shows the task, the elapsed clock and the time left", () => {
    setup(timed(25));
    expect(screen.getByRole("dialog", { name: "Lab report" })).toBeTruthy();
    expect(screen.getByRole("timer").textContent).toMatch(/^25:0\d$/);
    expect(screen.getByText(/35 min left of 1 hour/)).toBeTruthy();
    // Sound is opt-in.
    expect(screen.getByRole("checkbox", { name: /Soft chime/ }).checked).toBe(
      false,
    );
  });

  it("says the planned time is up gently instead of counting below zero", () => {
    setup(timed(70));
    expect(screen.getByText(/That’s the planned time/)).toBeTruthy();
    expect(screen.getByRole("timer").textContent).toMatch(/^1:10:0\d$/);
  });

  it("pauses, finishes and steps back to the plan", async () => {
    const { onChange, onHide } = setup(timed(10));
    await userEvent.click(screen.getByRole("button", { name: "Pause" }));
    expect(isPaused(onChange.mock.calls[0][0])).toBe(true);
    await userEvent.click(screen.getByRole("button", { name: "I’m done" }));
    expect(onChange.mock.calls[1][0].finishedAt).not.toBeNull();
    await userEvent.keyboard("{Escape}");
    expect(onHide).toHaveBeenCalled();
  });

  it("resumes a paused timer", async () => {
    const paused = { ...timed(10), pauses: [[Date.now() - MIN, null]] };
    const { onChange } = setup(paused);
    expect(screen.getByText(/Paused/)).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "Resume" }));
    expect(isPaused(onChange.mock.calls[0][0])).toBe(false);
  });
});

describe("FocusSession check-in", () => {
  it("Done sends the real minutes beside the ordinary check-in", async () => {
    const fetchMock = serve({
      task_id: "lab",
      start: block.start,
      outcome: "done",
      logged_minutes: 60,
      actual_minutes: 85,
      already_recorded: false,
      superseded: false,
    });
    const { onSaved } = setup(timed(85, true));
    expect(
      screen.getByRole("heading", {
        name: "You focused for 1 hour 25 minutes.",
      }),
    ).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "Done" }));
    expect(fetchMock.mock.calls[0][0]).toBe(
      "/api/scheduling/versions/v1/checkins",
    );
    expect(sent(fetchMock)).toEqual({
      task_id: "lab",
      start: block.start,
      outcome: "done",
      actual_minutes: 85,
    });
    await waitFor(() =>
      expect(onSaved).toHaveBeenCalledWith(
        expect.objectContaining({ actual_minutes: 85 }),
      ),
    );
  });

  it("Partly starts from the real minutes, capped at the session", async () => {
    const fetchMock = serve({ outcome: "partly", logged_minutes: 60 });
    setup(timed(85, true));
    await userEvent.click(screen.getByRole("button", { name: "Partly" }));
    const minutes = screen.getByRole("spinbutton", {
      name: "Minutes of the plan you got done",
    });
    expect(minutes.value).toBe("60");
    await userEvent.clear(minutes);
    await userEvent.type(minutes, "40");
    await userEvent.click(screen.getByRole("button", { name: "Log minutes" }));
    expect(sent(fetchMock)).toEqual({
      task_id: "lab",
      start: block.start,
      outcome: "partly",
      minutes: 40,
      actual_minutes: 85,
    });
  });

  it("lets the student correct a timer left running", async () => {
    const fetchMock = serve({ outcome: "done", logged_minutes: 60 });
    setup(timed(300, true));
    // Five times the plan: the correction is offered up front.
    expect(screen.getByText(/much longer than planned/)).toBeTruthy();
    expect(screen.queryByText("Timer not quite right?")).toBeNull();
    await userEvent.type(
      screen.getByRole("spinbutton", { name: "Minutes you really spent" }),
      "70",
    );
    await userEvent.click(screen.getByRole("button", { name: "Done" }));
    expect(sent(fetchMock).actual_minutes).toBe(70);
  });

  it("folds the correction away when the time looks right", async () => {
    const fetchMock = serve({ outcome: "done", logged_minutes: 60 });
    setup(timed(50, true));
    expect(screen.queryByText(/much longer than planned/)).toBeNull();
    await userEvent.click(screen.getByText("Timer not quite right?"));
    await userEvent.type(
      screen.getByRole("spinbutton", { name: "Minutes you really spent" }),
      "45",
    );
    await userEvent.click(screen.getByRole("button", { name: "Done" }));
    expect(sent(fetchMock).actual_minutes).toBe(45);
  });

  it("keeps Tab inside the view when focus is on the page behind", async () => {
    render(
      <>
        <FocusSession
          timer={timed(10)}
          timeZone={timeZone}
          chime={false}
          onChime={vi.fn()}
          onChange={vi.fn()}
          onHide={vi.fn()}
          onDiscard={vi.fn()}
          onSaved={vi.fn()}
        />
        <button type="button">Behind the view</button>
        {/* Without the trap, Tab would move here, outside the view. */}
        <button type="button">Further behind</button>
      </>,
    );
    const dialog = screen.getByRole("dialog");
    screen.getByRole("button", { name: "Behind the view" }).focus();
    await userEvent.tab();
    expect(dialog.contains(document.activeElement)).toBe(true);
  });

  it("wraps Tab past a folded correction while an answer saves", async () => {
    // The answer never comes back, so every answer button stays disabled.
    vi.stubGlobal(
      "fetch",
      vi.fn(() => new Promise(() => {})),
    );
    setup(timed(50, true));
    await userEvent.click(screen.getByRole("button", { name: "Done" }));
    const back = screen.getByRole("button", { name: "Back to my plan" });
    const summary = screen.getByText("Timer not quite right?");
    summary.focus();
    await userEvent.tab();
    expect(document.activeElement).toBe(back);
    await userEvent.tab({ shift: true });
    expect(document.activeElement).toBe(summary);
  });

  it("Missed sends no real minutes", async () => {
    const fetchMock = serve({ outcome: "missed", logged_minutes: 0 });
    setup(timed(5, true));
    await userEvent.click(screen.getByRole("button", { name: "Missed" }));
    expect(sent(fetchMock)).toEqual({
      task_id: "lab",
      start: block.start,
      outcome: "missed",
    });
  });

  it("keeps the time calmly when the session has not started", async () => {
    serve({ detail: "That session has not started yet." }, 409);
    const { onSaved } = setup(timed(20, true));
    await userEvent.click(screen.getByRole("button", { name: "Done" }));
    expect((await screen.findByRole("alert")).textContent).toMatch(
      /hasn’t started yet\. Your time is kept/,
    );
    expect(onSaved).not.toHaveBeenCalled();
  });
});

describe("CheckIns with a timed session", () => {
  it("sends the timer's real minutes and offers to return to it", async () => {
    const fetchMock = serve({ outcome: "done", logged_minutes: 60 });
    const onStart = vi.fn();
    render(
      <CheckIns
        version="v1"
        tasks={[{ id: "lab", title: "Lab report" }]}
        sessions={[block]}
        checkIns={[]}
        timeZone={timeZone}
        now={new Date("2026-11-26T20:00:00Z")}
        onReplan={vi.fn()}
        timer={timed(50)}
        onStart={onStart}
      />,
    );
    expect(
      screen.getByRole("button", { name: "Return to your session" }),
    ).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: /^Done/ }));
    expect(sent(fetchMock).actual_minutes).toBe(50);
  });

  it("asks in the focus view when the timer ran far past the plan", async () => {
    const fetchMock = serve({ outcome: "done", logged_minutes: 60 });
    const onReview = vi.fn();
    render(
      <CheckIns
        version="v1"
        tasks={[{ id: "lab", title: "Lab report" }]}
        sessions={[block]}
        checkIns={[]}
        timeZone={timeZone}
        now={new Date("2026-11-26T20:00:00Z")}
        onReplan={vi.fn()}
        timer={timed(180)}
        onStart={vi.fn()}
        onReview={onReview}
      />,
    );
    await userEvent.click(screen.getByRole("button", { name: /^Done/ }));
    expect(onReview).toHaveBeenCalled();
    expect(fetchMock).not.toHaveBeenCalled();
    // Missed needs no minutes, so it still saves at once.
    await userEvent.click(screen.getByRole("button", { name: /^Missed/ }));
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});
