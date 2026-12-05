// @vitest-environment node
/**
 * A lint-style guard for text written outside JSX.
 *
 * The ESLint rule in `eslint.config.js` catches letters placed straight into
 * JSX. This test covers the rest: a quoted sentence-like English string in a
 * source file (a status message, an error, a label table) that never went
 * through the catalogs. It looks for quoted strings of three or more words
 * that start with a capital letter, outside comments, tests and the catalogs.
 */
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

const SRC = join(import.meta.dirname, "..");

/** Quoted strings that are data values, not text a student reads. */
const ALLOWED = new Set([
  // A stored `source` value on a hand-typed assignment (see drafts.js).
  "Manual entry",
]);

/** Three or more words, the first capitalised: "Could not save this." */
const SENTENCE = /(["'`])([A-Z][a-z]+(?: [A-Za-z’'-]+){2,}[.!?…]?)\1/g;

/** Source files that can hold student-visible text. */
function sourceFiles() {
  return readdirSync(SRC)
    .filter((name) => /\.(js|jsx)$/.test(name) && !/\.test\./.test(name))
    .map((name) => join(SRC, name));
}

/** Drop block and line comments so prose in docs is not mistaken for text. */
function withoutComments(source) {
  return source
    .replace(/\/\*[\s\S]*?\*\//g, "")
    .replace(/(^|[^:"'`\\])\/\/.*$/gm, "$1");
}

describe("no hard-coded English sentences outside the catalogs", () => {
  it("finds none in the source files", () => {
    const found = [];
    for (const file of sourceFiles()) {
      const code = withoutComments(readFileSync(file, "utf8"));
      for (const match of code.matchAll(SENTENCE)) {
        if (!ALLOWED.has(match[2])) {
          found.push(`${file.slice(SRC.length + 1)}: ${match[2]}`);
        }
      }
    }
    expect(found).toEqual([]);
  });

  it("does catch a sentence when one is present", () => {
    const sample = 'const message = "Something went wrong today.";';
    const matches = [...withoutComments(sample).matchAll(SENTENCE)];
    expect(matches.map((m) => m[2])).toEqual(["Something went wrong today."]);
  });
});
