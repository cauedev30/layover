// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { getConversation, listScenarios, sendMessage, startConversation } from "@/lib/api";
import type { ConversationView, Scenario } from "@/lib/api";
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
  replace.mockClear();
  vi.mocked(listScenarios).mockResolvedValue([scenario]);
  vi.mocked(startConversation).mockResolvedValue(conversation);
  vi.mocked(getConversation).mockResolvedValue(conversation);
});

afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

describe("ChatScreen", () => {
  it("shows the scenario cards enabled again after the URL goes back from a conversation to the picker", async () => {
    const { rerender } = render(<ChatScreen />);
    const card = await screen.findByRole("button", { name: /Voo atrasou 5 horas/ });

    await act(async () => fireEvent.click(card));
    expect(replace).toHaveBeenCalledWith("/?c=c1");

    // The URL gained the id: the conversation takes the place of the picker.
    await act(async () => rerender(<ChatScreen />));
    // The script of this fixture has no line left, so the link shows twice (the composer and the side column).
    expect((await screen.findAllByText("Escolher outra situação")).length).toBeGreaterThan(0);

    // "Escolher outra situação": same component, no id.
    search = "";
    await act(async () => rerender(<ChatScreen />));

    const again = await screen.findByRole("button", { name: /Voo atrasou 5 horas/ });
    expect((again as HTMLButtonElement).disabled).toBe(false);
    expect(screen.queryByText("Abrindo o atendimento…")).toBeNull();
  });

  describe("the composer follows the mode", () => {
    const LINE = "Meu voo atrasou 5 horas, quero meu dinheiro de volta.";

    async function open(overrides: Partial<ConversationView>) {
      vi.mocked(getConversation).mockResolvedValue({ ...conversation, ...overrides });
      search = "c=c1";
      render(<ChatScreen />);
      await screen.findAllByText("Escolher outra situação");
    }

    it("offers only the suggested line, and the banner, in a scripted conversation", async () => {
      await open({ mode: "scripted", suggested_messages: [LINE, "Outra fala."] });

      expect(screen.getByRole("button", { name: LINE })).toBeTruthy();
      expect(screen.getByText("Próxima fala do roteiro")).toBeTruthy();
      expect(screen.queryByRole("textbox")).toBeNull();
      expect(screen.getByText(/esta conversa segue um roteiro, sem IA/)).toBeTruthy();
    });

    it("says the script is over when no line is left", async () => {
      await open({ mode: "scripted", suggested_messages: [] });

      expect(screen.getByText("Fim do roteiro.")).toBeTruthy();
      expect(screen.getAllByRole("link", { name: "Escolher outra situação" })).toHaveLength(2);
    });

    it("says it waits for the attendant while the refund is pending, with no field and no line", async () => {
      await open({
        mode: "scripted",
        status: "awaiting_approval",
        pending_refund: { request_id: "r1", amount_cents: 124000 },
        suggested_messages: [LINE],
      });

      expect(screen.getAllByText("Aguardando a decisão do atendente").length).toBeGreaterThan(0);
      expect(screen.queryByRole("textbox")).toBeNull();
      expect(screen.queryByRole("button", { name: LINE })).toBeNull();
    });

    it("does not say it waits for the attendant while our own message is being answered", async () => {
      await open({ mode: "scripted", suggested_messages: [LINE] });
      vi.mocked(sendMessage).mockReturnValue(new Promise(() => undefined));
      // The thread scrolls to the new bubble; jsdom has no layout, so no such method.
      Element.prototype.scrollIntoView = vi.fn();

      await act(async () => fireEvent.click(screen.getByRole("button", { name: LINE })));

      expect(screen.queryByText("Aguardando a decisão do atendente")).toBeNull();
      expect(screen.queryByRole("button", { name: LINE })).toBeNull();
    });

    it("keeps the free-text field, with the line as a shortcut, in a live conversation", async () => {
      await open({ mode: "live", suggested_messages: [LINE] });

      expect(screen.getByLabelText("Mensagem")).toBeTruthy();
      expect(screen.getByRole("button", { name: LINE })).toBeTruthy();
      expect(screen.queryByText("Próxima fala do roteiro")).toBeNull();
      expect(screen.queryByText(/segue um roteiro/)).toBeNull();
    });
  });
});
