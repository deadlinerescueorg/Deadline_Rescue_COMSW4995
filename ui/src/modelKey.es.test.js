// @vitest-environment jsdom
/** The model key helpers' own error text, in Spanish. */
import { afterEach, describe, expect, it } from "vitest";
import { saveLanguagePreference } from "./i18n/language.js";
import { saveModelKey } from "./modelKey.js";

afterEach(() => {
  sessionStorage.clear();
  localStorage.clear();
  saveLanguagePreference("auto");
});

describe("modelKey in Spanish", () => {
  it("asks for a key and a model name in Spanish", () => {
    saveLanguagePreference("es");
    expect(() =>
      saveModelKey({ provider: "gemini", model: "", key: "" }),
    ).toThrow("Agrega una clave y el nombre de un modelo.");
  });

  it("keeps the English wording in English", () => {
    saveLanguagePreference("en");
    expect(() =>
      saveModelKey({ provider: "gemini", model: "", key: "" }),
    ).toThrow("Add a key and a model name.");
  });
});
