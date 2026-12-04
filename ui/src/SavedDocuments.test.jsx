// @vitest-environment jsdom
/** Settings → Saved documents: list, delete, and quiet failure modes. */
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import SavedDocuments from "./SavedDocuments.jsx";

const DOCS = [
  { id: "a".repeat(64), name: "syllabus.pdf", course: "COMS W4995", pages: 3 },
  { id: "b".repeat(64), name: "Pasted instructions", course: "", pages: 1 },
];

/** Stub fetch with one handler per "METHOD path". */
function serve(routes) {
  const fetchMock = vi.fn(async (path, options = {}) => {
    const handler = routes[`${options.method ?? "GET"} ${path}`];
    if (!handler) throw Error(`Unexpected request ${path}`);
    return handler();
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

const json = (status, body) =>
  new Response(body === undefined ? null : JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("SavedDocuments", () => {
  it("lists saved documents without any text", async () => {
    serve({ "GET /api/intake/documents": () => json(200, DOCS) });
    render(<SavedDocuments />);
    expect(await screen.findByText("syllabus.pdf")).toBeTruthy();
    expect(screen.getByText(/COMS W4995 · 3 pages/)).toBeTruthy();
    expect(screen.getByText(/1 page$/)).toBeTruthy();
  });

  it("says so when nothing is saved", async () => {
    serve({ "GET /api/intake/documents": () => json(200, []) });
    render(<SavedDocuments />);
    expect(await screen.findByText("Nothing saved yet.")).toBeTruthy();
  });

  it("hides itself when the server has no documents route", async () => {
    serve({
      "GET /api/intake/documents": () => json(404, { detail: "Not Found" }),
    });
    const { container } = render(<SavedDocuments />);
    await waitFor(() => expect(container.querySelector("section")).toBeNull());
  });

  it("deletes one document after confirming, with the CSRF header", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const fetchMock = serve({
      "GET /api/intake/documents": () => json(200, DOCS),
      [`DELETE /api/intake/documents/${DOCS[0].id}`]: () => json(204),
    });
    render(<SavedDocuments />);
    await userEvent.click(
      await screen.findByRole("button", {
        name: "Delete document syllabus.pdf",
      }),
    );
    expect(await screen.findByText(/Deleted the saved text/)).toBeTruthy();
    expect(screen.queryByText("syllabus.pdf")).toBeNull();
    expect(screen.getByText("Pasted instructions")).toBeTruthy();
    const [, options] = fetchMock.mock.calls.at(-1);
    expect(options.headers["X-Requested-With"]).toBe("deadline-rescue");
  });

  it("keeps everything when the student declines", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(false);
    const fetchMock = serve({
      "GET /api/intake/documents": () => json(200, DOCS),
    });
    render(<SavedDocuments />);
    await userEvent.click(
      await screen.findByRole("button", {
        name: "Delete document syllabus.pdf",
      }),
    );
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(screen.getByText("syllabus.pdf")).toBeTruthy();
  });

  it("shows a failure and keeps the document", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    serve({
      "GET /api/intake/documents": () => json(200, DOCS),
      [`DELETE /api/intake/documents/${DOCS[0].id}`]: () =>
        json(500, { detail: "boom" }),
    });
    render(<SavedDocuments />);
    await userEvent.click(
      await screen.findByRole("button", {
        name: "Delete document syllabus.pdf",
      }),
    );
    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(screen.getByText("syllabus.pdf")).toBeTruthy();
  });
});
