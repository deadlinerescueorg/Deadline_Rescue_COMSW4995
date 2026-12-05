// @vitest-environment jsdom
/**
 * Component tests for the weekly recap card: it appears once per new week,
 * opens from the "This week" link, stays dismissed, is calm and accessible,
 * and quietly disappears when the server cannot provide it.
 */
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import WeeklyRecap, { DISMISSED_KEY } from "./WeeklyRecap.jsx";

const base = {
  quiet: false,
  details: ["You kept 4 of your 6 planned sessions."],
  note: "A couple of sessions slipped — that's normal; your plan already adjusted.",
  suggestion: "Next week looks lighter on Tuesday.",
};
const thisWeek = {
  ...base,
  week_start: "2026-12-07",
  quiet: true,
  message: "A quiet week. Whenever you're ready, your plan is here.",
  details: [],
  note: null,
  suggestion: null,
};
const lastWeek = {
  ...base,
  week_start: "2026-11-30",
  message:
    "Last week you studied 9 hours across 5 days and finished 3 assignments. That's real progress.",
};

/** A loader that answers by the `week` parameter of the URL. */
function loader(overrides = {}) {
  return vi.fn(async (url) => {
    const week = new URL(url, "http://x").searchParams.get("week");
    if (overrides.fail) throw Error("down");
    return week === "2026-11-30" ? (overrides.last ?? lastWeek) : thisWeek;
  });
}

beforeEach(() => localStorage.clear());
afterEach(cleanup);

describe("WeeklyRecap", () => {
  it("shows last week's card on the first visit of a new week", async () => {
    const load = loader();
    render(<WeeklyRecap load={load} />);
    const card = await screen.findByRole("region", { name: "Your last week" });
    // It asked for the week before the current one, by calendar date.
    expect(load.mock.calls.map(([url]) => url)).toEqual([
      expect.stringMatching(/recap(\?tz=[^&]*)?$/),
      expect.stringContaining("week=2026-11-30"),
    ]);
    expect(card.textContent).toContain("Last week you studied 9 hours");
    expect(card.textContent).toContain("A couple of sessions slipped");
    expect(card.textContent).toContain("Next week looks lighter on Tuesday.");
    expect(card.textContent).not.toMatch(/missed/i);
  });

  it("stays dismissed for the rest of the week and returns the link", async () => {
    const user = userEvent.setup();
    const { unmount } = render(<WeeklyRecap load={loader()} />);
    await screen.findByRole("region", { name: "Your last week" });
    await user.click(screen.getByRole("button", { name: "Dismiss" }));
    expect(screen.queryByRole("region")).toBeNull();
    const link = screen.getByRole("button", { name: "This week" });
    await waitFor(() => expect(document.activeElement).toBe(link));
    expect(localStorage.getItem(DISMISSED_KEY)).toBe("2026-12-07");
    unmount();

    const load = loader();
    render(<WeeklyRecap load={load} />);
    await screen.findByRole("button", { name: "This week" });
    expect(screen.queryByRole("region")).toBeNull();
    // Only the current week was asked for: nothing to look back at.
    expect(load).toHaveBeenCalledTimes(1);
  });

  it("opens this week from the link, with focus on the card heading", async () => {
    const user = userEvent.setup();
    localStorage.setItem(DISMISSED_KEY, "2026-12-07");
    render(<WeeklyRecap load={loader()} />);
    await user.click(await screen.findByRole("button", { name: "This week" }));
    const card = screen.getByRole("region", { name: "Your week" });
    expect(card.textContent).toContain(
      "A quiet week. Whenever you're ready, your plan is here.",
    );
    expect(document.activeElement).toBe(
      screen.getByRole("heading", { name: "Your week" }),
    );
    // Closing a card the student opened is not a dismissal of the new week.
    await user.click(screen.getByRole("button", { name: "Dismiss" }));
    expect(localStorage.getItem(DISMISSED_KEY)).toBe("2026-12-07");
  });

  it("reads the week afresh when the link is opened", async () => {
    const user = userEvent.setup();
    localStorage.setItem(DISMISSED_KEY, "2026-12-07");
    const busy = {
      ...thisWeek,
      quiet: false,
      message:
        "This week you studied 45 minutes across 1 day. That's real progress.",
    };
    let calls = 0;
    const load = vi.fn(async () => (calls++ === 0 ? thisWeek : busy));
    render(<WeeklyRecap load={load} />);
    await user.click(await screen.findByRole("button", { name: "This week" }));
    const card = await screen.findByRole("region", { name: "Your week" });
    expect(card.textContent).toContain("studied 45 minutes");
  });

  it("never replaces a card the student chose with a slow automatic one", async () => {
    const user = userEvent.setup();
    let release;
    const slowLast = new Promise((resolve) => {
      release = () => resolve(lastWeek);
    });
    const load = vi.fn(async (url) =>
      url.includes("week=2026-11-30") ? slowLast : thisWeek,
    );
    render(<WeeklyRecap load={load} />);
    await user.click(await screen.findByRole("button", { name: "This week" }));
    await screen.findByRole("region", { name: "Your week" });
    release();
    await waitFor(() => expect(load).toHaveBeenCalledTimes(3));
    expect(screen.queryByRole("region", { name: "Your last week" })).toBeNull();
    expect(screen.getByRole("region", { name: "Your week" })).toBeTruthy();
  });

  it("does not greet a quiet last week with a card", async () => {
    render(
      <WeeklyRecap load={loader({ last: { ...lastWeek, quiet: true } })} />,
    );
    await screen.findByRole("button", { name: "This week" });
    expect(screen.queryByRole("region")).toBeNull();
  });

  it("shows no shaming framing or red styling hooks", async () => {
    render(<WeeklyRecap load={loader()} />);
    const card = await screen.findByRole("region", { name: "Your last week" });
    expect(card.textContent).not.toMatch(/missed|behind|failed|!/i);
    expect(card.querySelector(".danger, .error, [role='alert']")).toBeNull();
  });

  it("renders nothing when the recap cannot be loaded", async () => {
    const load = loader({ fail: true });
    const { container } = render(<WeeklyRecap load={load} />);
    await waitFor(() => expect(load).toHaveBeenCalled());
    expect(container.innerHTML).toBe("");
  });
});
