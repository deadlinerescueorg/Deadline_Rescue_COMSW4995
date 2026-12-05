/**
 * Apply the saved appearance before the page first paints.
 *
 * Loaded as a plain, render-blocking script from <head> in index.html, so the
 * page never flashes the wrong mode or palette. It is a same-origin file, not
 * inline code, so a strict Content-Security-Policy (`script-src 'self'`)
 * allows it. Keep the ids in step with MODES and PALETTES in src/theme.js;
 * src/theme.test.js runs this file to check they match.
 */
(() => {
  const modes = ["system", "light", "dark"];
  const palettes = ["green", "blue", "purple", "pink"];
  let saved = null;
  try {
    saved = JSON.parse(localStorage.getItem("deadline-rescue:theme") ?? "null");
  } catch {
    // Blocked storage or a damaged value: use the default.
  }
  const root = document.documentElement;
  const mode = modes.includes(saved?.mode) ? saved.mode : "system";
  const palette = palettes.includes(saved?.palette) ? saved.palette : "green";
  root.dataset.theme = mode;
  root.dataset.palette = palette;

  // Interface language: the saved "en" / "es", else the first English or
  // Spanish entry of the browser's language list (same rule as
  // resolveLanguage in src/i18n/language.js; src/i18n/i18n.test.js runs this
  // file to check they agree). Setting it now gives screen readers and the
  // browser the right <html lang> from the first paint.
  const titles = {
    en: "Deadline Rescue: your study plan",
    es: "Deadline Rescue: tu plan de estudio",
  };
  let language = null;
  try {
    language = localStorage.getItem("deadline-rescue:language");
  } catch {
    // Blocked storage: match the browser.
  }
  if (language !== "en" && language !== "es") {
    const tags = navigator.languages?.length
      ? navigator.languages
      : [navigator.language];
    language = "en";
    for (const tag of tags) {
      const primary = String(tag).toLowerCase().split(/[-_]/, 1)[0];
      if (primary === "en" || primary === "es") {
        language = primary;
        break;
      }
    }
  }
  root.lang = language;
  document.title = titles[language];
  // Installing the app uses the manifest in the student's language.
  const manifest = document.querySelector('link[rel="manifest"]');
  manifest?.setAttribute(
    "href",
    language === "es" ? "/manifest.es.webmanifest" : "/manifest.webmanifest",
  );

  // Browser chrome colour: each palette's page colour (copy of THEME_COLORS
  // in src/theme.js). "system" keeps each tag on its own media side; a pinned
  // mode sets both tags to that mode's colour.
  const colors = {
    green: { light: "#e9f0ec", dark: "#111c18" },
    blue: { light: "#e9eff5", dark: "#0f1720" },
    purple: { light: "#efecf4", dark: "#16121d" },
    pink: { light: "#f6eef2", dark: "#1c1318" },
  }[palette];
  for (const meta of document.querySelectorAll('meta[name="theme-color"]')) {
    const side = (meta.getAttribute("media") || "").includes("dark")
      ? "dark"
      : "light";
    meta.setAttribute("content", colors[mode === "system" ? side : mode]);
  }
})();
