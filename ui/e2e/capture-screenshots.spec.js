/**
 * Captures the README screenshots from the seeded demo workspaces.
 *
 * This is not a test of the product, so the normal E2E run skips it (see
 * `testIgnore` in `playwright.config.js`). Capture again, after a UI change,
 * with:
 *
 *     cd ui
 *     CAPTURE_SCREENSHOTS=1 E2E_PORT=8461 npx playwright test e2e/capture-screenshots.spec.js
 *     ../scripts/optimize-screenshots.sh   # raw files -> docs/screenshots/*.png
 *
 * Only the demo seed's own data appears (no personal data), at the suite's
 * frozen clock and time zone, so every capture shows the same screens. The raw
 * images go to `E2E_SHOTS_DIR` (default `/tmp/deadline-rescue-shots`); the
 * script above shrinks them into `docs/screenshots/`.
 */
import { mkdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test } from "@playwright/test";
import { E2E_NOW } from "./clock.js";
import { seedFile } from "./inputs.js";

const OUT = process.env.E2E_SHOTS_DIR ?? "/tmp/deadline-rescue-shots";
mkdirSync(OUT, { recursive: true });

const DESKTOP = { width: 1440, height: 900 };
const PHONE = { width: 390, height: 844 };

test.use({ viewport: DESKTOP, colorScheme: "light" });

/** Keep the automatic weekly greeting from covering the screen. */
function skipGreeting(page) {
  return page.addInitScript(() =>
    localStorage.setItem("deadline-rescue:recap-dismissed-week", "2026-12-07"),
  );
}

/** Save the viewport as `<name>.png` after letting animations settle. */
async function shot(page, name) {
  await page.waitForTimeout(600);
  await page.screenshot({ path: join(OUT, `${name}.png`) });
}

/** Scroll so `locator` sits `offset` pixels below the top of the viewport. */
async function scrollNear(locator, offset) {
  await locator.evaluate((element, gap) => {
    const top = element.getBoundingClientRect().top + window.scrollY;
    window.scrollTo(0, Math.max(0, top - gap));
  }, offset);
}

/** Open the page on a demo workspace with the clock held at the demo time. */
async function open(page, workspace) {
  await page.clock.install({ time: new Date(E2E_NOW) });
  await page.goto(`/?demo=${workspace}`);
}

test.describe.configure({ mode: "serial" });

test("missed workspace: focus timer, recap, what-if, appearance, Spanish", async ({
  page,
  browser,
}) => {
  test.setTimeout(5 * 60_000);

  // Focus timer: a session that has begun, twelve minutes in.
  await skipGreeting(page);
  await open(page, "missed");
  const prompt = page.getByRole("region", { name: "How did it go?" });
  await expect(prompt).toBeVisible();
  await prompt
    .getByRole("button", { name: /^Start session/ })
    .first()
    .click();
  await expect(page.getByRole("timer")).toBeVisible();
  await page.clock.fastForward("12:07");
  await shot(page, "focus-timer");

  // Weekly recap: the card opened from the small "This week" link.
  const recap = await browser.newContext({
    viewport: DESKTOP,
    timezoneId: "America/New_York",
    locale: "en-US",
    colorScheme: "light",
  });
  const recapPage = await recap.newPage();
  await skipGreeting(recapPage);
  await open(recapPage, "missed");
  await expect(
    recapPage.getByRole("button", { name: "This week" }),
  ).toBeVisible();
  await recapPage.getByRole("button", { name: "This week" }).click();
  const card = recapPage.getByRole("region", { name: "Your week" });
  await expect(card).toBeVisible();
  await scrollNear(card, 120);
  await shot(recapPage, "weekly-recap");

  // What-if: preview a rest rule in Settings without saving it.
  await recapPage.getByRole("button", { name: "Settings" }).click();
  await recapPage
    .getByRole("heading", { name: "Rest" })
    .scrollIntoViewIfNeeded();
  await recapPage.getByRole("checkbox", { name: "Sunday" }).check();
  await recapPage
    .getByRole("button", { name: "Preview how this changes my week (rest)" })
    .click();
  const result = recapPage.getByRole("region", { name: "What this would do" });
  await expect(result).toBeVisible();
  await result.scrollIntoViewIfNeeded();
  await shot(recapPage, "what-if");
  await recapPage.getByRole("button", { name: "Never mind" }).click();

  // Appearance: the mode switch and the four palettes.
  await recapPage
    .getByRole("heading", { name: "Appearance" })
    .scrollIntoViewIfNeeded();
  await recapPage
    .getByRole("group", { name: "Colour" })
    .getByText("Purple", { exact: true })
    .click();
  await shot(recapPage, "appearance");
  await recap.close();

  // Spanish: the same workspace in Español, on a 24-hour clock.
  const es = await browser.newContext({
    viewport: DESKTOP,
    timezoneId: "America/New_York",
    locale: "en-US",
    colorScheme: "light",
  });
  const esPage = await es.newPage();
  await skipGreeting(esPage);
  await esPage.addInitScript(() =>
    localStorage.setItem("deadline-rescue:language", "es"),
  );
  await open(esPage, "missed");
  const esPrompt = esPage.getByRole("region", { name: "¿Cómo te fue?" });
  await expect(esPrompt).toBeVisible();
  await scrollNear(esPrompt, 380);
  await shot(esPage, "spanish");
  await es.close();

  // About this plan: miss a session, replan and read why sessions moved. This
  // changes the workspace, so it comes last.
  const about = await browser.newContext({
    viewport: DESKTOP,
    timezoneId: "America/New_York",
    locale: "en-US",
    colorScheme: "light",
  });
  const aboutPage = await about.newPage();
  await skipGreeting(aboutPage);
  await open(aboutPage, "missed");
  const rows = aboutPage.getByRole("region", { name: "How did it go?" });
  await rows
    .getByRole("button", { name: /^Missed/ })
    .first()
    .click();
  await aboutPage
    .getByRole("button", { name: "Fit the rest into my week" })
    .click();
  await expect(
    aboutPage.getByText("Draft ready. Look it over, then approve it."),
  ).toBeVisible();
  const summary = aboutPage.getByText("About this plan").first();
  await summary.click();
  await scrollNear(summary, 140);
  await shot(aboutPage, "about-this-plan");
  await about.close();
});

