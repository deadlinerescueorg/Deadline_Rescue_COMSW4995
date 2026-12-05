// @vitest-environment jsdom
/** Unit tests for the intake API client. */
import { afterEach, describe, expect, it, vi } from "vitest";
import { saveLanguagePreference } from "./i18n/language.js";
import {
  CSRF_HEADERS,
  LANGUAGE_HEADER,
  api,
  isMissingRoute,
  json,
  requestCalendar,
  requestJson,
  requestJsonWithHeaders,
  requestNoContent,
} from "./api.js";

/** The language header every request carries by default. */
const LANGUAGE = { [LANGUAGE_HEADER]: "en-US" };

/** Stub `fetch` to answer with `body` (a string is sent verbatim). */
function respond(status, body, contentType = "application/json") {
  const text = typeof body === "string" ? body : JSON.stringify(body);
  const fetchMock = vi.fn(
    async () =>
      new Response(text, { status, headers: { "Content-Type": contentType } }),
  );
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

afterEach(() => vi.unstubAllGlobals());

describe("api", () => {
  it("returns the parsed body and prefixes the base path", async () => {
    const fetchMock = respond(200, { tasks: [], busy: [] });
    await expect(api("/workspace")).resolves.toEqual({ tasks: [], busy: [] });
    expect(fetchMock).toHaveBeenCalledWith("/api/intake/workspace", {
      headers: LANGUAGE,
    });
  });

  it("surfaces the server's detail message", async () => {
    respond(422, { detail: "Choose a .pdf file." });
    await expect(api("/parse/pdf")).rejects.toThrow("Choose a .pdf file.");
  });

  it("names the field and item for structured validation errors", async () => {
    const problem = {
      loc: ["body", "tasks", 1, "due"],
      msg: "Input should be a valid datetime",
    };
    respond(422, { detail: [problem] });
    const error = await api("/confirm").catch((e) => e);
    expect(error.message).toBe(
      "Due date (task 2): Input should be a valid datetime.",
    );
    expect(error.status).toBe(422);
    expect(error.fields).toEqual([problem]);
  });

  it("summarizes several validation problems and model-level errors", async () => {
    respond(422, {
      detail: [
        { loc: ["body", "text"], msg: "Field required" },
        {
          loc: ["body", "blocked", 0],
          msg: "Value error, A blocked period must end after it starts.",
        },
        { loc: ["body"], msg: "Value error, Use 30-minute steps" },
        { loc: ["body", "timezone"], msg: "Field required" },
      ],
    });
    await expect(api("/x")).rejects.toThrow(
      "Assignment instructions: Field required; Blocked period 1: A blocked " +
        "period must end after it starts.; Use 30-minute steps; and 1 more.",
    );
  });

  it("keeps a generic message when validation details are malformed", async () => {
    respond(422, { detail: [{ msg: "no location" }] });
    await expect(api("/x")).rejects.toThrow(
      "Check the required fields and try again.",
    );
  });

  it("shows the rate-limit detail, or the Retry-After wait without one", async () => {
    respond(429, { detail: "Slow down: 5 messages a minute." });
    await expect(api("/x")).rejects.toThrow("Slow down: 5 messages a minute.");
    vi.stubGlobal(
      "fetch",
      vi.fn(
        async () =>
          new Response("", { status: 429, headers: { "Retry-After": "12" } }),
      ),
    );
    await expect(api("/x")).rejects.toThrow(
      "Too many requests. Try again in 12 seconds.",
    );
  });

  it("explains server failures that are not JSON", async () => {
    respond(502, "<html>Bad Gateway</html>", "text/html");
    await expect(api("/workspace")).rejects.toThrow(
      "The server could not complete the request. Please try again.",
    );
  });

  it("explains oversized uploads rejected before reaching the API", async () => {
    respond(413, "Request Entity Too Large", "text/plain");
    await expect(api("/parse/pdf")).rejects.toThrow(
      "The file is too large to upload.",
    );
  });
});

describe("json", () => {
  it("builds a JSON POST request", () => {
    expect(json({ text: "hi" })).toEqual({
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: '{"text":"hi"}',
    });
  });

  it("builds a JSON request with another method", () => {
    expect(json({ a: 1 }, "PUT").method).toBe("PUT");
  });
});

describe("requestNoContent", () => {
  it("accepts an empty 204 reply", async () => {
    const fetchMock = vi.fn(async () => new Response(null, { status: 204 }));
    vi.stubGlobal("fetch", fetchMock);
    await expect(
      requestNoContent("/api/intake/tasks/a", { method: "DELETE" }),
    ).resolves.toBeUndefined();
    expect(fetchMock).toHaveBeenCalledWith("/api/intake/tasks/a", {
      method: "DELETE",
      headers: { ...CSRF_HEADERS, ...LANGUAGE },
    });
  });

  it("rejects failures with the server detail", async () => {
    respond(404, { detail: "Assignment not found." });
    const error = await requestNoContent("/x").catch((e) => e);
    expect(error.message).toBe("Assignment not found.");
    expect(error.detail).toBe("Assignment not found.");
    expect(isMissingRoute(error)).toBe(false);
  });
});

describe("isMissingRoute", () => {
  it("recognizes unknown routes and unsupported methods only", () => {
    expect(isMissingRoute({ status: 404, detail: "Not Found" })).toBe(true);
    expect(isMissingRoute({ status: 405, detail: "Method Not Allowed" })).toBe(
      true,
    );
    expect(isMissingRoute({ status: 404, detail: "Gone." })).toBe(false);
    expect(isMissingRoute({ status: 500 })).toBe(false);
    expect(isMissingRoute(Error("network"))).toBe(false);
  });
});

describe("CSRF header", () => {
  it("is added to every write without dropping existing headers", async () => {
    const fetchMock = respond(200, { ok: true });
    await api("/confirm", json({ a: 1 }));
    expect(fetchMock).toHaveBeenLastCalledWith("/api/intake/confirm", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Requested-With": "deadline-rescue",
        ...LANGUAGE,
      },
      body: '{"a":1}',
    });
    await requestJson("/api/scheduling/constraints", json({}, "PUT"));
    expect(fetchMock.mock.lastCall[1].headers).toMatchObject(CSRF_HEADERS);
    const body = new FormData();
    await requestJson("/api/agent/chat", { method: "POST", body });
    expect(fetchMock.mock.lastCall[1]).toEqual({
      method: "POST",
      body,
      headers: { ...CSRF_HEADERS, ...LANGUAGE },
    });
  });

  it("is added to deletes and approvals that have no body", async () => {
    const fetchMock = vi.fn(async () => new Response(null, { status: 204 }));
    vi.stubGlobal("fetch", fetchMock);
    await requestNoContent("/api/intake/workspace", { method: "delete" });
    expect(fetchMock.mock.lastCall[1].headers).toEqual({
      ...CSRF_HEADERS,
      ...LANGUAGE,
    });
    await requestNoContent("/api/scheduling/versions/v1/approve", {
      method: "POST",
      headers: new Headers({ Accept: "application/json" }),
    });
    expect(fetchMock.mock.lastCall[1].headers).toEqual({
      accept: "application/json",
      ...CSRF_HEADERS,
      ...LANGUAGE,
    });
  });

  it("is not added to reads", async () => {
    const fetchMock = respond(200, { tasks: [] });
    await api("/workspace");
    await api("/workspace", { method: "GET" });
    expect(fetchMock.mock.calls.map((call) => call[1])).toEqual([
      { headers: LANGUAGE },
      { method: "GET", headers: LANGUAGE },
    ]);
  });
});

