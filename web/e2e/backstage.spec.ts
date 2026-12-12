import { expect, test } from "@playwright/test";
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
  await expect(panel.getByText("Decidido pelo código, não pelo modelo")).toBeVisible();
  await expect(panel.getByText("Precisa de aprovação")).toBeVisible();
  const firstTurn = panel.getByRole("list", { name: "Passos do turno 1" });
  await expect(firstTurn.getByText("Esperando um atendente")).toBeVisible();

  // The rule search of the same turn brought passages, and the article the notice cites is the highlighted one.
  await expect(panel.getByText("search_rules", { exact: true })).toBeVisible();
  await expect(panel.locator('[data-node="tools"][data-state="lit"]')).toBeVisible();
  await panel.getByRole("button", { name: /^Ver os \d+ trechos$/ }).click();
  await expect(panel.getByText("citado na resposta")).toHaveCount(1);
  await expect(panel.getByText("citado na resposta").locator("..")).toContainText("Resolução 400, art. 21");

  // The approver pays in the other tab; the passenger's panel (not reloaded) catches up by itself.
  const approvals = await context.newPage();
  await approvals.goto("/approvals");
  const card = pendingCard(approvals, id);
  await expect(card).toBeVisible();
  await card.getByRole("button", { name: "Aprovar reembolso" }).click();

  await page.bringToFront();
  await expect(page.getByRole("log").getByText(PAID_TEXT)).toBeVisible();
  // The resume belongs to the same turn: nothing new was said, so there is still only turn 1.
  await expect(panel.getByText("Um atendente aprovou")).toBeVisible();
  await expect(panel.getByText("Reembolso de R$ 1.240,00 pago")).toBeVisible();
  await expect(firstTurn.getByText("Esperando um atendente")).toHaveCount(0);
  await expect(panel.locator(WAITING_NODE)).toHaveCount(0);
  await expect(panel.locator('[data-node="execute_refund"][data-state="lit"]')).toBeVisible();
});

test("a 40-minute delay shows the denial and why", async ({ page }) => {
  await startScenario(page, SCENARIOS.shortDelay);
  await say(page, SCENARIOS.shortDelay.lines[0]);
  await expect(page.getByRole("log").getByText("Não posso fazer esse reembolso")).toBeVisible();

  const panel = page.getByRole("region", { name: "Bastidores" });
  await expect(panel.getByText("Sem direito")).toBeVisible();
  await expect(panel.getByText("O atraso não passa de 4 horas.")).toBeVisible();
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
      await expect(dialog.getByText("Decidido pelo código, não pelo modelo")).toBeVisible();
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
});