test("loaded workspace: plan view, dark mode, phone, extension email", async ({
  page,
  browser,
}) => {
  test.setTimeout(5 * 60_000);
  await skipGreeting(page);
  await open(page, "loaded");
  await expect(page.getByText("Your assignments")).toBeVisible();
  await page.getByRole("button", { name: "Make my plan" }).first().click();
  await expect(page.getByText(/Here’s your plan/).first()).toBeVisible();
  await page.getByRole("button", { name: "Approve this plan" }).click();
  await expect(
    page.getByRole("heading", { name: "You’re on track." }),
  ).toBeVisible();

  // The plan view: the calm summary, the next session and the week.
  await page.evaluate(() => window.scrollTo(0, 0));
  await shot(page, "plan");

  // Dark mode on the same approved plan.
  const dark = await browser.newContext({
    viewport: DESKTOP,
    timezoneId: "America/New_York",
    locale: "en-US",
    colorScheme: "dark",
  });
  const darkPage = await dark.newPage();
  await skipGreeting(darkPage);
  await darkPage.addInitScript(() =>
    localStorage.setItem(
      "deadline-rescue:theme",
      JSON.stringify({ mode: "dark", palette: "green" }),
    ),
  );
  await open(darkPage, "loaded");
  await expect(
    darkPage.getByRole("heading", { name: "You’re on track." }),
  ).toBeVisible();
  await shot(darkPage, "dark");
  await dark.close();

  // A phone: the same approved plan at 390 px wide.
  const phone = await browser.newContext({
    viewport: PHONE,
    deviceScaleFactor: 2,
    isMobile: true,
    hasTouch: true,
    timezoneId: "America/New_York",
    locale: "en-US",
    colorScheme: "light",
  });
  const phonePage = await phone.newPage();
  await skipGreeting(phonePage);
  await open(phonePage, "loaded");
  await expect(
    phonePage.getByRole("heading", { name: "You’re on track." }),
  ).toBeVisible();
  await shot(phonePage, "phone");
  await phone.close();

  // A workload that cannot fit: the best plan, and the email asking for time.
  await page.getByRole("button", { name: "Add more" }).click();
  await page
    .getByLabel("Paste assignment instructions")
    .fill(readFileSync(seedFile("overload.txt"), "utf8"));
  await page.getByRole("button", { name: "Find assignments" }).click();
  await page.getByRole("button", { name: "Save 1 assignment" }).click();
  await page
    .getByRole("button", { name: /^(Make my plan|Make a new draft)$/ })
    .first()
    .click();
  await page.getByRole("button", { name: "Make the best plan anyway" }).click();
  await expect(
    page.getByRole("heading", { name: "Here’s the best plan that fits." }),
  ).toBeVisible();
  await page
    .locator("ul.assignments")
    .getByRole("button", { name: "Draft an email asking for more time" })
    .first()
    .click();
  const dialog = page.getByRole("dialog", { name: "Ask for more time" });
  await expect(dialog).toBeVisible();
  // Behind the dialog, show the best-plan summary rather than the list.
  await page.evaluate(() => window.scrollTo(0, 0));
  await shot(page, "triage-email");
});
