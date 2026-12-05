// @vitest-environment jsdom
/** The saved-assignments list in Spanish. */
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import Checklist from "./Checklist.jsx";
import { saveLanguagePreference } from "./i18n/language.js";

const tasks = [
  {
    id: "lab",
    title: "Informe de laboratorio",
    course: "QUIM 101",
    due: "2026-12-18T22:00:00Z",
    estimated_minutes: 180,
    completed_minutes: 60,
    minutes: 120,
    priority: "high",
    kind: "assignment",
  },
];

function show(overrides = {}) {
  render(
    <Checklist
      tasks={tasks}
      timeZone="America/New_York"
      disabled={false}
      onLog={vi.fn()}
      onRemove={vi.fn()}
      onFinishEarly={vi.fn()}
      onPriority={vi.fn()}
      onKind={vi.fn()}
      onAddStage={vi.fn()}
      feedback={{}}
      {...overrides}
    />,
  );
}

beforeEach(() => saveLanguagePreference("es"));
afterEach(() => {
  cleanup();
  localStorage.clear();
  saveLanguagePreference("auto");
});

describe("Checklist in Spanish", () => {
  it("shows Spanish text, progress and a 24-hour due time", () => {
    show();
    expect(screen.getByRole("heading", { name: "Tus tareas" })).toBeTruthy();
    expect(screen.getByText("1 guardada")).toBeTruthy();
    expect(
      screen.getByText("QUIM 101, entrega el 18 dic 2026, 17:00"),
    ).toBeTruthy();
    expect(screen.getByText("1 h hechos, faltan 2 h")).toBeTruthy();
    expect(
      screen
        .getByRole("progressbar", {
          name: "Progreso de Informe de laboratorio",
        })
        .getAttribute("aria-valuetext"),
    ).toBe("1 h de 3 h completados");
    expect(
      screen.getByRole("button", { name: "Registrar tiempo" }),
    ).toBeTruthy();
    expect(
      screen.getByRole("button", {
        name: "Eliminar Informe de laboratorio",
      }),
    ).toBeTruthy();
    expect(
      screen.getByRole("combobox", {
        name: "Prioridad de Informe de laboratorio",
      }),
    ).toBeTruthy();
    expect(screen.getByText("Dividir en pasos")).toBeTruthy();
    expect(screen.queryByText("Your assignments")).toBeNull();
    expect(screen.queryByText("Log time")).toBeNull();
  });

  it("opens the log form with Spanish labels", async () => {
    show();
    await userEvent.click(
      screen.getByRole("button", { name: "Registrar tiempo" }),
    );
    expect(
      screen.getByRole("button", { name: "Registrar trabajo hecho" }),
    ).toBeTruthy();
    expect(
      screen.getByRole("group", { name: "Cantidades rápidas" }),
    ).toBeTruthy();
  });

  it("says when nothing is saved", () => {
    show({ tasks: [] });
    expect(screen.getByText("Aún no has guardado ninguna tarea.")).toBeTruthy();
  });
});
