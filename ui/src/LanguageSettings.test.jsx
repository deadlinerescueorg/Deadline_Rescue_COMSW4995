// @vitest-environment jsdom
/**
 * Tests for the Settings → Language picker: the choices, persistence, the
 * live switch of the interface text, <html lang>, and the language header
 * every API request carries (an explicit pick overrides the browser).
 */
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api, LANGUAGE_HEADER } from "./api.js";
import { LANGUAGE_KEY } from "./i18n/language.js";
import LanguageSettings from "./LanguageSettings.jsx";
import SettingsDrawer from "./SettingsDrawer.jsx";

afterEach(() => {
  cleanup();
  localStorage.clear();
  document.documentElement.removeAttribute("lang");
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

/** Make the browser report these languages, most preferred first. */
function browserLanguages(...tags) {
  vi.spyOn(navigator, "languages", "get").mockReturnValue(tags);
  vi.spyOn(navigator, "language", "get").mockReturnValue(tags[0]);
}

/** Replace fetch with a stub that answers `{}`; returns the stub. */
function stubFetch() {
  const fetchStub = vi.fn(async () => Response.json({}));
  vi.stubGlobal("fetch", fetchStub);
  return fetchStub;
}

/** The value the last request sent in the language header. */
const sentLanguage = (fetchStub) =>
  fetchStub.mock.calls.at(-1)[1].headers[LANGUAGE_HEADER];

describe("LanguageSettings", () => {
  it("offers English, Español and Match my browser, defaulting to the last", () => {
    render(<LanguageSettings />);
    const group = screen.getByRole("group", { name: "Interface language" });
    const radios = within(group).getAllByRole("radio");
    expect(radios.map((r) => r.labels[0].textContent)).toEqual([
      "Match my browser",
      "English",
      "Español",
    ]);
    expect(
      within(group).getByRole("radio", { name: "Match my browser" }).checked,
    ).toBe(true);
  });

  it("remembers a choice, switches the text at once and sets <html lang>", async () => {
    const user = userEvent.setup();
    render(
      <>
        <LanguageSettings />
        <SettingsDrawer open onClose={() => {}}>
          <p>panel</p>
        </SettingsDrawer>
      </>,
    );
    expect(screen.getByRole("dialog", { name: "Settings" })).toBeTruthy();

    await user.click(screen.getByRole("radio", { name: "Español" }));
    expect(localStorage.getItem(LANGUAGE_KEY)).toBe("es");
    expect(document.documentElement.lang).toBe("es");
    expect(screen.getByRole("heading", { name: "Idioma" })).toBeTruthy();
    expect(screen.getByRole("dialog", { name: "Ajustes" })).toBeTruthy();
    expect(screen.getByRole("radio", { name: "Español" }).checked).toBe(true);
    expect(
      screen.getByRole("radio", { name: "Usar el de mi navegador" }),
    ).toBeTruthy();

    await user.click(screen.getByRole("radio", { name: "English" }));
    expect(localStorage.getItem(LANGUAGE_KEY)).toBe("en");
    expect(screen.getByRole("dialog", { name: "Settings" })).toBeTruthy();

    await user.click(screen.getByRole("radio", { name: "Match my browser" }));
    expect(localStorage.getItem(LANGUAGE_KEY)).toBeNull();
  });

  it("starts from the saved choice on a fresh mount", () => {
    localStorage.setItem(LANGUAGE_KEY, "es");
    render(<LanguageSettings />);
    expect(screen.getByRole("radio", { name: "Español" }).checked).toBe(true);
    expect(screen.getByRole("heading", { name: "Idioma" })).toBeTruthy();
  });
});

describe("the language header on API requests", () => {
  it("sends the matching browser tag while matching the browser", async () => {
    browserLanguages("es-MX", "en");
    const fetchStub = stubFetch();
    await api("/workspace");
    expect(sentLanguage(fetchStub)).toBe("es-MX");
  });

  it("sends an explicit choice instead of a conflicting browser", async () => {
    browserLanguages("es-MX");
    localStorage.setItem(LANGUAGE_KEY, "en");
    const fetchStub = stubFetch();
    await api("/workspace");
    expect(sentLanguage(fetchStub)).toBe("en");
  });

  it("keeps headers given as pairs or as a Headers object", async () => {
    const fetchStub = stubFetch();
    await api("/workspace", { headers: [["Accept", "application/json"]] });
    expect(fetchStub.mock.calls.at(-1)[1].headers).toMatchObject({
      accept: "application/json",
      [LANGUAGE_HEADER]: "en-US",
    });
    await api("/workspace", { headers: new Headers({ "X-Test": "1" }) });
    expect(fetchStub.mock.calls.at(-1)[1].headers).toMatchObject({
      "x-test": "1",
      [LANGUAGE_HEADER]: "en-US",
    });
  });

  it("sends it on writes too, next to the CSRF header", async () => {
    localStorage.setItem(LANGUAGE_KEY, "es");
    const fetchStub = stubFetch();
    await api("/tasks", { method: "POST", headers: { "X-Test": "1" } });
    const { headers } = fetchStub.mock.calls.at(-1)[1];
    expect(headers).toMatchObject({
      [LANGUAGE_HEADER]: "es",
      "X-Requested-With": "deadline-rescue",
      "X-Test": "1",
    });
  });
});