describe("language header", () => {
  afterEach(() => saveLanguagePreference("auto"));

  it("rides on every request, reads and writes alike", async () => {
    const fetchMock = respond(200, { ok: true });
    await api("/workspace");
    await api("/confirm", json({}));
    await requestJsonWithHeaders("/x");
    for (const call of fetchMock.mock.calls) {
      expect(call[1].headers[LANGUAGE_HEADER]).toBe("en-US");
    }
    const noContent = vi.fn(async () => new Response(null, { status: 204 }));
    vi.stubGlobal("fetch", noContent);
    await requestNoContent("/x", { method: "DELETE" });
    expect(noContent.mock.lastCall[1].headers[LANGUAGE_HEADER]).toBe("en-US");
  });

  it("sends an explicit choice, even over a Spanish browser", async () => {
    vi.spyOn(navigator, "languages", "get").mockReturnValue(["es-MX"]);
    const fetchMock = respond(200, { ok: true });
    await api("/workspace");
    expect(fetchMock.mock.lastCall[1].headers[LANGUAGE_HEADER]).toBe("es-MX");
    saveLanguagePreference("en");
    await api("/workspace");
    expect(fetchMock.mock.lastCall[1].headers[LANGUAGE_HEADER]).toBe("en");
    saveLanguagePreference("es");
    await api("/workspace", { headers: { [LANGUAGE_HEADER]: "stale" } });
    expect(fetchMock.mock.lastCall[1].headers[LANGUAGE_HEADER]).toBe("es");
    vi.restoreAllMocks();
  });
});

