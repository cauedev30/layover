// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { ConversationView, Step } from "@/lib/api";
import { Backstage } from "./Backstage";

afterEach(cleanup);

const NOTICE = /No modo demonstração, as falas do agente vêm de um roteiro/;
const LEGACY = "Esta conversa começou antes do painel existir, então não há passos gravados.";
const WORKING = "O agente está trabalhando neste turno. Os passos aparecem aqui quando ele terminar.";
const SEAL = "Decidido pelo código, não pelo modelo";

function conversation(overrides: Partial<ConversationView> = {}): ConversationView {
  return {
    id: "c1",
    scenario_id: "delay-5h",
    status: "active",
    mode: "scripted",
    booking: {} as ConversationView["booking"],
    messages: [],
    pending_refund: null,
    suggested_messages: [],
    usage: { input_tokens: 0, output_tokens: 0, cost_usd: 0, model_ms: 0 },
    steps: [],
    ...overrides,
  };
}

const model = (turn: number, tool_calls: string[] = [], cost_usd = 0.0002): Step => ({
  kind: "model",
  node: "agent",
  turn,
  duration_ms: 900,
  input_tokens: 780,
  output_tokens: 22,
  cost_usd,
  tool_calls,
  limited: false,
});

const search: Step = {
  kind: "tool",
  node: "tools",
  turn: 1,
  duration_ms: 640,
  tool: "search_rules",
  args: { query: "atraso de voo" },
  ok: true,
  result: "…",
  passages: [
    { article: "21", heading: "Da reacomodação", text: "O transportador deverá oferecer…" },
    { article: "27", heading: "Da assistência", text: "O transportador deverá assegurar…" },
  ],
};

const policy: Step = {
  kind: "policy",
  node: "check_refund",
  turn: 2,
  duration_ms: 35,
  outcome: "needs_approval",
  amount_cents: 124_000,
  approval_limit_cents: 50_000,
  article: "Art. 21, I",
  basis: "DELAY",
  booking_code: "LAY001",
  denial: null,
  eligible: true,
};

const messages: ConversationView["messages"] = [
  { role: "passenger", text: "Meu voo atrasou 5 horas.", articles: [] },
  { role: "agent", text: "Sinto muito.", articles: ["21"] },
  { role: "passenger", text: "Prefiro o reembolso.", articles: [] },
];

function paused(): ConversationView {
  return conversation({
    status: "awaiting_approval",
    messages,
    steps: [model(1, ["search_rules"]), search, model(1), model(2, ["request_refund"]), policy],
  });
}

function show(view: ConversationView, open = true, onToggle = vi.fn()) {
  render(<Backstage conversation={view} open={open} onToggle={onToggle} />);
  return onToggle;
}

