/** Every fallback reason the extension-draft endpoint can return has copy. */
import { describe, expect, it } from "vitest";
import { REASONS } from "./emailDraft.js";

// Mirrors `agent.extension.Reason`.
const SERVER_REASONS = [
  "no_key",
  "flagged",
  "busy",
  "model_error",
  "timeout",
  "rate_limited",
  "key_rejected",
  "unavailable",
  "provider_rejected",
  "token_limit",
  "rejected",
  "no_date",
];

describe("REASONS", () => {
  it("has a calm sentence for each server reason", () => {
    for (const reason of SERVER_REASONS) {
      expect(REASONS[reason], reason).toMatch(/\.$/);
    }
    expect(Object.keys(REASONS).sort()).toEqual([...SERVER_REASONS].sort());
  });
});
