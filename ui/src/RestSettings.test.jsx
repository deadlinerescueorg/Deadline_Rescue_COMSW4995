// @vitest-environment jsdom
/** Tests for Settings → Rest: days off, meal times and study times. */
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { REST, restSummary, toRestForm } from "./rest.js";
import StudyLimits, { CONSTRAINTS } from "./StudyLimits.jsx";

function reply(status, body) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const SAVED = {
  daily_max_minutes: 240,
  blocked: [],
  study_start: null,
  study_end: null,
  rest: {
    days_off: ["sunday"],
    meals: [{ start: "12:00", end: "13:00" }],
    no_study_after: "22:00",
    no_study_before: null,
  },
  revision: 3,
};

/**
 * Stub the limits routes. Each PUT bumps the revision unless `stale` says
 * that route should answer 409 once.
 */
function serve({ stale = null } = {}) {
  const state = { record: structuredClone(SAVED), stale };
  const mock = vi.fn((path, options = {}) => {
    const method = options.method ?? "GET";
    if (method === "GET" && path === CONSTRAINTS)
      return Promise.resolve(reply(200, state.record));
    if (method === "PUT" && state.stale === path) {
      state.stale = null;
      state.record = {
        ...state.record,
        rest: { ...state.record.rest, days_off: ["friday"] },
        revision: state.record.revision + 1,
      };
      return Promise.resolve(reply(409, { detail: "changed" }));
    }
    if (method === "PUT") {
      const body = JSON.parse(options.body);
      const { revision, ...fields } = body;
      expect(revision).toBe(state.record.revision);
      state.record =
        path === REST
          ? { ...state.record, rest: fields, revision: revision + 1 }
          : { ...state.record, ...fields, revision: revision + 1 };
      return Promise.resolve(reply(200, state.record));
    }
    throw Error(`Unexpected request ${method} ${path}`);
  });
  vi.stubGlobal("fetch", mock);
  return mock;
}

/** StudyLimits with a minimal version of the page's `run` and feedback. */
function Harness({ onSaved = () => {} }) {
  const [feedback, setFeedback] = useState({
    section: "",
    status: "",
    error: "",
  });
  async function run(section, task) {
    try {
      setFeedback({ section, status: await task(), error: "" });
    } catch (e) {
      setFeedback({ section, status: "", error: e.message });
    }
  }
  return (
    <StudyLimits
      timeZone="America/New_York"
      disabled={false}
      run={run}
      onSaved={onSaved}
      feedback={feedback}
    />
  );
}

const puts = (mock, path) =>
  mock.mock.calls
    .filter(([p, o]) => p === path && o?.method === "PUT")
    .map(([, o]) => JSON.parse(o.body));

describe("Settings → Rest", () => {
  it("shows the saved rules with labelled, keyboard-friendly controls", async () => {
    serve();
    render(<Harness />);
    expect(await screen.findByRole("heading", { name: "Rest" })).toBeTruthy();
    expect(screen.getByRole("checkbox", { name: "Sunday" }).checked).toBe(true);
    expect(screen.getByRole("checkbox", { name: "Monday" }).checked).toBe(
      false,
    );
    expect(screen.getByLabelText("Meal 1 starts at").value).toBe("12:00");
    expect(screen.getByLabelText("Meal 1 ends at").value).toBe("13:00");
    expect(screen.getByLabelText("Latest study time").value).toBe("22:00");
    expect(screen.queryByLabelText("Earliest study time")).toBeNull();
    expect(
      screen.getByText(
        "Sundays off, meals at 12 PM–1 PM, and nothing after 10 PM.",
      ),
    ).toBeTruthy();
  });

  it("keeps one day open for study", async () => {
    serve();
    const user = userEvent.setup();
    render(<Harness />);
    for (const day of [
      "Monday",
      "Tuesday",
      "Wednesday",
      "Thursday",
      "Friday",
    ]) {
      await user.click(await screen.findByRole("checkbox", { name: day }));
    }
    expect(screen.getByRole("checkbox", { name: "Saturday" }).disabled).toBe(
      true,
    );
  });

  it("saves only rest, and both sections share one revision", async () => {
    const mock = serve();
    const onSaved = vi.fn();
    const user = userEvent.setup();
    render(<Harness onSaved={onSaved} />);
    await user.click(await screen.findByRole("checkbox", { name: "Saturday" }));
    await user.click(screen.getByRole("button", { name: "Add a meal time" }));
    await user.click(screen.getByRole("checkbox", { name: "No study before" }));
    await user.click(screen.getByRole("button", { name: "Save rest" }));
    expect(
      await screen.findByText(
        "Rest saved. Your next plan keeps this time free.",
      ),
    ).toBeTruthy();
    expect(puts(mock, REST)).toEqual([
      {
        days_off: ["saturday", "sunday"],
        meals: [
          { start: "12:00", end: "13:00" },
          { start: "18:00", end: "19:00" },
        ],
        no_study_after: "22:00",
        no_study_before: "08:00",
        revision: 3,
      },
    ]);
    expect(onSaved).toHaveBeenCalledTimes(1);

    // Saving limits next uses the revision the rest save returned and
    // leaves the rest rules out, so the server keeps them.
    await user.click(screen.getByRole("button", { name: "Save limits" }));
    await waitFor(() => expect(puts(mock, CONSTRAINTS)).toHaveLength(1));
    const [limits] = puts(mock, CONSTRAINTS);
    expect(limits.revision).toBe(4);
    expect("rest" in limits).toBe(false);
  });

  it("reloads the latest rules when another tab saved first", async () => {
    serve({ stale: REST });
    const user = userEvent.setup();
    render(<Harness />);
    await user.click(await screen.findByRole("checkbox", { name: "Monday" }));
    await user.click(screen.getByRole("button", { name: "Save rest" }));
    expect(
      (await screen.findByRole("alert")).textContent.startsWith(
        "Your rest settings changed in another tab",
      ),
    ).toBe(true);
    expect(screen.getByRole("checkbox", { name: "Friday" }).checked).toBe(true);
    expect(screen.getByRole("checkbox", { name: "Monday" }).checked).toBe(
      false,
    );
  });

  it("summarizes rules calmly, or says there are none", () => {
    expect(restSummary(toRestForm(null))).toBeNull();
    expect(
      restSummary(
        toRestForm({
          days_off: ["saturday", "sunday", "monday"],
          no_study_before: "08:30:00",
        }),
      ),
    ).toBe("Mondays, Saturdays, and Sundays off and nothing before 8:30 AM.");
  });
});
