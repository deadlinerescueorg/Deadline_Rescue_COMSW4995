// @vitest-environment jsdom
/** Tests for "Preview how this changes my week" and where it is offered. */
import {
  cleanup,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import PaceSuggestions from "./PaceSuggestions.jsx";
import { REST } from "./rest.js";
import ReviewDrafts from "./ReviewDrafts.jsx";
import StudyLimits, { CONSTRAINTS } from "./StudyLimits.jsx";
import WhatIfPreview, { WHAT_IF } from "./WhatIfPreview.jsx";

const FITS = {
  status: "fits",
  summary:
    "This would add 2 sessions on Thu and move Lab 4 from Fri 3 PM to Sat 10 AM. Everything is still on time.",
  explanation:
    "Lab 4: moved from Fri, Nov 27, 3:00-4:00 PM to Sat, Nov 28, 10:00-11:00 AM because it overlapped busy time.\nQuiz: added Thu, Nov 26, 9:00-10:00 AM.",
};
const TRIAGE = {
  status: "triage",
  summary:
    "This would add 1 session on Thu. Something would have to give: Essay would get 1 hour of its 3 hours.",
  explanation: "Everything important fits. Essay is cut short.",
};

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

/** Stub fetch: what-if answers `answer`; other routes come from `routes`. */
function serve(answer, routes = {}) {
  const mock = vi.fn((path, options = {}) => {
    const method = options.method ?? "GET";
    if (path === WHAT_IF) return Promise.resolve(answer());
    const route = routes[`${method} ${path}`];
    if (route) return Promise.resolve(route(options));
    throw Error(`Unexpected request ${method} ${path}`);
  });
  vi.stubGlobal("fetch", mock);
  return mock;
}

const asked = (mock) =>
  mock.mock.calls
    .filter(([path]) => path === WHAT_IF)
    .map(([, options]) => JSON.parse(options.body));

const PREVIEW = { name: /^Preview how this changes my week/ };

function Panel({
  onSave = () => {},
  build,
  resetKey = "a",
  startDate = "2026-11-25",
  timeZone = "America/New_York",
  onConflict,
}) {
  return (
    <WhatIfPreview
      build={build ?? (() => ({ limits: { daily_max_minutes: 120 } }))}
      startDate={startDate}
      timeZone={timeZone}
      resetKey={resetKey}
      onSave={onSave}
      onConflict={onConflict}
    />
  );
}

describe("WhatIfPreview", () => {
  it("shows what would change and saves nothing until asked", async () => {
    const mock = serve(() => reply(200, FITS));
    const onSave = vi.fn();
    const user = userEvent.setup();
    render(<Panel onSave={onSave} />);
    await user.click(screen.getByRole("button", PREVIEW));
    const region = await screen.findByRole("region", {
      name: "What this would do",
    });
    expect(within(region).getByText(FITS.summary)).toBeTruthy();
    expect(asked(mock)).toEqual([
      {
        start_date: "2026-11-25",
        timezone: "America/New_York",
        limits: { daily_max_minutes: 120 },
      },
    ]);
    expect(onSave).not.toHaveBeenCalled();
    expect(within(region).getByText(/Nothing is saved until/)).toBeTruthy();
    // Focus moves to the result so a keyboard or screen-reader user lands on it.
    expect(document.activeElement).toBe(
      within(region).getByRole("heading", { name: "What this would do" }),
    );
  });

  it("lists every change in a closed disclosure", async () => {
    serve(() => reply(200, FITS));
    const user = userEvent.setup();
    render(<Panel />);
    await user.click(screen.getByRole("button", PREVIEW));
    const details = (await screen.findByText("See the details")).closest(
      "details",
    );
    expect(details.open).toBe(false);
    expect(within(details).getAllByRole("listitem")).toHaveLength(2);
  });

  it("says plainly when something would have to give", async () => {
    serve(() => reply(200, TRIAGE));
    const user = userEvent.setup();
    render(<Panel />);
    await user.click(screen.getByRole("button", PREVIEW));
    const region = await screen.findByRole("region", {
      name: "What this would do",
    });
    expect(region.className).toContain("whatif__result--triage");
    expect(
      within(region).getByText(/Something would have to give: Essay/),
    ).toBeTruthy();
    expect(within(region).queryByText(/still on time/)).toBeNull();
  });

  it("Save this change runs the real save once and closes the preview", async () => {
    serve(() => reply(200, FITS));
    const onSave = vi.fn();
    const user = userEvent.setup();
    render(<Panel onSave={onSave} />);
    await user.click(screen.getByRole("button", PREVIEW));
    await user.click(
      await screen.findByRole("button", { name: "Save this change" }),
    );
    expect(onSave).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("region")).toBeNull();
  });

  it("Never mind discards the preview and returns focus to the button", async () => {
    serve(() => reply(200, FITS));
    const onSave = vi.fn();
    const user = userEvent.setup();
    render(<Panel onSave={onSave} />);
    await user.click(screen.getByRole("button", PREVIEW));
    await user.click(await screen.findByRole("button", { name: "Never mind" }));
    expect(screen.queryByRole("region")).toBeNull();
    expect(onSave).not.toHaveBeenCalled();
    expect(document.activeElement).toBe(screen.getByRole("button", PREVIEW));
  });

  it("drops a preview once the proposed change is edited", async () => {
    serve(() => reply(200, FITS));
    const user = userEvent.setup();
    const { rerender } = render(<Panel resetKey="a" />);
    await user.click(screen.getByRole("button", PREVIEW));
    await screen.findByRole("region");
    rerender(<Panel resetKey="b" />);
    expect(screen.queryByRole("region")).toBeNull();
  });

  it("drops a preview when the planning window changes", async () => {
    serve(() => reply(200, FITS));
    const user = userEvent.setup();
    const { rerender } = render(<Panel />);
    await user.click(screen.getByRole("button", PREVIEW));
    await screen.findByRole("region");
    rerender(<Panel timeZone="Europe/Berlin" />);
    expect(screen.queryByRole("region")).toBeNull();
  });

  it("drops a preview when the first planning day changes", async () => {
    serve(() => reply(200, FITS));
    const user = userEvent.setup();
    const { rerender } = render(<Panel />);
    await user.click(screen.getByRole("button", PREVIEW));
    await screen.findByRole("region");
    rerender(<Panel startDate="2026-11-30" />);
    expect(screen.queryByRole("region")).toBeNull();
  });

  it("tells the host when the inputs changed since the student looked (409)", async () => {
    serve(() => reply(409, { detail: "Your limits changed in another tab." }));
    const onConflict = vi.fn();
    const user = userEvent.setup();
    render(<Panel onConflict={onConflict} />);
    await user.click(screen.getByRole("button", PREVIEW));
    expect((await screen.findByRole("alert")).textContent).toContain(
      "changed in another tab",
    );
    await waitFor(() => expect(onConflict).toHaveBeenCalledTimes(1));
  });

  it("does not call that a conflict for other failures", async () => {
    serve(() => reply(422, { detail: "Choose a later date." }));
    const onConflict = vi.fn();
    const user = userEvent.setup();
    render(<Panel onConflict={onConflict} />);
    await user.click(screen.getByRole("button", PREVIEW));
    await screen.findByRole("alert");
    expect(onConflict).not.toHaveBeenCalled();
  });

  it("shows the server's calm message and offers no save when the preview fails", async () => {
    serve(() =>
      reply(409, {
        detail:
          "This task changed since you looked. Here is the latest version.",
      }),
    );
    const user = userEvent.setup();
    render(<Panel />);
    await user.click(screen.getByRole("button", PREVIEW));
    expect((await screen.findByRole("alert")).textContent).toContain(
      "changed since you looked",
    );
    expect(
      screen.queryByRole("button", { name: "Save this change" }),
    ).toBeNull();
  });

  it("shows a message instead of asking when the change is not ready", async () => {
    const mock = serve(() => reply(200, FITS));
    const user = userEvent.setup();
    render(
      <Panel
        build={() => {
          throw new Error("Fill in the due date first.");
        }}
      />,
    );
    await user.click(screen.getByRole("button", PREVIEW));
    expect((await screen.findByRole("alert")).textContent).toBe(
      "Fill in the due date first.",
    );
    expect(asked(mock)).toEqual([]);
  });

  it("does not show an answer that arrives after the change was edited", async () => {
    let finish = () => {};
    vi.stubGlobal(
      "fetch",
      vi.fn(
        () =>
          new Promise((resolve) => {
            finish = () => resolve(reply(200, FITS));
          }),
      ),
    );
    const user = userEvent.setup();
    const { rerender } = render(<Panel resetKey="a" />);
    await user.click(screen.getByRole("button", PREVIEW));
    expect(await screen.findByText("Working out your week…")).toBeTruthy();
    expect(screen.getByRole("button", PREVIEW).disabled).toBe(true);
    rerender(<Panel resetKey="b" />);
    finish();
    await waitFor(() =>
      expect(screen.getByRole("button", PREVIEW).disabled).toBe(false),
    );
    expect(screen.queryByRole("region")).toBeNull();
  });
});

