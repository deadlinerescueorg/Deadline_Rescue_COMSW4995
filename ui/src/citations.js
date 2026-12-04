/** Helpers for quoted sources shown under assistant answers. */

/** Keep only well-formed citations so one bad entry cannot crash the chat. */
export function citationList(value) {
  if (!Array.isArray(value)) return [];
  return value.filter(
    (c) =>
      c &&
      typeof c.quote === "string" &&
      c.quote.trim() &&
      typeof c.source === "string",
  );
}
