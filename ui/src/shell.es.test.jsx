// @vitest-environment jsdom
/**
 * Spanish tests for the small shell components: the error fallback, the
 * install hint, appearance settings, "Your data" and the Today list.
 */
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import AppearanceSettings from "./AppearanceSettings.jsx";
import DeleteAllData from "./DeleteAllData.jsx";
import ErrorBoundary from "./ErrorBoundary.jsx";
import { saveLanguagePreference } from "./i18n/language.js";
import { MODES, PALETTES } from "./theme.js";
import TodaySessions from "./TodaySessions.jsx";

beforeEach(() => saveLanguagePreference("es"));
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  localStorage.clear();
  saveLanguagePreference("auto");
});

function Boom() {
  throw Error("boom");
}

describe("error boundary in Spanish", () => {
  it("explains the failure kindly and offers recovery", () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    render(
      <ErrorBoundary name="el horario">
        <Boom />
      </ErrorBoundary>,
    );
    expect(
      screen.getByRole("heading", { name: "Algo salió mal en el horario" }),
    ).toBeTruthy();
    expect(
      screen.getByRole("button", { name: "Recargar la página" }),
    ).toBeTruthy();
    expect(
      screen.getByRole("button", { name: "Intentar de nuevo sin recargar" }),
    ).toBeTruthy();
    expect(screen.queryByText(/Something went wrong/)).toBeNull();
  });
});

describe("appearance settings in Spanish", () => {
  it("labels the groups, modes and palettes", () => {
    render(<AppearanceSettings />);
    expect(screen.getByRole("heading", { name: "Apariencia" })).toBeTruthy();
    const mode = screen.getByRole("group", { name: "Modo" });
    expect(
      within(mode)
        .getAllByRole("radio")
        .map((r) => r.labels[0].textContent),
    ).toEqual(["Igual que el sistema", "Claro", "Oscuro"]);
    const colour = screen.getByRole("group", { name: "Color" });
    expect(
      within(colour)
        .getAllByRole("radio")
        .map((r) => r.labels[0].textContent),
    ).toEqual(["Verde", "Azul", "Morado", "Rosa"]);
    expect(MODES.map((m) => m.id)).toEqual(["system", "light", "dark"]);
    expect(PALETTES.map((p) => p.label)).toEqual([
      "Verde",
      "Azul",
      "Morado",
      "Rosa",
    ]);
  });
});

describe("delete all data in Spanish", () => {
  it("asks for confirmation in Spanish", async () => {
    render(
      <DeleteAllData
        disabled={false}
        onDelete={async () => true}
        feedback={{ section: "", status: "", error: "" }}
        headingRef={{ current: null }}
      />,
    );
    expect(screen.getByRole("heading", { name: "Tus datos" })).toBeTruthy();
    await userEvent.click(
      screen.getByRole("button", { name: "Eliminar todos mis datos" }),
    );
    const dialog = screen.getByRole("alertdialog", {
      name: "¿Eliminar todos tus datos?",
    });
    expect(within(dialog).getAllByRole("listitem")).toHaveLength(5);
    expect(
      within(dialog).getByRole("button", { name: "Eliminar todo" }),
    ).toBeTruthy();
    expect(
      within(dialog).getByRole("button", { name: "Cancelar" }),
    ).toBeTruthy();
    expect(screen.queryByText("Delete all your data?")).toBeNull();
  });
});

describe("today list in Spanish", () => {
  it("shows 24-hour times and Spanish actions", () => {
    const now = new Date("2026-12-01T17:00:00Z");
    render(
      <TodaySessions
        version="v1"
        sessions={[
          {
            task_id: "a",
            start: "2026-12-01T21:00:00Z",
            end: "2026-12-01T22:00:00Z",
          },
        ]}
        checkIns={[]}
        titles={new Map([["a", "Informe de laboratorio"]])}
        timeZone="America/New_York"
        now={now}
        timer={null}
        onStart={() => {}}
        onReturn={() => {}}
      />,
    );
    expect(screen.getByRole("heading", { name: "Hoy" })).toBeTruthy();
    expect(screen.getByText(/16:00/)).toBeTruthy();
    expect(document.body.textContent).not.toMatch(/[AP]M/);
    expect(
      screen.getByText(/Puedes empezar a partir de las 15:45/),
    ).toBeTruthy();
  });
});
