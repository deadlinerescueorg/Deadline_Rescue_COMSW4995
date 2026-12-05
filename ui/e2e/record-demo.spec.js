/**
 * Records the silent screen video of the core demo path (docs/demo.md).
 *
 * This is not a test of the product: it drives the same flows as the real
 * specs at a calm pace, with short pauses and a visible cursor, so a viewer
 * can follow without sound. It is skipped by the normal E2E run (see
 * `testIgnore` in `playwright.config.js`) so CI time does not grow. Record it
 * again with:
 *
 *     cd ui
 *     RECORD_DEMO=1 E2E_PORT=8461 npx playwright test e2e/record-demo.spec.js
 *
 * The seeded server, the frozen demo clock and the time zone are the same as
 * the E2E suite's, so every run films the same screens. The video is saved
 * outside the repository (default `/tmp/deadline-rescue-demo.webm`; set
 * `DEMO_VIDEO` to change it). To also make an mp4:
 *
 *     ffmpeg -i /tmp/deadline-rescue-demo.webm -c:v libx264 -pix_fmt yuv420p \
 *       -movflags +faststart /tmp/deadline-rescue-demo.mp4
 *
 * Order, about three minutes: a plan from an empty workspace, recovery from a
 * missed session, a workload that cannot fit with the extension email, the
 * what-if preview, then a dark palette and the Spanish interface.
 */
import { readFileSync } from "node:fs";
import { expect, test } from "@playwright/test";
import { E2E_NOW } from "./clock.js";
import { seedFile } from "./inputs.js";

const SIZE = { width: 1280, height: 800 };
const OUTPUT = process.env.DEMO_VIDEO ?? "/tmp/deadline-rescue-demo.webm";

test.use({
  viewport: SIZE,
  video: { mode: "on", size: SIZE },
});

/** A small ring that follows the pointer, so a viewer sees where we click. */
function showCursor() {
  const ring = document.createElement("div");
  ring.setAttribute("aria-hidden", "true");
  ring.style.cssText =
    "position:fixed;z-index:2147483647;width:22px;height:22px;margin:-11px 0 0 -11px;" +
    "border:3px solid #e8590c;border-radius:50%;background:rgba(232,89,12,.18);" +
    "pointer-events:none;left:-40px;top:-40px;transition:left .05s,top .05s";
  window.addEventListener("DOMContentLoaded", () => document.body.append(ring));
  window.addEventListener(
    "mousemove",
    (event) => {
      ring.style.left = `${event.clientX}px`;
      ring.style.top = `${event.clientY}px`;
    },
    true,
  );
}

