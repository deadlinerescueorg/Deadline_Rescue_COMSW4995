// @vitest-environment jsdom
/**
 * Spanish tests for the intake forms: add work, calendar import, busy times
 * and the planning window.
 */
import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import AddAssignments from "./AddAssignments.jsx";
import BusyTimes from "./BusyTimes.jsx";
import CalendarImport from "./CalendarImport.jsx";
import { saveLanguagePreference } from "./i18n/language.js";
import PlanningWindow from "./PlanningWindow.jsx";

const FEEDBACK = { section: "", status: "", error: "" };

beforeEach(() => saveLanguagePreference("es"));
afterEach(() => {
  cleanup();
  localStorage.clear();
  saveLanguagePreference("auto");
});

describe("AddAssignments in Spanish", () => {
  it("labels the paste box, the PDF picker and the button", () => {
    render(
      <AddAssignments
        onExtract={() => {}}
        feedback={FEEDBACK}
        fieldRef={{ current: null }}
      />,
    );
    const box = screen.getByLabelText("Pega las instrucciones de la tarea");
    expect(box.getAttribute("placeholder")).toContain("17:00");
    expect(
      screen.getByLabelText("PDF del programa del curso o de la tarea"),
    ).toBeTruthy();
    expect(screen.getByText("Suelta un PDF aquí")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Buscar tareas" })).toBeTruthy();
    expect(screen.queryByText("Find assignments")).toBeNull();
  });
});

describe("CalendarImport in Spanish", () => {
  it("names the window and pluralises the saved calendars", () => {
    render(
      <CalendarImport
        startDate="2026-12-07"
        timeZone="America/New_York"
        onImport={() => {}}
        feedback={FEEDBACK}
        calendars={2}
      />,
    );
    expect(
      screen.getByRole("heading", { name: "Planifica según tu calendario" }),
    ).toBeTruthy();
    expect(screen.getByText(/2 calendarios agregados\./)).toBeTruthy();
    expect(screen.getByText(/Cubre /)).toBeTruthy();
    expect(
      screen.getByRole("button", { name: "Agregar calendario" }),
    ).toBeTruthy();
  });
});

describe("BusyTimes in Spanish", () => {
  it("lists calendars with plural counts and 24-hour times", () => {
    render(
      <BusyTimes
        busy={[
          {
            source: "clases.ics",
            start: "2026-12-07T21:00:00Z",
            end: "2026-12-07T22:30:00Z",
          },
          {
            source: "clases.ics",
            start: "2026-12-08T21:00:00Z",
            end: "2026-12-08T22:30:00Z",
          },
        ]}
        timeZone="America/New_York"
        disabled={false}
        onRemove={() => {}}
        feedback={FEEDBACK}
        headingRef={{ current: null }}
      />,
    );
    expect(
      screen.getByRole("heading", { name: "Tus calendarios" }),
    ).toBeTruthy();
    expect(
      screen.getByRole("button", { name: "Quitar el calendario clases.ics" }),
    ).toBeTruthy();
    expect(screen.getByText("2 horarios ocupados")).toBeTruthy();
    const items = within(document.body).getAllByRole("listitem", {
      hidden: true,
    });
    expect(items[0].textContent).toMatch(/16:00/);
    expect(items[0].textContent).not.toMatch(/[AP]M/);
  });

  it("explains the empty state", () => {
    render(
      <BusyTimes
        busy={[]}
        timeZone="America/New_York"
        disabled={false}
        onRemove={null}
        feedback={FEEDBACK}
        headingRef={{ current: null }}
      />,
    );
    expect(screen.getByText(/Aún no hay calendarios/)).toBeTruthy();
  });
});

describe("PlanningWindow in Spanish", () => {
  it("labels both fields and explains the window", () => {
    render(
      <PlanningWindow
        timeZone="America/New_York"
        startDate="2026-12-07"
        onTimeZone={() => {}}
        onStartDate={() => {}}
      />,
    );
    expect(
      screen.getByRole("group", { name: "Cuándo y dónde planificas" }),
    ).toBeTruthy();
    expect(screen.getByLabelText("Zona horaria")).toBeTruthy();
    expect(screen.getByLabelText("Los planes empiezan el")).toBeTruthy();
    expect(screen.getByText(/Cada plan cubre dos semanas/)).toBeTruthy();
  });
});
