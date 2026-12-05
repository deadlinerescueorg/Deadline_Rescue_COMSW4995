// @vitest-environment jsdom
/** Spanish tests for the one-sentence summary at the top of the page. */
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { saveLanguagePreference } from "./i18n/language.js";
import { summary } from "./summary.js";

const ZONE = "America/New_York";
const NOW = new Date("2026-12-01T17:00:00Z");
const TASKS = [
  { id: "a", minutes: 240, due: "2026-12-04T03:59:00Z" },
  { id: "b", minutes: 600, due: "2026-12-10T04:59:00Z" },
];
const SESSIONS = [
  { task_id: "a", start: "2026-12-01T21:00:00Z", end: "2026-12-02T01:00:00Z" },
  { task_id: "b", start: "2026-12-02T14:00:00Z", end: "2026-12-02T20:00:00Z" },
];

const state = (overrides) =>
  summary({
    ready: true,
    tasks: TASKS,
    drafts: [],
    planState: { phase: "none", sessions: [], excluded: 0 },
    timeZone: ZONE,
    now: NOW,
    ...overrides,
  });

beforeEach(() => saveLanguagePreference("es"));
afterEach(() => {
  localStorage.clear();
  saveLanguagePreference("auto");
});

describe("summary in Spanish", () => {
  it("waits while loading and greets an empty workspace", () => {
    expect(state({ ready: false }).title).toBe("Preparando tu plan…");
    expect(state({ tasks: [] })).toMatchObject({
      title: "Vamos a armar tu plan.",
      action: "add",
    });
  });

  it("asks for what is missing in review, with plurals", () => {
    expect(
      state({
        drafts: [
          { due: "", minutes: "" },
          { due: "2026-12-04T17:00", minutes: "60" },
        ],
      }),
    ).toEqual({
      title: "Revisa estas 2 tareas y luego planificamos.",
      detail:
        "1 de ellas necesita una fecha de entrega o una estimación de tiempo de tu parte.",
      action: "review",
    });
    expect(state({ drafts: [{ due: "", minutes: "" }] }).title).toBe(
      "Revisa esta tarea y luego planificamos.",
    );
  });

  it("names the work with Spanish durations and dates", () => {
    const text = state({});
    expect(text.title).toMatch(/^Tienes 14 horas de trabajo antes del /);
    expect(text.title).not.toMatch(/hours|work before/);
    expect(text.detail).toBe(
      "Crea un plan y repartiremos el trabajo en tu tiempo libre.",
    );
  });

  it("keeps only what happened from the server's Spanish triage note", () => {
    // The server's Spanish wording: "<lead> <details>. Te cuento por qué: ...".
    const explanation =
      "Todo lo importante cabe. Lectura 9 recibe 1 h de sus 2 h. Te cuento por qué: se acabó el tiempo.";
    const draft = state({
      planState: {
        phase: "triage",
        sessions: SESSIONS,
        excluded: 0,
        explanation,
      },
    });
    expect(draft.detail).toBe(
      "Todo lo importante cabe. Lectura 9 recibe 1 h de sus 2 h. Échale un vistazo y luego apruébalo.",
    );
  });

  it("describes an approved plan with day plurals", () => {
    const approved = state({
      planState: { phase: "approved", sessions: SESSIONS, excluded: 0 },
    });
    expect(approved.title).toBe("Vas por buen camino.");
    expect(approved.detail).toMatch(
      /^10 horas en \d+ días?\. Todas las entregas están cubiertas\.$/,
    );
  });
});
