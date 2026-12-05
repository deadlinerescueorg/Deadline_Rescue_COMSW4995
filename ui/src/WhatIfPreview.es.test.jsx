// @vitest-environment jsdom
/** The what-if preview, the weekly recap and pace suggestions in Spanish. */
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { saveLanguagePreference } from "./i18n/language.js";
import PaceSuggestions from "./PaceSuggestions.jsx";
import WeeklyRecap from "./WeeklyRecap.jsx";
import WhatIfPreview, { WHAT_IF } from "./WhatIfPreview.jsx";

const ANSWER = {
  status: "fits",
  summary: "Se agregarían 2 sesiones el jueves. Todo sigue a tiempo.",
  explanation: "Laboratorio 4: movido al sábado.\nExamen: agregado el jueves.",
};

function serve() {
  const mock = vi.fn(() =>
    Promise.resolve(
      new Response(JSON.stringify(ANSWER), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    ),
  );
  vi.stubGlobal("fetch", mock);
  return mock;
}

beforeEach(() => saveLanguagePreference("es"));
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  localStorage.clear();
  saveLanguagePreference("auto");
});

describe("WhatIfPreview in Spanish", () => {
  it("speaks Spanish and asks the server in Spanish", async () => {
    const mock = serve();
    const onSave = vi.fn();
    const user = userEvent.setup();
    render(
      <WhatIfPreview
        build={() => ({ limits: { daily_max_minutes: 120 } })}
        startDate="2026-11-25"
        timeZone="America/New_York"
        onSave={onSave}
      />,
    );
    await user.click(
      screen.getByRole("button", { name: "Ver cómo cambiaría mi semana" }),
    );
    const region = await screen.findByRole("region", { name: "Qué pasaría" });
    expect(mock.mock.calls[0][0]).toBe(WHAT_IF);
    expect(mock.mock.calls[0][1].headers["X-Chat-Language"]).toBe("es");
    expect(within(region).getByText(ANSWER.summary)).toBeTruthy();
    expect(within(region).getByText("Ver los detalles")).toBeTruthy();
    expect(
      within(region).getByText("No se guarda nada hasta que tú lo decidas."),
    ).toBeTruthy();
    expect(screen.queryByText("What this would do")).toBeNull();
    await user.click(
      screen.getByRole("button", { name: "Guardar este cambio" }),
    );
    expect(onSave).toHaveBeenCalledTimes(1);
  });

  it("offers a way to back out in Spanish", async () => {
    serve();
    const user = userEvent.setup();
    render(
      <WhatIfPreview
        build={() => ({})}
        startDate="2026-11-25"
        timeZone="America/New_York"
        onSave={() => {}}
      />,
    );
    await user.click(screen.getByRole("button", { name: /^Ver cómo/ }));
    await user.click(await screen.findByRole("button", { name: "Mejor no" }));
    expect(screen.queryByRole("region")).toBeNull();
  });
});

describe("WeeklyRecap in Spanish", () => {
  const week = (start, extra = {}) => ({
    week_start: start,
    quiet: false,
    message: "La semana pasada estudiaste 9 horas.",
    details: ["Cumpliste 4 de tus 6 sesiones."],
    note: null,
    suggestion: null,
    ...extra,
  });
  const load = vi.fn(async (url) =>
    url.includes("week=2026-11-30")
      ? week("2026-11-30")
      : week("2026-12-07", { quiet: true }),
  );

  it("labels the card and its button in Spanish", async () => {
    const user = userEvent.setup();
    render(<WeeklyRecap load={load} />);
    const card = await screen.findByRole("region", {
      name: "Tu semana pasada",
    });
    expect(card.textContent).toContain("La semana pasada estudiaste 9 horas.");
    await user.click(within(card).getByRole("button", { name: "Descartar" }));
    expect(screen.getByRole("button", { name: "Esta semana" })).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Esta semana" }));
    expect(
      await screen.findByRole("region", { name: "Tu semana" }),
    ).toBeTruthy();
    expect(screen.queryByText("This week")).toBeNull();
  });
});

describe("PaceSuggestions in Spanish", () => {
  const suggestions = [
    {
      task_id: "a",
      title: "Problem set 4",
      from_minutes: 100,
      to_minutes: 120,
      revision: 3,
      message: "Sueles necesitar un 20 % más de tiempo.",
    },
    {
      task_id: "b",
      title: "Lab report",
      from_minutes: 60,
      to_minutes: 75,
      revision: 2,
      message: "Otro mensaje.",
    },
  ];

  it("shows Spanish headings, durations and labelled buttons", async () => {
    const onApply = vi.fn().mockResolvedValue(undefined);
    const user = userEvent.setup();
    render(
      <PaceSuggestions
        suggestions={suggestions}
        onApply={onApply}
        feedback={{ section: "", status: "", error: "" }}
      />,
    );
    expect(
      screen.getByRole("heading", {
        name: "¿Planificamos con un poco más de margen?",
      }),
    ).toBeTruthy();
    expect(screen.getByText(/Tu ritmo en algunas clases/)).toBeTruthy();
    expect(screen.getByText("1 h 40 min a 2 h")).toBeTruthy();
    expect(
      screen.getByRole("button", { name: "Usar para Problem set 4" }),
    ).toBeTruthy();
    expect(
      screen.getByRole("button", { name: "Ahora no para Lab report" }),
    ).toBeTruthy();
    await user.click(
      screen.getByRole("button", { name: "Usar para todas (2)" }),
    );
    expect(onApply).toHaveBeenCalledTimes(1);
    await user.click(screen.getAllByRole("button", { name: "Ahora no" })[0]);
    expect(
      await screen.findByText("Listo, tus estimaciones se quedan como están."),
    ).toBeTruthy();
    expect(screen.queryByText(/Okay/)).toBeNull();
  });
});
