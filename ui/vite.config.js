/**
 * Vite configuration for the Deadline Rescue interface.
 *
 * - JSX uses React's automatic runtime, so components do not import React
 *   just to render JSX.
 * - `npm run dev` proxies `/api` to the FastAPI server on port 8000, so the
 *   hot-reloading dev server reaches the API on the same origin (cookies and
 *   the CSRF header work without CORS configuration).
 */
import { defineConfig } from "vite";

export default defineConfig({
  oxc: { jsx: { runtime: "automatic" } },
  server: {
    proxy: {
      "/api": "http://127.0.0.1:8000",
    },
  },
});
