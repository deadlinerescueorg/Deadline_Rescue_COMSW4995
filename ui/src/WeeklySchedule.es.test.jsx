// @vitest-environment jsdom
/** The week calendar in Spanish: headings, labels, 24-hour times, agenda. */
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { saveLanguagePreference } from "./i18n/language.js";
import WeeklySchedule from "./WeeklySchedule.jsx";

const tasks = [
  {
    id: "lab",
    title: "Lab report",
    course: "CHEM 101",
    due: "2026-11-27T22:00:00Z",
  },
];
const timeZone = "America/New_York";
const startDate = "2026-11-25";
const sessions = [
  // 21:00 on the 25th in New York, two back-to-back blocks.
  {
    task_id: "lab",
    start: "2026-11-26T02:00:00Z",
    end: "2026-11-26T02:30:00Z",
  },
  {
    task_id: "lab",
    start: "2026-11-26T02:30:00Z",
    end: "2026-11-26T03:00:00Z",
  },
];

beforeEach(() => saveLanguagePreference("es"));
afterEach(() => {
  cleanup();
  localStorage.clear();
  saveLanguagePreference("auto");
});

describe("WeeklySchedule in Spanish", () => {
  it("shows Spanish labels and 24-hour times in the grid", () => {
    render(
      <WeeklySchedule
        startDate={startDate}
        timeZone={timeZone}
        tasks={tasks}
        sessions={sessions}
        busy={[
          {
            source: "x",
            start: "2026-11-25T15:00:00Z",
            end: "2026-11-25T16:30:00Z",
          },
        ]}
        compact={false}
      />,
    );
    expect(
      screen.getByRole("heading", { name: "Horario semanal" }),
    ).toBeTruthy();
    expect(
      screen.getByRole("button", { name: "Semana anterior" }),
    ).toBeTruthy();
    expect(
      screen.getByRole("button", { name: "Semana siguiente" }),
    ).toBeTruthy();
    expect(
      screen.getByRole("region", { name: "Calendario de la semana" }),
    ).toBeTruthy();
    expect(screen.getByText(/^Zona horaria: /)).toBeTruthy();
    const wed = within(
      screen.getByRole("heading", { name: "mié, 25 nov" }).closest("li"),
    );
    expect(wed.getByText("21:00–22:00")).toBeTruthy();
    expect(wed.getByText("Ocupado 10:00–11:30")).toBeTruthy();
    // No English leftovers.
    expect(screen.queryByText("Weekly schedule")).toBeNull();
    expect(screen.queryByText(/AM|PM/)).toBeNull();
    expect(screen.queryByRole("heading", { name: "Wed, Nov 25" })).toBeNull();
  });

  it("says when a week has no study sessions", () => {
    render(
      <WeeklySchedule
        startDate={startDate}
        timeZone={timeZone}
        tasks={tasks}
        sessions={[]}
        compact={false}
      />,
    );
    expect(
      screen.getByText("No hay sesiones de estudio esta semana."),
    ).toBeTruthy();
    expect(screen.queryByText("No study sessions this week.")).toBeNull();
  });

  it("translates the one-day agenda and its deadline lines", async () => {
    render(
      <WeeklySchedule
        startDate={startDate}
        timeZone={timeZone}
        tasks={tasks}
        sessions={sessions}
        compact
      />,
    );
    expect(screen.getByRole("group", { name: "Elige un día" })).toBeTruthy();
    expect(screen.getByText("21:00–22:00")).toBeTruthy();
    const next = screen.getByRole("button", { name: "Día siguiente" });
    expect(screen.getByRole("button", { name: "Día anterior" })).toBeTruthy();
    await userEvent.click(next);
    // Thursday the 26th has nothing planned.
    expect(screen.getByText("Nada planeado. Un día libre.")).toBeTruthy();
    await userEvent.click(next);
    expect(screen.getByText("Lab report: entrega")).toBeTruthy();
    expect(screen.getByText("17:00")).toBeTruthy();
  });

  it("lists what changed in Spanish", () => {
    render(
      <WeeklySchedule
        startDate={startDate}
        timeZone={timeZone}
        tasks={tasks}
        sessions={sessions}
        changes={{ added: [sessions[0]], removed: [], moved: [] }}
        compact={false}
      />,
    );
    expect(
      screen.getByText("Qué cambió respecto a la versión anterior"),
    ).toBeTruthy();
    expect(screen.getByText("Agregada:")).toBeTruthy();
    expect(screen.queryByText("Added:")).toBeNull();
  });
});
