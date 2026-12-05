/**
 * ESLint flat config for the intake UI.
 *
 * Uses the core recommended rules plus React Hooks and React Refresh checks
 * (the same baseline as Vite's React template) and the strict JSX
 * accessibility rules. jsx-a11y-x is the maintained fork of
 * eslint-plugin-jsx-a11y that supports ESLint 10. Formatting is left to
 * Prettier, so eslint-config-prettier switches off conflicting style rules.
 */
import js from "@eslint/js";
import jsxA11y from "eslint-plugin-jsx-a11y-x";
import prettier from "eslint-config-prettier";
import reactHooks from "eslint-plugin-react-hooks";
import reactRefresh from "eslint-plugin-react-refresh";
import { defineConfig, globalIgnores } from "eslint/config";
import globals from "globals";

export default defineConfig([
  globalIgnores(["dist", "test-results", "playwright-report"]),
  {
    files: ["**/*.{js,jsx}"],
    extends: [
      js.configs.recommended,
      reactHooks.configs.flat["recommended-latest"] ??
        reactHooks.configs["recommended-latest"],
      reactRefresh.configs.vite,
      jsxA11y.configs.strict,
      prettier,
    ],
    languageOptions: {
      ecmaVersion: "latest",
      globals: globals.browser,
      parserOptions: { ecmaFeatures: { jsx: true } },
    },
    rules: {
      // JSX uses the automatic runtime (vite.config.js), so nothing needs an
      // unused `React` import any more; only _-prefixed args may go unused.
      "no-unused-vars": ["error", { argsIgnorePattern: "^_" }],
      // A scrollable role="region" must take focus so keyboard users can
      // scroll it (WCAG 2.1.1, axe "scrollable-region-focusable").
      "jsx-a11y-x/no-noninteractive-tabindex": [
        "error",
        { roles: ["tabpanel", "region"] },
      ],
    },
  },
  {
    // Every word a student reads comes from the i18n catalogs
    // (src/i18n/{en,es}/*.js) through `t()`, so Spanish cannot be missed.
    // These selectors flag letters written straight into JSX: text between
    // tags, a string literal in braces, and a literal in an attribute a
    // screen reader or tooltip shows. Tests may use literal text.
    files: ["src/**/*.jsx"],
    ignores: ["src/**/*.test.jsx"],
    rules: {
      "no-restricted-syntax": [
        "error",
        {
          selector: "JSXText[value=/\\p{L}{2}/u]",
          message: "Move visible text into the i18n catalogs and use t().",
        },
        {
          selector: "JSXExpressionContainer > Literal[value=/\\p{L}{2}/u]",
          message: "Move visible text into the i18n catalogs and use t().",
        },
        {
          selector:
            "JSXAttribute[name.name=/^(aria-label|aria-description|aria-placeholder|aria-roledescription|aria-valuetext|title|alt|placeholder|label)$/] > Literal[value=/\\p{L}{2}/u]",
          message: "Move this label into the i18n catalogs and use t().",
        },
        {
          selector:
            "JSXAttribute[name.name=/^(aria-label|aria-description|aria-placeholder|aria-roledescription|aria-valuetext|title|alt|placeholder|label)$/] > JSXExpressionContainer > Literal[value=/\\p{L}{2}/u]",
          message: "Move this label into the i18n catalogs and use t().",
        },
        {
          selector:
            "JSXAttribute[name.name=/^(aria-label|aria-description|aria-placeholder|aria-roledescription|aria-valuetext|title|alt|placeholder|label)$/] > JSXExpressionContainer > TemplateLiteral > TemplateElement[value.raw=/\\p{L}{2}/u]",
          message: "Move this label into the i18n catalogs and use t().",
        },
      ],
    },
  },
  {
    // The service worker and its policy run in a worker, not a page.
    files: ["public/sw*.js"],
    languageOptions: { globals: { ...globals.serviceworker } },
  },
  {
    files: [
      "*.config.js",
      "scripts/**/*.mjs",
      "**/*.test.{js,jsx}",
      "e2e/**/*.js",
    ],
    languageOptions: { globals: { ...globals.node } },
  },
]);
