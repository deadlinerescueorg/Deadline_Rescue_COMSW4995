/** Unit tests for the intake API client. */
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  CSRF_HEADERS,
  api,
  isMissingRoute,
  json,
  requestCalendar,
  requestJson,
  requestJsonWithHeaders,
  requestNoContent,
} from "./api.js";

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
    expect(fetchMock).toHaveBeenCalledWith("/api/intake/workspace", undefined);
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
      headers: CSRF_HEADERS,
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
      headers: CSRF_HEADERS,
    });
  });

  it("is added to deletes and approvals that have no body", async () => {
    const fetchMock = vi.fn(async () => new Response(null, { status: 204 }));
    vi.stubGlobal("fetch", fetchMock);
    await requestNoContent("/api/intake/workspace", { method: "delete" });
    expect(fetchMock.mock.lastCall[1].headers).toEqual(CSRF_HEADERS);
    await requestNoContent("/api/scheduling/versions/v1/approve", {
      method: "POST",
      headers: new Headers({ Accept: "application/json" }),
    });
    expect(fetchMock.mock.lastCall[1].headers).toEqual({
      accept: "application/json",
      ...CSRF_HEADERS,
    });
  });

  it("is not added to reads", async () => {
    const fetchMock = respond(200, { tasks: [] });
    await api("/workspace");
    await api("/workspace", { method: "GET" });
    expect(fetchMock.mock.calls.map((call) => call[1])).toEqual([
      undefined,
      { method: "GET" },
    ]);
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
