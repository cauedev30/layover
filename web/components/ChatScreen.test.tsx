// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, decide, getConversation, listScenarios, sendMessage, startConversation } from "@/lib/api";
import type { ConversationView, MessageView, Scenario, Step } from "@/lib/api";
import { ChatScreen } from "./ChatScreen";

// The URL is the test's to move: `router.replace` writes it, and the test re-renders to let React read it.
let search = "";
const replace = vi.fn((url: string) => {
  search = url.split("?")[1] ?? "";
});

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace }),
  useSearchParams: () => new URLSearchParams(search),
}));

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return {
    ...actual,
    listScenarios: vi.fn(),
    startConversation: vi.fn(),
    getConversation: vi.fn(),
    sendMessage: vi.fn(),
    decide: vi.fn(),
  };
});

const scenario: Scenario = {
  id: "delay-5h",
  title: "Voo atrasou 5 horas",
  description: "Um atraso longo.",
  origin: "GRU",
  destination: "REC",
  booking_code: "LAY001",
  suggested_messages: [],
};

const conversation = {
  id: "c1",
  scenario_id: "delay-5h",
  status: "active",
  mode: "scripted",
  booking: {
    code: "LAY001",
    fare_cents: 124000,
    passenger_name: "Helena Duarte",
    purchased_at: "2026-11-07T12:00:00Z",
    status: "CONFIRMED",
    flight: {
      number: "VOO1001",
      origin: "GRU",
      destination: "REC",
      departure: "2026-12-07T09:00:00Z",
      delay_minutes: 300,
      status: "DELAYED",
    },
  },
  messages: [],
  pending_refund: null,
  suggested_messages: [],
  usage: { input_tokens: 0, output_tokens: 0, cost_usd: 0, model_ms: 0 },
  steps: [],
} as ConversationView;

beforeEach(() => {
  search = "";
  window.localStorage.clear();
  // The thread scrolls to what is added; jsdom has no layout, so no such method.
  Element.prototype.scrollIntoView = vi.fn();
  replace.mockClear();
  vi.mocked(listScenarios).mockResolvedValue([scenario]);
  vi.mocked(startConversation).mockResolvedValue(conversation);
  vi.mocked(getConversation).mockResolvedValue(conversation);
});

afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

const LINE = "Meu voo atrasou 5 horas, quero meu dinheiro de volta.";

const passengerMessage: MessageView = { role: "passenger", text: LINE, articles: [] };
const agentMessage: MessageView = { role: "agent", text: "Pelo Art. 21, você pode escolher.", articles: ["21"] };

const searchStep = {
  kind: "tool",
  node: "tools",
  turn: 1,
  duration_ms: 10,
  tool: "search_rules",
  args: {},
  ok: true,
  result: "",
  passages: [{ article: "21", heading: "Da reacomodação", text: "O transportador…" }],
} as Step;

const policyStep = {
  kind: "policy",
  node: "check_refund",
  turn: 1,
  duration_ms: 3,
  outcome: "needs_approval",
  amount_cents: 124000,
  approval_limit_cents: 50000,
  article: "Art. 21, I",
  basis: "DELAY",
  booking_code: "LAY001",
  denial: null,
  eligible: true,
} as Step;

/** The conversation waiting for the visitor to decide a R$ 1.240,00 refund. */
const waitingForDecision: ConversationView = {
  ...conversation,
  mode: "live",
  status: "awaiting_approval",
  messages: [passengerMessage, agentMessage],
  pending_refund: { request_id: "r1", amount_cents: 124000 },
  steps: [searchStep, policyStep],
};

async function openConversation(overrides: Partial<ConversationView>) {
  vi.mocked(getConversation).mockResolvedValue({ ...conversation, ...overrides });
  search = "c=c1";
  render(<ChatScreen />);
  await screen.findAllByRole("link", { name: "Trocar de caso" });
}

