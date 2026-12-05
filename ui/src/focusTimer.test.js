// @vitest-environment jsdom
/**
 * Unit tests for the focus timer's maths and storage: elapsed time across
 * pause, resume, finish and reopen; surviving a reload; the check-in
 * pre-fill; and ignoring damaged or foreign stored data.
 */
import { afterEach, describe, expect, it } from "vitest";
import {
  canStartAt,
  CHIME_KEY,
  FOCUS_KEY,
  clearTimer,
  clockText,
  elapsedMs,
  finishTimer,
  isPaused,
  loadChime,
  loadTimer,
  matchesSession,
  pauseTimer,
  plannedMs,
  prefill,
  reopenTimer,
  resumeTimer,
  retarget,
  saveChime,
  saveTimer,
  startTimer,
} from "./focusTimer.js";

const MIN = 60_000;
const t0 = Date.parse("2026-12-07T15:00:00Z");
const block = {
  task_id: "lab",
  start: "2026-12-07T15:00:00Z",
  end: "2026-12-07T16:00:00Z",
};
const fresh = () =>
  startTimer({ version: "v1", block, title: "Lab report" }, t0);

afterEach(() => localStorage.clear());

describe("focus timer maths", () => {
  it("counts wall time while running", () => {
    const timer = fresh();
    expect(elapsedMs(timer, t0)).toBe(0);
    expect(elapsedMs(timer, t0 + 25 * MIN)).toBe(25 * MIN);
    expect(plannedMs(timer)).toBe(60 * MIN);
  });

  it("leaves paused time out, across several pauses", () => {
    let timer = pauseTimer(fresh(), t0 + 10 * MIN);
    expect(isPaused(timer)).toBe(true);
    // Time stands still while paused.
    expect(elapsedMs(timer, t0 + 30 * MIN)).toBe(10 * MIN);
    timer = resumeTimer(timer, t0 + 30 * MIN);
    expect(isPaused(timer)).toBe(false);
    timer = pauseTimer(timer, t0 + 40 * MIN);
    timer = resumeTimer(timer, t0 + 45 * MIN);
    expect(elapsedMs(timer, t0 + 50 * MIN)).toBe(25 * MIN);
  });

  it("ignores a repeated pause or resume", () => {
    const paused = pauseTimer(fresh(), t0 + 5 * MIN);
    expect(pauseTimer(paused, t0 + 9 * MIN)).toBe(paused);
    const running = fresh();
    expect(resumeTimer(running, t0 + 9 * MIN)).toBe(running);
  });

  it("stops at finish, even when finished while paused", () => {
    const done = finishTimer(fresh(), t0 + 70 * MIN);
    expect(elapsedMs(done, t0 + 500 * MIN)).toBe(70 * MIN);
    const pausedThenDone = finishTimer(
      pauseTimer(fresh(), t0 + 20 * MIN),
      t0 + 50 * MIN,
    );
    expect(isPaused(pausedThenDone)).toBe(false);
    expect(elapsedMs(pausedThenDone, t0 + 90 * MIN)).toBe(20 * MIN);
  });

  it("reopening after an accidental finish skips the gap", () => {
    const done = finishTimer(fresh(), t0 + 20 * MIN);
    const again = reopenTimer(done, t0 + 30 * MIN);
    expect(again.finishedAt).toBeNull();
    expect(elapsedMs(again, t0 + 40 * MIN)).toBe(30 * MIN);
  });

  it("never goes negative when the device clock moves back", () => {
    expect(elapsedMs(fresh(), t0 - 5 * MIN)).toBe(0);
  });

  it("formats elapsed time as a clock", () => {
    expect(clockText(0)).toBe("0:00");
    expect(clockText(65_000)).toBe("1:05");
    expect(clockText(61 * MIN + 2000)).toBe("1:01:02");
  });

  it("matches only its own session and version", () => {
    const timer = fresh();
    expect(matchesSession(timer, "v1", block)).toBe(true);
    expect(
      matchesSession(timer, "v1", {
        ...block,
        start: "2026-12-07T15:00:00.000Z",
      }),
    ).toBe(true);
    expect(matchesSession(timer, "v2", block)).toBe(false);
    expect(matchesSession(timer, "v1", { ...block, task_id: "x" })).toBe(false);
    expect(matchesSession(null, "v1", block)).toBe(false);
  });
});

