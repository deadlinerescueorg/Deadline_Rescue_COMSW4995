/** Unit tests for the plan summary and calendar helpers. */
import { describe, expect, it } from "vitest";
import {
  cleanTitle,
  clockRange,
  colorSlots,
  COLOR_SLOTS,
  durationShort,
  durationWords,
  mergeSessions,
  nextBlock,
  plannedMinutes,
  relativeDay,
  remainingWork,
  shortTitle,
  studyDays,
  zoneCity,
  zoneName,
} from "./plan.js";

const ZONE = "America/New_York";
const NOW = new Date("2026-12-01T17:00:00Z"); // Tue Dec 1, 12:00 PM in New York

const s = (task_id, start, end) => ({ task_id, start, end });

describe("durations", () => {
  it("reads naturally in words and in short form", () => {
    expect(durationWords(0)).toBe("0 minutes");
    expect(durationWords(1)).toBe("1 minute");
    expect(durationWords(60)).toBe("1 hour");
    expect(durationWords(150)).toBe("2 hours 30 minutes");
    expect(durationShort(45)).toBe("45 min");
    expect(durationShort(120)).toBe("2 h");
    expect(durationShort(90)).toBe("1 h 30 min");
    expect(durationShort("not a number")).toBe("0 min");
  });
});

describe("titles", () => {
  it("drops a trailing full stop and, for short titles, a parenthetical", () => {
    expect(cleanTitle("Final project report.")).toBe("Final project report");
    expect(shortTitle("Lab Report 4 (indexing benchmark).")).toBe(
      "Lab Report 4",
    );
    // A title that is only a parenthetical keeps it.
    expect(shortTitle("(untitled)")).toBe("(untitled)");
    expect(cleanTitle(undefined)).toBe("");
  });
});

describe("mergeSessions", () => {
  it("joins back-to-back blocks of the same assignment only", () => {
    const blocks = mergeSessions([
      s("b", "2026-12-01T20:00:00Z", "2026-12-01T20:30:00Z"),
      s("a", "2026-12-01T19:00:00Z", "2026-12-01T19:30:00Z"),
      s("a", "2026-12-01T19:30:00Z", "2026-12-01T20:00:00Z"),
      // A gap starts a new block even for the same assignment.
      s("a", "2026-12-01T21:00:00Z", "2026-12-01T21:30:00Z"),
      { task_id: "bad", start: "garbage", end: "garbage" },
    ]);
    expect(
      blocks.map((b) => [b.task_id, b.start, b.end, b.parts.length]),
    ).toEqual([
      ["a", "2026-12-01T19:00:00Z", "2026-12-01T20:00:00Z", 2],
      ["b", "2026-12-01T20:00:00Z", "2026-12-01T20:30:00Z", 1],
      ["a", "2026-12-01T21:00:00Z", "2026-12-01T21:30:00Z", 1],
    ]);
    expect(mergeSessions(undefined)).toEqual([]);
  });
});

describe("plan totals", () => {
  const sessions = [
    s("a", "2026-12-01T15:00:00Z", "2026-12-01T16:00:00Z"), // finished
    s("a", "2026-12-01T16:30:00Z", "2026-12-01T17:30:00Z"), // half left
    s("b", "2026-12-02T15:00:00Z", "2026-12-02T16:00:00Z"),
  ];

  it("counts only the time still ahead", () => {
    expect(plannedMinutes(sessions, NOW)).toBe(90);
    expect(studyDays(sessions, ZONE, NOW)).toBe(2);
  });

  it("finds the next block that has not ended", () => {
    expect(nextBlock(sessions, NOW).start).toBe("2026-12-01T16:30:00Z");
    expect(nextBlock(sessions, new Date("2027-01-01T00:00:00Z"))).toBeNull();
  });

  it("sums open work and names the nearest and furthest deadlines", () => {
    const work = remainingWork(
      [
        { id: "late", minutes: 60, due: "2026-12-09T05:00:00Z" },
        { id: "soon", minutes: 30, due: "2026-12-03T05:00:00Z" },
        { id: "done", minutes: 0, due: "2026-12-05T05:00:00Z" },
        { id: "past", minutes: 45, due: "2026-11-20T05:00:00Z" },
      ],
      NOW,
    );
    expect(work.minutes).toBe(90);
    expect(work.open.map((t) => t.id)).toEqual(["soon", "late"]);
    expect(work.nextDue.id).toBe("soon");
    expect(work.lastDue.id).toBe("late");
  });
});

describe("times and zones", () => {
  it("formats a range once per half of the day", () => {
    expect(
      clockRange("2026-12-01T21:00:00Z", "2026-12-01T22:30:00Z", ZONE),
    ).toBe("4:00–5:30 PM");
    expect(
      clockRange("2026-12-01T16:00:00Z", "2026-12-01T18:00:00Z", ZONE),
    ).toBe("11:00 AM–1:00 PM");
    expect(
      clockRange("2026-12-01T21:00:00Z", "2026-12-01T21:30:00Z", ZONE, true),
    ).toBe("4:00–4:30 PM EST");
  });

  it("says today and tomorrow, then the weekday", () => {
    expect(relativeDay("2026-12-01T22:00:00Z", ZONE, NOW)).toBe("today");
    expect(relativeDay("2026-12-02T22:00:00Z", ZONE, NOW)).toBe("tomorrow");
    expect(relativeDay("2026-12-04T22:00:00Z", ZONE, NOW)).toBe("Fri, Dec 4");
  });

  it("names zones in plain words", () => {
    expect(zoneName(ZONE)).toBe("Eastern Time");
    expect(zoneName("Not/AZone")).toBe("Not/AZone");
    expect(zoneCity("America/Los_Angeles")).toBe("Los Angeles");
  });
});

describe("colorSlots", () => {
  it("gives assignments colours in deadline order and wraps around", () => {
    const tasks = Array.from({ length: COLOR_SLOTS + 1 }, (_, i) => ({
      id: `t${i}`,
      due: `2026-12-${String(10 - i).padStart(2, "0")}T00:00:00Z`,
    }));
    const slots = colorSlots(tasks);
    // The latest deadline sorts last; the earliest gets the first colour.
    expect(slots.get(`t${COLOR_SLOTS}`)).toBe(0);
    expect(slots.get("t0")).toBe(0);
    expect(slots.get("t1")).toBe(COLOR_SLOTS - 1);
    expect(colorSlots(undefined).size).toBe(0);
  });
});
