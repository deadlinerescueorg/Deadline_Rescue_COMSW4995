/** Unit tests for the time-zone, date and id helpers. */
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  timeOfDay,
  formatInstant,
  isListedZone,
  isoToZonedLocal,
  isPlanningDay,
  isTimeZone,
  localToday,
  newId,
  timeZones,
  windowRange,
  zonedToIso,
} from "./time.js";

const UUID_V4 =
  /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;

afterEach(() => vi.unstubAllGlobals());

describe("time zones", () => {
  it("builds the zone list once and checks membership", () => {
    expect(timeZones()).toBe(timeZones());
    expect(timeZones()).toContain("America/New_York");
    expect(isListedZone("America/New_York")).toBe(true);
    expect(isListedZone("America/New")).toBe(false);
  });

  it("accepts runtime-supported zones and rejects half-typed ones", () => {
    expect(isTimeZone("UTC")).toBe(true);
    expect(isTimeZone("Europe/Rome")).toBe(true);
    expect(isTimeZone("Europe/Ro")).toBe(false);
    expect(isTimeZone("")).toBe(false);
    expect(isTimeZone(undefined)).toBe(false);
  });
});

describe("localToday", () => {
  it("formats the device's current date when called", () => {
    expect(localToday(new Date(2026, 0, 5, 23, 59))).toBe("2026-01-05");
    expect(localToday()).toMatch(/^\d{4}-\d{2}-\d{2}$/);
  });
});

describe("formatInstant", () => {
  it("formats in the zone and falls back to the raw value", () => {
    expect(formatInstant("2026-11-25T15:00:00Z", "America/New_York")).toMatch(
      /10:00/,
    );
    expect(formatInstant("2026-11-25T15:00:00Z", "Nowhere/Zone")).toBe(
      "2026-11-25T15:00:00Z",
    );
  });
});

describe("zonedToIso", () => {
  it("adds the zone's offset to a wall time", () => {
    expect(zonedToIso("2026-11-26T18:00", "America/New_York")).toBe(
      "2026-11-26T18:00:00-05:00",
    );
    expect(zonedToIso("2026-07-01T09:30", "America/New_York")).toBe(
      "2026-07-01T09:30:00-04:00",
    );
    expect(zonedToIso("2026-07-01T09:30", "Asia/Kolkata")).toBe(
      "2026-07-01T09:30:00+05:30",
    );
  });

  it("resolves daylight-saving gaps and repeats", () => {
    // 02:30 does not exist on 8 March 2026 in New York.
    expect(zonedToIso("2026-03-08T02:30", "America/New_York")).toBe(
      "2026-03-08T03:30:00-04:00",
    );
    // 01:30 happens twice on 1 November 2026; the first is daylight time.
    expect(zonedToIso("2026-11-01T01:30", "America/New_York")).toBe(
      "2026-11-01T01:30:00-04:00",
    );
  });

  it("rejects malformed input", () => {
    expect(zonedToIso("", "UTC")).toBeNull();
    expect(zonedToIso("2026-11-26", "UTC")).toBeNull();
    expect(zonedToIso("2026-11-26T18:00", "Bad/Zone")).toBeNull();
  });

  it("round-trips through isoToZonedLocal", () => {
    const iso = zonedToIso("2026-11-26T18:00", "Europe/Berlin");
    expect(isoToZonedLocal(iso, "Europe/Berlin")).toBe("2026-11-26T18:00");
    expect(isoToZonedLocal("2026-11-26T23:00:00Z", "America/New_York")).toBe(
      "2026-11-26T18:00",
    );
    expect(isoToZonedLocal("nonsense", "UTC")).toBe("");
  });
});

describe("windowRange", () => {
  it("describes the 14-day planning window", () => {
    // ICU uses thin spaces around the dash; compare with plain spaces.
    expect(windowRange("2026-11-25").replace(/\s/g, " ")).toBe(
      "Nov 25 – Dec 8, 2026",
    );
    expect(windowRange("")).toBe("");
  });
});

describe("isPlanningDay", () => {
  it("accepts complete, real dates in a plausible year only", () => {
    expect(isPlanningDay("2026-11-25")).toBe(true);
    expect(isPlanningDay("2028-02-29")).toBe(true);
    // Cleared, part-typed years and impossible days.
    for (const value of [
      "",
      "0002-11-25",
      "0202-11-25",
      "1999-12-31",
      "2100-01-01",
      "2026-02-30",
      "2026-11-5",
      undefined,
    ])
      expect(isPlanningDay(value)).toBe(false);
  });
});

describe("newId", () => {
  it("uses crypto.randomUUID when available", () => {
    expect(newId()).toMatch(UUID_V4);
  });

  it("falls back to getRandomValues outside secure contexts", () => {
    vi.stubGlobal("crypto", {
      getRandomValues: (bytes) => bytes.fill(0xff),
    });
    expect(newId()).toBe("ffffffff-ffff-4fff-bfff-ffffffffffff");
  });
});

describe("timeOfDay", () => {
  it("formats server times the way the rest of the page does", () => {
    expect(timeOfDay("09:00:00")).toBe("9 AM");
    expect(timeOfDay("21:00")).toBe("9 PM");
    expect(timeOfDay("07:30")).toBe("7:30 AM");
    expect(timeOfDay("00:00")).toBe("12 AM");
    expect(timeOfDay("12:00")).toBe("12 PM");
    expect(timeOfDay("24:00")).toBe("12 AM");
    expect(timeOfDay("later")).toBe("later");
  });
});