describe("Backstage", () => {
  it("shows the demo notice only in scripted mode", () => {
    show(conversation({ mode: "scripted" }));
    expect(screen.getByText(NOTICE)).toBeTruthy();
    cleanup();

    show(conversation({ mode: "live" }));
    expect(screen.queryByText(NOTICE)).toBeNull();
  });

  it("invites a visitor who has not spoken yet instead of claiming the conversation is old", () => {
    show(conversation());
    expect(
      screen.getByText("Os passos do agente aparecem aqui assim que você mandar a primeira mensagem."),
    ).toBeTruthy();
    expect(screen.queryByText(LEGACY)).toBeNull();
    // Nothing is lit: every node is idle.
    expect(document.querySelectorAll('[data-node][data-state="lit"]').length).toBe(0);
  });

  it("says the agent is working during the first turn, before any step is recorded", () => {
    show(conversation({ status: "running", messages: [messages[0]] }));
    expect(screen.getByText(WORKING)).toBeTruthy();
    expect(screen.queryByText(LEGACY)).toBeNull();
    cleanup();

    // The send is in flight and the server has not returned the message yet.
    render(<Backstage conversation={conversation()} working open onToggle={() => {}} />);
    expect(screen.getByText(WORKING)).toBeTruthy();
    expect(screen.queryByText(LEGACY)).toBeNull();
  });

  it("explains a conversation recorded before the panel existed", () => {
    show(conversation({ messages }));
    expect(screen.getByText(LEGACY)).toBeTruthy();
    // Nothing is lit: every node is idle.
    expect(document.querySelectorAll('[data-node][data-state="lit"]').length).toBe(0);
  });

  it("seals the policy decision as the code's, with its verdict and facts", () => {
    show(paused());
    const decision = screen.getByText(SEAL).parentElement?.parentElement as HTMLElement;
    expect(within(decision).getByText("Precisa de aprovação")).toBeTruthy();
    expect(within(decision).getByText("R$ 1.240,00")).toBeTruthy();
    expect(within(decision).getByText("Resolução 400, art. 21, I")).toBeTruthy();
    expect(within(decision).getByText("R$ 500,00 sem aprovação")).toBeTruthy();
  });

  it("opens the last turn, lists its steps in an ordered list and waits at the human approval", () => {
    show(paused());
    const second = screen.getByRole("button", { name: /Turno 2/ });
    expect(second.getAttribute("aria-expanded")).toBe("true");
    expect(screen.getByRole("button", { name: /Turno 1/ }).getAttribute("aria-expanded")).toBe("false");

    const list = screen.getByRole("list", { name: "Passos do turno 2" });
    expect(list.tagName).toBe("OL");
    expect(within(list).getByText("Esperando um atendente")).toBeTruthy();
    expect(second.textContent).toContain("parado na aprovação");

    const waiting = document.querySelector('[data-node="human_approval"][data-state="waiting"]');
    expect(waiting).not.toBeNull();
  });

  it("opens another turn on click, lights its path and keeps it as new turns arrive", () => {
    const view = paused();
    const { rerender } = render(<Backstage conversation={view} open onToggle={() => {}} />);
    fireEvent.click(screen.getByRole("button", { name: /Turno 1/ }));
    expect(screen.getByRole("button", { name: /Turno 1/ }).getAttribute("aria-expanded")).toBe("true");
    expect(document.querySelector('[data-node="tools"]')?.getAttribute("data-state")).toBe("lit");
    expect(document.querySelector('[data-node="human_approval"]')?.getAttribute("data-state")).toBe(
      "idle",
    );

    rerender(
      <Backstage
        conversation={{ ...view, steps: [...view.steps, model(3)] }}
        open
        onToggle={() => {}}
      />,
    );
    expect(screen.getByRole("button", { name: /Turno 1/ }).getAttribute("aria-expanded")).toBe("true");
    expect(screen.getByRole("button", { name: /Turno 3/ }).getAttribute("aria-expanded")).toBe("false");
  });

  it("shows the rule search with the cited article highlighted, behind a button", () => {
    show(paused());
    fireEvent.click(screen.getByRole("button", { name: /Turno 1/ }));
    const toggle = screen.getByRole("button", { name: "Ver os 2 trechos" });
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(toggle);
    expect(screen.getByRole("button", { name: "Esconder" }).getAttribute("aria-expanded")).toBe("true");
    expect(screen.getAllByText("citado na resposta")).toHaveLength(1);
    expect(screen.getByText("Resolução 400, art. 21")).toBeTruthy();
  });

  it("the title button tells whether the panel is open and flips it", () => {
    const onToggle = show(paused(), false);
    const button = screen.getByRole("button", { name: "Bastidores" });
    expect(button.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(button);
    expect(onToggle).toHaveBeenCalledOnce();
  });

  it("describes the graph with a title", () => {
    show(paused());
    expect(screen.getByRole("img", { name: /Grafo do agente/ })).toBeTruthy();
  });

  it("adds tokens and cost in live mode, and none in scripted mode", () => {
    show({ ...paused(), mode: "live" });
    expect(screen.getByText("Conversa até aqui:")).toBeTruthy();
    expect(screen.getByText(/chamadas ao modelo/).textContent).toBe("3 chamadas ao modelo");
    expect(screen.getAllByText(/tokens de entrada/).length).toBeGreaterThan(0);
    cleanup();

    show(paused());
    expect(screen.queryByText("Conversa até aqui:")).toBeNull();
    expect(screen.getAllByText("Fala do roteiro, sem modelo e sem custo").length).toBeGreaterThan(0);
  });
});

describe("Backstage step copy", () => {
  const approval = (turn: number, note: string | null = null): Step => ({
    kind: "approval",
    node: "human_approval",
    turn,
    duration_ms: 4,
    approved: true,
    note,
    waited_seconds: 12,
  });
  const refund = (turn: number): Step => ({
    kind: "refund",
    node: "execute_refund",
    turn,
    duration_ms: 20,
    amount_cents: 124_000,
    outcome: "executed",
  });
  const booking: Step = {
    kind: "tool",
    node: "tools",
    turn: 1,
    duration_ms: 12,
    tool: "get_booking",
    args: { booking_code: "LAY001" },
    ok: true,
    result: "Booking LAY001, passenger Ana, status CONFIRMED",
    passages: [],
  };

  it("calls the attendant's text a reason, as the field is named", () => {
    show(conversation({ messages, steps: [model(2), policy, approval(2, "Dados não conferem.")] }));
    expect(screen.getByText(/Motivo:/)).toBeTruthy();
    expect(screen.queryByText(/Nota:/)).toBeNull();
  });

  it("says the tool's text is in English because that is what the model reads", () => {
    show(conversation({ messages, steps: [model(1, ["get_booking"]), booking] }));
    expect(screen.getByRole("button", { name: /Ver o texto que o modelo recebeu/ })).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Ver resultado/ })).toBeNull();
    expect(screen.getByText(/em inglês, como o modelo lê/)).toBeTruthy();
  });

  it("promises a single payment on both paths, and the replay only where there was a pause", () => {
    show(conversation({ messages, steps: [model(2), policy, approval(2), refund(2)] }));
    expect(
      screen.getByText("Registrado uma vez só no livro de reembolsos, mesmo se a retomada se repetir"),
    ).toBeTruthy();
    cleanup();

    show(conversation({ messages, steps: [model(2), refund(2)] }));
    expect(screen.getByText("Registrado uma vez só no livro de reembolsos")).toBeTruthy();
    expect(screen.queryByText(/retomada/)).toBeNull();
  });
});

