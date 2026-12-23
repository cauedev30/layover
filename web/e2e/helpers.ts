import { expect, type APIRequestContext, type Locator, type Page } from "@playwright/test";

/** Where the API listens: only the cleanup helpers below call it, the screens use their own setting. */
const API_URL = process.env.E2E_API_URL ?? "http://localhost:8000";

/**
 * The demo scenarios as the picker shows them, with the passenger's two suggested lines in order. In the
 * two refund cases the first line already is the request (the real model solves them there), so the
 * refund pauses (`refund`) or is paid (`withdrawal`) on line 1, and line 2 asks to be paid again. Line 2
 * is not on offer from the start: it shows once the refund is paid (the two refund cases; after a refusal
 * it never shows) or right after line 1, while the booking is open (`cancelled`).
 */
export const SCENARIOS = {
  refund: {
    title: "Voo atrasou 5 horas",
    lines: [
      "Meu voo atrasou 5 horas, quero meu dinheiro de volta.",
      "Ainda não caiu, pode pagar de novo?",
    ],
  },
  cancelled: {
    title: "Voo cancelado",
    lines: ["Cancelaram meu voo, preciso chegar a Porto Alegre.", "Quero o primeiro voo disponível."],
  },
  withdrawal: {
    title: "Arrependimento em 24 horas",
    lines: [
      "Comprei a passagem ontem e me arrependi, quero cancelar.",
      "Ainda não caiu, pode pagar de novo?",
    ],
  },
  shortDelay: {
    title: "Voo atrasou 40 minutos",
    lines: [
      "Meu voo atrasou 40 minutos, quero reembolso.",
      "Tenho direito a alguma coisa por esse atraso?",
    ],
  },
} as const;

type Scenario = (typeof SCENARIOS)[keyof typeof SCENARIOS];

/** The title of the card that stops the chat while a refund waits for a decision. */
export const DECISION_TEXT = "O agente parou. Agora a decisão é sua.";

/** The refund scenario's amount, as the approve button writes it. */
export const APPROVE_NAME = "Aprovar R$ 1.240,00";

/** What the composer says in place of the line while a refund waits. */
export const WAITING_COMPOSER_TEXT = "Esperando a sua decisão";

/** What the passenger is told when the refund was refused and nobody gave a reason. */
export const REJECTED_TEXT = "Um atendente analisou o seu pedido e não aprovou o reembolso.";

/** What the agent says once the refund is paid. The second answer ("já foi aprovado e enviado...") contains it too. */
export const PAID_TEXT = "foi aprovado e enviado para pagamento";

/** What the agent answers to "Ainda não caiu, pode pagar de novo?": one refund per booking, and the deadline (Art. 29). */
export const PAID_ONCE_TEXT = "eu não posso pagar de novo";

/** What the code tells the passenger when it sends the refund to a human (the refund scenario). */
export const NOTICE_TEXT = "um atendente da nossa equipe precisa aprová-lo";

/** Opens the picker, chooses a scenario and returns the conversation id the page put in the URL. */
export async function startScenario(page: Page, scenario: Scenario): Promise<string> {
  await page.goto("/");
  await page.getByRole("button", { name: scenario.title }).click();
  await page.waitForURL(/[?&]c=/);
  const id = new URL(page.url()).searchParams.get("c");
  expect(id, "the chat URL carries the conversation id").toBeTruthy();
  return id as string;
}

/**
 * Sends the passenger's next line. The first one is a card with the line and the button "Enviar mensagem" (the
 * button's name does not carry the line, so the card is checked first); the next ones are buttons named by the
 * line. A line is not on the page while the agent works on the message before it, nor before its moment
 * (the refund paid), so waiting for it to be visible makes one line go after the answer to the one before.
 */
export async function say(page: Page, line: string): Promise<void> {
  const first = page.getByRole("button", { name: "Enviar mensagem" });
  const next = page.getByRole("button", { name: line, exact: true });
  await expect(first.or(next)).toBeVisible();
  if (await first.isVisible()) {
    await expect(page.locator("q").filter({ hasText: line })).toBeVisible();
    await first.click();
  } else {
    await next.click();
  }
  await expect(page.getByRole("log").getByText(line, { exact: true })).toBeVisible();
}

/**
 * The thread stopped at the decision card and the composer says it waits. In a scripted conversation there
 * is no text field and no line on offer.
 */
export async function expectWaitingForHuman(page: Page): Promise<void> {
  await expect(page.getByText(DECISION_TEXT)).toBeVisible();
  await expect(page.getByText(WAITING_COMPOSER_TEXT)).toBeVisible();
  await expect(page.getByRole("textbox")).toHaveCount(0);
  await expect(page.getByText("Próxima fala do roteiro")).toHaveCount(0);
}

/** Decides in the chat, with the card's own buttons. */
export async function decideInChat(page: Page, decision: "approve" | "reject"): Promise<void> {
  const name = decision === "approve" ? APPROVE_NAME : "Recusar";
  await page.getByRole("button", { name, exact: true }).click();
}

