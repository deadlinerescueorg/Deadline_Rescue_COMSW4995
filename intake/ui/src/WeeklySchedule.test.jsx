// @vitest-environment jsdom
/** Component tests for calendar grouping, navigation, and changed blocks. */
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";
import WeeklySchedule from "./WeeklySchedule.jsx";

const tasks = [
  { id: "lab", title: "Lab report", course: "CHEM 101" },
  { id: "essay", title: "Essay outline", course: "HIST 225" },
];
const timeZone = "America/New_York";
const startDate = "2026-11-25";

function block(task_id, start, end) {
  return { task_id, start, end };
}

afterEach(cleanup);

describe("WeeklySchedule", () => {
  it("shows seven local dates and navigates the 14-day planning window", async () => {
    render(
      <WeeklySchedule
        startDate={startDate}
        timeZone={timeZone}
        tasks={tasks}
        sessions={[
          block("essay", "2026-12-02T15:00:00Z", "2026-12-02T15:30:00Z"),
          block("lab", "2026-11-26T02:00:00Z", "2026-11-26T02:30:00Z"),
        ]}
      />,
    );

    const firstDay = screen.getByRole("heading", { name: "Wed, Nov 25" });
    const day = within(firstDay.closest("li"));
    expect(screen.getAllByRole("heading", { level: 4 })).toHaveLength(7);
    expect(day.getByText("Lab report")).toBeTruthy();
    expect(day.getByText("CHEM 101")).toBeTruthy();
    expect(day.getByText("21:00 EST")).toBeTruthy();
    expect(screen.queryByText("Essay outline")).toBeNull();

    const previous = screen.getByRole("button", { name: "Previous week" });
    const next = screen.getByRole("button", { name: "Next week" });
    expect(previous.disabled).toBe(true);
    await userEvent.click(next);
    expect(next.disabled).toBe(true);
    expect(screen.getByRole("heading", { name: "Wed, Dec 2" })).toBeTruthy();
    expect(screen.getByText("Essay outline")).toBeTruthy();
    expect(screen.queryByText("Lab report")).toBeNull();
    await userEvent.click(previous);
    expect(screen.getByText("Lab report")).toBeTruthy();
  });

  it("marks the matching moved block and shows where it was before", () => {
    const current = block(
      "lab",
      "2026-11-25T15:30:00Z",
      "2026-11-25T16:00:00Z",
    );
    const previous = block(
      "lab",
      "2026-11-25T14:30:00Z",
      "2026-11-25T15:00:00Z",
    );
    const unchanged = block(
      "lab",
      "2026-11-25T17:00:00Z",
      "2026-11-25T17:30:00Z",
    );
    render(
      <WeeklySchedule
        startDate={startDate}
        timeZone={timeZone}
        tasks={tasks}
        sessions={[unchanged, current]}
        changes={{
          moved: [
            {
              previous,
              current: { ...current, start: "2026-11-25T10:30:00-05:00" },
            },
          ],
        }}
      />,
    );

    const cards = screen
      .getAllByText("Lab report")
      .map((title) => title.closest("li"));
    expect(cards).toHaveLength(2);
    expect(within(cards[0]).getByText(/Moved from/).textContent).toContain(
      "09:30 EST",
    );
    expect(within(cards[1]).queryByText(/Moved from/)).toBeNull();
  });

  it("marks added blocks and lists added and removed blocks in words", () => {
    const kept = block("lab", "2026-11-25T15:00:00Z", "2026-11-25T15:30:00Z");
    const added = block(
      "essay",
      "2026-11-26T15:00:00Z",
      "2026-11-26T15:30:00Z",
    );
    const removed = block(
      "lab",
      "2026-11-27T15:00:00Z",
      "2026-11-27T15:30:00Z",
    );
    render(
      <WeeklySchedule
        startDate={startDate}
        timeZone={timeZone}
        tasks={tasks}
        sessions={[kept, added]}
        changes={{ moved: [], added: [added], removed: [removed] }}
      />,
    );

    const calendar = screen.getByRole("region", { name: "Week calendar" });
    const newCard = within(calendar).getByText("Essay outline").closest("li");
    expect(newCard.className).toContain("weekly-schedule__block--added");
    expect(within(newCard).getByText("New")).toBeTruthy();
    const summary = screen
      .getByRole("heading", { name: "Changes from the previous version" })
      .closest("div");
    const rows = within(summary)
      .getAllByRole("listitem")
      .map((li) => li.textContent);
    expect(rows).toEqual([
      "Removed: Lab report · Fri, Nov 27, 10:00 EST",
      "Added: Essay outline · Thu, Nov 26, 10:00 EST",
    ]);
  });

  it("tolerates missing sessions and tasks", () => {
    render(
      <WeeklySchedule
        startDate={startDate}
        timeZone={timeZone}
        tasks={undefined}
        sessions={undefined}
      />,
    );
    expect(screen.getByText("No study sessions this week.")).toBeTruthy();
    expect(
      screen.queryByRole("heading", {
        name: "Changes from the previous version",
      }),
    ).toBeNull();
  });

  it("distinguishes both copies of a repeated local time", () => {
    render(
      <WeeklySchedule
        startDate="2026-11-01"
        timeZone={timeZone}
        tasks={tasks}
        sessions={[
          block("lab", "2026-11-01T05:00:00Z", "2026-11-01T05:30:00Z"),
          block("lab", "2026-11-01T06:00:00Z", "2026-11-01T06:30:00Z"),
        ]}
      />,
    );

    const day = within(
      screen.getByRole("heading", { name: "Sun, Nov 1" }).closest("li"),
    );
    expect(day.getByText("01:00 EDT")).toBeTruthy();
    expect(day.getByText("01:00 EST")).toBeTruthy();
  });

  it("shows the following local date when a block ends at midnight", () => {
    render(
      <WeeklySchedule
        startDate={startDate}
        timeZone={timeZone}
        tasks={tasks}
        sessions={[
          block("lab", "2026-11-26T04:30:00Z", "2026-11-26T05:00:00Z"),
        ]}
      />,
    );

    const day = within(
      screen.getByRole("heading", { name: "Wed, Nov 25" }).closest("li"),
    );
    expect(day.getByText("Lab report")).toBeTruthy();
    expect(day.getByText("Thu, Nov 26, 00:00 EST")).toBeTruthy();
  });

  it("shows a message for an empty week", () => {
    render(
      <WeeklySchedule
        startDate={startDate}
        timeZone={timeZone}
        tasks={[]}
        sessions={[]}
      />,
    );

    expect(screen.getByRole("status").textContent).toBe(
      "No study sessions this week.",
    );
  });
});
