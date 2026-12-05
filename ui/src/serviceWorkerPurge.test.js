// @vitest-environment node
/**
 * Runs the real `public/sw.js` against an in-memory Cache API and checks that
 * the stored workspace data is purged on a successful workspace delete, on a
 * "clear-data" message and when the workspace scope changes, but not by a
 * failed delete or an unchanged scope.
 */
import { readFileSync } from "node:fs";
import { join } from "node:path";
import vm from "node:vm";
import { describe, expect, it } from "vitest";

const root = join(import.meta.dirname, "..", "public");
const policySource = readFileSync(join(root, "sw-policy.js"), "utf8");
const workerSource = readFileSync(join(root, "sw.js"), "utf8");

const ORIGIN = "https://app.example";

/** A minimal in-memory `caches` (string keys only). */
function fakeCaches() {
  const stores = new Map();
  const open = async (name) => {
    if (!stores.has(name)) stores.set(name, new Map());
    const store = stores.get(name);
    return {
      put: async (key, value) => void store.set(String(key), value),
      // A real cache hands out a fresh, readable copy on every match.
      match: async (key) => store.get(String(key))?.clone(),
      addAll: async () => {},
      keys: async () => [...store.keys()],
    };
  };
  return {
    stores,
    open,
    keys: async () => [...stores.keys()],
    delete: async (name) => stores.delete(name),
  };
}

/** Load the worker with fakes and return its listeners and caches. */
function loadWorker(fetchImpl) {
  const listeners = {};
  const caches = fakeCaches();
  const scope = {
    caches,
    fetch: fetchImpl,
    Request,
    Response,
    Headers,
    URL,
    location: { origin: ORIGIN },
    clients: { claim: async () => {} },
    skipWaiting: async () => {},
    addEventListener: (type, fn) => {
      listeners[type] = fn;
    },
    importScripts: () => {},
  };
  scope.self = scope;
  vm.createContext(scope);
  vm.runInContext(policySource, scope);
  scope.DR_BUILD = { version: "v1", assets: [] };
  vm.runInContext(workerSource.replace(/^importScripts\(.*\);$/m, ""), scope);
  return { listeners, caches };
}

/** Deliver a message and wait for the work it registered. */
async function post(listeners, data) {
  const pending = [];
  listeners.message({
    data,
    origin: ORIGIN,
    waitUntil: (p) => pending.push(p),
  });
  await Promise.all(pending);
}

/** Deliver a fetch event and return the response and its extra work. */
async function request(listeners, url, method) {
  const pending = [];
  let response;
  listeners.fetch({
    request: {
      url,
      method,
      mode: "cors",
      headers: new Headers(),
    },
    respondWith: (p) => {
      response = p;
    },
    waitUntil: (p) => pending.push(p),
  });
  const result = await response;
  await Promise.all(pending);
  return result;
}

const WORKSPACE = `${ORIGIN}/api/intake/workspace`;

async function seed(caches) {
  const data = await caches.open("dr-data-v1");
  await data.put(WORKSPACE, new Response("{}"));
}

const hasData = (caches) => caches.stores.has("dr-data-v1");

describe("stored workspace data is purged", () => {
  it("stores the workspace response when online", async () => {
    const { listeners, caches } = loadWorker(
      async () =>
        new Response('{"tasks":[]}', {
          headers: { "Content-Type": "application/json" },
        }),
    );
    await request(listeners, WORKSPACE, "GET");
    const kept = await (await caches.open("dr-data-v1")).match(WORKSPACE);
    expect(kept.headers.get("X-DR-Cached-At")).toBeTruthy();
  });

  it("when the workspace delete succeeds", async () => {
    const { listeners, caches } = loadWorker(
      async () => new Response(null, { status: 204 }),
    );
    await seed(caches);
    await request(listeners, WORKSPACE, "DELETE");
    expect(hasData(caches)).toBe(false);
  });

  it("not when the workspace delete fails", async () => {
    const { listeners, caches } = loadWorker(
      async () => new Response("no", { status: 500 }),
    );
    await seed(caches);
    await request(listeners, WORKSPACE, "DELETE");
    expect(hasData(caches)).toBe(true);
  });

  it("not for a message from another origin", async () => {
    const { listeners, caches } = loadWorker(async () => new Response());
    await seed(caches);
    const pending = [];
    listeners.message({
      data: { type: "clear-data" },
      origin: "https://evil.example",
      waitUntil: (p) => pending.push(p),
    });
    await Promise.all(pending);
    expect(hasData(caches)).toBe(true);
  });

  it("on a clear-data message", async () => {
    const { listeners, caches } = loadWorker(async () => new Response());
    await seed(caches);
    await post(listeners, { type: "clear-data" });
    expect(hasData(caches)).toBe(false);
  });

  it("when the workspace scope changes, but not when it stays", async () => {
    const { listeners, caches } = loadWorker(async () => new Response());
    await post(listeners, { type: "workspace-scope", id: "one" });
    await seed(caches);
    await post(listeners, { type: "workspace-scope", id: "one" });
    expect(hasData(caches)).toBe(true);
    await post(listeners, { type: "workspace-scope", id: "two" });
    expect(hasData(caches)).toBe(false);
  });
});