describe("where the preview is offered", () => {
  function Limits({ onReplan = () => true, onSaved = () => {} }) {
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
        startDate="2026-11-25"
        disabled={false}
        run={run}
        onSaved={onSaved}
        onReplan={onReplan}
        feedback={feedback}
      />
    );
  }

  const RECORD = {
    daily_max_minutes: 240,
    blocked: [],
    study_start: null,
    study_end: null,
    rest: {
      days_off: [],
      meals: [],
      no_study_after: null,
      no_study_before: null,
    },
    revision: 3,
  };

  const saves = (mock, path) =>
    mock.mock.calls
      .filter(([p, o]) => p === path && o?.method === "PUT")
      .map(([, o]) => JSON.parse(o.body));

  it("previews study limits, then saves them with the revision and replans", async () => {
    const mock = serve(() => reply(200, FITS), {
      [`GET ${CONSTRAINTS}`]: () => reply(200, RECORD),
      [`PUT ${CONSTRAINTS}`]: (o) =>
        reply(200, { ...RECORD, ...JSON.parse(o.body), revision: 4 }),
    });
    const onReplan = vi.fn(() => true);
    const user = userEvent.setup();
    render(<Limits onReplan={onReplan} />);
    await screen.findByRole("heading", { name: "Study limits" });
    await user.click(
      screen.getByRole("button", {
        name: "Preview how this changes my week (study limits)",
      }),
    );
    await screen.findByRole("region", { name: "What this would do" });
    expect(asked(mock)[0].limits).toMatchObject({
      daily_max_minutes: 240,
      revision: 3,
    });
    expect("rest" in asked(mock)[0].limits).toBe(false);
    expect(saves(mock, CONSTRAINTS)).toEqual([]);
    await user.click(screen.getByRole("button", { name: "Save this change" }));
    expect(
      await screen.findByText("Limits saved. Rechecking your plan."),
    ).toBeTruthy();
    expect(saves(mock, CONSTRAINTS)).toHaveLength(1);
    expect(saves(mock, CONSTRAINTS)[0].revision).toBe(3);
    expect(onReplan).toHaveBeenCalledTimes(1);
  });

  it("a stale save after a preview gets the usual calm reload, not a replan", async () => {
    serve(() => reply(200, FITS), {
      [`GET ${CONSTRAINTS}`]: () => reply(200, RECORD),
      [`PUT ${CONSTRAINTS}`]: () => reply(409, { detail: "changed" }),
    });
    const onReplan = vi.fn(() => true);
    const user = userEvent.setup();
    render(<Limits onReplan={onReplan} />);
    await screen.findByRole("heading", { name: "Study limits" });
    await user.click(
      screen.getByRole("button", {
        name: "Preview how this changes my week (study limits)",
      }),
    );
    await user.click(
      await screen.findByRole("button", { name: "Save this change" }),
    );
    expect(
      (await screen.findByRole("alert")).textContent.startsWith(
        "Your limits changed in another tab",
      ),
    ).toBe(true);
    expect(onReplan).not.toHaveBeenCalled();
  });

  it("previews rest rules on their own", async () => {
    const mock = serve(() => reply(200, TRIAGE), {
      [`GET ${CONSTRAINTS}`]: () => reply(200, RECORD),
      [`PUT ${REST}`]: (o) =>
        reply(200, { ...RECORD, rest: JSON.parse(o.body), revision: 4 }),
    });
    const user = userEvent.setup();
    render(<Limits />);
    await user.click(await screen.findByRole("checkbox", { name: "Sunday" }));
    await user.click(
      screen.getByRole("button", {
        name: "Preview how this changes my week (rest)",
      }),
    );
    await screen.findByRole("region", { name: "What this would do" });
    expect(asked(mock)[0].rest).toMatchObject({
      days_off: ["sunday"],
      revision: 3,
    });
    expect(saves(mock, REST)).toEqual([]);
    await user.click(screen.getByRole("button", { name: "Save this change" }));
    expect(
      await screen.findByText("Rest saved. Rechecking your plan."),
    ).toBeTruthy();
    expect(saves(mock, REST)).toHaveLength(1);
  });

  it("reloads the latest rest rules when a preview finds another tab saved first", async () => {
    let loads = 0;
    serve(
      () =>
        reply(409, {
          detail:
            "Your rest settings changed in another tab. Here are the latest.",
        }),
      {
        [`GET ${CONSTRAINTS}`]: () => {
          loads += 1;
          return reply(
            200,
            loads === 1
              ? RECORD
              : {
                  ...RECORD,
                  rest: { ...RECORD.rest, days_off: ["friday"] },
                  revision: 4,
                },
          );
        },
      },
    );
    const user = userEvent.setup();
    render(<Limits />);
    await user.click(await screen.findByRole("checkbox", { name: "Monday" }));
    await user.click(
      screen.getByRole("button", {
        name: "Preview how this changes my week (rest)",
      }),
    );
    expect((await screen.findByRole("alert")).textContent).toContain(
      "changed in another tab",
    );
    await waitFor(() =>
      expect(screen.getByRole("checkbox", { name: "Friday" }).checked).toBe(
        true,
      ),
    );
    expect(screen.getByRole("checkbox", { name: "Monday" }).checked).toBe(
      false,
    );
  });

  it("previews new assignments only once they are complete", async () => {
    const mock = serve(() => reply(200, FITS));
    const onSave = vi.fn();
    const draft = {
      id: "fd24e7ba-1d9c-4c55-bfa9-c8042ee23a01",
      title: "Quiz",
      course: "CHEM 101",
      due: "",
      minutes: 90,
      priority: "normal",
      kind: "assignment",
      source: "Manual entry",
      page: 1,
      excerpt: "",
      reader: "built-in",
    };
    const whatIf = {
      startDate: "2026-11-25",
      timeZone: "America/New_York",
      disabled: false,
      onSave,
    };
    const user = userEvent.setup();
    const { rerender } = render(
      <ReviewDrafts
        drafts={[draft]}
        onEdit={() => {}}
        onDiscard={() => {}}
        onAdd={() => {}}
        onConfirm={() => {}}
        whatIf={whatIf}
      />,
    );
    const button = screen.getByRole("button", {
      name: "Preview how this changes my week (new assignments)",
    });
    await user.click(button);
    expect((await screen.findByRole("alert")).textContent).toContain(
      "Fill in each due date",
    );
    expect(asked(mock)).toEqual([]);

    rerender(
      <ReviewDrafts
        drafts={[{ ...draft, due: "2026-11-26T17:00" }]}
        onEdit={() => {}}
        onDiscard={() => {}}
        onAdd={() => {}}
        onConfirm={() => {}}
        whatIf={whatIf}
      />,
    );
    await user.click(button);
    await screen.findByRole("region", { name: "What this would do" });
    const [body] = asked(mock);
    expect(body.tasks).toHaveLength(1);
    expect(body.tasks[0]).toMatchObject({
      title: "Quiz",
      due: "2026-11-26T17:00",
    });
    expect("reader" in body.tasks[0]).toBe(false);
    await user.click(screen.getByRole("button", { name: "Save this change" }));
    expect(onSave).toHaveBeenCalledTimes(1);
  });

  it("previews pace estimates as edits carrying the revision seen", async () => {
    const mock = serve(() => reply(200, FITS));
    const onApply = vi.fn();
    const suggestions = [
      {
        task_id: "fd24e7ba-1d9c-4c55-bfa9-c8042ee23a01",
        title: "Lab 4",
        course: "CHEM 101",
        from_minutes: 120,
        to_minutes: 180,
        revision: 7,
        message: "You tend to need a bit more time.",
      },
    ];
    const user = userEvent.setup();
    render(
      <PaceSuggestions
        suggestions={suggestions}
        onApply={onApply}
        startDate="2026-11-25"
        timeZone="America/New_York"
        feedback={{ section: "", status: "", error: "" }}
      />,
    );
    await user.click(
      screen.getByRole("button", {
        name: "Preview how this changes my week (new estimates)",
      }),
    );
    await screen.findByRole("region", { name: "What this would do" });
    expect(asked(mock)[0].edits).toEqual([
      {
        id: "fd24e7ba-1d9c-4c55-bfa9-c8042ee23a01",
        minutes: 180,
        revision: 7,
      },
    ]);
    expect(onApply).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "Save this change" }));
    await waitFor(() => expect(onApply).toHaveBeenCalledTimes(1));
    expect(onApply.mock.calls[0][0][0]).toMatchObject({ revision: 7 });
  });
});