/** The next suggested line is on offer and can be sent (it only shows when it can). */
export async function expectLineOffered(page: Page, line: string): Promise<void> {
  await expect(page.getByRole("button", { name: line, exact: true })).toBeEnabled();
  await expect(page.getByRole("textbox")).toHaveCount(0);
}

/** No line is on offer (all said, or the refund was refused): the composer says the script is over and offers the way back to the picker. */
export async function expectScriptOver(page: Page): Promise<void> {
  await expect(page.getByText("Fim do roteiro.")).toBeVisible();
  await expect(page.getByRole("textbox")).toHaveCount(0);
}

/** Plays a scenario's two lines, one after the other. */
export async function sayBoth(page: Page, scenario: Scenario): Promise<void> {
  for (const line of scenario.lines) await say(page, line);
}

/**
 * Starts the refund scenario and sends its first line, which already asks for the money back: the
 * conversation ends with the refund waiting for a human. The second line comes after the decision.
 */
export async function playToApproval(page: Page): Promise<string> {
  const id = await startScenario(page, SCENARIOS.refund);
  await say(page, SCENARIOS.refund.lines[0]);
  await expect(page.getByText(DECISION_TEXT)).toBeVisible();
  return id;
}

/**
 * The waiting card of one conversation on `/approvals`. Every demo request is the same passenger's, and the
 * database keeps old ones, so a test finds its own by the conversation id and never by position.
 */
export function pendingCard(approvals: Page, conversationId: string): Locator {
  return approvals.locator(`article[data-conversation-id="${conversationId}"]`);
}

/** The row of a decided request in "Decididos recentemente". */
export function decidedRow(approvals: Page, requestId: string): Locator {
  return approvals.locator(`li[data-request-id="${requestId}"]`);
}

/** The id of the request a card shows. */
export async function requestIdOf(card: Locator): Promise<string> {
  const id = await card.getAttribute("data-request-id");
  expect(id, "the card carries its request id").toBeTruthy();
  return id as string;
}

/** Waits until the page has loaded the approvals (the "Em espera" heading only shows after the first answer). */
export async function approvalsLoaded(approvals: Page): Promise<void> {
  await expect(approvals.getByRole("heading", { name: "Em espera" })).toBeVisible();
}

/** The page has no horizontal scrollbar: nothing is wider than the window. */
export async function fitsTheWidth(page: Page): Promise<boolean> {
  return page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth);
}

interface WaitingRequest {
  id: string;
  conversation_id: string;
}

async function waitingRequests(request: APIRequestContext): Promise<WaitingRequest[]> {
  const response = await request.get(`${API_URL}/api/approvals?status=pending`);
  expect(response.ok()).toBe(true);
  return (await response.json()) as WaitingRequest[];
}

async function reject(request: APIRequestContext, requestId: string): Promise<void> {
  const response = await request.post(`${API_URL}/api/approvals/${requestId}/decision`, {
    data: { decision: "reject", note: "limpeza do teste" },
  });
  expect(response.ok()).toBe(true);
}

/** Asserts, through the API, that the conversation has exactly one refund request and that it was paid. */
export async function expectPaidOnce(
  request: APIRequestContext,
  conversationId: string,
): Promise<void> {
  const response = await request.get(`${API_URL}/api/approvals`);
  expect(response.ok()).toBe(true);
  const all = (await response.json()) as (WaitingRequest & { status: string })[];
  const own = all.filter((item) => item.conversation_id === conversationId);
  expect(
    own.map((item) => item.status),
    "one refund request for the conversation, paid",
  ).toEqual(["EXECUTED"]);
}

/** Asserts, through the API, that the conversation has exactly one refund request and that it was refused. */
export async function expectRejectedOnce(
  request: APIRequestContext,
  conversationId: string,
): Promise<void> {
  const response = await request.get(`${API_URL}/api/approvals`);
  expect(response.ok()).toBe(true);
  const all = (await response.json()) as (WaitingRequest & { status: string })[];
  const own = all.filter((item) => item.conversation_id === conversationId);
  expect(
    own.map((item) => item.status),
    "one refund request for the conversation, refused",
  ).toEqual(["REJECTED"]);
}

/** Leaves the waiting queue as the test found it: rejects the request of one conversation, if any. */
export async function rejectWaiting(
  request: APIRequestContext,
  conversationId: string,
): Promise<void> {
  for (const waiting of await waitingRequests(request)) {
    if (waiting.conversation_id === conversationId) await reject(request, waiting.id);
  }
}

/** Rejects every waiting request except the conversation's own: for a screenshot of a short queue. */
export async function rejectWaitingExcept(
  request: APIRequestContext,
  conversationId: string,
): Promise<void> {
  for (const waiting of await waitingRequests(request)) {
    if (waiting.conversation_id !== conversationId) await reject(request, waiting.id);
  }
}
