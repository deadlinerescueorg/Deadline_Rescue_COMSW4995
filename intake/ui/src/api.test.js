/** Unit tests for the intake API client. */
import { afterEach, describe, expect, it, vi } from "vitest";
import { api, json, requestCalendar } from "./api.js";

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

  it("uses a generic message for structured validation errors", async () => {
    respond(422, {
      detail: [{ loc: ["body", "text"], msg: "Field required" }],
    });
    await expect(api("/parse/text")).rejects.toThrow(
      "Check the required fields and try again.",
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
});

describe("requestCalendar", () => {
  it("rejects a successful response with a different content type", async () => {
    respond(200, "<html>Sign in</html>", "text/html");
    await expect(requestCalendar("/calendar.ics")).rejects.toThrow(
      "The server did not return a calendar file.",
    );
  });
});
