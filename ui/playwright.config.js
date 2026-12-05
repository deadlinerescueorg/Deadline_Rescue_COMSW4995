/**
 * Playwright Test configuration for the end-to-end demo checks.
 *
 * The suite is deterministic: the demo starts with `--now` (see
 * `e2e/clock.js`), the specs freeze the browser clock to the same instant, and
 * the time zone is fixed below, so results do not depend on when it runs.
 *
 * `webServer` builds the UI, then starts `python -m scripts.demo --serve` on
 * throwaway databases in a temp folder. The seed writes its input files
 * (PDF, .ics, text) into `<E2E_DIR>/inputs`, which the specs upload through
 * real file inputs (see `e2e/inputs.js`). No chat or model call is made.
 *
 * Environment variables (all optional):
 * - `PLAYWRIGHT_CHROMIUM_EXECUTABLE`: path to a Chromium binary. Unset in CI,
 *   where Playwright uses the browser from `npx playwright install`. Set it
 *   locally when the bundled headless shell cannot run.
 * - `E2E_PYTHON`: Python used to start the demo (default `python`, so
 *   activate the repository's virtual environment first).
 * - `E2E_PORT`: port of the demo server (default 8000); set it when another
 *   server, or another run, already uses 8000.
 * - `E2E_DIR`: scratch folder for the databases and seed inputs (default: a
 *   new temp folder, shared with the worker processes through this variable).
 */
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { defineConfig, devices } from "@playwright/test";
import { E2E_NOW } from "./e2e/clock.js";

const PORT = Number(process.env.E2E_PORT ?? 8000);
const HOST = "127.0.0.1";

// The config is loaded again in every worker; the first load exports the
// folder so they all agree on where the seed wrote its files.
process.env.E2E_DIR = resolve(
  process.env.E2E_DIR || mkdtempSync(join(tmpdir(), "deadline-rescue-e2e-")),
);
const dir = process.env.E2E_DIR;
const python = process.env.E2E_PYTHON ?? "python";
const executablePath = process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE || undefined;

export default defineConfig({
  testDir: "./e2e",
  // The silent demo video and the README screenshots are made on request
  // (RECORD_DEMO=1, CAPTURE_SCREENSHOTS=1), never in the regular run, so CI
  // time does not grow. See e2e/record-demo.spec.js and
  // e2e/capture-screenshots.spec.js.
  testIgnore: [
    ...(process.env.RECORD_DEMO ? [] : ["**/record-demo.spec.js"]),
    ...(process.env.CAPTURE_SCREENSHOTS
      ? []
      : ["**/capture-screenshots.spec.js"]),
  ],
  outputDir: "./test-results",
  // Each scenario has its own seeded workspace, but the cookie-pinned demo
  // server is a single process; run one at a time for stable timing.
  workers: 1,
  fullyParallel: false,
  forbidOnly: !!process.env.CI,
  retries: 0,
  timeout: 60_000,
  // PDF extraction and planning run server-side; give auto-waiting room.
  expect: { timeout: 20_000 },
  reporter: process.env.CI
    ? [["list"], ["html", { open: "never" }]]
    : [["list"]],
  use: {
    baseURL: `http://${HOST}:${PORT}`,
    // The demo plan is in America/New_York; the page adopts the browser zone.
    timezoneId: "America/New_York",
    locale: "en-US",
    acceptDownloads: true,
    trace: "retain-on-failure",
  },
  projects: [
    {
      name: "chromium",
      use: {
        ...devices["Desktop Chrome"],
        launchOptions: executablePath ? { executablePath } : {},
      },
    },
  ],
  webServer: {
    // Build first (the server refuses to start without ui/dist), then seed
    // and serve from the repository root on fresh databases.
    command:
      `npm run build && cd .. && ${python} -m scripts.demo --serve` +
      ` --port ${PORT} --now ${E2E_NOW} --db-dir "${dir}/db" --output "${dir}/inputs"`,
    url: `http://${HOST}:${PORT}/?demo=fresh`,
    reuseExistingServer: false,
    timeout: 180_000,
    stdout: "pipe",
    stderr: "pipe",
  },
});
