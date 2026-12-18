import { expect, test } from "@playwright/test";
import { CONVERSATION_POLL_MS } from "../lib/useConversation";
import {
  APPROVE_NAME,
  DECISION_TEXT,
  NOTICE_TEXT,
  PAID_ONCE_TEXT,
  PAID_TEXT,
  REJECTED_TEXT,
  SCENARIOS,
  approvalsLoaded,
  decideInChat,
  decidedRow,
  expectLineOffered,
  expectPaidOnce,
  expectRejectedOnce,
  expectScriptOver,
  expectWaitingForHuman,
  pendingCard,
  playToApproval,
  rejectWaiting,
  requestIdOf,
  say,
  startScenario,
} from "./helpers";

// Acceptance criteria 1 and 2: a visitor plays the passenger in one tab and the approver in another.

// A negative assertion ("still exactly one payment") passes at once unless a late duplicate has had time to
// show up, so the tests wait one poll of the chat plus a margin before asserting it.
const CONVERSATION_SETTLE_MS = CONVERSATION_POLL_MS + 500;

test("the passenger waits, the approver pays, the passenger is told", async ({ page, context }) => {
  const id = await playToApproval(page);
  await expectWaitingForHuman(page);

  const approvals = await context.newPage();
  await approvals.goto("/approvals");
  const card = pendingCard(approvals, id);
  await expect(card).toBeVisible();
  const requestId = await requestIdOf(card);
  await card.getByRole("button", { name: "Aprovar reembolso" }).click();

  // The chat page is not reloaded: its own polling finds the decision and pays.
  await page.bringToFront();
  await expect(page.getByText(DECISION_TEXT)).toBeHidden();
  await expect(page.getByRole("log").getByText(PAID_TEXT)).toBeVisible();
  await expectLineOffered(page, SCENARIOS.refund.lines[1]);

  // The second line comes after the refund: the money is asked for again, and the system refuses (one
  // refund per booking) and gives the deadline, from Art. 29.
  await say(page, SCENARIOS.refund.lines[1]);
  await expect(page.getByRole("log").getByText(PAID_ONCE_TEXT)).toBeVisible();
  await expect(page.getByRole("log").getByText("Resolução 400, art. 29")).toBeVisible();

  // The approver's list says "Pago" only once the chat's poll has paid (it may read "pagamento em andamento" first).
  await approvals.bringToFront();
  await expect(decidedRow(approvals, requestId)).toContainText("Pago em");
});

test("a double click on Aprovar reembolso pays once", async ({ page, context, request }) => {
  const id = await playToApproval(page);

  const approvals = await context.newPage();
  await approvals.goto("/approvals");
  const card = pendingCard(approvals, id);
  await expect(card).toBeVisible();
  const requestId = await requestIdOf(card);
  await card.getByRole("button", { name: "Aprovar reembolso" }).dblclick();

  await page.bringToFront();
  await expect(page.getByRole("log").getByText(PAID_TEXT)).toBeVisible();
  await approvals.bringToFront();
  await expect(decidedRow(approvals, requestId)).toContainText("Pago em");

  await page.bringToFront();
  await page.waitForTimeout(CONVERSATION_SETTLE_MS);
  await expect(page.getByRole("log").getByText(PAID_TEXT)).toHaveCount(1);
  await expectPaidOnce(request, id);
});

test("two approvers deciding at the same moment pay once", async ({ page, context, request }) => {
  const id = await playToApproval(page);

  const first = await context.newPage();
  const second = await context.newPage();
  await Promise.all([first.goto("/approvals"), second.goto("/approvals")]);
  const firstCard = pendingCard(first, id);
  const secondCard = pendingCard(second, id);
  await expect(firstCard).toBeVisible();
  await expect(secondCard).toBeVisible();
  const requestId = await requestIdOf(firstCard);

  await Promise.all([
    firstCard.getByRole("button", { name: "Aprovar reembolso" }).click(),
    secondCard.getByRole("button", { name: "Aprovar reembolso" }).click(),
  ]);

  await page.bringToFront();
  await expect(page.getByRole("log").getByText(PAID_TEXT)).toBeVisible();
  await first.bringToFront();
  await expect(decidedRow(first, requestId)).toContainText("Pago em");

  await page.bringToFront();
  await page.waitForTimeout(CONVERSATION_SETTLE_MS);
  await expect(page.getByRole("log").getByText(PAID_TEXT)).toHaveCount(1);
  await expectPaidOnce(request, id);
});

test("a rejection on the approvals page reaches the passenger with the reason, and the script ends: no next line is offered", async ({
  page,
  context,
}) => {
  const id = await playToApproval(page);

  const approvals = await context.newPage();
  await approvals.goto("/approvals");
  const card = pendingCard(approvals, id);
  await expect(card).toBeVisible();
  const requestId = await requestIdOf(card);
  await card.getByLabel("Motivo para o passageiro (opcional)").fill("Documentos incompletos");
  await card.getByRole("button", { name: "Recusar" }).click();

  await page.bringToFront();
  await expect(page.getByText(DECISION_TEXT)).toBeHidden();
  await expect(
    page
      .getByRole("log")
      .getByText(
        "Um atendente analisou o seu pedido e não aprovou o reembolso. Motivo informado: Documentos incompletos",
      ),
  ).toBeVisible();
  // A refused refund never offers "Ainda não caiu, pode pagar de novo?": nothing was paid.
  await expectScriptOver(page);

  await approvals.bringToFront();
  await expect(decidedRow(approvals, requestId)).toContainText("Recusado em");
});

