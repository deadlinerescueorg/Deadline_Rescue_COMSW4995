/**
 * Offline state for the page, as a tiny external store.
 *
 * Two things can be true:
 * - `offline`: the browser reports no connection, or a plan request was just
 *   answered from the service worker's stored copy because the server could
 *   not be reached.
 * - `stale`: what is on screen came from that stored copy. It stays set after
 *   the connection returns, until the page is reloaded, so the student is
 *   offered a refresh instead of silently looking at old data.
 *
 * While either holds, writes are blocked (`writesBlocked`). Nothing is queued
 * for later: a change is only ever sent while the student is online.
 */
import { useSyncExternalStore } from "react";
import { dateTimeFormat } from "./i18n/format.js";
import { t } from "./i18n/index.js";

/** Response header the service worker adds to a copy it stored (epoch ms). */
export const CACHED_AT_HEADER = "X-DR-Cached-At";

/** Why a write is disabled, for tooltips and descriptions. */
export function offlineReason() {
  return t("offline.reason");
}

const initialOnline = globalThis.navigator?.onLine !== false;
let state = { offline: !initialOnline, stale: false, asOf: null };
const listeners = new Set();

function update(next) {
  const merged = { ...state, ...next };
  if (
    merged.offline === state.offline &&
    merged.stale === state.stale &&
    merged.asOf === state.asOf
  ) {
    return;
  }
  state = merged;
  listeners.forEach((listener) => listener());
}

/** The current offline state (a stable object until something changes). */
export function getOfflineState() {
  return state;
}

/** Subscribe to changes; returns the unsubscribe function. */
export function subscribeOffline(listener) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/**
 * Inspect a response from the server: one the service worker served from its
 * stored copy carries the time it was saved.
 *
 * @param {{headers?: {get?: (name: string) => string|null}}} response
 */
export function noteResponse(response) {
  const stored = Number(response?.headers?.get?.(CACHED_AT_HEADER));
  if (!(stored > 0)) return;
  // Several stored answers may arrive; the plan is only as fresh as the
  // oldest of them.
  const asOf = state.asOf === null ? stored : Math.min(state.asOf, stored);
  update({ offline: true, stale: true, asOf });
}

/** Test hook: put the store back to a fresh page load. */
export function resetOffline(online = true) {
  state = { offline: !online, stale: false, asOf: null };
  listeners.forEach((listener) => listener());
}

if (typeof globalThis.addEventListener === "function") {
  globalThis.addEventListener("offline", () => update({ offline: true }));
  globalThis.addEventListener("online", () => update({ offline: false }));
}

/** Whether changes must wait: offline, or showing a stored copy. */
export function writesBlocked(current) {
  return current.offline || current.stale;
}

/**
 * The banner sentence for the current state.
 *
 * @param {{offline: boolean, stale: boolean, asOf: number|null}} current
 * @returns {string} Empty when there is nothing to say, in the current
 *   language; the time is on a 12-hour clock in English and a 24-hour clock
 *   in Spanish.
 */
export function offlineMessage(current) {
  if (current.offline) {
    if (current.asOf === null) return t("offline.noTime");
    const time = dateTimeFormat({
      hour: "numeric",
      minute: "2-digit",
    }).format(current.asOf);
    return t("offline.withTime", { time });
  }
  if (current.stale) return t("offline.backOnline");
  return "";
}

/** React hook: the live offline state. */
export function useOffline() {
  return useSyncExternalStore(
    subscribeOffline,
    getOfflineState,
    getOfflineState,
  );
}
