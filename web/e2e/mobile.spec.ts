import { expect, test } from "@playwright/test";
import {
  PENDING_TEXT,
  SCENARIOS,
  expectWaitingForHuman,
  fitsTheWidth,
  playToApproval,
  rejectWaiting,
} from "./helpers";

// A phone: the layout for narrow screens has CSS rules but is only ever seen here.
test.use({ viewport: { width: 390, height: 844 } });

test("the picker and a chat with a waiting refund fit a 390 px screen", async ({
  page,
  request,
}) => {
  await page.goto("/");
  await expect(page.getByRole("button", { name: SCENARIOS.refund.title })).toBeVisible();
  expect(await fitsTheWidth(page), "the picker scrolls sideways").toBe(true);

  const id = await playToApproval(page);
  try {
    await expect(page.getByText(PENDING_TEXT)).toBeVisible();
    await expectWaitingForHuman(page);
    await expect(page.getByRole("region", { name: "Sua reserva" })).toBeVisible();
    expect(await fitsTheWidth(page), "the chat scrolls sideways").toBe(true);
  } finally {
    await rejectWaiting(request, id);
  }
});