test("reloading in the middle of a conversation keeps the messages", async ({ page }) => {
  // The withdrawal case, which needs no human: the refund is paid on the first line, so the
  // conversation can be reloaded with the second line still on offer.
  const [opening, next] = SCENARIOS.withdrawal.lines;
  await startScenario(page, SCENARIOS.withdrawal);
  await say(page, opening);
  await expect(page.getByRole("log").getByText(PAID_TEXT)).toBeVisible();

  await page.reload();

  await expect(page.getByRole("log").getByText(opening, { exact: true })).toBeVisible();
  await expect(page.getByRole("log").getByText(PAID_TEXT)).toBeVisible();
  // The conversation goes on from where it was: the next line is the one on offer.
  await expect(page.getByRole("button", { name: next, exact: true })).toBeVisible();
});

test("reloading while the refund waits for a human keeps the notice and the pause", async ({
  page,
  request,
}) => {
  const id = await playToApproval(page);
  try {
    await expect(page.getByRole("log").getByText(NOTICE_TEXT)).toBeVisible();

    await page.reload();

    await expect(page.getByRole("log").getByText(SCENARIOS.refund.lines[0], { exact: true })).toBeVisible();
    await expect(page.getByRole("log").getByText(NOTICE_TEXT)).toBeVisible();
    await expect(page.getByText(DECISION_TEXT)).toBeVisible();
    await expectWaitingForHuman(page);
  } finally {
    await rejectWaiting(request, id);
  }
});

test("Ver conversa opens that conversation's chat in a new page", async ({
  page,
  context,
  request,
}) => {
  const id = await playToApproval(page);
  try {
    const approvals = await context.newPage();
    await approvals.goto("/approvals");
    await approvalsLoaded(approvals);
    const card = pendingCard(approvals, id);
    await expect(card).toBeVisible();

    const opened = context.waitForEvent("page");
    await card.getByRole("link", { name: /Ver conversa/ }).click();
    const chat = await opened;
    await chat.waitForURL(/[?&]c=/);

    expect(new URL(chat.url()).searchParams.get("c")).toBe(id);
    await expect(
      chat.getByRole("log").getByText(SCENARIOS.refund.lines[0], { exact: true }),
    ).toBeVisible();
    await expect(chat.getByText(DECISION_TEXT)).toBeVisible();
  } finally {
    // The request is still waiting: leave the queue as the test found it.
    await rejectWaiting(request, id);
  }
});

// The decision in the chat: the card under the thread has the same effect as the approvals page.

test("approving in the chat pays once, and the next line is offered", async ({ page, request }) => {
  const id = await playToApproval(page);
  try {
    await decideInChat(page, "approve");

    await expect(page.getByRole("log").getByText(PAID_TEXT)).toBeVisible();
    await expect(page.getByText(DECISION_TEXT)).toBeHidden();
    await expectLineOffered(page, SCENARIOS.refund.lines[1]);

    await page.waitForTimeout(CONVERSATION_SETTLE_MS);
    await expect(page.getByRole("log").getByText(PAID_TEXT)).toHaveCount(1);
    await expectPaidOnce(request, id);
  } finally {
    await rejectWaiting(request, id);
  }
});

test("a double click on the chat's approve button pays once", async ({ page, request }) => {
  const id = await playToApproval(page);
  try {
    await page.getByRole("button", { name: APPROVE_NAME, exact: true }).dblclick();

    await expect(page.getByRole("log").getByText(PAID_TEXT)).toBeVisible();
    await page.waitForTimeout(CONVERSATION_SETTLE_MS);
    await expect(page.getByRole("log").getByText(PAID_TEXT)).toHaveCount(1);
    await expectPaidOnce(request, id);
  } finally {
    await rejectWaiting(request, id);
  }
});

test("refusing in the chat tells the passenger, with no reason nobody gave", async ({
  page,
  request,
}) => {
  const id = await playToApproval(page);
  try {
    await decideInChat(page, "reject");

    const log = page.getByRole("log");
    await expect(log.getByText(REJECTED_TEXT)).toBeVisible();
    await expect(page.getByText(DECISION_TEXT)).toBeHidden();
    await expectScriptOver(page);
    // The chat sends no note, so neither the passenger's text nor the page says one was given.
    await expect(page.locator("body")).not.toContainText("Motivo informado");
    await expect(page.locator("body")).not.toContainText("no reason given");

    await page.waitForTimeout(CONVERSATION_SETTLE_MS);
    await expect(log.getByText(REJECTED_TEXT)).toHaveCount(1);
    await expectRejectedOnce(request, id);
  } finally {
    await rejectWaiting(request, id);
  }
});

test("the chat and the approvals page approving at the same moment pay once", async ({
  page,
  context,
  request,
}) => {
  const id = await playToApproval(page);
  try {
    const approvals = await context.newPage();
    await approvals.goto("/approvals");
    const card = pendingCard(approvals, id);
    await expect(card).toBeVisible();
    const requestId = await requestIdOf(card);

    await Promise.all([
      page.getByRole("button", { name: APPROVE_NAME, exact: true }).click(),
      card.getByRole("button", { name: "Aprovar reembolso" }).click(),
    ]);

    await expect(page.getByRole("log").getByText(PAID_TEXT)).toBeVisible();
    await approvals.bringToFront();
    await expect(decidedRow(approvals, requestId)).toContainText("Pago em");

    await page.bringToFront();
    await page.waitForTimeout(CONVERSATION_SETTLE_MS);
    await expect(page.getByRole("log").getByText(PAID_TEXT)).toHaveCount(1);
    await expectPaidOnce(request, id);
  } finally {
    await rejectWaiting(request, id);
  }
});
