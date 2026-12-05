// @vitest-environment jsdom
/** Unit tests for the one-time "Add to home screen" hint logic. */
import { afterEach, describe, expect, it } from "vitest";
import {
  HINT_KEY,
  hintKind,
  isDismissed,
  isIos,
  isStandalone,
  markDismissed,
} from "./installHint.js";

afterEach(() => localStorage.clear());

const base = {
  mobile: true,
  standalone: false,
  dismissed: false,
  canPrompt: true,
  ios: false,
};

describe("hintKind", () => {
  it("offers the install prompt on a phone that can install", () => {
    expect(hintKind(base)).toBe("prompt");
  });

  it("explains the Share sheet on iOS, which has no prompt", () => {
    expect(hintKind({ ...base, canPrompt: false, ios: true })).toBe("ios");
  });

  it("stays quiet on desktop, when installed, or after dismissal", () => {
    expect(hintKind({ ...base, mobile: false })).toBeNull();
    expect(hintKind({ ...base, standalone: true })).toBeNull();
    expect(hintKind({ ...base, dismissed: true })).toBeNull();
  });

  it("stays quiet when there is nothing to offer", () => {
    expect(hintKind({ ...base, canPrompt: false })).toBeNull();
  });
});

describe("dismissal", () => {
  it("is remembered", () => {
    expect(isDismissed()).toBe(false);
    markDismissed();
    expect(localStorage.getItem(HINT_KEY)).toBe("1");
    expect(isDismissed()).toBe(true);
  });

  it("survives blocked storage", () => {
    const blocked = {
      getItem() {
        throw new Error("blocked");
      },
      setItem() {
        throw new Error("blocked");
      },
    };
    expect(isDismissed(blocked)).toBe(false);
    expect(() => markDismissed(blocked)).not.toThrow();
  });
});

describe("environment checks", () => {
  it("spots the installed app and iOS", () => {
    expect(isStandalone({ matchMedia: () => ({ matches: true }) })).toBe(true);
    expect(isStandalone({ navigator: { standalone: true } })).toBe(true);
    expect(isStandalone({})).toBe(false);
    expect(isIos("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0)")).toBe(true);
    expect(isIos("Mozilla/5.0 (Linux; Android 14)")).toBe(false);
  });
});
