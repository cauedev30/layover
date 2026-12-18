import { expect, test, type Locator } from "@playwright/test";
import {
  PAID_TEXT,
  SCENARIOS,
  fitsTheWidth,
  pendingCard,
  playToApproval,
  rejectWaiting,
  say,
  startScenario,
} from "./helpers";

// The "Bastidores" panel: what the agent did, read from the steps the API records. Scripted mode, so no cost.

const FOOTER_TEXT = "Roteiro, sem modelo e sem custo";

/** The panel's own area scrolls (it has more than the window shows) and, at its end, the whole footer is on screen. */
async function expectFooterInViewAtTheEnd(panel: Locator): Promise<void> {
  const area = panel.locator("[data-backstage-scroll]");
  const sizes = await area.evaluate((element) => ({
    scrollHeight: element.scrollHeight,
    clientHeight: element.clientHeight,
  }));
  expect(sizes.scrollHeight, "the panel has more than the window shows").toBeGreaterThan(sizes.clientHeight);

  await area.evaluate((element) => {
    element.scrollTop = element.scrollHeight;
  });
  await expect
    .poll(() => area.evaluate((element) => element.scrollHeight - element.clientHeight - element.scrollTop))
    .toBeLessThanOrEqual(1);
  await expect(panel.getByText(FOOTER_TEXT, { exact: true })).toBeInViewport({ ratio: 1 });
}

const WAITING_NODE = '[data-node="human_approval"][data-state="waiting"]';

test("the pause shows the search, the decision and the waiting node; the approval and the refund follow", async ({
  page,
  context,
}) => {
  const id = await playToApproval(page);
  const panel = page.getByRole("region", { name: "Bastidores" });

  // The notice, the graph stopped at the human approval, and the one turn open with the search and the
  // code's decision: the first line already asks for the refund, so the pause comes in turn 1.
  await expect(panel.getByText(/No modo demonstração, as falas do agente vêm de um roteiro/)).toBeVisible();
  await expect(panel.locator(WAITING_NODE)).toBeVisible();
  await expect(panel.getByRole("button", { name: /Turno 1/ })).toHaveAttribute("aria-expanded", "true");
  await expect(panel.getByRole("button", { name: /Turno 2/ })).toHaveCount(0);
  const firstTurn = panel.getByRole("list", { name: "Passos do turno 1" });
  const check = firstTurn.locator('[data-node="check_refund"]');
  await expect(check.getByText("Conferiu o direito e o valor")).toBeVisible();
  await expect(check.getByText("Código, não IA")).toBeVisible();
  await expect(check.getByText(/Precisa de uma pessoa\./)).toBeVisible();
  await expect(firstTurn.getByText("Parou e espera a sua decisão")).toBeVisible();
  await expect(firstTurn.getByText("Human-in-the-loop")).toBeVisible();

  // The rule search of the same turn brought passages, and the article the notice cites is the highlighted one.
  // The tool's code name is folded in the details, so it shows only after the click.
  await expect(firstTurn.getByText("Buscou na Resolução 400")).toBeVisible();
  await expect(panel.locator('[data-node="tools"][data-state="lit"]')).toBeVisible();
  await expect(panel.getByText("search_rules", { exact: true })).toBeHidden();
  await panel.getByRole("button", { name: /^Ver os \d+ trechos$/ }).click();
  await expect(panel.getByText("search_rules", { exact: true })).toBeVisible();
  // The booking lookup carries the art. 21 passage too (hidden, and also cited), so look at the search row only.
  const search = firstTurn.locator('[data-node="tools"]', { hasText: "Buscou na Resolução 400" });
  await expect(search.getByText("citado na resposta")).toHaveCount(1);
  await expect(search.getByText("citado na resposta").locator("..")).toContainText("Resolução 400, art. 21");

  // The approver pays in the other tab; the passenger's panel (not reloaded) catches up by itself.
  const approvals = await context.newPage();
  await approvals.goto("/approvals");
  const card = pendingCard(approvals, id);
  await expect(card).toBeVisible();
  await card.getByRole("button", { name: "Aprovar reembolso" }).click();

  await page.bringToFront();
  await expect(page.getByRole("log").getByText(PAID_TEXT)).toBeVisible();
  // The resume belongs to the same turn: nothing new was said, so there is still only turn 1.
  await expect(panel.getByText("Uma pessoa aprovou")).toBeVisible();
  await expect(panel.getByText("Pagou R$ 1.240,00")).toBeVisible();
  await expect(firstTurn.getByText("Parou e espera a sua decisão")).toHaveCount(0);
  await expect(panel.locator(WAITING_NODE)).toHaveCount(0);
  await expect(panel.locator('[data-node="execute_refund"][data-state="lit"]')).toBeVisible();
});

test("a 40-minute delay shows the denial and why", async ({ page }) => {
  await startScenario(page, SCENARIOS.shortDelay);
  await say(page, SCENARIOS.shortDelay.lines[0]);
  await expect(page.getByRole("log").getByText("Não posso fazer esse reembolso")).toBeVisible();

  const panel = page.getByRole("region", { name: "Bastidores" });
  // The code's check says no, and why, in the row of the policy check.
  const check = panel.getByRole("list", { name: "Passos do turno 1" }).locator('[data-node="check_refund"]');
  await expect(check.getByText("Conferiu o direito e o valor")).toBeVisible();
  await expect(check.getByText("O atraso não passa de 4 horas.")).toBeVisible();
  await expect(panel.locator('[data-node="check_refund"][data-state="lit"]')).toBeVisible();
  await expect(panel.locator('[data-node="human_approval"][data-state="idle"]')).toBeVisible();
});