test("record the demo", async ({ page }) => {
  test.setTimeout(15 * 60_000);
  await page.clock.install({ time: new Date(E2E_NOW) });
  await page.addInitScript(showCursor);
  // The weekly card has its own beat below; keep it from covering the plan.
  await page.addInitScript(() =>
    localStorage.setItem("deadline-rescue:recap-dismissed-week", "2026-12-07"),
  );

  /** Hold still so the viewer can read. */
  const pause = (seconds = 2) => page.waitForTimeout(seconds * 1000);

  /** Glide the pointer to an element, pause briefly, then click it. */
  async function tap(locator, { after = 1.5 } = {}) {
    await locator.scrollIntoViewIfNeeded();
    const box = await locator.boundingBox();
    if (box) {
      await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2, {
        steps: 25,
      });
      await pause(0.4);
    }
    await locator.click();
    await pause(after);
  }

  const button = (name, options) =>
    page.getByRole("button", { name, ...options });

  // 1. An empty workspace to an approved plan.
  await page.goto("/?demo=fresh");
  await expect(
    page.getByRole("heading", { name: "Let’s get you a plan." }),
  ).toBeVisible();
  await pause(3);

  await page
    .getByLabel("Calendar file (.ics)")
    .setInputFiles(seedFile("busy-calendar.ics"));
  await pause(1);
  await tap(button("Add calendar"));
  await expect(page.getByText(/Added busy-calendar\.ics/)).toBeVisible();
  await pause(2);

  await page
    .getByLabel("Syllabus or assignment PDF")
    .setInputFiles(seedFile("syllabus.pdf"));
  await pause(1);
  await tap(button("Find assignments"), { after: 3 });
  await expect(
    page.getByRole("heading", { name: "Check details" }),
  ).toBeVisible();
  await tap(page.getByText("See where this came from").first(), { after: 3 });
  await tap(button("Save 4 assignments"), { after: 3 });

  await tap(button("Make my plan").first(), { after: 4 });
  await expect(page.getByText(/Here’s your plan/)).toBeVisible();
  await pause(3);
  await page
    .getByRole("heading", { name: "Weekly schedule" })
    .scrollIntoViewIfNeeded();
  await pause(4);
  await tap(button("Approve this plan"), { after: 4 });
  await expect(page.getByText(/Plan approved/)).toBeVisible();
  await pause(2);

  // 2. A session was missed.
  await page.goto("/?demo=missed");
  await expect(
    page.getByRole("heading", { name: "Your plan needs a quick refresh." }),
  ).toBeVisible();
  await pause(4);
  const prompt = page.getByRole("region", { name: "How did it go?" });
  await tap(prompt.getByRole("button", { name: /^Start session/ }).first(), {
    after: 3,
  });
  await page.clock.fastForward("25:00");
  await pause(3);
  await tap(
    page.getByRole("dialog").getByRole("button", { name: "I’m done" }),
    {
      after: 3,
    },
  );
  await tap(
    page.getByRole("dialog").getByRole("button", { name: "Done", exact: true }),
    { after: 2 },
  );
  await tap(prompt.getByRole("button", { name: /^Missed/ }).first(), {
    after: 3,
  });
  await tap(button("Fit the rest into my week"), { after: 4 });
  await expect(
    page.getByText("Draft ready. Look it over, then approve it."),
  ).toBeVisible();
  await tap(page.getByText("About this plan").first(), { after: 5 });
  await tap(button("Approve this plan"), { after: 3 });
  await tap(button("This week"), { after: 5 });
  await tap(
    page.getByRole("region", { name: "Your week" }).getByRole("button", {
      name: "Dismiss",
    }),
  );

  // 3. A workload that cannot fit, and the email asking for more time.
  await page.goto("/?demo=loaded");
  await expect(page.getByText("Your assignments")).toBeVisible();
  await pause(2);
  await tap(button("Add more"));
  await page
    .getByLabel("Paste assignment instructions")
    .fill(readFileSync(seedFile("overload.txt"), "utf8"));
  await pause(2);
  await tap(button("Find assignments"), { after: 3 });
  await tap(button("Save 1 assignment"), { after: 2 });
  await tap(button("Make my plan").first(), { after: 4 });
  await expect(
    page.getByRole("heading", {
      name: "This stretch is tight, but there are options.",
    }),
  ).toBeVisible();
  await pause(4);
  // The picker already starts on the Take-Home Exam, the assignment the
  // plan cannot fit.
  await expect(
    page.getByLabel("Which assignment?").locator("option:checked"),
  ).toHaveText("Take-Home Exam");
  await pause(1.5);
  await tap(button("Draft an email asking for more time"), { after: 7 });
  await page.keyboard.press("Escape");
  await pause(1);
  await tap(button(/Allow up to 6 h a day/), { after: 5 });
  await expect(page.getByText(/Here’s your plan/)).toBeVisible();

  // 4. "What if" in the workspace with an approved plan.
  await page.goto("/?demo=missed");
  await expect(page.getByText("Problem Set 3").first()).toBeVisible();
  await pause(2);
  await tap(button("Settings"));
  await page.getByRole("heading", { name: "Rest" }).scrollIntoViewIfNeeded();
  await tap(page.getByRole("checkbox", { name: "Sunday" }), { after: 2 });
  await tap(button("Preview how this changes my week (rest)"), { after: 6 });
  await tap(button("Never mind"), { after: 2 });
  await page.keyboard.press("Escape");
  await pause(1);

  // 5. A dark palette and the Spanish interface.
  await tap(button("Settings"));
  const settings = page.getByRole("dialog", { name: "Settings" });
  await tap(settings.getByText("Dark", { exact: true }), { after: 2 });
  await tap(settings.getByText("Purple", { exact: true }), { after: 3 });
  await tap(settings.getByRole("radio", { name: "Español" }), { after: 4 });
  await page.keyboard.press("Escape");
  await pause(5);

  const video = page.video();
  await page.close();
  await video?.saveAs(OUTPUT);
});
