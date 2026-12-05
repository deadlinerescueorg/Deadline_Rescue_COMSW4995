// @vitest-environment jsdom
/**
 * Spanish tests for the focus view and the "¿Cómo te fue?" list: headings,
 * buttons and labels are Spanish, times use the 24-hour clock, and none of
 * the English strings are left behind.
 */
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import CheckIns from "./CheckIns.jsx";
import FocusSession from "./FocusSession.jsx";
import { startTimer } from "./focusTimer.js";
import { saveLanguagePreference } from "./i18n/language.js";

const MIN = 60_000;
// The session runs 14:00Z to 15:00Z; the zone is UTC so the 24-hour clock
// reads "14:00–15:00".
const timeZone = "UTC";
const block = {
  task_id: "lab",
  start: "2026-11-26T14:00:00Z",
  end: "2026-11-26T15:00:00Z",
};

/** A timer that started `minutes` ago (and finished now when `done`). */
function timed(minutes, done = false) {
  const now = Date.now();
  const timer = startTimer(
    { version: "v1", block, title: "Informe de laboratorio" },
    now - minutes * MIN,
  );
  return done ? { ...timer, finishedAt: now } : timer;
}

function show(timer) {
  render(
    <FocusSession
      timer={timer}
      timeZone={timeZone}
      chime={false}
      onChime={vi.fn()}
      onChange={vi.fn()}
      onHide={vi.fn()}
      onDiscard={vi.fn()}
      onSaved={vi.fn()}
    />,
  );
}

beforeEach(() => saveLanguagePreference("es"));

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  localStorage.clear();
  saveLanguagePreference("auto");
});

describe("FocusSession in Spanish", () => {
  it("speaks Spanish while the timer runs", () => {
    show(timed(25));
    expect(screen.getByText("Sesión de enfoque")).toBeTruthy();
    expect(
      screen.getByRole("button", { name: "Volver a mi plan" }),
    ).toBeTruthy();
    expect(screen.getByRole("button", { name: "Pausar" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Terminé" })).toBeTruthy();
    expect(
      screen.getByRole("timer", { name: "Tiempo de enfoque: 25 minutos" }),
    ).toBeTruthy();
    expect(screen.getByText(/Te quedan 35 min de 1 hora/)).toBeTruthy();
    expect(screen.getByText(/Planeada: .*26 nov, 14:00–15:00/)).toBeTruthy();
    expect(
      screen.getByLabelText("Sonido suave cuando se cumpla el tiempo planeado"),
    ).toBeTruthy();
    // Nothing English is left.
    expect(screen.queryByText("Focus session")).toBeNull();
    expect(screen.queryByText("Back to my plan")).toBeNull();
    expect(screen.queryByText(/AM|PM/)).toBeNull();
  });

  it("asks how it went in Spanish after the timer is finished", () => {
    show(timed(25, true));
    expect(
      screen.getByRole("heading", { name: "Te enfocaste durante 25 minutos." }),
    ).toBeTruthy();
    expect(screen.getByText("¿Cómo te fue?")).toBeTruthy();
    for (const name of ["Hecha", "En parte", "No la hice"]) {
      expect(screen.getByRole("button", { name })).toBeTruthy();
    }
    expect(screen.getByText("¿El temporizador no marca bien?")).toBeTruthy();
    expect(
      screen.getByRole("button", { name: "Volver al temporizador" }),
    ).toBeTruthy();
    expect(
      screen.getByRole("button", { name: "Descartar este temporizador" }),
    ).toBeTruthy();
    expect(screen.queryByText("How did it go?")).toBeNull();
    expect(screen.queryByText("Partly")).toBeNull();
  });

  it("validates the partial minutes with a Spanish message", async () => {
    const user = userEvent.setup();
    show(timed(25, true));
    await user.click(screen.getByRole("button", { name: "En parte" }));
    const field = screen.getByLabelText("Minutos del plan que lograste hacer");
    await user.clear(field);
    await user.type(field, "999");
    await user.click(screen.getByRole("button", { name: "Registrar minutos" }));
    expect((await screen.findByRole("alert")).textContent).toBe(
      "Escribe un número entre 1 y 60.",
    );
  });
});

describe("CheckIns in Spanish", () => {
  const tasks = [{ id: "lab", title: "Informe de laboratorio" }];
  const sessions = [block];

  it("lists waiting sessions in Spanish with a 24-hour range", () => {
    render(
      <CheckIns
        version="v1"
        tasks={tasks}
        sessions={sessions}
        checkIns={[]}
        timeZone={timeZone}
        now={new Date("2026-11-26T20:00:00Z")}
        onReplan={vi.fn()}
        onStart={vi.fn()}
      />,
    );
    const list = screen.getByRole("region", { name: "¿Cómo te fue?" });
    expect(within(list).getByText(/Hoy, 14:00–15:00/)).toBeTruthy();
    expect(
      within(list).getByRole("button", {
        name: "Hecha, Informe de laboratorio",
      }),
    ).toBeTruthy();
    expect(
      within(list).getByRole("button", {
        name: "En parte, Informe de laboratorio",
      }),
    ).toBeTruthy();
    expect(
      within(list).getByRole("button", {
        name: "No la hice, Informe de laboratorio",
      }),
    ).toBeTruthy();
    expect(
      within(list).getByRole("button", {
        name: "Empezar sesión, Informe de laboratorio",
      }),
    ).toBeTruthy();
    expect(screen.queryByText(/AM|PM/)).toBeNull();
  });

  it("offers minute choices and announces the result in Spanish", async () => {
    const fetchMock = vi.fn(
      async () =>
        new Response(
          JSON.stringify({
            session_id: "lab@x",
            task_id: "lab",
            start: block.start,
            end: block.end,
            outcome: "partly",
            logged_minutes: 30,
            already_recorded: false,
            superseded: false,
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        ),
    );
    vi.stubGlobal("fetch", fetchMock);
    const user = userEvent.setup();
    render(
      <CheckIns
        version="v1"
        tasks={tasks}
        sessions={sessions}
        checkIns={[]}
        timeZone={timeZone}
        now={new Date("2026-11-26T20:00:00Z")}
        onReplan={vi.fn()}
      />,
    );
    await user.click(
      screen.getByRole("button", { name: "En parte, Informe de laboratorio" }),
    );
    expect(
      screen.getByRole("group", {
        name: "¿Cuántos minutos lograste hacer en Informe de laboratorio?",
      }),
    ).toBeTruthy();
    expect(screen.getByLabelText("Otros minutos")).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "30 min" }));
    expect(
      await screen.findByText("Gracias. Registrado: 30 minutos."),
    ).toBeTruthy();
    expect(
      screen.getByRole("button", {
        name: "Acomodar lo que falta en mi semana",
      }),
    ).toBeTruthy();
  });
});
