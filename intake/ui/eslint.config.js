/**
 * ESLint flat config for the intake UI.
 *
 * Uses the core recommended rules plus React Hooks and React Refresh checks
 * (the same baseline as Vite's React template). Formatting is left to
 * Prettier, so eslint-config-prettier switches off conflicting style rules.
 */
import js from "@eslint/js";
import prettier from "eslint-config-prettier";
import reactHooks from "eslint-plugin-react-hooks";
import reactRefresh from "eslint-plugin-react-refresh";
import { defineConfig, globalIgnores } from "eslint/config";
import globals from "globals";

export default defineConfig([
  globalIgnores(["dist"]),
  {
    files: ["**/*.{js,jsx}"],
    extends: [
      js.configs.recommended,
      reactHooks.configs.flat["recommended-latest"] ??
        reactHooks.configs["recommended-latest"],
      reactRefresh.configs.vite,
      prettier,
    ],
    languageOptions: {
      ecmaVersion: "latest",
      globals: globals.browser,
      parserOptions: { ecmaFeatures: { jsx: true } },
    },
    rules: {
      // Allow intentionally unused UPPER_CASE constants and _-prefixed args.
      "no-unused-vars": [
        "error",
        { varsIgnorePattern: "^[A-Z_]", argsIgnorePattern: "^_" },
      ],
    },
  },
  {
    files: ["*.config.js", "**/*.test.{js,jsx}"],
    languageOptions: { globals: { ...globals.node } },
  },
]);
