// @vitest-environment jsdom
/** Tests for Settings → Calendar: create, copy, rotate and turn off the feed. */
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import CalendarFeed from "./CalendarFeed.jsx";
import { FEED, webcalUrl } from "./calendarFeed.js";

const TOKEN = "t".repeat(43);
const PATH = `${FEED}/${TOKEN}.ics`;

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

/**
 * Stub the feed route. `active` is what GET reports; each POST hands out the
 * next path from `links`.
 */
function serve({ active = false, links = [PATH], missing = false } = {}) {
  const state = { active };
  const mock = vi.fn((path, options = {}) => {
    const method = options.method ?? "GET";
    if (path !== FEED) throw Error(`Unexpected request ${path}`);
    if (missing) return Promise.resolve(reply(404, { detail: "Not Found" }));
    if (method === "GET")
      return Promise.resolve(reply(200, { active: state.active }));
    if (method === "POST") {
      state.active = true;
      return Promise.resolve(
        reply(201, { url: links.shift(), created_at: "x" }),
      );
    }
    if (method === "DELETE") {
      state.active = false;
      return Promise.resolve(new Response(null, { status: 204 }));
    }
    throw Error(`Unexpected method ${method}`);
  });
  vi.stubGlobal("fetch", mock);
  return mock;
}

const writes = (mock) =>
  mock.mock.calls.filter(([, o]) => o?.method && o.method !== "GET");

