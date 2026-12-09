import path from "node:path";
import { test } from "@playwright/test";
import { SCENARIOS, pendingCard, playToApproval, rejectWaiting, rejectWaitingExcept } from "./helpers";

// The pictures in the README. They are retaken by hand (`npm run screenshots`, its own Playwright project),
// never by CI. The last one needs a short waiting queue, so this test first rejects every other waiting
// request: run it against a demo database only.
test.use({ viewport: { width: 1280, height: 800 } });

const IMAGES = path.join(__dirname, "..", "..", "docs", "images");

test("README pictures", async ({ page, request }) => {
  await page.goto("/");
  await page.getByRole("button", { name: SCENARIOS.shortDelay.title }).waitFor();
  await page.evaluate(() => document.fonts.ready);
  await page.screenshot({ path: path.join(IMAGES, "picker.png") });

  const id = await playToApproval(page);
  try {
    await page.evaluate(() => document.fonts.ready);
    await page.screenshot({ path: path.join(IMAGES, "chat-pending.png") });

    // The Bastidores panel on its own, with the window tall enough for the whole column (it scrolls inside
    // itself when the window is short).
    await page.setViewportSize({ width: 1280, height: 1500 });
    const panel = page.getByRole("region", { name: "Bastidores" });
    await panel.locator('[data-node="human_approval"][data-state="waiting"]').waitFor();
    await panel.screenshot({ path: path.join(IMAGES, "backstage.png") });
    await page.setViewportSize({ width: 1280, height: 800 });

    await rejectWaitingExcept(request, id);
    const approvals = await page.context().newPage();
    await approvals.goto("/approvals");
    await pendingCard(approvals, id).waitFor();
    await approvals.evaluate(() => document.fonts.ready);
    await approvals.screenshot({ path: path.join(IMAGES, "approvals.png"), fullPage: true });
  } finally {
    await rejectWaiting(request, id);
  }
});
