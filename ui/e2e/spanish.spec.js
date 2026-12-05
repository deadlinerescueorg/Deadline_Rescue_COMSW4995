/**
 * The Spanish interface, end to end, in the "missed" demo workspace.
 *
 * A student with an English browser opens Settings → Language and picks
 * Español: the Settings panel and the plan view switch at once, times move to
 * a 24-hour clock, every API request now asks the server for Spanish, and the
 * choice survives a reload (public/theme-init.js sets <html lang>, the page
 * title and the manifest before first paint). Choosing English again, or
 * "Match my browser", brings the page back. Expected Spanish text comes from
 * the catalogs themselves, so a reworded string does not break this spec.
 */
import { expect, test } from "@playwright/test";
import { freezeBrowserClock } from "./clock.js";
import { seedFile } from "./inputs.js";
import addAssignments from "../src/i18n/es/addAssignments.js";
import appearance from "../src/i18n/es/appearance.js";
import app from "../src/i18n/es/app.js";
import common from "../src/i18n/es/common.js";
import settings from "../src/i18n/es/settings.js";
import studyLimits from "../src/i18n/es/studyLimits.js";
import weeklySchedule from "../src/i18n/es/weeklySchedule.js";

test.use({ locale: "en-US" });

test.beforeEach(async ({ page }) => {
  await freezeBrowserClock(page);
  // Skip the automatic weekly greeting so it never covers the plan.
  await page.addInitScript(() =>
    localStorage.setItem("deadline-rescue:recap-dismissed-week", "2026-12-07"),
  );
});

test("switching to Spanish translates Settings and the plan view, and sticks", async ({
  page,
}) => {
  /** Language header of every API request the page makes. */
  const sent = new Set();
  page.on("request", (request) => {
    if (request.url().includes("/api/")) {
      sent.add(request.headers()["x-chat-language"]);
    }
  });

  await page.goto("/?demo=missed");
  await expect(page.locator("html")).toHaveAttribute("lang", "en");
  await expect(
    page.getByRole("heading", { name: "Weekly schedule" }),
  ).toBeVisible();
  expect([...sent]).toEqual(["en-US"]);

  // Pick Español in Settings: the panel itself switches at once.
  await page.getByRole("button", { name: "Settings" }).click();
  await page.getByRole("dialog", { name: "Settings" }).waitFor();
  await page.getByRole("radio", { name: "Español" }).check();
  const panel = page.getByRole("dialog", { name: settings["settings.title"] });
  await expect(panel).toBeVisible();
  await expect(
    panel.getByRole("heading", { name: appearance["appearance.title"] }),
  ).toBeVisible();
  await expect(
    panel.getByRole("heading", { name: settings["settings.language.title"] }),
  ).toBeVisible();
  await expect(
    panel.getByRole("heading", { name: studyLimits["studyLimits.title"] }),
  ).toBeVisible();
  await expect(
    panel.getByRole("heading", { name: "Study limits" }),
  ).toHaveCount(0);
  await expect(page.locator("html")).toHaveAttribute("lang", "es");
  await expect(page).toHaveTitle(common["common.pageTitle"]);
  await expect(page.locator('link[rel="manifest"]')).toHaveAttribute(
    "href",
    "/manifest.es.webmanifest",
  );

  // Close it: the plan view is Spanish too, on a 24-hour clock.
  await panel.getByRole("button", { name: common["common.close"] }).click();
  await expect(
    page.getByRole("button", { name: app["app.settings"] }),
  ).toBeVisible();
  const schedule = page.getByRole("heading", {
    name: weeklySchedule["weeklySchedule.title"],
  });
  await expect(schedule).toBeVisible();
  await expect(page.getByRole("button", { name: /^Tu plan/ })).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "Weekly schedule" }),
  ).toHaveCount(0);
  // Session times read "09:00–10:00", never "9:00–10:00 AM". (Text copied
  // from an uploaded document, such as a due date in a task's excerpt, is
  // the student's own and stays as written.)
  const body = page.locator("body");
  await expect(body).toContainText(/\d{2}:\d{2}–\d{2}:\d{2}/);
  await expect(body).not.toContainText(
    /\d{1,2}:\d{2}[–-]\d{1,2}:\d{2}\s?[AP]M/,
  );

  // The next requests ask the server for Spanish; the choice is remembered.
  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("lang", "es");
  await expect(
    page.getByRole("heading", { name: weeklySchedule["weeklySchedule.title"] }),
  ).toBeVisible();
  expect(sent.has("es")).toBe(true);

  // The server writes its own text in the requested language too.
  const zone = await page.evaluate(
    () => Intl.DateTimeFormat().resolvedOptions().timeZone,
  );
  const recapMessage = async (language) => {
    const response = await page.request.get(
      `/api/scheduling/recap?tz=${encodeURIComponent(zone)}`,
      { headers: { "X-Chat-Language": language } },
    );
    return (await response.json()).message;
  };
  const spanish = await recapMessage("es");
  expect(spanish).toBeTruthy();
  expect(spanish).not.toBe(await recapMessage("en"));

  // "Usar el de mi navegador" returns to the English browser's language.
  await page.getByRole("button", { name: app["app.settings"] }).click();
  await page
    .getByRole("radio", { name: settings["settings.language.auto"] })
    .check();
  await expect(page.locator("html")).toHaveAttribute("lang", "en");
  await expect(page.getByRole("dialog", { name: "Settings" })).toBeVisible();
});

test("the review notes under 'Check details' are Spanish in Spanish mode", async ({
  page,
}) => {
  await page.addInitScript(() =>
    localStorage.setItem("deadline-rescue:language", "es"),
  );
  // Reading a file saves nothing, so the shared workspace is left as it was.
  await page.goto("/?demo=missed");
  await expect(page.locator("html")).toHaveAttribute("lang", "es");
  await page.getByRole("button", { name: app["app.addMore"] }).click();
  await page
    .getByLabel(addAssignments["addAssignments.fileLabel"])
    .setInputFiles(seedFile("syllabus.pdf"));
  await page
    .getByRole("button", { name: addAssignments["addAssignments.submit"] })
    .click();
  // The syllabus gives its deadlines in ET; the note says they were converted.
  await expect(
    page
      .getByText(
        "Convertida de ET a America/New_York. Verifica la fecha límite.",
      )
      .first(),
  ).toBeVisible();
  await expect(page.locator("body")).not.toContainText("Converted from");
  await expect(page.locator("body")).not.toContainText("Verify the deadline");
});