test("the title closes and opens the panel, and the choice is remembered", async ({ page }) => {
  await startScenario(page, SCENARIOS.shortDelay);
  const panel = page.getByRole("region", { name: "Bastidores" });
  const title = panel.getByRole("button", { name: "Bastidores" });
  await expect(title).toHaveAttribute("aria-expanded", "true");
  await expect(panel.getByRole("figure")).toBeVisible();

  await title.click();
  await expect(title).toHaveAttribute("aria-expanded", "false");
  await expect(panel.getByRole("figure")).toBeHidden();

  await page.reload();
  await expect(panel.getByRole("button", { name: "Bastidores" })).toHaveAttribute("aria-expanded", "false");
  await expect(panel.getByRole("figure")).toBeHidden();
  await expect(page.getByRole("region", { name: "Sua reserva" })).toBeVisible();

  await panel.getByRole("button", { name: "Bastidores" }).click();
  await expect(panel.getByRole("figure")).toBeVisible();
});

test.describe("on a short computer window", () => {
  test.use({ viewport: { width: 1280, height: 640 } });

  test("a click on the cited article opens that passage in the panel, without moving the page", async ({
    page,
    request,
  }) => {
    const id = await playToApproval(page);
    try {
      const panel = page.getByRole("region", { name: "Bastidores" });
      const article = page.getByRole("log").getByRole("button", { name: /Resolução 400, art\. 21/ });
      // The page has to be able to move for "it did not move" to mean something: scroll it a little. The button is
      // brought into view first, because Playwright would scroll to it before the click.
      await article.scrollIntoViewIfNeeded();
      await page.evaluate(() => window.scrollBy(0, 20));
      const scrolledBefore = await page.evaluate(() => window.scrollY);
      expect(scrolledBefore, "the page can scroll").toBeGreaterThan(0);
      await expect(panel.locator("[data-passage-focus]")).toHaveCount(0);

      await article.click();

      const passage = panel.locator("[data-passage-focus]");
      await expect(passage).toBeVisible();
      await expect(passage).toBeFocused();
      // It is the passage of the article that was clicked, and it is inside the panel's own scrolling area.
      await expect(passage).toContainText("Resolução 400, art. 21");
      await expect(passage).toContainText("citado na resposta");
      const area = await panel.locator("[data-backstage-scroll]").boundingBox();
      const shown = await passage.boundingBox();
      expect(area, "the panel's scrolling area has a box").not.toBeNull();
      expect(shown, "the passage has a box").not.toBeNull();
      expect(shown!.y).toBeGreaterThanOrEqual(area!.y);
      expect(shown!.y + shown!.height).toBeLessThanOrEqual(area!.y + area!.height);
      expect(await page.evaluate(() => window.scrollY), "the page did not move").toBe(scrolledBefore);
    } finally {
      await rejectWaiting(request, id);
    }
  });

  test("the footer stays in view with the panel scrolled to its end", async ({ page, request }) => {
    const id = await playToApproval(page);
    try {
      const panel = page.getByRole("region", { name: "Bastidores" });
      await expectFooterInViewAtTheEnd(panel);
    } finally {
      await rejectWaiting(request, id);
    }
  });
});

test.describe("on a phone", () => {
  test.use({ viewport: { width: 390, height: 844 } });

  test("a button opens the panel full screen and a button closes it, with no sideways scroll", async ({
    page,
    request,
  }) => {
    const id = await playToApproval(page);
    try {
      const open = page.getByRole("button", { name: "Ver bastidores" });
      await expect(open).toHaveAttribute("aria-expanded", "false");
      expect(await fitsTheWidth(page), "the chat scrolls sideways").toBe(true);

      await open.click();
      const dialog = page.getByRole("dialog", { name: "Bastidores" });
      const back = dialog.getByRole("button", { name: "Voltar à conversa" });
      await expect(dialog).toBeVisible();
      await expect(back).toBeFocused();
      await expect(dialog.locator(WAITING_NODE)).toBeVisible();
      await expect(dialog.getByText("Parou e espera a sua decisão")).toBeVisible();
      expect(await fitsTheWidth(page), "the panel scrolls sideways").toBe(true);

      await back.click();
      await expect(dialog).toBeHidden();
      await expect(open).toBeFocused();

      await open.click();
      await page.keyboard.press("Escape");
      await expect(dialog).toBeHidden();
      await expect(open).toBeFocused();
    } finally {
      await rejectWaiting(request, id);
    }
  });

  test("a click on the cited article opens the dialog on that passage, and closing it gives the focus back", async ({
    page,
    request,
  }) => {
    const id = await playToApproval(page);
    try {
      const article = page.getByRole("log").getByRole("button", { name: /Resolução 400, art\. 21/ });
      await article.click();

      const dialog = page.getByRole("dialog", { name: "Bastidores" });
      await expect(dialog).toBeVisible();
      const passage = dialog.locator("[data-passage-focus]");
      await expect(passage).toBeVisible();
      await expect(passage).toBeFocused();
      await expect(passage).toContainText("Resolução 400, art. 21");
      await expect(passage).toBeInViewport();

      await dialog.getByRole("button", { name: "Voltar à conversa" }).click();
      await expect(dialog).toBeHidden();
      await expect(article).toBeFocused();
    } finally {
      await rejectWaiting(request, id);
    }
  });

  test("the footer stays in view with the panel scrolled to its end", async ({ page, request }) => {
    const id = await playToApproval(page);
    try {
      await page.getByRole("button", { name: "Ver bastidores" }).click();
      const dialog = page.getByRole("dialog", { name: "Bastidores" });
      await expect(dialog).toBeVisible();
      await expectFooterInViewAtTheEnd(dialog);
    } finally {
      await rejectWaiting(request, id);
    }
  });
});
