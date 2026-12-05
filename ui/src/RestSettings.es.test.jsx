// @vitest-environment jsdom
/**
 * Spanish tests for Settings → Study limits and Rest: labels, the one-line
 * summary (24-hour times, Spanish list "y"), saved messages and the other
 * settings panels in this group (calendar, reminders, saved documents).
 */
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import CalendarFeed from "./CalendarFeed.jsx";
import CalendarReminders from "./CalendarReminders.jsx";
import { saveLanguagePreference } from "./i18n/language.js";
import { allowRestOnceLabel, restSummary, toRestForm } from "./rest.js";
import SavedDocuments from "./SavedDocuments.jsx";
import StudyLimits, { CONSTRAINTS } from "./StudyLimits.jsx";

function reply(status, body) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const SAVED = {
  daily_max_minutes: 240,
  blocked: [
    {
      start: "2026-11-28T15:00:00Z",
      end: "2026-11-28T18:00:00Z",
      label: "Viaje",
    },
  ],
  study_start: null,
  study_end: null,
  rest: {
    days_off: ["saturday", "sunday"],
    meals: [{ start: "12:00", end: "13:00" }],
    no_study_after: "22:00",
    no_study_before: "08:00",
  },
  revision: 3,
};

/** Answer the limits routes (and any extra route given as `{path: body}`). */
function serve(extra = {}) {
  const mock = vi.fn((path, options = {}) => {
    const method = options.method ?? "GET";
    if (path in extra && method === "GET")
      return Promise.resolve(reply(200, extra[path]));
    if (method === "GET" && path === CONSTRAINTS)
      return Promise.resolve(reply(200, SAVED));
    if (method === "PUT")
      return Promise.resolve(reply(200, { ...SAVED, revision: 4 }));
    throw Error(`Unexpected request ${method} ${path}`);
  });
  vi.stubGlobal("fetch", mock);
  return mock;
}

function Harness() {
  const [feedback, setFeedback] = useState({
    section: "",
    status: "",
    error: "",
  });
  async function run(section, task) {
    try {
      setFeedback({ section, status: await task(), error: "" });
    } catch (e) {
      setFeedback({ section, status: "", error: e.message });
    }
  }
  return (
    <StudyLimits
      timeZone="America/Mexico_City"
      disabled={false}
      run={run}
      onSaved={() => {}}
      feedback={feedback}
    />
  );
}

beforeEach(() => saveLanguagePreference("es"));

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  localStorage.clear();
  saveLanguagePreference("auto");
});

describe("Study limits and Rest in Spanish", () => {
  it("shows Spanish headings, labels and a 24-hour summary", async () => {
    serve();
    render(<Harness />);
    expect(
      await screen.findByRole("heading", { name: "Límites de estudio" }),
    ).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Descanso" })).toBeTruthy();
    expect(screen.getByText("4 h al día")).toBeTruthy();
    expect(screen.getByLabelText("Máximo de estudio por día")).toBeTruthy();
    expect(screen.getByText("Período bloqueado 1")).toBeTruthy();
    expect(screen.getByRole("checkbox", { name: "Sábado" }).checked).toBe(true);
    expect(screen.getByLabelText("Comida 1 empieza a las").value).toBe("12:00");
    expect(screen.getByLabelText("La comida 1 termina a las").value).toBe(
      "13:00",
    );
    expect(screen.getByLabelText("Última hora de estudio").value).toBe("22:00");
    expect(
      screen.getByText(
        "Sábados y domingos libres, comidas de 12:00–13:00, nada antes de las 08:00 y nada después de las 22:00.",
      ),
    ).toBeTruthy();
    expect(screen.queryByText(/AM|PM/)).toBeNull();
    expect(screen.queryByText("Study limits")).toBeNull();
    expect(screen.queryByText("Days off")).toBeNull();
  });

  it("confirms a save in Spanish", async () => {
    serve();
    const user = userEvent.setup();
    render(<Harness />);
    await user.click(
      await screen.findByRole("button", { name: "Guardar descanso" }),
    );
    expect(
      await screen.findByText(
        "Descanso guardado. Tu próximo plan dejará libre este tiempo.",
      ),
    ).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Guardar límites" }));
    expect(
      await screen.findByText(
        "Límites guardados. Tu próximo plan los respetará.",
      ),
    ).toBeTruthy();
  });

  it("summarizes rest rules and labels the allow-once offer", () => {
    expect(restSummary(toRestForm(null))).toBeNull();
    expect(
      restSummary(toRestForm({ days_off: ["monday", "tuesday", "friday"] })),
    ).toBe("Lunes, martes y viernes libres.");
    expect(allowRestOnceLabel()).toBe(
      "Usar algo de tiempo de descanso, solo esta vez",
    );
  });
});

describe("Calendar, reminders and saved documents in Spanish", () => {
  it("translates the calendar panel", async () => {
    serve({ "/api/scheduling/feed": { active: false } });
    render(<CalendarFeed />);
    expect(
      await screen.findByRole("button", {
        name: "Suscribirme en mi app de calendario",
      }),
    ).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Calendario" })).toBeTruthy();
    expect(screen.queryByText("Subscribe in your calendar app")).toBeNull();
  });

  it("translates the reminders choices with plurals", async () => {
    serve({ "/api/scheduling/reminders": { minutes: 10, revision: 1 } });
    render(<CalendarReminders />);
    expect(
      await screen.findByRole("heading", { name: "Recordatorios" }),
    ).toBeTruthy();
    await waitFor(() =>
      expect(screen.getByLabelText("Recordarme").value).toBe("10"),
    );
    expect(
      screen.getByRole("option", { name: "10 minutos antes" }),
    ).toBeTruthy();
    expect(screen.getByRole("option", { name: "Desactivado" })).toBeTruthy();
    expect(screen.queryByText("Off")).toBeNull();
  });

  it("translates the saved documents list and its page plurals", async () => {
    serve({
      "/api/intake/documents": [
        { id: "a", name: "Programa.pdf", course: "QUIM 101", pages: 3 },
        { id: "b", name: "Notas.txt", pages: 1 },
      ],
    });
    render(<SavedDocuments />);
    expect(
      await screen.findByRole("heading", { name: "Documentos guardados" }),
    ).toBeTruthy();
    expect(screen.getByText(/QUIM 101 · 3 páginas/)).toBeTruthy();
    expect(screen.getByText(/1 página$/)).toBeTruthy();
    expect(
      screen.getByRole("button", {
        name: "Eliminar el documento Programa.pdf",
      }),
    ).toBeTruthy();
    expect(screen.queryByText("Saved documents")).toBeNull();
  });
});