describe("Backstage on a phone", () => {
  function phone() {
    vi.stubGlobal("matchMedia", () => ({
      matches: false,
      addEventListener: () => {},
      removeEventListener: () => {},
    }));
  }

  afterEach(() => {
    vi.unstubAllGlobals();
    document.body.style.overflow = "";
  });

  it("opens full screen from a button, focuses the way back, and Escape closes it", () => {
    phone();
    show(paused());
    expect(screen.queryByRole("dialog")).toBeNull();
    const open = screen.getByRole("button", { name: "Ver bastidores" });
    expect(open.getAttribute("aria-expanded")).toBe("false");

    fireEvent.click(open);
    const dialog = screen.getByRole("dialog", { name: "Bastidores" });
    expect(document.activeElement).toBe(within(dialog).getByRole("button", { name: "Voltar à conversa" }));
    expect(document.body.style.overflow).toBe("hidden");
    expect(within(dialog).getByText(SEAL)).toBeTruthy();

    fireEvent.keyDown(dialog, { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.body.style.overflow).toBe("");
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Ver bastidores" }));
  });

  it("still closes on Escape after focus fell back to the page (a click on plain text)", () => {
    phone();
    show(paused());
    fireEvent.click(screen.getByRole("button", { name: "Ver bastidores" }));
    const dialog = screen.getByRole("dialog", { name: "Bastidores" });

    // What a browser does when the visitor taps text: the focused button blurs and focus goes to `body`.
    fireEvent.click(within(dialog).getByText("O que o agente fez em cada turno, passo a passo"));
    (document.activeElement as HTMLElement).blur();
    expect(document.activeElement).toBe(document.body);

    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Ver bastidores" }));
  });

  it("keeps Tab inside the panel after focus fell back to the page", () => {
    phone();
    show(paused());
    fireEvent.click(screen.getByRole("button", { name: "Ver bastidores" }));
    const dialog = screen.getByRole("dialog", { name: "Bastidores" });
    (document.activeElement as HTMLElement).blur();

    fireEvent.keyDown(document.body, { key: "Tab" });
    expect(dialog.contains(document.activeElement)).toBe(true);
  });

  it("closes from the way-back button", () => {
    phone();
    show(paused());
    fireEvent.click(screen.getByRole("button", { name: "Ver bastidores" }));
    fireEvent.click(screen.getByRole("button", { name: "Voltar à conversa" }));
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});
