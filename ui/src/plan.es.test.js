// @vitest-environment jsdom
/** Spanish output of the shared plan helpers: durations, days and clocks. */
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { saveLanguagePreference } from "./i18n/language.js";
import {
  clock,
  clockRange,
  durationShort,
  durationWords,
  relativeDay,
  zoneName,
} from "./plan.js";

const zone = "America/New_York";
const now = new Date("2026-12-05T12:00:00Z");

beforeEach(() => saveLanguagePreference("es"));
afterEach(() => {
  localStorage.clear();
  saveLanguagePreference("auto");
});

describe("plan helpers in Spanish", () => {
  it("writes durations in Spanish with correct plurals", () => {
    expect(durationWords(150)).toBe("2 horas y 30 minutos");
    expect(durationWords(60)).toBe("1 hora");
    expect(durationWords(1)).toBe("1 minuto");
    expect(durationShort(150)).toBe("2 h 30 min");
    expect(durationShort(45)).toBe("45 min");
  });

  it("names today, tomorrow and other days in Spanish", () => {
    expect(relativeDay("2026-12-05T20:00:00Z", zone, now)).toBe("hoy");
    expect(relativeDay("2026-12-06T20:00:00Z", zone, now)).toBe("mañana");
    expect(relativeDay("2026-12-10T20:00:00Z", zone, now)).toBe("jue, 10 dic");
  });

  it("uses a 24-hour clock and never AM or PM", () => {
    expect(clock("2026-12-05T21:00:00Z", zone)).toBe("16:00");
    expect(
      clockRange("2026-12-05T21:00:00Z", "2026-12-05T22:30:00Z", zone),
    ).toBe("16:00–17:30");
    expect(
      clockRange("2026-12-05T15:00:00Z", "2026-12-05T18:00:00Z", zone),
    ).toBe("10:00–13:00");
    expect(
      clockRange("2026-12-05T21:00:00Z", "2026-12-05T22:30:00Z", zone, true),
    ).not.toMatch(/AM|PM/);
  });

  it("names the zone in Spanish", () => {
    expect(zoneName(zone)).toBe("hora oriental");
  });

  it("keeps English output unchanged after switching back", () => {
    saveLanguagePreference("en");
    expect(durationWords(150)).toBe("2 hours 30 minutes");
    expect(relativeDay("2026-12-05T20:00:00Z", zone, now)).toBe("today");
    expect(
      clockRange("2026-12-05T21:00:00Z", "2026-12-05T22:30:00Z", zone),
    ).toBe("4:00–5:30 PM");
  });
});
