/** Unit tests for the one-sentence summary at the top of the page. */
import { describe, expect, it } from "vitest";
import { summary } from "./summary.js";

const ZONE = "America/New_York";
const NOW = new Date("2026-12-01T17:00:00Z");
const TASKS = [
  { id: "a", minutes: 240, due: "2026-12-04T03:59:00Z" },
  { id: "b", minutes: 600, due: "2026-12-10T04:59:00Z" },
];
const SESSIONS = [
  { task_id: "a", start: "2026-12-01T21:00:00Z", end: "2026-12-02T01:00:00Z" },
  { task_id: "b", start: "2026-12-02T14:00:00Z", end: "2026-12-02T20:00:00Z" },
];

const state = (overrides) =>
  summary({
    ready: true,
    tasks: TASKS,
    drafts: [],
    planState: { phase: "none", sessions: [], excluded: 0 },
    timeZone: ZONE,
    now: NOW,
    ...overrides,
  });

describe("summary", () => {
  it("waits while loading", () => {
    expect(state({ ready: false }).title).toBe("Getting your plan ready…");
  });

  it("starts an empty workspace with one step", () => {
    expect(state({ tasks: [] })).toMatchObject({
      title: "Let’s get you a plan.",
      action: "add",
    });
  });

  it("asks for the details that are missing in review", () => {
    expect(
      state({
        drafts: [
          { due: "", minutes: "" },
          { due: "2026-12-04T17:00", minutes: "60" },
        ],
      }),
    ).toEqual({
      title: "Check these 2 assignments, then we’ll plan.",
      detail: "1 of them needs a due date or a time estimate from you.",
      action: "review",
    });
    expect(
      state({ drafts: [{ due: "2026-12-04T17:00", minutes: "60" }] }).detail,
    ).toBe("Everything was found. Save them when they look right.");
  });

  it("names the work before a plan exists", () => {
    expect(state({})).toEqual({
      title: "You have 14 hours of work before Wed, Dec 9.",
      detail: "Make a plan and we’ll spread it across your free time.",
      action: "plan",
    });
  });

  it("describes a draft and an approved plan", () => {
    const sessions = SESSIONS;
    expect(state({ planState: { phase: "draft", sessions } })).toMatchObject({
      title: "Here’s your plan: 10 hours over 2 days.",
      detail: "Every deadline is covered. Look it over, then approve it.",
    });
    expect(state({ planState: { phase: "approved", sessions } })).toEqual({
      title: "You’re on track.",
      detail: "10 hours over 2 days. Every deadline is covered.",
    });
    expect(
      state({ planState: { phase: "approved", sessions, excluded: 1 } }).detail,
    ).toBe(
      "10 hours over 2 days. Some assignments fall outside these two weeks.",
    );
  });

  it("stays calm when the plan is tight, stale or still working", () => {
    expect(state({ planState: { phase: "infeasible" } }).title).toBe(
      "This stretch is tight, but there are options.",
    );
    expect(state({ planState: { phase: "stale" } })).toMatchObject({
      title: "Your plan needs a quick refresh.",
      action: "plan",
    });
    expect(state({ planState: { phase: "working" } }).title).toBe(
      "Fitting your work around your week…",
    );
  });

  it("tells done apart from overdue", () => {
    expect(
      state({ tasks: [{ id: "a", minutes: 0, due: "2026-12-04T03:59:00Z" }] })
        .title,
    ).toBe("Everything’s done. Nice work.");
    expect(
      state({ tasks: [{ id: "a", minutes: 30, due: "2026-11-20T03:59:00Z" }] }),
    ).toMatchObject({
      title: "Some deadlines have passed.",
      detail:
        "One assignment still has time left on it. Log what you finished, or remove what no longer matters.",
    });
  });

  it("shows a calm triage summary instead of claiming full coverage", () => {
    const explanation =
      "Everything important fits. Reading 9 gets 1 h of its 2 h. Here’s why.\nMoved a session.";
    const draft = state({
      planState: {
        phase: "triage",
        sessions: SESSIONS,
        excluded: 0,
        explanation,
      },
    });
    expect(draft.title).toBe("Here’s the best plan that fits.");
    // The hero keeps it short: what happened and what gets less time. The
    // full reason stays in the plan panel below.
    expect(draft.detail).toBe(
      "Everything important fits. Reading 9 gets 1 h of its 2 h. Look it over, then approve it.",
    );
    expect(`${draft.title} ${draft.detail}`).not.toMatch(/Every deadline/);
    const dotted = state({
      planState: {
        phase: "triage",
        sessions: SESSIONS,
        explanation:
          "Not everything is in this plan. Ch. 3 reading gets 1 h of its 2 h. Here's why: time ran out. You can change a priority.",
      },
    });
    expect(dotted.detail).toBe(
      "Not everything is in this plan. Ch. 3 reading gets 1 h of its 2 h. Look it over, then approve it.",
    );
    const approved = state({
      planState: {
        phase: "triage",
        approved: true,
        sessions: SESSIONS,
        explanation,
      },
    });
    expect(approved.title).toBe("Your best plan is approved.");
    expect(approved.detail).not.toMatch(/approve it/);
  });
});
