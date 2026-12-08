import path from "node:path";
import { test } from "@playwright/test";
import { SCENARIOS, pendingCard, playToApproval, rejectWaiting, rejectWaitingExcept } from "./helpers";

// The pictures in the README. They are retaken by hand (`npm run screenshots`), never by CI. The last one
// needs a short waiting queue, so this test first rejects every other waiting request: run it against a
// demo database only.
test.skip(!process.env.SCREENSHOTS, "set SCREENSHOTS=1 to retake the README pictures");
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
