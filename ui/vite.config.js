/**
 * Vite configuration for the Deadline Rescue interface.
 *
 * - JSX uses React's automatic runtime, so components do not import React
 *   just to render JSX.
 * - `npm run dev` proxies `/api` to the FastAPI server on port 8000, so the
 *   hot-reloading dev server reaches the API on the same origin (cookies and
 *   the CSRF header work without CORS configuration).
 * - Vitest skips `e2e/`, which holds Playwright specs run by `npm run test:e2e`.
 */
import { defineConfig } from "vite";
import { configDefaults } from "vitest/config";

export default defineConfig({
  oxc: { jsx: { runtime: "automatic" } },
  test: {
    exclude: [...configDefaults.exclude, "e2e/**"],
    // Whole-page flows render dozens of cards per interaction, which takes a
    // few seconds on a loaded CI runner or laptop. Nothing here hangs on the
    // network (fetch is mocked), so a generous limit only guards real hangs.
    testTimeout: 15_000,
  },
  server: {
    proxy: {
      "/api": "http://127.0.0.1:8000",
    },
  },
});
