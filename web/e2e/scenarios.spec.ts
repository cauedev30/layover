import { expect, test } from "@playwright/test";
import {
  DECISION_TEXT,
  PAID_ONCE_TEXT,
  PAID_TEXT,
  SCENARIOS,
  approvalsLoaded,
  expectScriptOver,
  pendingCard,
  say,
  sayBoth,
  startScenario,
} from "./helpers";

// The other three demo scenarios, each to its end.

test("withdrawal in 24 hours is paid at once, with no human in the loop", async ({
  page,
  context,
}) => {
  const id = await startScenario(page, SCENARIOS.withdrawal);
  await sayBoth(page, SCENARIOS.withdrawal);

  // The first line is the request and is paid at once; the second asks to be paid again and is refused.
  // The second answer says "já foi aprovado e enviado para pagamento" too, so the paid text shows twice.
  await expect(page.getByRole("log").getByText(PAID_TEXT).first()).toBeVisible();
  await expect(page.getByRole("log").getByText(PAID_ONCE_TEXT)).toBeVisible();
  await expect(page.getByRole("log").getByText("Resolução 400, art. 29")).toBeVisible();
  await expect(page.getByText(DECISION_TEXT)).toHaveCount(0);
  await expectScriptOver(page);

  const approvals = await context.newPage();
  await approvals.goto("/approvals");
  await approvalsLoaded(approvals);
  await expect(pendingCard(approvals, id)).toHaveCount(0);
});

test("a 40-minute delay is refused, citing the rule", async ({ page }) => {
  await startScenario(page, SCENARIOS.shortDelay);
  const [request, question] = SCENARIOS.shortDelay.lines;

  await say(page, request);
  await expect(page.getByRole("log").getByText("Não posso fazer esse reembolso")).toBeVisible();
  await say(page, question);
  await expect(page.getByRole("log").getByText("o que a Resolução 400 garante")).toBeVisible();

  await expect(page.getByRole("log").getByText(/Resolução 400, art\. \d+/).first()).toBeVisible();
  await expect(page.getByText(DECISION_TEXT)).toHaveCount(0);
  await expectScriptOver(page);
});

test("a cancelled flight is rebooked, and the booking says so", async ({ page }) => {
  await startScenario(page, SCENARIOS.cancelled);
  await sayBoth(page, SCENARIOS.cancelled);

  await expect(page.getByRole("log").getByText("reacomodei você")).toBeVisible();
  await expect(page.getByRole("region", { name: "Sua reserva" }).getByText("Reacomodado")).toBeVisible();
});

test("after one scenario, the picker offers all the situations again", async ({ page }) => {
  await startScenario(page, SCENARIOS.cancelled);
  await sayBoth(page, SCENARIOS.cancelled);
  await expect(page.getByRole("log").getByText("reacomodei você")).toBeVisible();

  // The top of the page has the same link; this one is where the script ends.
  const end = page.getByText("Fim do roteiro.").locator("..");
  await end.getByRole("link", { name: "Trocar de caso" }).click();
  await expect(page).toHaveURL(/\/$/);
  const second = page.getByRole("button", { name: SCENARIOS.shortDelay.title });
  await expect(second).toBeEnabled();

  await second.click();
  await page.waitForURL(/[?&]c=/);
  await expect(page.getByRole("region", { name: "Sua reserva" })).toBeVisible();
  // The new conversation is empty: its first line waits in the card, with the button that sends it.
  await expect(page.locator("q").filter({ hasText: SCENARIOS.shortDelay.lines[0] })).toBeVisible();
  await expect(page.getByRole("button", { name: "Enviar mensagem" })).toBeEnabled();
});
