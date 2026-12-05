// @vitest-environment jsdom
/** The extension-email dialog and its draft helpers, in Spanish. */
import {
  act,
  cleanup,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { copyText, REASONS } from "./emailDraft.js";
import ExtensionEmailButton from "./ExtensionEmail.jsx";
import { saveLanguagePreference } from "./i18n/language.js";

const DRAFT = {
  subject: "Solicitud de prórroga: Examen (QUIM 101)",
  body: "Estimado/a [Nombre]:\n\nGracias.\n[Tu nombre]",
  source: "template",
  reason: "no_key",
};

function stub(status, body) {
  const fetchMock = vi.fn(() =>
    Promise.resolve(
      new Response(JSON.stringify(body), {
        status,
        headers: { "Content-Type": "application/json" },
      }),
    ),
  );
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

async function open(user) {
  render(
    <ExtensionEmailButton
      taskId="quiz-1"
      startDate="2026-11-25"
      timeZone="America/New_York"
    />,
  );
  await user.click(
    screen.getByRole("button", {
      name: "Redactar un correo para pedir una prórroga",
    }),
  );
  return screen.findByRole("dialog", { name: "Pedir más tiempo" });
}

beforeEach(() => saveLanguagePreference("es"));
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  localStorage.clear();
  saveLanguagePreference("auto");
});

describe("ExtensionEmailButton in Spanish", () => {
  it("shows the dialog chrome in Spanish and asks in Spanish", async () => {
    const fetchMock = stub(200, DRAFT);
    const user = userEvent.setup();
    const dialog = await open(user);
    expect(fetchMock.mock.calls[0][1].headers["X-Chat-Language"]).toBe("es");
    expect(dialog.textContent).toContain("Tú lo revisas y lo envías.");
    expect(dialog.textContent).toContain(
      "Deadline Rescue nunca envía correos.",
    );
    await screen.findByRole("textbox", { name: "Asunto" });
    expect(screen.getByRole("textbox", { name: "Correo" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Copiar" })).toBeTruthy();
    expect(
      screen.getByRole("link", { name: "Abrir en la app de correo" }),
    ).toBeTruthy();
    expect(dialog.textContent).toContain("Agrega tu propia clave en Ajustes");
    expect(dialog.textContent).toContain("entre [corchetes]");
    expect(screen.getAllByRole("button", { name: "Cerrar" })).toHaveLength(2);
    expect(screen.queryByText("Ask for more time")).toBeNull();
    expect(screen.queryByText("Copy")).toBeNull();
  });

  it("lets the student choose the email's language, starting with the UI's", async () => {
    const english = {
      ...DRAFT,
      subject: "Request for an extension: Quiz (CHEM 101)",
      body: "Dear [Instructor name],\n\nThank you,\n[Your name]",
    };
    const fetchMock = vi.fn((_path, options) =>
      Promise.resolve(
        new Response(
          JSON.stringify(JSON.parse(options.body).language ? english : DRAFT),
          { status: 200, headers: { "Content-Type": "application/json" } },
        ),
      ),
    );
    vi.stubGlobal("fetch", fetchMock);
    const user = userEvent.setup();
    await open(user);
    const choice = await screen.findByRole("combobox", {
      name: "Escribirlo en",
    });
    expect(choice.value).toBe("es");
    expect(
      JSON.parse(fetchMock.mock.calls[0][1].body).language,
    ).toBeUndefined();
    expect(screen.getByRole("textbox", { name: "Asunto" }).value).toBe(
      DRAFT.subject,
    );
    await user.selectOptions(choice, "en");
    await waitFor(() =>
      expect(screen.getByRole("textbox", { name: "Asunto" }).value).toBe(
        english.subject,
      ),
    );
    expect(JSON.parse(fetchMock.mock.calls.at(-1)[1].body).language).toBe("en");
    // The chrome stays in the interface language.
    expect(screen.getByRole("button", { name: "Copiar" })).toBeTruthy();
  });

  it("writes a new draft when the interface language changes while it is open", async () => {
    const fetchMock = stub(200, DRAFT);
    const user = userEvent.setup();
    await open(user);
    const choice = await screen.findByRole("combobox", {
      name: "Escribirlo en",
    });
    expect(choice.value).toBe("es");
    act(() => saveLanguagePreference("en"));
    await waitFor(() => expect(fetchMock.mock.calls.length).toBe(2));
    expect(fetchMock.mock.calls[1][1].headers["X-Chat-Language"]).toBe("en");
    expect(
      (await screen.findByRole("combobox", { name: "Write it in" })).value,
    ).toBe("en");
  });

  it("answers a Spanish 'nothing to ask for' calmly, without a retry", async () => {
    stub(409, {
      detail: "Esa tarea cabe en tu plan, así que no hace falta pedir nada.",
    });
    const user = userEvent.setup();
    const dialog = await open(user);
    expect(
      await within(dialog).findByText(/no hace falta pedir nada/),
    ).toBeTruthy();
    expect(within(dialog).queryByRole("alert")).toBeNull();
    expect(
      within(dialog).queryByRole("button", { name: "Intentar de nuevo" }),
    ).toBeNull();
  });

  it("copies with a Spanish subject line and confirms in Spanish", async () => {
    stub(200, DRAFT);
    const user = userEvent.setup();
    await open(user);
    const writeText = vi
      .spyOn(navigator.clipboard, "writeText")
      .mockResolvedValue(undefined);
    await screen.findByRole("textbox", { name: "Asunto" });
    await user.click(screen.getByRole("button", { name: "Copiar" }));
    expect(writeText).toHaveBeenCalledWith(
      `Asunto: ${DRAFT.subject}\n\n${DRAFT.body}`,
    );
    expect(await screen.findByText(/^Copiado\./)).toBeTruthy();
  });

  it("explains a blocked copy and a failed draft in Spanish", async () => {
    stub(200, DRAFT);
    const user = userEvent.setup();
    await open(user);
    vi.spyOn(navigator.clipboard, "writeText").mockRejectedValue(Error("no"));
    await screen.findByRole("textbox", { name: "Correo" });
    await user.click(screen.getByRole("button", { name: "Copiar" }));
    expect(await screen.findByText(/No se pudo copiar/)).toBeTruthy();
  });

  it("shows a Spanish retry when the draft cannot be written", async () => {
    const fetchMock = vi.fn(() => Promise.resolve(new Response("<html>")));
    vi.stubGlobal("fetch", fetchMock);
    const user = userEvent.setup();
    await open(user);
    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(
      screen.getByRole("button", { name: "Intentar de nuevo" }),
    ).toBeTruthy();
  });
});

describe("emailDraft in Spanish", () => {
  it("has a Spanish sentence for every reason", () => {
    for (const reason of Object.keys(REASONS)) {
      expect(REASONS[reason], reason).toMatch(/[.]$/);
      expect(REASONS[reason]).not.toMatch(/\b(your|the assistant)\b/i);
    }
    expect(copyText("S", "B")).toBe("Asunto: S\n\nB");
  });
});
