// @vitest-environment jsdom
/** Spanish output of the shared time helpers: 24-hour clocks and dates. */
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { saveLanguagePreference } from "./i18n/language.js";
import { formatClock, formatInstant, timeOfDay, windowRange } from "./time.js";

beforeEach(() => saveLanguagePreference("es"));
afterEach(() => {
  localStorage.clear();
  saveLanguagePreference("auto");
});

describe("time helpers in Spanish", () => {
  it("shows a time of day on the 24-hour clock", () => {
    expect(timeOfDay("09:00")).toBe("09:00");
    expect(timeOfDay("21:30")).toBe("21:30");
    expect(timeOfDay("00:00:00")).toBe("00:00");
    expect(timeOfDay("not a time")).toBe("not a time");
  });

  it("formats an instant and a clock without AM or PM", () => {
    expect(formatInstant("2026-12-05T21:00:00Z", "America/New_York")).toBe(
      "5 dic 2026, 16:00",
    );
    expect(
      formatClock(new Date("2026-12-05T21:05:00Z"), "America/New_York"),
    ).toBe("16:05");
  });

  it("describes the planning window in Spanish", () => {
    // Intl puts thin or no-break spaces around the dash, so match loosely.
    expect(windowRange("2026-11-25")).toMatch(
      /^25 de nov\s*–\s*8 de dic de 2026$/,
    );
  });

  it("keeps English time of day after switching back", () => {
    saveLanguagePreference("en");
    expect(timeOfDay("09:00")).toBe("9 AM");
    expect(timeOfDay("21:30")).toBe("9:30 PM");
  });
});