describe("ChatScreen", () => {
  it("shows the scenario cards enabled again after the URL goes back from a conversation to the picker", async () => {
    const { rerender } = render(<ChatScreen />);
    const card = await screen.findByRole("button", { name: /Voo atrasou 5 horas/ });

    await act(async () => fireEvent.click(card));
    expect(replace).toHaveBeenCalledWith("/?c=c1");

    // The URL gained the id: the conversation takes the place of the picker.
    await act(async () => rerender(<ChatScreen />));
    expect((await screen.findAllByRole("link", { name: "Trocar de caso" })).length).toBeGreaterThan(0);

    // "Trocar de caso": same component, no id.
    search = "";
    await act(async () => rerender(<ChatScreen />));

    const again = await screen.findByRole("button", { name: /Voo atrasou 5 horas/ });
    expect((again as HTMLButtonElement).disabled).toBe(false);
    expect(screen.queryByText("Abrindo o atendimento…")).toBeNull();
  });

  describe("the page", () => {
    it("shows the way back, the booking strip and the chat, with no cost or token line", async () => {
      await openConversation({ messages: [passengerMessage, agentMessage], suggested_messages: [LINE] });

      expect(screen.getAllByRole("link", { name: "Trocar de caso" })[0].getAttribute("href")).toBe("/");
      expect(screen.getByRole("region", { name: "Sua reserva" })).toBeTruthy();
      expect(screen.getByRole("log", { name: "Conversa" })).toBeTruthy();
      expect(screen.queryByText(/tokens/)).toBeNull();
      expect(screen.queryByText(/Custo/)).toBeNull();
      expect(screen.queryByText(/Tempo de resposta/)).toBeNull();
      expect(screen.queryByText("Escolher outra situação")).toBeNull();
    });

    it("keeps the way back in every state: empty, waiting and ended", async () => {
      await openConversation({ mode: "live" });
      expect(screen.getAllByRole("link", { name: "Trocar de caso" })).toHaveLength(1);
      cleanup();

      vi.mocked(getConversation).mockResolvedValue(waitingForDecision);
      render(<ChatScreen />);
      expect((await screen.findAllByRole("link", { name: "Trocar de caso" })).length).toBe(1);
      cleanup();

      await openConversation({ mode: "scripted", messages: [passengerMessage, agentMessage] });
      expect(screen.getAllByRole("link", { name: "Trocar de caso" })).toHaveLength(2);
    });

    it("shows the purchase date in the withdrawal scenario only", async () => {
      await openConversation({ scenario_id: "withdrawal-24h" });
      expect(screen.getByRole("region", { name: "Sua reserva" }).textContent).toContain("Comprada em");
      cleanup();

      await openConversation({ scenario_id: "delay-5h" });
      expect(screen.getByRole("region", { name: "Sua reserva" }).textContent).not.toContain("Comprada em");
    });
  });

  describe("the first message", () => {
    it("offers the line as a card alone in a scripted conversation, and sends it", async () => {
      await openConversation({ mode: "scripted", suggested_messages: [LINE, "Outra fala."] });

      expect(screen.getByText("Comece com esta mensagem:")).toBeTruthy();
      expect(screen.getByText(LINE)).toBeTruthy();
      expect(screen.queryByRole("textbox")).toBeNull();
      expect(screen.queryByText("Próxima fala do roteiro")).toBeNull();
      expect(screen.getByRole("log", { name: "Conversa" })).toBeTruthy();

      vi.mocked(sendMessage).mockReturnValue(new Promise(() => undefined));
      await act(async () => fireEvent.click(screen.getByRole("button", { name: "Enviar mensagem" })));
      expect(sendMessage).toHaveBeenCalledExactlyOnceWith("c1", LINE);
    });

    it("puts the focus on the next line once the first scripted message is answered", async () => {
      await openConversation({ mode: "scripted", suggested_messages: [LINE, "Outra fala."] });
      vi.mocked(sendMessage).mockResolvedValue({
        ...conversation,
        mode: "scripted",
        messages: [passengerMessage, agentMessage],
        suggested_messages: [LINE, "Outra fala."],
      });

      await act(async () => fireEvent.click(screen.getByRole("button", { name: "Enviar mensagem" })));

      expect(document.activeElement).toBe(screen.getByRole("button", { name: "Outra fala." }));
    });

    it("offers the card and the free field, without the chip, in a live conversation", async () => {
      await openConversation({ mode: "live", suggested_messages: [LINE] });

      expect(screen.getByText("Comece com esta mensagem:")).toBeTruthy();
      expect(screen.getByPlaceholderText("Ou escreva com as suas palavras")).toBeTruthy();
      // The line shows once (in the card): the shortcut chip would be a second button with it.
      expect(screen.getAllByText(LINE)).toHaveLength(1);
      expect(screen.queryAllByRole("button", { name: /Meu voo atrasou/ })).toHaveLength(0);
    });

    it("goes away with the first message, and the field says the agent is working", async () => {
      await openConversation({ mode: "live", suggested_messages: [LINE] });
      vi.mocked(sendMessage).mockReturnValue(new Promise(() => undefined));

      await act(async () => fireEvent.click(screen.getByRole("button", { name: "Enviar mensagem" })));

      expect(screen.queryByText("Comece com esta mensagem:")).toBeNull();
      expect((screen.getByLabelText("Mensagem") as HTMLInputElement).placeholder).toBe("O agente está trabalhando");
      expect(screen.getByText("Lendo a mensagem…")).toBeTruthy();
      expect(screen.queryByText(/está escrevendo/)).toBeNull();
    });
  });

  describe("the composer follows the mode", () => {
    it("offers only the next line, and the banner, in a scripted conversation under way", async () => {
      await openConversation({
        mode: "scripted",
        messages: [passengerMessage, agentMessage],
        suggested_messages: [LINE, "Outra fala."],
      });

      expect(screen.getByRole("button", { name: "Outra fala." })).toBeTruthy();
      expect(screen.getByText("Próxima fala do roteiro")).toBeTruthy();
      expect(screen.queryByRole("textbox")).toBeNull();
      expect(screen.getByText(/esta conversa segue um roteiro, sem IA/)).toBeTruthy();
    });

    it("says the script is over when no line is left", async () => {
      await openConversation({ mode: "scripted", suggested_messages: [] });

      expect(screen.getByText("Fim do roteiro.")).toBeTruthy();
      expect(screen.getAllByRole("link", { name: "Trocar de caso" })).toHaveLength(2);
    });

    it("keeps the free-text field, with the line as a shortcut, in a live conversation under way", async () => {
      await openConversation({
        mode: "live",
        messages: [passengerMessage, agentMessage],
        suggested_messages: [LINE, "Outra fala."],
      });

      expect(screen.getByLabelText("Mensagem")).toBeTruthy();
      expect(screen.getByRole("button", { name: "Outra fala." })).toBeTruthy();
      expect(screen.queryByText("Próxima fala do roteiro")).toBeNull();
      expect(screen.queryByText(/segue um roteiro/)).toBeNull();
    });

    it("does not say the agent is waiting for the visitor while our own message is being answered", async () => {
      await openConversation({
        mode: "scripted",
        messages: [passengerMessage, agentMessage],
        suggested_messages: [LINE, "Outra fala."],
      });
      vi.mocked(sendMessage).mockReturnValue(new Promise(() => undefined));

      await act(async () => fireEvent.click(screen.getByRole("button", { name: "Outra fala." })));

      expect(screen.queryByText("Esperando a sua decisão")).toBeNull();
      expect(screen.queryByRole("group")).toBeNull();
    });

    it.each(["live", "scripted"] as const)(
      "shows no line while the agent answers the one before, in %s mode, and shows it again after",
      async (mode) => {
        await openConversation({ mode, messages: [passengerMessage, agentMessage], suggested_messages: ["Outra fala."] });
        let answer: (view: ConversationView) => void = () => undefined;
        vi.mocked(sendMessage).mockReturnValue(new Promise((resolve) => (answer = resolve)));

        await act(async () => fireEvent.click(screen.getByRole("button", { name: "Outra fala." })));

        expect(screen.queryByRole("button", { name: "Outra fala." })).toBeNull();

        await act(async () =>
          answer({
            ...conversation,
            mode,
            messages: [passengerMessage, agentMessage, passengerMessage, agentMessage],
            suggested_messages: ["Mais uma."],
          }),
        );

        expect(screen.getByRole("button", { name: "Mais uma." })).toBeTruthy();
      },
    );

    it("says the agent is working in the grey box when the last scripted line is being answered", async () => {
      await openConversation({
        mode: "scripted",
        messages: [passengerMessage, agentMessage],
        suggested_messages: [LINE, "Última."],
      });
      vi.mocked(sendMessage).mockReturnValue(new Promise(() => undefined));

      await act(async () => fireEvent.click(screen.getByRole("button", { name: "Última." })));

      expect(screen.getAllByText("O agente está trabalhando").length).toBeGreaterThan(0);
      expect(screen.queryByText("Fim do roteiro.")).toBeNull();
    });
  });

  describe("the decision, in the chat", () => {
    const decided: ConversationView = {
      ...waitingForDecision,
      status: "active",
      pending_refund: null,
      messages: [...waitingForDecision.messages, { role: "agent", text: "Reembolso pago.", articles: [] }],
    };

    async function openWaiting(mode: "live" | "scripted") {
      vi.mocked(getConversation).mockResolvedValueOnce({ ...waitingForDecision, mode });
      search = "c=c1";
      render(<ChatScreen />);
      return screen.findByRole("group", { name: "O agente parou. Agora a decisão é sua." });
    }

    it("shows the card with the amount and the limit, and the field locked", async () => {
      const group = await openWaiting("live");

      expect(within(group).getByRole("button", { name: "Aprovar R$ 1.240,00" })).toBeTruthy();
      expect(within(group).getByRole("button", { name: "Recusar" })).toBeTruthy();
      expect(group.textContent).toContain("Acima de R$ 500,00");
      expect((screen.getByLabelText("Mensagem") as HTMLInputElement).placeholder).toBe("Esperando a sua decisão");
    });

    it("approves once with the request id, then shows the new conversation with the field enabled and focused", async () => {
      await openWaiting("live");
      vi.mocked(decide).mockResolvedValue({} as never);
      vi.mocked(getConversation).mockResolvedValue({ ...decided, mode: "live" });

      await act(async () => fireEvent.click(screen.getByRole("button", { name: "Aprovar R$ 1.240,00" })));

      expect(decide).toHaveBeenCalledExactlyOnceWith("r1", "approve", null);
      expect(await screen.findByText("Reembolso pago.")).toBeTruthy();
      expect(screen.queryByRole("group")).toBeNull();
      const field = screen.getByLabelText("Mensagem") as HTMLInputElement;
      expect(field.disabled).toBe(false);
      expect(document.activeElement).toBe(field);
    });

    it("says the decision is being recorded only after the visitor decides, not while the agent gets to the pause", async () => {
      await openWaiting("live");
      vi.mocked(decide).mockReturnValue(new Promise(() => undefined));
      await act(async () => fireEvent.click(screen.getByRole("button", { name: "Recusar" })));
      expect(screen.getByText("Registrando a decisão…")).toBeTruthy();
      cleanup();

      // The same last step, but the passenger's message has no answer yet.
      vi.mocked(getConversation).mockResolvedValue({
        ...waitingForDecision,
        status: "running",
        pending_refund: null,
        messages: [passengerMessage],
      });
      render(<ChatScreen />);
      expect(await screen.findByText("Chamando uma pessoa para decidir…")).toBeTruthy();
    });

    it("rejects once with the request id", async () => {
      await openWaiting("live");
      vi.mocked(decide).mockResolvedValue({} as never);
      vi.mocked(getConversation).mockResolvedValue({ ...decided, mode: "live" });

      await act(async () => fireEvent.click(screen.getByRole("button", { name: "Recusar" })));

      expect(decide).toHaveBeenCalledExactlyOnceWith("r1", "reject", null);
      expect(await screen.findByText("Reembolso pago.")).toBeTruthy();
    });

    it("moves the focus to the next line after a decision in a scripted conversation", async () => {
      await openWaiting("scripted");
      vi.mocked(decide).mockResolvedValue({} as never);
      vi.mocked(getConversation).mockResolvedValue({
        ...decided,
        mode: "scripted",
        suggested_messages: ["Próxima."],
      });

      await act(async () => fireEvent.click(screen.getByRole("button", { name: "Aprovar R$ 1.240,00" })));

      const next = await screen.findByRole("button", { name: "Próxima." });
      expect(document.activeElement).toBe(next);
    });

    it("shows the error with the buttons back after a failed decision, and puts the focus nowhere", async () => {
      await openWaiting("live");
      vi.mocked(decide).mockRejectedValue(new ApiError("network_error", "down", 0));
      vi.mocked(getConversation).mockResolvedValue({ ...waitingForDecision, mode: "live" });

      await act(async () => fireEvent.click(screen.getByRole("button", { name: "Aprovar R$ 1.240,00" })));

      expect((await screen.findByRole("alert")).textContent).toContain("Não foi possível falar com o atendimento");
      expect(screen.getByRole("button", { name: "Aprovar R$ 1.240,00" })).toBeTruthy();
      expect(screen.getByRole("button", { name: "Recusar" })).toBeTruthy();
      expect(document.activeElement).toBe(document.body);
      expect((screen.getByLabelText("Mensagem") as HTMLInputElement).disabled).toBe(true);
    });
  });

  describe("the error", () => {
    const failure = "Não foi possível falar com o atendimento";

    it.each(["live", "scripted"] as const)("shows a failed first message in %s mode, once, above the field", async (mode) => {
      await openConversation({ mode, suggested_messages: [LINE] });
      vi.mocked(sendMessage).mockRejectedValue(new ApiError("network_error", "down", 0));

      await act(async () => fireEvent.click(screen.getByRole("button", { name: "Enviar mensagem" })));

      const alerts = await screen.findAllByRole("alert");
      expect(alerts).toHaveLength(1);
      expect(alerts[0].textContent).toContain(failure);
    });
  });

  describe("the articles", () => {
    it("opens the passage in the panel from an article that has one", async () => {
      window.localStorage.setItem("layover.backstage.open", "0");
      await openConversation({ messages: [passengerMessage, agentMessage], steps: [searchStep] });
      const toggle = screen.getByRole("button", { name: "Bastidores", expanded: false });

      await act(async () =>
        fireEvent.click(screen.getByRole("button", { name: "Resolução 400, art. 21, ver o trecho nos Bastidores" })),
      );

      expect(screen.getByRole("button", { name: "Bastidores", expanded: true })).toBe(toggle);
    });

    it("leaves an article with no passage as a label", async () => {
      await openConversation({ messages: [passengerMessage, agentMessage], steps: [] });

      expect(screen.getByText("Resolução 400, art. 21")).toBeTruthy();
      expect(screen.queryByRole("button", { name: /ver o trecho/ })).toBeNull();
    });

    it("forgets the request on leaving the conversation: coming back does not open the panel by itself", async () => {
      window.localStorage.setItem("layover.backstage.open", "0");
      vi.mocked(getConversation).mockResolvedValue({
        ...conversation,
        messages: [passengerMessage, agentMessage],
        steps: [searchStep],
      });
      search = "c=c1";
      const { rerender } = render(<ChatScreen />);
      const article = await screen.findByRole("button", { name: /ver o trecho nos Bastidores/ });
      await act(async () => fireEvent.click(article));
      // The visitor closes the panel again, then goes to the picker and comes back to the same conversation.
      await act(async () => fireEvent.click(screen.getByRole("button", { name: "Bastidores", expanded: true })));
      expect(screen.getByRole("button", { name: "Bastidores", expanded: false })).toBeTruthy();

      search = "";
      await act(async () => rerender(<ChatScreen />));
      await screen.findByRole("button", { name: /Voo atrasou 5 horas/ });
      search = "c=c1";
      await act(async () => rerender(<ChatScreen />));

      expect(await screen.findByRole("button", { name: "Bastidores", expanded: false })).toBeTruthy();
    });
  });
});