describe("Settings → Calendar", () => {
  it("warns that anyone with the link can see titles and times", async () => {
    serve();
    render(<CalendarFeed />);
    const subscribe = await screen.findByRole("button", {
      name: "Subscribe in your calendar app",
    });
    expect(subscribe.disabled).toBe(false);
    expect(
      screen.getByText(
        /anyone with this link can see your study-session titles and times/i,
      ),
    ).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Calendar" })).toBeTruthy();
  });

  it("creates the link with the CSRF header, shows it, and focuses it", async () => {
    const mock = serve();
    const user = userEvent.setup();
    render(<CalendarFeed />);
    await user.click(
      await screen.findByRole("button", {
        name: "Subscribe in your calendar app",
      }),
    );
    const field = await screen.findByLabelText("Your calendar link");
    expect(field.value).toBe(`${window.location.origin}${PATH}`);
    expect(field.hasAttribute("readonly")).toBe(true);
    await waitFor(() => expect(document.activeElement).toBe(field));
    const [[path, options]] = writes(mock);
    expect(path).toBe(FEED);
    expect(options).toMatchObject({
      method: "POST",
      headers: { "X-Requested-With": "deadline-rescue" },
    });
    expect(screen.getByRole("status").textContent).toMatch(/ready/i);
  });

  it("offers a webcal link for Apple and Outlook plus steps for all three apps", async () => {
    serve();
    const user = userEvent.setup();
    render(<CalendarFeed />);
    await user.click(
      await screen.findByRole("button", {
        name: "Subscribe in your calendar app",
      }),
    );
    const open = await screen.findByRole("link", {
      name: "Subscribe in your calendar app",
    });
    expect(open.getAttribute("href")).toBe(
      webcalUrl(`${window.location.origin}${PATH}`),
    );
    expect(open.getAttribute("href")).toMatch(/^webcal:\/\//);
    // Google gets the secure https link, never the webcal form.
    const google = screen.getByRole("link", {
      name: "Open Google Calendar with this link",
    });
    expect(google.getAttribute("href")).toContain(
      encodeURIComponent(`${window.location.origin}${PATH}`),
    );
    for (const app of ["Google Calendar", "Apple Calendar", "Outlook"])
      expect(screen.getByText(app, { selector: "summary" })).toBeTruthy();
  });

  it("copies the link to the clipboard", async () => {
    serve();
    const user = userEvent.setup();
    const writeText = vi.fn().mockResolvedValue();
    vi.stubGlobal("navigator", { ...navigator, clipboard: { writeText } });
    render(<CalendarFeed />);
    await user.click(
      await screen.findByRole("button", {
        name: "Subscribe in your calendar app",
      }),
    );
    await user.click(await screen.findByRole("button", { name: "Copy link" }));
    expect(writeText).toHaveBeenCalledWith(`${window.location.origin}${PATH}`);
    expect(screen.getByRole("status").textContent).toMatch(/copied/i);
  });

  it("tells the student when the browser blocks copying", async () => {
    serve();
    const user = userEvent.setup();
    vi.stubGlobal("navigator", {
      ...navigator,
      clipboard: { writeText: vi.fn().mockRejectedValue(new Error("no")) },
    });
    render(<CalendarFeed />);
    await user.click(
      await screen.findByRole("button", {
        name: "Subscribe in your calendar app",
      }),
    );
    await user.click(await screen.findByRole("button", { name: "Copy link" }));
    expect((await screen.findByRole("alert")).textContent).toMatch(
      /copy it by hand/i,
    );
  });

  it("rotates the link and says the old one stopped working", async () => {
    const other = `${FEED}/${"u".repeat(43)}.ics`;
    const mock = serve({ links: [PATH, other] });
    const user = userEvent.setup();
    render(<CalendarFeed />);
    await user.click(
      await screen.findByRole("button", {
        name: "Subscribe in your calendar app",
      }),
    );
    await user.click(
      await screen.findByRole("button", { name: "Get a new link" }),
    );
    await waitFor(() =>
      expect(screen.getByLabelText("Your calendar link").value).toBe(
        `${window.location.origin}${other}`,
      ),
    );
    expect(screen.getByRole("status").textContent).toMatch(
      /old link no longer works/i,
    );
    expect(writes(mock).length).toBe(2);
  });

  it("turns the link off and returns to the subscribe button", async () => {
    const mock = serve();
    const user = userEvent.setup();
    render(<CalendarFeed />);
    await user.click(
      await screen.findByRole("button", {
        name: "Subscribe in your calendar app",
      }),
    );
    await user.click(await screen.findByRole("button", { name: "Turn off" }));
    const subscribe = await screen.findByRole("button", {
      name: "Subscribe in your calendar app",
    });
    await waitFor(() => expect(document.activeElement).toBe(subscribe));
    expect(screen.queryByLabelText("Your calendar link")).toBeNull();
    expect(screen.getByRole("status").textContent).toMatch(/turned off/i);
    expect(writes(mock)[1][1]).toMatchObject({
      method: "DELETE",
      headers: { "X-Requested-With": "deadline-rescue" },
    });
  });

  it("never shows a link it was not just given", async () => {
    serve({ active: true });
    render(<CalendarFeed />);
    const renew = await screen.findByRole("button", { name: "Get a new link" });
    expect(renew.disabled).toBe(false);
    expect(screen.getByRole("button", { name: "Turn off" }).disabled).toBe(
      false,
    );
    expect(screen.queryByLabelText("Your calendar link")).toBeNull();
    expect(screen.queryByRole("button", { name: "Copy link" })).toBeNull();
    expect(screen.getByText(/only shown when it is made/i)).toBeTruthy();
  });

  it("shows a server failure as an alert and keeps the controls", async () => {
    const mock = serve();
    const user = userEvent.setup();
    render(<CalendarFeed />);
    const button = await screen.findByRole("button", {
      name: "Subscribe in your calendar app",
    });
    mock.mockImplementationOnce(() =>
      Promise.resolve(reply(500, { detail: "boom" })),
    );
    await user.click(button);
    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(
      screen.getByRole("button", { name: "Subscribe in your calendar app" })
        .disabled,
    ).toBe(false);
  });

  it("hides itself when the server has no feed route", async () => {
    serve({ missing: true });
    const { container } = render(<CalendarFeed />);
    await waitFor(() => expect(container.childElementCount).toBe(0));
  });
});
