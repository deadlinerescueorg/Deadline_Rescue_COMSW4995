// @vitest-environment jsdom
/** The "Ways to make it fit" panel in Spanish, with 24-hour study hours. */
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { requestJson } from "./api.js";
import { saveLanguagePreference } from "./i18n/language.js";
import InfeasibleHelp from "./InfeasibleHelp.jsx";

vi.mock("./api.js", async (importOriginal) => ({
  ...(await importOriginal()),
  requestJson: vi.fn(),
}));

beforeEach(() => {
  saveLanguagePreference("es");
  requestJson.mockResolvedValue({
    daily_max_minutes: 120,
    study_start: "09:00",
    study_end: "21:30",
  });
});
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  localStorage.clear();
  saveLanguagePreference("auto");
});

describe("InfeasibleHelp in Spanish", () => {
  it("offers Spanish fixes and shows hours on a 24-hour clock", async () => {
    const onAsk = vi.fn();
    render(
      <InfeasibleHelp
        disabled={false}
        onFixed={() => {}}
        onTriage={() => {}}
        onAsk={onAsk}
        tasks={[]}
      />,
    );
    expect(
      await screen.findByRole("heading", { name: "Formas de hacerlo caber" }),
    ).toBeTruthy();
    expect(
      screen.getByRole("button", { name: "Permitir hasta 4 h al día" }),
    ).toBeTruthy();
    expect(screen.getByText("Ahora tu límite es de 2 h al día.")).toBeTruthy();
    expect(
      screen.getByRole("button", { name: "Estudiar de 07:00 a 23:00" }),
    ).toBeTruthy();
    expect(
      screen.getByText("Ahora tu horario de estudio es de 09:00 a 21:30."),
    ).toBeTruthy();
    await userEvent.click(
      screen.getByRole("button", {
        name: "Preguntarle al asistente qué cambiar",
      }),
    );
    expect(onAsk).toHaveBeenCalledWith(
      "Mi plan no cabe. ¿Qué fecha de entrega o estimación debería cambiar para que funcione?",
    );
    expect(screen.queryByText(/AM|PM/)).toBeNull();
  });
});
