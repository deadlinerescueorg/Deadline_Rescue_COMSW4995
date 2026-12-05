// @vitest-environment jsdom
/**
 * Tests for the i18n layer: catalog completeness (every key in both
 * languages, same placeholders, plural forms), `t` with params and plurals,
 * language resolution and persistence, locale-aware formatting, and the
 * pre-paint `theme-init.js` script.
 */
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { CATALOGS, t, translate } from "./index.js";
import {
  LANGUAGE_KEY,
  readLanguagePreference,
  requestLanguage,
  resolveLanguage,
  saveLanguagePreference,
  subscribeLanguage,
} from "./language.js";
import {
  dateTimeFormat,
  formatDate,
  formatDuration,
  formatList,
  uses24HourClock,
} from "./format.js";

const PLACEHOLDER = /\{(\w+)\}/g;

/** Every string a catalog value can render (a plural object has several). */
const forms = (value) =>
  typeof value === "string" ? [value] : Object.values(value);

/** The sorted set of `{names}` used across all forms of one value. */
const placeholders = (value) => {
  const names = forms(value).flatMap((form) =>
    [...form.matchAll(PLACEHOLDER)].map((match) => match[1]),
  );
  return [...new Set(names)].sort();
};

/** Pretend the browser prefers these languages, most preferred first. */
function browserLanguages(...tags) {
  vi.spyOn(navigator, "languages", "get").mockReturnValue(tags);
  vi.spyOn(navigator, "language", "get").mockReturnValue(tags[0]);
}

beforeEach(() => {
  localStorage.clear();
});

afterEach(() => {
  localStorage.clear();
  document.documentElement.removeAttribute("lang");
  vi.restoreAllMocks();
});

describe("catalog completeness", () => {
  const en = Object.keys(CATALOGS.en).sort();
  const es = Object.keys(CATALOGS.es).sort();

  it("has the same keys in English and Spanish", () => {
    expect(es.filter((key) => !(key in CATALOGS.en))).toEqual([]);
    expect(en.filter((key) => !(key in CATALOGS.es))).toEqual([]);
  });

  it("uses the same placeholders in both languages", () => {
    const mismatched = en.filter(
      (key) =>
        key in CATALOGS.es &&
        placeholders(CATALOGS.en[key]).join() !==
          placeholders(CATALOGS.es[key]).join(),
    );
    expect(mismatched).toEqual([]);
  });

  it("gives every plural an `other` form and a count placeholder", () => {
    const broken = [];
    for (const lang of ["en", "es"]) {
      for (const [key, value] of Object.entries(CATALOGS[lang])) {
        if (typeof value === "string") continue;
        const other = value.other;
        if (typeof other !== "string" || !other.includes("{count}")) {
          broken.push(`${lang}:${key}`);
        }
      }
    }
    expect(broken).toEqual([]);
  });

  it("has no empty messages", () => {
    const empty = [];
    for (const lang of ["en", "es"]) {
      for (const [key, value] of Object.entries(CATALOGS[lang])) {
        const blank = forms(value).some(
          (form) => typeof form !== "string" || !form.trim(),
        );
        if (blank) empty.push(`${lang}:${key}`);
      }
    }
    expect(empty).toEqual([]);
  });

  it("keeps each key inside its own domain file", () => {
    const files = import.meta.glob("./{en,es}/*.js", {
      eager: true,
      import: "default",
    });
    const stray = [];
    for (const [path, entries] of Object.entries(files)) {
      const domain = /\/([^/]+)\.js$/.exec(path)[1];
      for (const key of Object.keys(entries)) {
        if (!key.startsWith(`${domain}.`)) stray.push(`${path}: ${key}`);
      }
    }
    expect(stray).toEqual([]);
  });

  it("has an English and a Spanish file for every domain", () => {
    const paths = Object.keys(import.meta.glob("./{en,es}/*.js"));
    const names = (lang) =>
      paths
        .filter((path) => path.startsWith(`./${lang}/`))
        .map((path) => path.split("/").at(-1))
        .sort();
    expect(names("es")).toEqual(names("en"));
  });
});

