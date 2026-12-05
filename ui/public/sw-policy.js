/**
 * Cache policy for the service worker, as pure functions.
 *
 * This is a classic script (not a module) so `sw.js` can `importScripts` it,
 * and the unit tests load it the same way. It publishes one global,
 * `DRCachePolicy`, and touches no browser API, so every decision is testable
 * without a worker.
 *
 * What is cached, and why:
 * - The built app shell (HTML, JS, CSS, icons) is precached under a versioned
 *   cache name, so a new build never mixes with an old one.
 * - A short allow-list of GET endpoints that render "today", the current plan
 *   and its check-ins is fetched network-first and the last good copy is kept
 *   for offline use.
 * - Everything else is left to the network, untouched: writes, the calendar
 *   feed and downloads, the assistant chat and history, saved document text,
 *   search, and any request that carries the student's model key
 *   (`X-Model-*`). Those never enter a cache.
 */
(function publish(root) {
  /** Prefix of the versioned app-shell caches (`dr-shell-<build>`). */
  const SHELL_PREFIX = "dr-shell-";
  /** Name of the one cache that holds the last copy of the allow-listed data. */
  const DATA_CACHE = "dr-data-v1";
  /** Cache holding which workspace scope the data cache belongs to. */
  const META_CACHE = "dr-meta-v1";
  /** Header the worker adds to a stored copy: when it was saved (epoch ms). */
  const CACHED_AT_HEADER = "X-DR-Cached-At";

  /**
   * GET endpoints safe to keep for offline reading. They return the
   * workspace's tasks and busy times, the approved plan with its check-ins,
   * the study limits and the pace suggestions. Nothing here carries a model
   * key or the text of an uploaded document.
   */
  const DATA_PATHS = Object.freeze([
    "/api/intake/workspace",
    "/api/scheduling/versions/latest-approved",
    "/api/scheduling/constraints",
    "/api/scheduling/pace",
  ]);

  /** The request that deletes a workspace; its success purges the data cache. */
  const WORKSPACE_PATH = "/api/intake/workspace";

  /** Files served from the shell cache, cache-first. */
  const STATIC_PATHS = Object.freeze([
    "/manifest.webmanifest",
    "/manifest.es.webmanifest",
    "/theme-init.js",
  ]);
  const STATIC_PREFIXES = Object.freeze(["/assets/", "/icons/"]);

  /** Names of the request headers of `headers` (a Headers or plain object). */
  function headerNames(headers) {
    if (!headers) return [];
    if (typeof headers.keys === "function") return [...headers.keys()];
    return Object.keys(headers);
  }

  /** Whether a request carries the student's model credentials or any auth. */
  function carriesCredentials(headers) {
    return headerNames(headers).some((name) => {
      const lower = name.toLowerCase();
      return lower.startsWith("x-model-") || lower === "authorization";
    });
  }

  /**
   * Decide how the worker handles one request.
   *
   * @param {object} request
   * @param {string} [request.method] HTTP method; defaults to GET.
   * @param {string} request.url Absolute URL of the request.
   * @param {string} request.origin The worker's own origin.
   * @param {string} [request.mode] Fetch mode ("navigate" for page loads).
   * @param {Headers|Record<string,string>} [request.headers] Request headers.
   * @returns {"bypass"|"network-first-data"|"navigation"|"static"|"purge-on-delete"}
   *   `bypass` means the worker does not touch the request at all.
   */
  function decideStrategy({
    method = "GET",
    url,
    origin,
    mode = "cors",
    headers,
  }) {
    let target;
    try {
      target = new URL(url);
    } catch {
      return "bypass";
    }
    // Never handle another site's requests, and never any request that
    // carries model keys, whatever the method or path.
    if (target.origin !== origin) return "bypass";
    if (carriesCredentials(headers)) return "bypass";

    const verb = method.toUpperCase();
    const path = target.pathname;
    if (verb === "DELETE" && path === WORKSPACE_PATH) return "purge-on-delete";
    // Writes (POST, PUT, PATCH, DELETE) are never cached or replayed.
    if (verb !== "GET") return "bypass";

    if (path.startsWith("/api/")) {
      return DATA_PATHS.includes(path) ? "network-first-data" : "bypass";
    }
    if (mode === "navigate" || path === "/" || path === "/index.html") {
      return "navigation";
    }
    if (
      STATIC_PATHS.includes(path) ||
      STATIC_PREFIXES.some((prefix) => path.startsWith(prefix))
    ) {
      return "static";
    }
    return "bypass";
  }

  /** Name of the shell cache for one build. */
  function shellCacheName(version) {
    return `${SHELL_PREFIX}${version}`;
  }

  /**
   * Names of the caches to delete when `version` is the current build:
   * every other shell cache. The data and meta caches are kept.
   *
   * @param {string[]} names All cache names.
   * @param {string} version The current build version.
   * @returns {string[]}
   */
  function staleCaches(names, version) {
    const current = shellCacheName(version);
    return names.filter(
      (name) => name.startsWith(SHELL_PREFIX) && name !== current,
    );
  }

  /**
   * Whether a network response is worth keeping as the offline copy: a
   * successful JSON answer.
   */
  function isCacheableData(status, contentType) {
    return (
      status === 200 &&
      String(contentType ?? "")
        .toLowerCase()
        .includes("application/json")
    );
  }

  /** Whether a failed answer should fall back to the stored copy. */
  function isServerUnreachable(status) {
    return status === 502 || status === 503 || status === 504;
  }

  /**
   * Names of the caches that hold workspace data, for clearing.
   *
   * @param {string[]} names All cache names.
   * @returns {string[]}
   */
  function workspaceCaches(names) {
    return names.filter((name) => name === DATA_CACHE || name === META_CACHE);
  }

  root.DRCachePolicy = Object.freeze({
    CACHED_AT_HEADER,
    DATA_CACHE,
    DATA_PATHS,
    META_CACHE,
    SHELL_PREFIX,
    decideStrategy,
    isCacheableData,
    isServerUnreachable,
    shellCacheName,
    staleCaches,
    workspaceCaches,
  });
})(globalThis);
