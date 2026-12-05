// @vitest-environment jsdom
/** Spanish output of the review helpers: summaries, notices, dates. */
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { mergeSummary, parseNotices, readSuggestion } from "./drafts.js";
import { saveLanguagePreference } from "./i18n/language.js";

beforeEach(() => saveLanguagePreference("es"));
afterEach(() => {
  localStorage.clear();
  saveLanguagePreference("auto");
});

describe("drafts helpers in Spanish", () => {
  it("summarizes added, skipped and overflowing candidates", () => {
    expect(
      mergeSummary(
        { added: 2, duplicates: 1, overflow: 3 },
        "listas para revisar",
      ),
    ).toBe(
      "2 tareas listas para revisar. Se omitió 1 tarea que ya estaba en tu " +
        "lista de revisión. La revisión admite como máximo 30 tareas a la " +
        "vez, así que 3 no se agregaron. Guarda estas primero y luego " +
        "agrega el resto.",
    );
    expect(
      mergeSummary({ added: 1, duplicates: 0, overflow: 0 }, "encontrada"),
    ).toBe("1 tarea encontrada.");
  });

  it("explains how a document was read", () => {
    const notices = parseNotices(
      new Headers({
        "X-Intake-Fallback": "rate_limited",
        "X-Intake-Flags": "1",
      }),
    );
    expect(notices).toEqual([
      "El asistente no pudo leer esto, así que se usó el lector integrado.",
      "El asistente está ocupado en este momento.",
      "Algunas partes de este documento parecían instrucciones; se trataron solo como texto.",
    ]);
  });

  it("labels a suggested date in Spanish", () => {
    expect(readSuggestion("2026-11-29T17:00")).toMatchObject({
      label: "29 nov 2026",
      value: "2026-11-29T17:00",
    });
  });
});
