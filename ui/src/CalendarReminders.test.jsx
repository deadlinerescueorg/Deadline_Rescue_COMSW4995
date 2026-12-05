// @vitest-environment jsdom
/** Tests for Settings → Reminders: the lead time before each session. */
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import CalendarReminders from "./CalendarReminders.jsx";
import { REMINDERS } from "./calendarReminders.js";

function reply(status, body) {
  return new Response(body === undefined ? null : JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

/** Stub the route; `stale` makes the first PUT answer 409. */
function serve({ minutes = 10, revision = 0, stale = false, missing = false }) {
  const state = { minutes, revision, stale };
  const mock = vi.fn((path, options = {}) => {
    if (path !== REMINDERS) throw Error(`Unexpected request ${path}`);
    if (missing) return Promise.resolve(reply(404, { detail: "Not Found" }));
    if (!options.method || options.method === "GET")
      return Promise.resolve(
        reply(200, { minutes: state.minutes, revision: state.revision }),
      );
    if (state.stale) {
      state.stale = false;
      state.minutes = 30;
      state.revision += 1;
      return Promise.resolve(reply(409, { detail: "changed" }));
    }
    const body = JSON.parse(options.body);
    state.minutes = body.minutes;
    state.revision += 1;
    return Promise.resolve(
      reply(200, { minutes: state.minutes, revision: state.revision }),
    );
  });
  vi.stubGlobal("fetch", mock);
  return mock;
}

const puts = (mock) => mock.mock.calls.filter(([, o]) => o?.method === "PUT");

describe("Settings → Reminders", () => {
  it("defaults to 10 minutes and offers Off, 5, 10, 15 and 30", async () => {
    serve({});
    render(<CalendarReminders />);
    const select = await screen.findByLabelText("Remind me");
    await waitFor(() => expect(select.disabled).toBe(false));
    expect(select.value).toBe("10");
    expect([...select.options].map((o) => o.value)).toEqual([
      "0",
      "5",
      "10",
      "15",
      "30",
    ]);
    expect(screen.getByRole("option", { name: "Off" })).toBeTruthy();
    expect(
      screen.getByText(
        "Your calendar app will remind you before each session.",
      ),
    ).toBeTruthy();
  });

  it("saves the choice with the revision it loaded", async () => {
    const mock = serve({ revision: 2 });
    const user = userEvent.setup();
    render(<CalendarReminders />);
    const select = await screen.findByLabelText("Remind me");
    await waitFor(() => expect(select.disabled).toBe(false));
    await user.selectOptions(select, "30");
    await waitFor(() =>
      expect(screen.getByRole("status").textContent).toMatch(/30 minutes/),
    );
    const [[, options]] = puts(mock);
    expect(JSON.parse(options.body)).toEqual({ minutes: 30, revision: 2 });
    expect(select.value).toBe("30");
  });

  it("says plainly when reminders are off", async () => {
    serve({});
    const user = userEvent.setup();
    render(<CalendarReminders />);
    const select = await screen.findByLabelText("Remind me");
    await waitFor(() => expect(select.disabled).toBe(false));
    await user.selectOptions(select, "0");
    await waitFor(() =>
      expect(screen.getByRole("status").textContent).toMatch(/won't remind/),
    );
  });

  it("shows the latest value after a change in another tab", async () => {
    serve({ stale: true });
    const user = userEvent.setup();
    render(<CalendarReminders />);
    const select = await screen.findByLabelText("Remind me");
    await waitFor(() => expect(select.disabled).toBe(false));
    await user.selectOptions(select, "5");
    expect((await screen.findByRole("alert")).textContent).toMatch(
      /another tab/i,
    );
    await waitFor(() => expect(select.value).toBe("30"));
  });

  it("does not claim the latest value when reloading it fails", async () => {
    const mock = serve({ stale: true });
    const user = userEvent.setup();
    render(<CalendarReminders />);
    const select = await screen.findByLabelText("Remind me");
    await waitFor(() => expect(select.disabled).toBe(false));
    const base = mock.getMockImplementation();
    mock.mockImplementation((path, options = {}) =>
      options.method === "PUT" || mock.mock.calls.length < 3
        ? base(path, options)
        : Promise.resolve(reply(500, { detail: "boom" })),
    );
    await user.selectOptions(select, "5");
    expect((await screen.findByRole("alert")).textContent).toMatch(
      /could not be loaded/i,
    );
  });

  it("hides itself when the server has no reminders route", async () => {
    serve({ missing: true });
    const { container } = render(<CalendarReminders />);
    await waitFor(() => expect(container.childElementCount).toBe(0));
  });
});
