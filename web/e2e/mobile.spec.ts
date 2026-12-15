import { expect, test } from "@playwright/test";
import {
  APPROVE_NAME,
  DECISION_TEXT,
  PAID_TEXT,
  SCENARIOS,
  decideInChat,
  expectLineOffered,
  expectPaidOnce,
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
    await expect(page.getByText(DECISION_TEXT)).toBeVisible();
    await expectWaitingForHuman(page);
    await expect(page.getByRole("region", { name: "Sua reserva" })).toBeVisible();
    expect(await fitsTheWidth(page), "the chat scrolls sideways").toBe(true);
  } finally {
    await rejectWaiting(request, id);
  }
});

test("the decision buttons can be reached and used on a phone", async ({ page, request }) => {
  const id = await playToApproval(page);
  try {
    const approve = page.getByRole("button", { name: APPROVE_NAME, exact: true });
    const refuse = page.getByRole("button", { name: "Recusar", exact: true });
    await approve.scrollIntoViewIfNeeded();
    await expect(approve).toBeInViewport({ ratio: 1 });
    await expect(refuse).toBeInViewport({ ratio: 1 });
    expect(await fitsTheWidth(page), "the decision card scrolls sideways").toBe(true);

    await decideInChat(page, "approve");

    await expect(page.getByRole("log").getByText(PAID_TEXT)).toBeVisible();
    await expect(page.getByText(DECISION_TEXT)).toBeHidden();
    await expectLineOffered(page, SCENARIOS.refund.lines[1]);
    expect(await fitsTheWidth(page), "the chat scrolls sideways after the decision").toBe(true);
    await expectPaidOnce(request, id);
  } finally {
    await rejectWaiting(request, id);
  }
});