describe("timer across plan versions", () => {
  it("moves to the shown approved plan when it has the same session", () => {
    const timer = fresh();
    const kept = [
      { task_id: "lab", start: "2026-12-07T15:00:00.000Z", end: block.end },
    ];
    expect(retarget(timer, "v2", kept)).toEqual({ ...timer, version: "v2" });
    const moved = [{ ...kept[0], start: "2026-12-07T18:00:00Z" }];
    expect(retarget(timer, "v2", moved)).toBe(timer);
    expect(retarget(timer, "v1", kept)).toBe(timer);
    expect(retarget(null, "v2", kept)).toBeNull();
  });

  it("can start from a quarter of an hour before the session", () => {
    expect(canStartAt(block, t0 - 15 * MIN)).toBe(true);
    expect(canStartAt(block, t0 - 16 * MIN)).toBe(false);
  });
});

describe("check-in pre-fill", () => {
  it("uses the real minutes, capping partly progress at the session", () => {
    const over = finishTimer(fresh(), t0 + 85 * MIN + 20_000);
    expect(prefill(over, t0 + 200 * MIN)).toEqual({
      actual: 85,
      partly: 60,
      length: 60,
    });
    const under = finishTimer(fresh(), t0 + 40 * MIN);
    expect(prefill(under, t0)).toEqual({ actual: 40, partly: 40, length: 60 });
  });

  it("reads a running timer at the moment asked", () => {
    expect(prefill(fresh(), t0 + 12 * MIN).actual).toBe(12);
  });

  it("has no real minutes for less than half a minute", () => {
    const blink = finishTimer(fresh(), t0 + 20_000);
    expect(prefill(blink, t0).actual).toBeNull();
    expect(prefill(blink, t0).partly).toBe(1);
  });

  it("keeps real minutes within a day", () => {
    const forgotten = finishTimer(fresh(), t0 + 3 * 24 * 60 * MIN);
    expect(prefill(forgotten, t0).actual).toBe(24 * 60);
  });
});

describe("focus timer storage", () => {
  it("survives a reload with its pauses", () => {
    const timer = resumeTimer(
      pauseTimer(fresh(), t0 + 10 * MIN),
      t0 + 15 * MIN,
    );
    saveTimer(timer);
    const restored = loadTimer();
    expect(restored).toEqual(timer);
    expect(elapsedMs(restored, t0 + 45 * MIN)).toBe(40 * MIN);
    clearTimer();
    expect(localStorage.getItem(FOCUS_KEY)).toBeNull();
    expect(loadTimer()).toBeNull();
  });

  it("ignores damaged or foreign data", () => {
    for (const raw of [
      "{",
      "null",
      "[]",
      JSON.stringify({ version: "v1" }),
      JSON.stringify({ ...fresh(), startedAt: "soon" }),
      JSON.stringify({ ...fresh(), pauses: [[1, 2, 3]] }),
      JSON.stringify({ ...fresh(), start: "not a date" }),
    ]) {
      localStorage.setItem(FOCUS_KEY, raw);
      expect(loadTimer()).toBeNull();
    }
  });

  it("keeps the chime off unless the student turns it on", () => {
    expect(loadChime()).toBe(false);
    saveChime(true);
    expect(loadChime()).toBe(true);
    saveChime(false);
    expect(localStorage.getItem(CHIME_KEY)).toBe("off");
    expect(loadChime()).toBe(false);
  });
});
