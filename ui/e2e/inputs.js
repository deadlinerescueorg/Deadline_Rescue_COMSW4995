/**
 * Paths of the files the demo seed writes (see `scripts/demo.py`).
 *
 * `playwright.config.js` points the seed at `<E2E_DIR>/inputs`, so the specs
 * can hand the same PDF, .ics and text files to real file inputs.
 */
import { join } from "node:path";

/**
 * @param {string} name File name written by the seed, e.g. "syllabus.pdf".
 * @returns {string} Absolute path of that file.
 */
export function seedFile(name) {
  const dir = process.env.E2E_DIR;
  if (!dir) throw new Error("E2E_DIR is not set; run through playwright.");
  return join(dir, "inputs", name);
}
