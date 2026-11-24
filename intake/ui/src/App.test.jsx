// @vitest-environment jsdom
/** Component tests for the intake screen's workspace loading. */
import React from "react";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import App from "./App.jsx";

const EMPTY = { tasks: [], busy: [] };

/** Build a JSON `Response` like the API would send. */
function reply(status, body) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

/** Stub `fetch` to return the given responses in order. */
function stubFetch(...responses) {
  const fetchMock = vi.fn();
  for (const r of responses) fetchMock.mockResolvedValueOnce(r);
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

/** The fieldset wrapping every input that needs a loaded workspace. */
const form = () => screen.getByRole("group");

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("App workspace loading", () => {
  it("enables the form once the workspace loads", async () => {
    stubFetch(reply(200, EMPTY));
    render(<App />);
    expect(form().disabled).toBe(true);
    await waitFor(() => expect(form().disabled).toBe(false));
    expect(screen.getByText("No assignments saved yet.")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("offers a retry when the first load fails", async () => {
    const fetchMock = stubFetch(
      reply(503, { detail: "Service temporarily unavailable." }),
      reply(200, EMPTY),
    );
    render(<App />);

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Service temporarily unavailable.");
    expect(form().disabled).toBe(true);

    await userEvent.click(screen.getByRole("button", { name: "Try again" }));

    await waitFor(() => expect(form().disabled).toBe(false));
    expect(screen.queryByRole("alert")).toBeNull();
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
});
