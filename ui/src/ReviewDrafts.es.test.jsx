// @vitest-environment jsdom
/** The "Check details" review list in Spanish. */
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { saveLanguagePreference } from "./i18n/language.js";
import ReviewDrafts from "./ReviewDrafts.jsx";

function draft(overrides = {}) {
  return {
    id: "d1",
    title: "Informe final",
    course: "QUIM 101",
    due: "",
    minutes: "",
    priority: "normal",
    source: "programa.pdf",
    page: 2,
    excerpt: "Informe final, 18 de diciembre",
    note: "",
    reader: "assistant",
    suggested_due: "2026-12-18",
    priority_suggestion: {
      priority: "high",
      category: "Proyecto final",
      percent: 40,
      items: 2,
      per_item: 20,
      quote: "Proyecto final 40%",
      page: 2,
    },
    ...overrides,
  };
}

function show(drafts, handlers = {}) {
  const props = {
    drafts,
    onEdit: vi.fn(),
    onDiscard: vi.fn(),
    onAdd: vi.fn(),
    onConfirm: vi.fn(),
    ...handlers,
  };
  render(<ReviewDrafts {...props} />);
  return props;
}

beforeEach(() => saveLanguagePreference("es"));
afterEach(() => {
  cleanup();
  localStorage.clear();
  saveLanguagePreference("auto");
});

describe("ReviewDrafts in Spanish", () => {
  it("shows Spanish headings, labels and hints", () => {
    show([draft()]);
    expect(screen.getByRole("heading", { name: "Tarea 1" })).toBeTruthy();
    expect(screen.getByText("de programa.pdf, página 2")).toBeTruthy();
    expect(screen.getByLabelText("Clase")).toBeTruthy();
    expect(screen.getByLabelText("Entrega")).toBeTruthy();
    expect(screen.getByLabelText("Tiempo necesario (horas)")).toBeTruthy();
    expect(
      screen.getByText(
        "El texto no lo decía con claridad. ¿Cuándo es la entrega?",
      ),
    ).toBeTruthy();
    expect(screen.getByText("Una idea aproximada está bien.")).toBeTruthy();
    expect(screen.getByRole("radio", { name: "Alta" })).toBeTruthy();
    expect(screen.getByText("Leído por el asistente")).toBeTruthy();
    expect(
      screen.getByRole("button", { name: "Guardar 1 tarea" }),
    ).toBeTruthy();
    expect(
      screen.getByRole("button", { name: "Agregar una a mano" }),
    ).toBeTruthy();
    // No English leftovers.
    expect(screen.queryByText("Assignment 1")).toBeNull();
    expect(screen.queryByText("Add one by hand")).toBeNull();
  });

  it("offers quick estimates with Spanish plurals", () => {
    show([draft()]);
    expect(screen.getByRole("button", { name: "1 hora" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "2 horas" })).toBeTruthy();
    expect(
      screen.getByRole("group", {
        name: "Estimaciones rápidas para la tarea 1",
      }),
    ).toBeTruthy();
  });

  it("states the suggested date and the 24-hour default time", () => {
    show([draft()]);
    expect(
      screen.getByRole("button", { name: "Usar esta fecha (18 dic 2026)" }),
    ).toBeTruthy();
    expect(
      screen.getByText("No se indicó la hora, así que empieza a las 23:59."),
    ).toBeTruthy();
  });

  it("describes a suggested priority in Spanish", async () => {
    const props = show([draft()]);
    expect(
      screen.getByText(
        "Sugerencia: prioridad alta — “Proyecto final 40%” (programa.pdf, página 2)",
      ),
    ).toBeTruthy();
    expect(
      screen.getByText(
        "Proyecto final: 40 % de la calificación, repartido entre 2 tareas (20 % cada una).",
      ),
    ).toBeTruthy();
    await userEvent.click(
      screen.getByRole("button", {
        name: "Usar prioridad alta para la tarea 1",
      }),
    );
    expect(props.onEdit).toHaveBeenCalledWith("d1", "priority", "high");
  });
});