describe("t", () => {
  const both = "common.duration.long.both";
  const minutes = "common.duration.long.minutes";

  it("fills placeholders and leaves unknown ones visible", () => {
    const params = { hours: "1 hour", minutes: "5 minutes" };
    expect(translate("en", both, params)).toBe("1 hour 5 minutes");
    expect(translate("en", both, { hours: "1 hour" })).toBe("1 hour {minutes}");
  });

  it("chooses plural forms by count in each language", () => {
    expect(translate("en", minutes, { count: 1 })).toBe("1 minute");
    expect(translate("en", minutes, { count: 0 })).toBe("0 minutes");
    expect(translate("es", minutes, { count: 1 })).toBe("1 minuto");
    expect(translate("es", minutes, { count: 5 })).toBe("5 minutos");
  });

  it("shows the key itself when no catalog has it", () => {
    expect(translate("es", "nope.missing")).toBe("nope.missing");
  });

  it("follows the saved language", () => {
    expect(t("settings.title")).toBe("Settings");
    saveLanguagePreference("es");
    expect(t("settings.title")).toBe("Ajustes");
  });
});

describe("language preference", () => {
  it("defaults to matching an English browser", () => {
    expect(readLanguagePreference()).toBe("auto");
    expect(resolveLanguage()).toBe("en");
  });

  it("matches a Spanish browser, even when Spanish is not its first", () => {
    browserLanguages("es-MX", "en");
    expect(resolveLanguage()).toBe("es");
    browserLanguages("fr-FR", "es", "en");
    expect(resolveLanguage()).toBe("es");
    browserLanguages("fr-FR", "de");
    expect(resolveLanguage()).toBe("en");
  });

  it("lets an explicit choice override the browser, and remembers it", () => {
    browserLanguages("es-MX");
    saveLanguagePreference("en");
    expect(localStorage.getItem(LANGUAGE_KEY)).toBe("en");
    expect(resolveLanguage()).toBe("en");
    saveLanguagePreference("auto");
    expect(localStorage.getItem(LANGUAGE_KEY)).toBeNull();
    expect(resolveLanguage()).toBe("es");
  });

  it("keeps a choice for this page when storage cannot save it", () => {
    browserLanguages("en-US");
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("quota");
    });
    saveLanguagePreference("es");
    expect(readLanguagePreference()).toBe("es");
    expect(resolveLanguage()).toBe("es");
    expect(requestLanguage()).toBe("es");

    // Going back to the browser's language also works when removal fails.
    vi.spyOn(Storage.prototype, "removeItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    saveLanguagePreference("auto");
    expect(readLanguagePreference()).toBe("auto");
    expect(resolveLanguage()).toBe("en");

    // Once storage works again the saved value takes over.
    vi.restoreAllMocks();
    saveLanguagePreference("es");
    expect(localStorage.getItem(LANGUAGE_KEY)).toBe("es");
    saveLanguagePreference("auto");
    expect(readLanguagePreference()).toBe("auto");
  });

  it("ignores a damaged stored value", () => {
    localStorage.setItem(LANGUAGE_KEY, "klingon");
    expect(readLanguagePreference()).toBe("auto");
  });

  it("sets <html lang> and notifies subscribers when it changes", () => {
    const listener = vi.fn();
    const stop = subscribeLanguage(listener);
    saveLanguagePreference("es");
    expect(document.documentElement.lang).toBe("es");
    expect(listener).toHaveBeenCalledTimes(1);
    stop();
    saveLanguagePreference("en");
    expect(listener).toHaveBeenCalledTimes(1);
    expect(document.documentElement.lang).toBe("en");
  });

  it("retitles the page and swaps the manifest link when it changes", () => {
    const link = document.createElement("link");
    link.rel = "manifest";
    link.href = "/manifest.webmanifest";
    document.head.append(link);
    saveLanguagePreference("es");
    expect(document.title).toBe(CATALOGS.es["common.pageTitle"]);
    expect(link.getAttribute("href")).toBe("/manifest.es.webmanifest");
    saveLanguagePreference("en");
    expect(document.title).toBe(CATALOGS.en["common.pageTitle"]);
    expect(link.getAttribute("href")).toBe("/manifest.webmanifest");
    link.remove();
  });

  it("sends the explicit language, or the matching browser tag", () => {
    browserLanguages("es-MX", "en");
    expect(requestLanguage()).toBe("es-MX");
    saveLanguagePreference("en");
    expect(requestLanguage()).toBe("en");
    browserLanguages("fr-FR");
    saveLanguagePreference("auto");
    expect(requestLanguage()).toBe("en");
  });
});

