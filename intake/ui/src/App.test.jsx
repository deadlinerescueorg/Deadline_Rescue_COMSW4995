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

it("logs partial progress and shows the refreshed checklist and historical session", async () => {
  const task = {
    id: "abc",
    title: "Field report",
    due: "2026-12-02T14:00:00Z",
    source: "Field.pdf",
    course: "COMS W4995",
    minutes: 45,
    estimated_minutes: 45,
    completed_minutes: 0,
  };
  const plan = {
    version: 1,
    recorded: task.due,
    sessions: [
      {
        title: "Prepare notes",
        start: "2026-12-01T10:00:00Z",
        end: "2026-12-01T10:30:00Z",
      },
    ],
  };
  const mock = stubFetch(
    reply(200, { tasks: [task], busy: [], plans: [plan] }),
    reply(200, { logged_minutes: 30 }),
    reply(200, {
      tasks: [{ ...task, minutes: 15, completed_minutes: 30 }],
      busy: [],
      plans: [plan],
    }),
  );
  render(<App />);
  await screen.findByText("Field report");
  await userEvent.click(
    screen.getByRole("button", { name: "Log completed work" }),
  );
  await screen.findByText("30 of 45 minutes completed");
  expect(JSON.parse(mock.mock.calls[1][1].body).minutes).toBe(30);
  expect(screen.getByText(/Prepare notes/)).toBeTruthy();
});
