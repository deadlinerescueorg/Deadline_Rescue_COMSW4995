/**
 * The focus timer, end to end, in the "missed" demo workspace.
 *
 * Start a session that waits for a check-in, let Playwright's clock run it,
 * pause, reload (the timer survives from localStorage, still paused),
 * resume past the planned length, then check in with one tap. The check-in
 * goes through the ordinary endpoint and carries the real minutes
 * (`actual_minutes`) beside the capped progress it logs.
 *
 * The browser clock is installed (not frozen) at the suite's instant so
 * `fastForward` can move it; the demo server stays at that instant, when
 * the session has already ended.
 */
import { expect, test } from "@playwright/test";
import { E2E_NOW } from "./clock.js";

const LATEST = "/api/scheduling/versions/latest-approved";

test.beforeEach(async ({ page }) => {
  await page.clock.install({ time: new Date(E2E_NOW) });
});

test("focus timer: pause, reload, run over and check in", async ({ page }) => {
  await page.goto("/?demo=missed");
  const prompt = page.getByRole("region", { name: "How did it go?" });
  await expect(prompt).toBeVisible();
  const before = (await (await page.request.get(LATEST)).json()).plan.checkins
    .length;

  // 1. Start the first waiting session: a calm full-screen view opens.
  await prompt
    .getByRole("button", { name: /^Start session/ })
    .first()
    .click();
  const focus = page.getByRole("dialog");
  const clock = focus.getByRole("timer");
  await expect(clock).toHaveText(/^0:0\d$/);
  await expect(
    focus.getByRole("checkbox", { name: /Soft chime/ }),
  ).not.toBeChecked();

  // 2. Twenty minutes in, pause; paused time does not count.
  await page.clock.fastForward("20:00");
  await expect(clock).toHaveText(/^20:\d\d$/);
  await focus.getByRole("button", { name: "Pause" }).click();
  await page.clock.fastForward("10:00");
  await expect(clock).toHaveText(/^20:\d\d$/);

  // 3. A reload brings the same paused timer back.
  await page.reload();
  const restored = page.getByRole("dialog");
  await expect(restored.getByRole("button", { name: "Resume" })).toBeVisible();
  await expect(restored.getByRole("timer")).toHaveText(/^20:\d\d$/);

  // 4. Resume and keep going: 85 minutes of focus in all.
  await restored.getByRole("button", { name: "Resume" }).click();
  await page.clock.fastForward("01:05:00");
  await expect(restored.getByRole("timer")).toHaveText(/^1:25:\d\d$/);
  await restored.getByRole("button", { name: "I’m done" }).click();

  // 5. One tap checks in; the real minutes travel with it.
  await expect(
    restored.getByRole("heading", {
      name: "You focused for 1 hour 25 minutes.",
    }),
  ).toBeVisible();
  const saved = page.waitForResponse(
    (r) => r.url().includes("/checkins") && r.request().method() === "POST",
  );
  await restored.getByRole("button", { name: "Done", exact: true }).click();
  const receipt = await (await saved).json();
  expect(receipt.outcome).toBe("done");
  expect(receipt.actual_minutes).toBe(85);
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(
    page.getByText(/You focused for 1 hour 25 minutes\./),
  ).toBeVisible();

  // Stored once, server-side, with the real minutes kept apart.
  const latest = (await (await page.request.get(LATEST)).json()).plan;
  expect(latest.checkins).toHaveLength(before + 1);
  const stored = latest.checkins.find(
    (c) => c.session_id === receipt.session_id,
  );
  expect(stored.actual_minutes).toBe(85);
  expect(stored.logged_minutes).toBe(receipt.logged_minutes);

  // The timer is gone: a reload does not reopen it.
  await page.reload();
  await expect(prompt).toBeVisible();
  await expect(page.getByRole("dialog")).toHaveCount(0);
});