describe("locale-aware formatting", () => {
  const instant = new Date("2026-12-03T21:30:00Z");

  it("uses a 12-hour clock in English and a 24-hour clock in Spanish", () => {
    const time = { hour: "numeric", minute: "2-digit", timeZone: "UTC" };
    expect(uses24HourClock("en")).toBe(false);
    expect(uses24HourClock("es")).toBe(true);
    expect(formatDate(instant, time)).toBe("9:30 PM");
    saveLanguagePreference("es");
    expect(formatDate(instant, time)).toBe("21:30");
  });

  it("writes just after midnight as 00:05 in Spanish, never 24:05", () => {
    saveLanguagePreference("es");
    const time = { hour: "numeric", minute: "2-digit", timeZone: "UTC" };
    expect(formatDate(new Date("2026-12-04T00:05:00Z"), time)).toBe("00:05");
  });

  it("names days and months in the active language", () => {
    const day = {
      weekday: "short",
      month: "short",
      day: "numeric",
      timeZone: "UTC",
    };
    expect(formatDate(instant, day)).toBe("Thu, Dec 3");
    saveLanguagePreference("es");
    expect(formatDate(instant, day)).toBe("jue, 3 dic");
  });

  it("caches formatters per language", () => {
    const options = { month: "long", timeZone: "UTC" };
    expect(dateTimeFormat(options)).toBe(dateTimeFormat(options));
    const english = dateTimeFormat(options);
    saveLanguagePreference("es");
    expect(dateTimeFormat(options)).not.toBe(english);
  });

  it("writes durations in words and in compact form", () => {
    expect(formatDuration(150)).toBe("2 hours 30 minutes");
    expect(formatDuration(60)).toBe("1 hour");
    expect(formatDuration(1)).toBe("1 minute");
    expect(formatDuration(150, { compact: true })).toBe("2 h 30 min");
    saveLanguagePreference("es");
    expect(formatDuration(150)).toBe("2 horas y 30 minutos");
    expect(formatDuration(60)).toBe("1 hora");
    expect(formatDuration(45, { compact: true })).toBe("45 min");
  });

  it("joins lists with the language's own 'and'", () => {
    expect(formatList(["a", "b", "c"])).toBe("a, b, and c");
    saveLanguagePreference("es");
    expect(formatList(["a", "b", "c"])).toBe("a, b y c");
  });
});

describe("public/theme-init.js", () => {
  const script = readFileSync(
    join(process.cwd(), "public", "theme-init.js"),
    "utf8",
  );
  const run = () => new Function(script)();

  it("sets <html lang> from the saved choice before first paint", () => {
    localStorage.setItem(LANGUAGE_KEY, "es");
    run();
    expect(document.documentElement.lang).toBe("es");
  });

  it("matches a Spanish browser when nothing is saved, else English", () => {
    browserLanguages("es-AR");
    run();
    expect(document.documentElement.lang).toBe("es");
    browserLanguages("de-DE");
    run();
    expect(document.documentElement.lang).toBe("en");
  });

  it("agrees with resolveLanguage for every saved choice and browser", () => {
    for (const saved of [null, "en", "es", "bogus"]) {
      for (const tags of [["en-US"], ["es-MX", "en"], ["fr", "es"], ["fr"]]) {
        localStorage.clear();
        if (saved) localStorage.setItem(LANGUAGE_KEY, saved);
        browserLanguages(...tags);
        run();
        expect(document.documentElement.lang).toBe(resolveLanguage());
      }
    }
  });

  it("titles the page in the chosen language, matching the catalog", () => {
    localStorage.setItem(LANGUAGE_KEY, "es");
    run();
    expect(document.title).toBe(CATALOGS.es["common.pageTitle"]);
    localStorage.setItem(LANGUAGE_KEY, "en");
    run();
    expect(document.title).toBe(CATALOGS.en["common.pageTitle"]);
  });

  it("points the manifest link at the Spanish manifest for Spanish", () => {
    const link = document.createElement("link");
    link.rel = "manifest";
    link.href = "/manifest.webmanifest";
    document.head.append(link);
    localStorage.setItem(LANGUAGE_KEY, "es");
    run();
    expect(link.getAttribute("href")).toBe("/manifest.es.webmanifest");
    localStorage.setItem(LANGUAGE_KEY, "en");
    run();
    expect(link.getAttribute("href")).toBe("/manifest.webmanifest");
    link.remove();
  });
});
