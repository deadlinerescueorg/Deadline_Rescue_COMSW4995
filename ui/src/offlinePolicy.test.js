// @vitest-environment node
/** Unit tests for the service worker's pure cache-strategy decisions. */
import { describe, expect, it } from "vitest";
import "../public/sw-policy.js";

const policy = globalThis.DRCachePolicy;
const ORIGIN = "https://app.example";

/** Decide for a request on the app's own origin unless told otherwise. */
function decide(path, extra = {}) {
  return policy.decideStrategy({
    url: `${ORIGIN}${path}`,
    origin: ORIGIN,
    ...extra,
  });
}

describe("decideStrategy", () => {
  it.each([
    "/api/intake/workspace",
    "/api/scheduling/versions/latest-approved",
    "/api/scheduling/constraints",
    "/api/scheduling/pace",
  ])("reads %s network-first so today and the plan work offline", (path) => {
    expect(decide(path)).toBe("network-first-data");
  });

  it("ignores a query string when matching plan data", () => {
    expect(decide("/api/scheduling/pace?x=1")).toBe("network-first-data");
  });

  it.each(["POST", "PUT", "PATCH", "DELETE", "post"])(
    "never touches a %s write",
    (method) => {
      expect(decide("/api/intake/confirm", { method })).toBe("bypass");
      expect(decide("/api/intake/tasks/1", { method })).toBe("bypass");
    },
  );

  it("purges stored data when the workspace delete goes through", () => {
    expect(decide("/api/intake/workspace", { method: "DELETE" })).toBe(
      "purge-on-delete",
    );
  });

  it.each([
    "/api/scheduling/feed",
    "/api/scheduling/versions/abc/calendar.ics",
    "/api/agent/history",
    "/api/agent/chat",
    "/api/intake/documents",
    "/api/intake/search",
    "/api/intake/unknown",
  ])("never caches %s", (path) => {
    expect(decide(path)).toBe("bypass");
  });

  it("never caches a request carrying model headers", () => {
    const headers = { "X-Model-Key": "secret", "x-model-name": "m" };
    expect(decide("/api/scheduling/pace", { headers })).toBe("bypass");
    expect(
      decide("/api/scheduling/pace", {
        headers: new Headers({ "X-Model-Provider": "p" }),
      }),
    ).toBe("bypass");
  });

  it("never caches a request carrying credentials", () => {
    expect(
      decide("/api/scheduling/pace", {
        headers: { Authorization: "Bearer x" },
      }),
    ).toBe("bypass");
  });

  it("leaves other origins alone", () => {
    expect(
      policy.decideStrategy({
        url: "https://elsewhere.example/api/scheduling/pace",
        origin: ORIGIN,
      }),
    ).toBe("bypass");
  });

  it("treats page loads as navigations", () => {
    expect(decide("/", { mode: "navigate" })).toBe("navigation");
    expect(decide("/anything", { mode: "navigate" })).toBe("navigation");
    expect(decide("/index.html")).toBe("navigation");
  });

  it("serves built files and icons from the shell cache", () => {
    expect(decide("/assets/index-abc123.js")).toBe("static");
    expect(decide("/icons/icon-192.png")).toBe("static");
    expect(decide("/manifest.webmanifest")).toBe("static");
    expect(decide("/manifest.es.webmanifest")).toBe("static");
    expect(decide("/theme-init.js")).toBe("static");
  });

  it("does not handle the worker's own files or unknown paths", () => {
    expect(decide("/sw.js")).toBe("bypass");
    expect(decide("/sw-manifest.js")).toBe("bypass");
    expect(decide("/somewhere/else.json")).toBe("bypass");
  });

  it("bypasses a URL it cannot parse", () => {
    expect(policy.decideStrategy({ url: "not a url", origin: ORIGIN })).toBe(
      "bypass",
    );
  });
});

describe("cache housekeeping", () => {
  it("deletes only the shell caches of other builds", () => {
    const names = [
      "dr-shell-old",
      "dr-shell-new",
      "dr-data-v1",
      "dr-meta-v1",
      "other-app",
    ];
    expect(policy.staleCaches(names, "new")).toEqual(["dr-shell-old"]);
  });

  it("names a build's cache by its version", () => {
    expect(policy.shellCacheName("abc")).toBe("dr-shell-abc");
  });

  it("clears the data and meta caches but not the shell", () => {
    const names = ["dr-shell-new", "dr-data-v1", "dr-meta-v1"];
    expect(policy.workspaceCaches(names)).toEqual(["dr-data-v1", "dr-meta-v1"]);
  });

  it("keeps only successful JSON answers", () => {
    expect(policy.isCacheableData(200, "application/json")).toBe(true);
    expect(policy.isCacheableData(200, "application/json; charset=utf-8")).toBe(
      true,
    );
    expect(policy.isCacheableData(200, "text/html")).toBe(false);
    expect(policy.isCacheableData(404, "application/json")).toBe(false);
    expect(policy.isCacheableData(200, null)).toBe(false);
  });

  it("falls back to the stored copy only when the server is unreachable", () => {
    expect(policy.isServerUnreachable(503)).toBe(true);
    expect(policy.isServerUnreachable(404)).toBe(false);
    expect(policy.isServerUnreachable(500)).toBe(false);
  });
});