describe("error text in Spanish", () => {
  afterEach(() => saveLanguagePreference("auto"));

  it("shows the server's Spanish sentence for a validation problem", async () => {
    const problems = [
      { loc: ["body", "title"], msg: "Field required", type: "missing" },
      {
        loc: ["body", "minutes"],
        msg: "Debe ser 15 o más",
        type: "greater_than_equal",
      },
      {
        loc: ["body", "label"],
        msg: "Value error, Use 30-minute steps",
        type: "value_error",
      },
    ];
    respond(422, { detail: problems });
    saveLanguagePreference("es");
    await expect(api("/confirm")).rejects.toThrow(
      "Tarea: Este dato es obligatorio; Tiempo necesario: Debe ser 15 o más; " +
        "Etiqueta: Use 30-minute steps.",
    );
    // English keeps Pydantic's own wording.
    saveLanguagePreference("en");
    respond(422, {
      detail: [
        problems[0],
        { ...problems[1], msg: "Input should be greater than or equal to 15" },
        problems[2],
      ],
    });
    await expect(api("/confirm")).rejects.toThrow(
      "Assignment: Field required; Time needed: Input should be greater than " +
        "or equal to 15; Label: Use 30-minute steps.",
    );
  });

  it("builds validation, size and rate-limit messages in Spanish", async () => {
    saveLanguagePreference("es");
    respond(422, {
      detail: [{ loc: ["body", "tasks", 1, "due"], msg: "Bad date" }],
    });
    await expect(api("/confirm")).rejects.toThrow(
      "Fecha de entrega (tarea 2): Bad date.",
    );
    respond(413, {});
    await expect(api("/x")).rejects.toThrow(
      "El archivo es demasiado grande para subirlo.",
    );
    vi.stubGlobal(
      "fetch",
      vi.fn(
        async () =>
          new Response("{}", { status: 429, headers: { "Retry-After": "7" } }),
      ),
    );
    await expect(api("/x")).rejects.toThrow(
      "Hay demasiadas solicitudes. Inténtalo de nuevo en 7 segundos.",
    );
    respond(500, {});
    await expect(api("/x")).rejects.toThrow(
      "El servidor no pudo completar la solicitud.",
    );
    respond(200, "<html>", "text/html");
    await expect(requestCalendar("/c.ics")).rejects.toThrow(
      "El servidor no devolvió un archivo de calendario.",
    );
  });
});

describe("requestCalendar", () => {
  it("rejects a successful response with a different content type", async () => {
    respond(200, "<html>Sign in</html>", "text/html");
    await expect(requestCalendar("/calendar.ics")).rejects.toThrow(
      "The server did not return a calendar file.",
    );
  });
});

describe("requestJsonWithHeaders", () => {
  it("returns the body together with the response headers", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(
        async () =>
          new Response("[1]", {
            status: 200,
            headers: { "X-Intake-Reader": "assistant" },
          }),
      ),
    );
    const { body, headers } = await requestJsonWithHeaders("/x");
    expect(body).toEqual([1]);
    expect(headers.get("X-Intake-Reader")).toBe("assistant");
  });

  it("fails like requestJson for errors and non-JSON bodies", async () => {
    respond(422, { detail: "Too long." });
    await expect(requestJsonWithHeaders("/x")).rejects.toMatchObject({
      message: "Too long.",
      status: 422,
    });
    respond(200, "<html>", "text/html");
    await expect(requestJsonWithHeaders("/x")).rejects.toThrow(
      "The server could not complete the request.",
    );
  });
});
