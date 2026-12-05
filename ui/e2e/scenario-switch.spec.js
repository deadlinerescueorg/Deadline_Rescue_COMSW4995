/**
 * Moving between the demo's scenario URLs lands in the right workspace.
 *
 * The presenter opens `/?demo=fresh`, `/?demo=loaded` and `/?demo=missed` one
 * after another in a single browser. Each page must be answered with
 * `Cache-Control: no-store` (a cached page would skip the `Set-Cookie` that
 * pins the workspace), the workspace cookie must follow the URL, and both the
 * page's own API calls and what it draws must belong to that workspace, on
 * every visit. Three rounds, each in a different order, so a stale answer
 * from an earlier round would show.
 */
import { expect, test } from "@playwright/test";
import { freezeBrowserClock } from "./clock.js";

const COOKIE = "dr_workspace";
// scripts/demo.py: workspace_token() pads "demo-<name>" to 43 characters.
const TOKEN_LENGTH = 43;
const ROUNDS = [
  ["fresh", "loaded", "missed"],
  ["missed", "fresh", "loaded"],
  ["loaded", "missed", "fresh"],
];

test.beforeEach(async ({ page }) => {
  await freezeBrowserClock(page);
});

/** The ids of the saved assignments, sorted, from a /workspace answer. */
function idsOf(workspace) {
  return workspace.tasks.map((task) => task.id).sort();
}

test("switching between scenario URLs shows the right workspace every time", async ({
  page,
  context,
}) => {
  /** The ids each workspace held on its first visit; they must never change. */
  const seen = {};
  for (const round of ROUNDS) {
    for (const name of round) {
      const [loaded, navigation] = await Promise.all([
        page.waitForResponse(
          (response) =>
            response.url().includes("/api/intake/workspace") &&
            response.request().method() === "GET",
        ),
        page.goto(`/?demo=${name}`),
      ]);

      // The page itself is never cached, so the cookie is set on every visit.
      expect(navigation.headers()["cache-control"]).toBe("no-store");
      const cookie = (await context.cookies()).find((c) => c.name === COOKIE);
      expect(cookie?.value).toBe(`demo-${name}`.padEnd(TOKEN_LENGTH, "x"));

      // What the page loaded is this workspace's, and matches a fresh ask.
      const shown = idsOf(await loaded.json());
      const direct = await page.request.get("/api/intake/workspace");
      expect(idsOf(await direct.json())).toEqual(shown);
      seen[name] ??= shown;
      expect(shown, `${name} changed between visits`).toEqual(seen[name]);

      // And what it drew: priority controls (finished assignments and steps
      // have none, so not one per saved task) that belong to this workspace
      // and nobody else's.
      const drawn = page.locator('[id^="task-"][id$="-priority"]');
      if (shown.length) await expect(drawn.first()).toBeVisible();
      const ids = await drawn.evaluateAll((nodes) =>
        nodes.map((node) => node.id.slice("task-".length, -"-priority".length)),
      );
      for (const id of ids) expect(shown).toContain(id);
    }
  }

  // The three workspaces really are different places.
  const first = Object.values(seen).map((ids) => ids.join());
  expect(new Set(first).size).toBe(first.length);
});
