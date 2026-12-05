/**
 * Register the offline service worker (production builds only) and tell it
 * which workspace scope this page belongs to.
 *
 * The workspace cookie is HTTP-only, so neither the page nor the worker can
 * read it. Instead the page keeps a random scope id in localStorage and sends
 * it to the worker on load. If the id differs from the one the worker's
 * stored plan data belongs to, the worker drops that data. Deleting the
 * workspace (or "Delete everything") clears it too, and rotates the id.
 */

/** localStorage key of this browser's workspace scope id. */
export const SCOPE_KEY = "dr.workspaceScope";

/**
 * Whether to register: only in production builds, where `/sw.js` and its
 * generated manifest exist, and only where service workers are supported.
 *
 * @param {boolean} production `import.meta.env.PROD`.
 * @param {object} [navigatorLike] The `navigator` to check (injectable).
 */
export function shouldRegister(
  production,
  navigatorLike = globalThis.navigator,
) {
  return Boolean(
    production && navigatorLike && "serviceWorker" in navigatorLike,
  );
}

/**
 * The saved scope id, creating one on first use.
 *
 * @param {Storage} [storage]
 * @returns {string}
 */
export function workspaceScope(storage) {
  try {
    // Read the `localStorage` getter inside the try: it throws when blocked.
    const store = storage ?? globalThis.localStorage;
    let id = store.getItem(SCOPE_KEY);
    if (!id) {
      id = globalThis.crypto.randomUUID();
      store.setItem(SCOPE_KEY, id);
    }
    return id;
  } catch {
    // Storage blocked: a per-load id means the worker never reuses old data
    // across loads, which is the safe direction.
    return globalThis.crypto.randomUUID();
  }
}

/** Post a message to the active worker, if there is one. */
async function tell(message) {
  const registration = await navigator.serviceWorker?.ready;
  registration?.active?.postMessage(message);
}

/**
 * Register `/sw.js` after the page has loaded, then send the scope id.
 * Failures are ignored: the app works the same without the worker.
 */
export function registerServiceWorker(production = import.meta.env.PROD) {
  if (!shouldRegister(production)) return;
  globalThis.addEventListener("load", () => {
    navigator.serviceWorker
      .register("/sw.js", { scope: "/" })
      .then(() => tell({ type: "workspace-scope", id: workspaceScope() }))
      .catch(() => {});
  });
}

/**
 * Drop every stored copy of plan data and start a new scope. Called after the
 * workspace is deleted; the worker also purges on its own when it sees the
 * delete succeed, so this is the page's belt to that braces.
 */
export async function clearOfflineData(storage) {
  try {
    (storage ?? globalThis.localStorage).removeItem(SCOPE_KEY);
  } catch {
    // Nothing to rotate when storage is blocked.
  }
  if (!shouldRegister(true)) return;
  try {
    await tell({ type: "clear-data" });
  } catch {
    // No worker to tell.
  }
}
