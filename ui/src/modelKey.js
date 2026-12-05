/**
 * The student's own model key, kept in this browser only.
 *
 * Stored as one JSON object `{provider, model, key}` under `STORAGE_KEY`.
 * By default it lives in sessionStorage (gone when the tab closes). Choosing
 * "Remember on this device" moves it to localStorage; either way there is
 * exactly one copy, so saving to one store clears the other.
 *
 * Every change dispatches `CHANGE_EVENT` on `window` so the chat panel and
 * the Settings section stay in sync. Storage can be missing or blocked
 * (private browsing); helpers then behave as if no key were saved.
 */
import { useSyncExternalStore } from "react";
import { t } from "./i18n/index.js";

export const STORAGE_KEY = "deadline-rescue:model-key";
export const CHANGE_EVENT = "deadline-rescue:model-key-change";

/** Providers the server accepts, with the default model for each. */
export const PROVIDERS = Object.freeze({
  gemini: {
    label: "Gemini (Google AI Studio)",
    defaultModel: "gemini-3-flash-preview",
    models: [
      "gemini-3-flash-preview",
      "gemini-3-pro-preview",
      "gemini-2.5-flash",
    ],
    keyUrl: "https://aistudio.google.com/apikey",
  },
  openrouter: {
    label: "OpenRouter",
    defaultModel: "nvidia/nemotron-3-ultra-550b-a55b:free",
    models: [
      "nvidia/nemotron-3-ultra-550b-a55b:free",
      "meta-llama/llama-3.3-70b-instruct:free",
      "qwen/qwen3-coder:free",
    ],
    keyUrl: "https://openrouter.ai/keys",
  },
});

/**
 * @typedef {object} ModelKey
 * @property {"gemini"|"openrouter"} provider
 * @property {string} model
 * @property {string} key
 */

function store(name) {
  try {
    return globalThis[name] ?? null;
  } catch {
    return null;
  }
}

/** Parse one stored value, returning null unless it is a complete entry. */
function parse(raw) {
  if (!raw) return null;
  try {
    const value = JSON.parse(raw);
    if (!value || typeof value !== "object") return null;
    const { provider, model, key } = value;
    if (!Object.hasOwn(PROVIDERS, provider)) return null;
    if (typeof model !== "string" || typeof key !== "string") return null;
    if (!model.trim() || !key.trim()) return null;
    return { provider, model, key };
  } catch {
    return null;
  }
}

function read(name) {
  try {
    return parse(store(name)?.getItem(STORAGE_KEY));
  } catch {
    return null;
  }
}

/**
 * Whether the saved key is kept across sessions.
 *
 * @returns {boolean}
 */
export function isRemembered() {
  return read("localStorage") !== null;
}

/**
 * Read the saved key, preferring the device-wide copy.
 *
 * @returns {ModelKey|null} Null when nothing valid is saved.
 */
export function loadModelKey() {
  return read("localStorage") ?? read("sessionStorage");
}

function notify() {
  window.dispatchEvent(new Event(CHANGE_EVENT));
}

function remove(name) {
  try {
    store(name)?.removeItem(STORAGE_KEY);
  } catch {
    // Blocked storage: nothing to remove.
  }
}

/**
 * Save the key to exactly one store.
 *
 * @param {ModelKey} value
 * @param {{remember?: boolean}} [options] Keep it across sessions.
 */
export function saveModelKey(
  { provider, model, key },
  { remember = false } = {},
) {
  const entry = { provider, model: model.trim(), key: key.trim() };
  if (!parse(JSON.stringify(entry))) throw Error(t("modelKey.incomplete"));
  const [keep, drop] = remember
    ? ["localStorage", "sessionStorage"]
    : ["sessionStorage", "localStorage"];
  remove(drop);
  try {
    store(keep)?.setItem(STORAGE_KEY, JSON.stringify(entry));
  } catch {
    // Full or blocked storage: the key simply is not kept.
  }
  notify();
}

/** Remove the key from both stores. */
export function forgetModelKey() {
  remove("localStorage");
  remove("sessionStorage");
  notify();
}

// useSyncExternalStore needs a stable snapshot; cache by raw text.
let cache = { raw: undefined, value: null };
function snapshot() {
  const raw = [store("localStorage"), store("sessionStorage")]
    .map((s) => {
      try {
        return s?.getItem(STORAGE_KEY) ?? "";
      } catch {
        return "";
      }
    })
    .join("|");
  if (raw !== cache.raw) cache = { raw, value: loadModelKey() };
  return cache.value;
}

function subscribe(callback) {
  window.addEventListener(CHANGE_EVENT, callback);
  window.addEventListener("storage", callback);
  return () => {
    window.removeEventListener(CHANGE_EVENT, callback);
    window.removeEventListener("storage", callback);
  };
}

/**
 * React hook returning the saved key (or null), updated on every change.
 *
 * @returns {ModelKey|null}
 */
export function useModelKey() {
  return useSyncExternalStore(subscribe, snapshot, () => null);
}
