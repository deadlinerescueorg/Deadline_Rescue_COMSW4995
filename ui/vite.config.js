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
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { defineConfig } from "vite";
import { configDefaults } from "vitest/config";

// Files copied as is from `public/` that the service worker precaches.
const PUBLIC_SHELL = [
  "/manifest.webmanifest",
  "/manifest.es.webmanifest",
  "/theme-init.js",
  "/icons/icon.svg",
  "/icons/icon-192.png",
  "/icons/icon-512.png",
  "/icons/icon-maskable-512.png",
  "/icons/apple-touch-icon.png",
];

/**
 * Emit `sw-manifest.js`: the build's version and the files the service worker
 * precaches (see `public/sw.js`). The version hashes the bundle's file names
 * (they carry content hashes) and the contents of the copied public files, so
 * it changes exactly when a shipped file does and the worker then installs a
 * fresh cache and drops the old one. Fonts are not listed; they are cached as
 * they are first used.
 */
function precacheManifest() {
  return {
    name: "precache-manifest",
    apply: "build",
    generateBundle(_options, bundle) {
      const built = Object.keys(bundle).sort();
      const hash = createHash("sha256");
      for (const file of built) hash.update(file);
      for (const file of PUBLIC_SHELL) {
        hash.update(readFileSync(join(import.meta.dirname, "public", file)));
      }
      const assets = [
        "/",
        ...built.filter((file) => /\.(js|css)$/.test(file)).map((f) => `/${f}`),
        ...PUBLIC_SHELL,
      ];
      const build = { version: hash.digest("hex").slice(0, 12), assets };
      this.emitFile({
        type: "asset",
        fileName: "sw-manifest.js",
        source: `self.DR_BUILD = ${JSON.stringify(build)};\n`,
      });
    },
  };
}

export default defineConfig({
  plugins: [precacheManifest()],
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
