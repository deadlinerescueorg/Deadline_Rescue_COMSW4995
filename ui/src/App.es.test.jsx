// @vitest-environment jsdom
/** Spanish tests for the app shell: headline, steps, tabs and Settings. */
import {
  cleanup,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App from "./App.jsx";
import { saveLanguagePreference } from "./i18n/language.js";

const LOAD_WAIT = { timeout: 3000 };

/** Build a JSON `Response` like the API would send. */
function reply(status, body) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

/** An empty workspace; every other route is "not found", like a bare server. */
function stubEmptyWorkspace() {
  vi.stubGlobal("fetch", (path) =>
    Promise.resolve(
      String(path).endsWith("/workspace")
        ? reply(200, { tasks: [], busy: [] })
        : reply(404, { detail: "Not Found" }),
    ),
  );
}

beforeEach(() => saveLanguagePreference("es"));
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  sessionStorage.clear();
  localStorage.clear();
  saveLanguagePreference("auto");
});

describe("App in Spanish", () => {
  it("greets a new student in Spanish with no English left over", async () => {
    stubEmptyWorkspace();
    render(<App />);
    expect(
      await screen.findByRole(
        "heading",
        { level: 1, name: "Vamos a armar tu plan." },
        LOAD_WAIT,
      ),
    ).toBeTruthy();
    expect(screen.getByRole("button", { name: "Ajustes" })).toBeTruthy();
    const steps = screen.getByRole("list", { name: "Pasos" });
    expect(within(steps).getByText("Agregar tareas")).toBeTruthy();
    expect(within(steps).getByText("Revisar detalles")).toBeTruthy();
    expect(within(steps).getByText("Tu plan")).toBeTruthy();
    expect(screen.getByRole("navigation", { name: "Secciones" })).toBeTruthy();
    expect(screen.getByText("Buscar tareas")).toBeTruthy();
    expect(screen.queryByText("Let’s get you a plan.")).toBeNull();
    expect(screen.queryByRole("button", { name: "Settings" })).toBeNull();
  });

  it("shows the Spanish settings wrappers", async () => {
    stubEmptyWorkspace();
    render(<App />);
    await waitFor(
      () =>
        expect(screen.getByRole("button", { name: "Ajustes" })).toBeTruthy(),
      LOAD_WAIT,
    );
    await userEvent.click(screen.getByRole("button", { name: "Ajustes" }));
    expect(await screen.findByText("Historial de planes")).toBeTruthy();
    expect(screen.getByText("Aún no hay planes.")).toBeTruthy();
    expect(screen.getByText("Apariencia")).toBeTruthy();
    expect(screen.queryByText("Plan history")).toBeNull();
  });

  it("asks the server for its notes again, in the new language, on a switch", async () => {
    const paceHeaders = [];
    vi.stubGlobal("fetch", (path, options) => {
      const url = String(path);
      if (url.endsWith("/workspace")) {
        return Promise.resolve(reply(200, { tasks: [], busy: [] }));
      }
      if (url.endsWith("/api/scheduling/pace")) {
        paceHeaders.push(options.headers["X-Chat-Language"]);
        return Promise.resolve(reply(200, { suggestions: [] }));
      }
      return Promise.resolve(reply(404, { detail: "Not Found" }));
    });
    render(<App />);
    await userEvent.click(
      await screen.findByRole("button", { name: "Ajustes" }, LOAD_WAIT),
    );
    const before = paceHeaders.length;
    await userEvent.click(
      await screen.findByRole("radio", { name: "English" }),
    );
    await waitFor(() => expect(paceHeaders.at(-1)).toBe("en"), LOAD_WAIT);
    expect(paceHeaders.length).toBeGreaterThan(before);
    expect(new Set(paceHeaders.slice(0, before))).toEqual(new Set(["es"]));
    expect(screen.getByRole("button", { name: "Settings" })).toBeTruthy();
  });
});
