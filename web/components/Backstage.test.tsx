// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { StrictMode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { ConversationView, Step } from "@/lib/api";
import { Backstage, type PassageFocus } from "./Backstage";

afterEach(cleanup);

const NOTICE = /No modo demonstração, as falas do agente vêm de um roteiro/;
const LEGACY = "Esta conversa começou antes do painel existir, então não há passos gravados.";
const WORKING = "O agente está trabalhando. Os passos aparecem aqui conforme ele avança.";
const SUBTITLE_BEFORE = "Este é o agente por dentro (LangGraph). Mande a mensagem e o caminho acende.";
const SUBTITLE_AFTER = "O caminho que o agente percorreu no grafo do LangGraph.";
const DIVISION = "O valor vem da reserva e o limite, da configuração. O modelo não escreve nenhum dos dois.";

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

  it("shows the policy decision as a row: title, caption and the code's tag, with the technical part closed", () => {
    show(paused());
    expect(screen.getByText("Conferiu o direito e o valor")).toBeTruthy();
    expect(screen.getByText("Código, não IA")).toBeTruthy();
    expect(
      screen.getByText("Há direito (Art. 21, I), mas o valor passa de R$ 500,00. Precisa de uma pessoa."),
    ).toBeTruthy();
    expect(screen.getByRole("button", { name: "Detalhes" }).getAttribute("aria-expanded")).toBe("false");
  });

  it("opens the last turn, lists its steps in an ordered list and waits at the human approval", () => {
    show(paused());
    const second = screen.getByRole("button", { name: /Turno 2/ });
    expect(second.getAttribute("aria-expanded")).toBe("true");
    expect(screen.getByRole("button", { name: /Turno 1/ }).getAttribute("aria-expanded")).toBe("false");

    const list = screen.getByRole("list", { name: "Passos do turno 2" });
    expect(list.tagName).toBe("OL");
    expect(within(list).getByText("Parou e espera a sua decisão")).toBeTruthy();
    expect(within(list).getByText("Human-in-the-loop")).toBeTruthy();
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
    show({ ...paused(), mode: "live" });
    fireEvent.click(screen.getByRole("button", { name: /Turno 1/ }));
    const toggle = screen.getByRole("button", { name: "Ver os 2 trechos" });
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(toggle);
    expect(screen.getByRole("button", { name: "Esconder" }).getAttribute("aria-expanded")).toBe("true");
    expect(screen.getAllByText("citado na resposta")).toHaveLength(1);
    expect(screen.getByText("Resolução 400, art. 21")).toBeTruthy();
    expect(screen.getByText(/Busca escrita pelo modelo: “atraso de voo”/)).toBeTruthy();
    // The small article labels that used to sit outside the button are gone.
    expect(screen.queryByText("art. 21")).toBeNull();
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

  it("explains the graph before and after the first message, and has no caption under it", () => {
    show(conversation());
    expect(screen.getByText(SUBTITLE_BEFORE)).toBeTruthy();
    cleanup();

    show(paused());
    expect(screen.getByText(SUBTITLE_AFTER)).toBeTruthy();
    expect(screen.queryByText(SUBTITLE_BEFORE)).toBeNull();
    expect(screen.queryByText(/Desenho gerado do grafo/)).toBeNull();
    expect(document.querySelector("figure")).not.toBeNull();
  });

  it("puts the scripted notice after the turns, at the end of the scrolling area", () => {
    show(paused());
    const scroll = document.querySelector("[data-backstage-scroll]") as HTMLElement;
    const notice = screen.getByText(NOTICE);
    const lastTurn = screen.getByRole("button", { name: /Turno 2/ });
    expect(scroll.contains(notice)).toBe(true);
    expect(lastTurn.compareDocumentPosition(notice) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });
});

describe("Backstage footer", () => {
  const totals = (label: string) => screen.getByText(label);

  it("sits outside the scrolling area, which holds the title, the graph and the turns", () => {
    show({ ...paused(), mode: "live" });
    const scroll = document.querySelector("[data-backstage-scroll]") as HTMLElement;
    expect(scroll.contains(screen.getByRole("heading", { name: "Bastidores" }))).toBe(true);
    expect(scroll.contains(screen.getByRole("img", { name: /Grafo do agente/ }))).toBe(true);
    expect(scroll.contains(screen.getByRole("button", { name: /Turno 1/ }))).toBe(true);
    expect(scroll.contains(totals("custo da conversa"))).toBe(false);
    expect(scroll.contains(totals("tokens"))).toBe(false);
  });

  it("shows tokens, cost and model calls in live mode, value over label", () => {
    show({ ...paused(), mode: "live" });
    expect(totals("tokens").textContent).toBe("2.406tokens");
    expect(totals("custo da conversa").textContent).toBe("US$ 0,0006custo da conversa");
    expect(totals("chamadas ao modelo").textContent).toBe("3chamadas ao modelo");
  });

  it("says 'chamada' for a single model call", () => {
    show(conversation({ mode: "live", messages: [messages[0]], steps: [model(1)] }));
    expect(totals("chamada ao modelo").textContent).toBe("1chamada ao modelo");
  });

  it("says in scripted mode that there is no model and no cost", () => {
    show(paused());
    expect(screen.getByText("Roteiro, sem modelo e sem custo")).toBeTruthy();
    expect(screen.queryByText("custo da conversa")).toBeNull();
  });

  it("shows nothing before the first step", () => {
    show(conversation({ mode: "live" }));
    expect(screen.queryByText("custo da conversa")).toBeNull();
    cleanup();
    show(conversation());
    expect(screen.queryByText("Roteiro, sem modelo e sem custo")).toBeNull();
  });

  it("stays visible with the panel closed, while the body is hidden", () => {
    show({ ...paused(), mode: "live" }, false);
    const footer = totals("custo da conversa");
    expect(footer.closest("[hidden]")).toBeNull();
    expect(screen.getByRole("heading", { name: "Bastidores" }).closest("[hidden]")).toBeNull();
    expect(screen.getByRole("button", { name: /Turno 1/, hidden: true }).closest("[hidden]")).not.toBeNull();
  });

  it("follows the steps as they arrive during a turn", () => {
    const view = conversation({ mode: "live", status: "running", messages: [messages[0]], steps: [model(1, ["get_booking"])] });
    const { rerender } = render(<Backstage conversation={view} open onToggle={() => {}} working />);
    expect(totals("tokens").textContent).toBe("802tokens");
    rerender(
      <Backstage conversation={{ ...view, steps: [...view.steps, model(1)] }} open onToggle={() => {}} working />,
    );
    expect(totals("tokens").textContent).toBe("1.604tokens");
  });
});

describe("Backstage rows and details", () => {
  const search2: Step = {
    ...search,
    args: { query: "bagagem extraviada" },
    passages: [{ article: "27", heading: "Da assistência", text: "Só um trecho veio." }],
  };

  it("keeps the technical part of a tool closed by default, and opens it with the model's line", () => {
    show({ ...paused(), mode: "live" });
    fireEvent.click(screen.getByRole("button", { name: /Turno 1/ }));
    const details = screen.getAllByRole("button", { name: /Ver os 2 trechos|Detalhes/ });
    expect(details.every((button) => button.getAttribute("aria-expanded") === "false")).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Ver os 2 trechos" }));
    expect(
      screen.getByText("O modelo escolheu esta ferramenta: 0,9 s, 802 tokens, US$ 0,0002."),
    ).toBeTruthy();
    expect(screen.getByText("search_rules")).toBeTruthy();
  });

  it("opens a policy row's details with the amount and who writes what", () => {
    show({ ...paused(), mode: "live" });
    const button = screen.getByRole("button", { name: "Detalhes" });
    fireEvent.click(button);
    expect(button.textContent).toBe("Esconder");
    // The graph also writes the code names, so look inside the row.
    const row = screen.getByText("Conferiu o direito e o valor").closest("li") as HTMLElement;
    expect(within(row).getByText("check_refund")).toBeTruthy();
    expect(screen.getByText("Valor: R$ 1.240,00")).toBeTruthy();
    expect(screen.getByText(DIVISION)).toBeTruthy();
    expect(screen.getByText("O modelo pediu o reembolso: 0,9 s, 802 tokens, US$ 0,0002.")).toBeTruthy();
  });

  it("leaves the amount out of the policy details when the code had none", () => {
    show(
      conversation({
        messages,
        steps: [model(2, ["request_refund"]), { ...policy, outcome: "denied", amount_cents: null, denial: "DELAY_NOT_OVER_4H" }],
      }),
    );
    fireEvent.click(screen.getByRole("button", { name: "Detalhes" }));
    expect(screen.queryByText(/^Valor:/)).toBeNull();
    expect(screen.getByText(DIVISION)).toBeTruthy();
  });

  it("gives a tool its arguments, the English text, the time and the model's line", () => {
    const booking: Step = {
      kind: "tool",
      node: "tools",
      turn: 1,
      duration_ms: 12,
      tool: "get_booking",
      args: { booking_code: "LAY001" },
      ok: true,
      result: "Booking LAY001, passenger Ana",
      passages: [],
    };
    show({ ...conversation({ messages, steps: [model(1, ["get_booking"]), booking] }), mode: "live" });
    fireEvent.click(screen.getByRole("button", { name: "Detalhes" }));
    expect(screen.getByText("get_booking")).toBeTruthy();
    expect(screen.getByText("LAY001")).toBeTruthy();
    expect(screen.getByText(/em inglês, como o modelo lê/)).toBeTruthy();
    expect(screen.getByText("Booking LAY001, passenger Ana")).toBeTruthy();
    expect(screen.getByText("Executada em 12 ms")).toBeTruthy();
    expect(screen.getByText(/O modelo escolheu esta ferramenta:/)).toBeTruthy();
  });

  it("names a refused tool 'Recusada'", () => {
    const refused: Step = { ...search, tool: "rebook", args: { flight: "X" }, ok: false, passages: null, result: "Refused" };
    show(conversation({ messages, steps: [model(1, ["rebook"]), refused] }));
    fireEvent.click(screen.getByRole("button", { name: "Detalhes" }));
    expect(screen.getByText("Recusada")).toBeTruthy();
  });

  it("says in scripted mode that the choice came from the script", () => {
    show(paused());
    fireEvent.click(screen.getByRole("button", { name: /Turno 1/ }));
    fireEvent.click(screen.getByRole("button", { name: "Ver os 2 trechos" }));
    expect(screen.getAllByText("Escolha do roteiro, sem modelo e sem custo.").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Fala do roteiro, sem modelo e sem custo.").length).toBeGreaterThan(0);
  });

  it("says in scripted mode that the search came from the script, not from a model", () => {
    show({ ...paused(), mode: "scripted" });
    fireEvent.click(screen.getByRole("button", { name: /Turno 1/ }));
    fireEvent.click(screen.getByRole("button", { name: "Ver os 2 trechos" }));
    expect(screen.getByText("Busca do roteiro: “atraso de voo”")).toBeTruthy();
    expect(screen.queryByText(/escrita pelo modelo/)).toBeNull();
  });

  it("gives an answer its figures, and no line for a tool row without a model call", () => {
    show({ ...paused(), mode: "live" });
    fireEvent.click(screen.getByRole("button", { name: /Turno 1/ }));
    const answer = screen.getByText("Respondeu ao passageiro").closest("li") as HTMLElement;
    fireEvent.click(within(answer).getByRole("button", { name: "Detalhes" }));
    expect(within(answer).getByText("agent")).toBeTruthy();
    expect(within(answer).getByText("0,9 s, 802 tokens, US$ 0,0002.")).toBeTruthy();
  });

  it("has no details on the pause, the approval or the payment", () => {
    const approved: Step = { kind: "approval", node: "human_approval", turn: 2, duration_ms: 3, approved: true, note: null, waited_seconds: 12 };
    const paid: Step = { kind: "refund", node: "execute_refund", turn: 2, duration_ms: 20, amount_cents: 124_000, outcome: "executed" };
    show(conversation({ messages, steps: [model(2, ["request_refund"]), policy, approved, paid] }));
    for (const title of ["Uma pessoa aprovou", "Pagou R$ 1.240,00"]) {
      const item = screen.getByText(title).closest("li") as HTMLElement;
      expect(within(item).queryByRole("button")).toBeNull();
    }
    cleanup();
    show(paused());
    const pause = screen.getByText("Parou e espera a sua decisão").closest("li") as HTMLElement;
    expect(within(pause).queryByRole("button")).toBeNull();
  });

  it("keeps two searches apart: each has its own button and opening one leaves the other closed", () => {
    show(
      conversation({
        mode: "live",
        messages,
        steps: [model(1, ["search_rules"]), search, model(1, ["search_rules"]), search2, model(1)],
      }),
    );
    fireEvent.click(screen.getByRole("button", { name: /Turno 1/ }));
    const two = screen.getByRole("button", { name: "Ver os 2 trechos" });
    const one = screen.getByRole("button", { name: "Ver o trecho" });
    fireEvent.click(one);
    expect(one.getAttribute("aria-expanded")).toBe("true");
    expect(two.getAttribute("aria-expanded")).toBe("false");
    expect(screen.getByText(/Busca escrita pelo modelo: “bagagem extraviada”/)).toBeTruthy();
  });
});

describe("Backstage passages the code wrote", () => {
  const WRITTEN = "O código escreveu o artigo; este é o texto dele.";
  const art21 = { article: "21", heading: "Art. 21", text: "Art. 21. O transportador deverá oferecer…" };
  const art28 = { article: "28", heading: "Art. 28", text: "Art. 28. A reacomodação será gratuita…" };

  function withNotice(): ConversationView {
    const asked = model(2, ["request_refund"]);
    const written = { ...policy, passages: [art21] } as Step;
    return conversation({ status: "awaiting_approval", messages, steps: [asked, written] });
  }

  it("shows the passage of a policy step the way a search shows its passages", () => {
    show(withNotice());
    const row = screen.getByText("Conferiu o direito e o valor").closest("li") as HTMLElement;
    const button = within(row).getByRole("button", { name: "Ver o trecho" });
    expect(button.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(button);
    expect(button.getAttribute("aria-expanded")).toBe("true");
    expect(within(row).getByText(WRITTEN)).toBeTruthy();
    expect(within(row).getByText("Art. 21. O transportador deverá oferecer…")).toBeTruthy();
    // The usual details are still there next to it.
    expect(within(row).getByRole("button", { name: "Detalhes" })).toBeTruthy();
  });

  it("shows the passages of a reply the code added a notice to, on the answer row", () => {
    const answer = { ...(model(1) as Extract<Step, { kind: "model" }>), passages: [art21, art28] };
    show(conversation({ messages, steps: [answer] }));
    const row = screen.getByText("Respondeu ao passageiro").closest("li") as HTMLElement;
    fireEvent.click(within(row).getByRole("button", { name: "Ver os 2 trechos" }));
    expect(within(row).getByText(WRITTEN)).toBeTruthy();
    expect(within(row).getByText("Art. 28. A reacomodação será gratuita…")).toBeTruthy();
  });

  it("shows the Art. 29 passage on the payment row of a paid refund", () => {
    const art29 = { article: "29", heading: "Art. 29", text: "Art. 29. O reembolso será feito em até sete dias…" };
    const paid = {
      kind: "refund",
      node: "execute_refund",
      turn: 1,
      duration_ms: 20,
      amount_cents: 124_000,
      outcome: "executed",
      passages: [art29],
    } as Step;
    show(conversation({ messages, steps: [model(1), paid] }));
    const row = screen.getByText(/^Pagou /).closest("li") as HTMLElement;
    fireEvent.click(within(row).getByRole("button", { name: "Ver o trecho" }));
    expect(within(row).getByText(WRITTEN)).toBeTruthy();
    expect(within(row).getByText("Art. 29. O reembolso será feito em até sete dias…")).toBeTruthy();
  });

  it("shows the art. 21 passage on the booking lookup row, next to its details", () => {
    const lookup = {
      kind: "tool",
      node: "tools",
      turn: 1,
      duration_ms: 12,
      tool: "get_booking",
      args: { booking_code: "LAY001" },
      ok: true,
      result:
        "Booking LAY001, passenger Ana, status CONFIRMED. Under Art. 21, I of Resolution 400 the passenger chooses between rebooking, a refund and another means of transport.",
      passages: [art21],
    } as Step;
    show(conversation({ messages, steps: [model(1, ["get_booking"]), lookup] }));
    const row = screen.getByText("Consultou a reserva").closest("li") as HTMLElement;
    expect(within(row).getByText(/o que o Art\. 21 diz sobre este voo/)).toBeTruthy();
    const button = within(row).getByRole("button", { name: "Ver o trecho" });
    fireEvent.click(button);
    expect(button.getAttribute("aria-expanded")).toBe("true");
    expect(within(row).getByText(WRITTEN)).toBeTruthy();
    expect(within(row).getByText("Art. 21. O transportador deverá oferecer…")).toBeTruthy();
    expect(within(row).getByRole("button", { name: "Detalhes" })).toBeTruthy();
  });

  it("has no passage button on a step that has none", () => {
    show(conversation({ messages, steps: [model(2, ["request_refund"]), policy] }));
    expect(screen.queryByRole("button", { name: /Ver o trecho|Ver os \d+ trechos/ })).toBeNull();
    expect(screen.queryByText(WRITTEN)).toBeNull();
  });

  it("opens and focuses the passage of a policy step when a badge asks for it", () => {
    vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockReturnValue({
      top: 0, bottom: 50, left: 0, right: 0, width: 0, height: 50, x: 0, y: 0, toJSON: () => ({}),
    });
    const view = withNotice();
    const asked: PassageFocus = { turn: 2, step: 1, passage: 0, request: 1 };
    const utils = render(<Backstage conversation={view} open onToggle={() => {}} focus={null} />);
    utils.rerender(<Backstage conversation={view} open onToggle={() => {}} focus={asked} />);
    const box = screen.getByText("Art. 21. O transportador deverá oferecer…").parentElement as HTMLElement;
    expect(box.hasAttribute("data-passage-focus")).toBe(true);
    expect(within(box.closest("li") as HTMLElement).getByRole("button", { name: "Esconder" }).getAttribute("aria-expanded")).toBe("true");
    expect(document.activeElement).toBe(box);
    vi.restoreAllMocks();
  });
});

describe("Backstage current node", () => {
  const running = () =>
    conversation({
      status: "running",
      messages: [messages[0]],
      steps: [model(1, ["get_booking"])],
    });

  it("fills the node the agent is at and says so in the graph's description", () => {
    show(running());
    const node = document.querySelector('g[data-node="tools"]');
    expect(node?.getAttribute("data-state")).toBe("current");
    expect(document.getElementById("graph-desc")?.textContent).toBe("O agente está agora no nó Ferramentas.");
    expect(screen.getByRole("button", { name: /Turno 1/ }).textContent).toContain("em andamento");
  });

  it("starts at the model while no step exists", () => {
    show(conversation({ status: "running", messages: [messages[0]] }));
    expect(document.querySelector('g[data-node="agent"]')?.getAttribute("data-state")).toBe("current");
  });

  it("has no current node when nothing runs, and the waiting node wins over it", () => {
    show(paused());
    expect(document.querySelector('g[data-state="current"]')).toBeNull();
    expect(document.querySelector('g[data-node="human_approval"]')?.getAttribute("data-state")).toBe(
      "waiting",
    );
  });

  it("has no current node on an older turn the visitor opened", () => {
    show({ ...running(), steps: [model(1), model(2, ["get_booking"])], messages: [messages[0], messages[1], messages[2]] });
    fireEvent.click(screen.getByRole("button", { name: /Turno 1/ }));
    expect(document.querySelector('g[data-state="current"]')).toBeNull();
  });
});

describe("Backstage follows the work", () => {
  it("goes back to the newest turn when the agent starts working, and then stays where the visitor goes", () => {
    const view = paused();
    const { rerender } = render(<Backstage conversation={view} open onToggle={() => {}} />);
    fireEvent.click(screen.getByRole("button", { name: /Turno 1/ }));
    expect(screen.getByRole("button", { name: /Turno 1/ }).getAttribute("aria-expanded")).toBe("true");

    rerender(<Backstage conversation={view} open onToggle={() => {}} working />);
    expect(screen.getByRole("button", { name: /Turno 2/ }).getAttribute("aria-expanded")).toBe("true");

    fireEvent.click(screen.getByRole("button", { name: /Turno 1/ }));
    rerender(
      <Backstage conversation={{ ...view, steps: [...view.steps, model(3)] }} open onToggle={() => {}} working />,
    );
    expect(screen.getByRole("button", { name: /Turno 1/ }).getAttribute("aria-expanded")).toBe("true");
  });

  it("gives the turn of a new message a card with the working text before any step exists", () => {
    const view = conversation({ messages: [messages[0]] });
    render(<Backstage conversation={view} open onToggle={() => {}} working />);
    const card = screen.getByRole("button", { name: /Turno 1/ }).parentElement as HTMLElement;
    expect(within(card).getByText(WORKING)).toBeTruthy();
    expect(card.textContent).toContain("em andamento");
  });
});

describe("Backstage step copy", () => {
  const approval = (turn: number, note: string | null = null, approved = true): Step => ({
    kind: "approval",
    node: "human_approval",
    turn,
    duration_ms: 4,
    approved,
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

  it("calls the person's text a reason, as the field is named", () => {
    show(conversation({ messages, steps: [model(2), policy, approval(2, "Dados não conferem.", false)] }));
    expect(screen.getByText("Uma pessoa recusou")).toBeTruthy();
    expect(screen.getByText(/Motivo:/)).toBeTruthy();
    expect(screen.queryByText(/Nota:/)).toBeNull();
  });

  it("says the tool's text is in English because that is what the model reads", () => {
    show(conversation({ messages, steps: [model(1, ["get_booking"]), booking] }));
    expect(screen.getByRole("button", { name: "Detalhes" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Ver o texto que o modelo recebeu/ })).toBeNull();
    expect(screen.getByText(/em inglês, como o modelo lê/)).toBeTruthy();
  });

  it("promises a single payment on both paths, and the replay only where there was a pause", () => {
    show(conversation({ messages, steps: [model(2), policy, approval(2), refund(2)] }));
    expect(screen.getByText("Pago uma vez só: a trava impede pagar de novo, mesmo que a aprovação chegue repetida.")).toBeTruthy();
    cleanup();

    show(conversation({ messages, steps: [model(2), refund(2)] }));
    expect(screen.getByText("Pago uma vez só: a trava impede pagar de novo.")).toBeTruthy();
    expect(screen.queryByText(/aprovação chegue repetida/)).toBeNull();
  });
});

function phone() {
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener: () => {},
    removeEventListener: () => {},
  }));
}

describe("Backstage focus", () => {
  // The search of turn 1 is step 1 of that turn; its second passage is article 27.
  const aim = (request: number, overrides: Partial<PassageFocus> = {}): PassageFocus => ({
    turn: 1,
    step: 1,
    passage: 1,
    request,
    ...overrides,
  });
  const PASSAGE = "O transportador deverá assegurar…";
  const passageBox = () => screen.getByText(PASSAGE).parentElement as HTMLElement;

  afterEach(() => {
    Reflect.deleteProperty(HTMLElement.prototype, "scrollIntoView");
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    document.body.style.overflow = "";
  });

  // jsdom has no layout: the scrolling area starts at y=100 and the passage at y=400.
  function mockLayout() {
    vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
      const top = this.hasAttribute("data-backstage-scroll") ? 100 : this.hasAttribute("data-passage-focus") ? 400 : 0;
      return { top, bottom: top + 50, left: 0, right: 0, width: 0, height: 50, x: 0, y: top, toJSON: () => ({}) };
    });
  }

  function mount(focus: PassageFocus | null, open = true, onToggle = vi.fn()) {
    const view = paused();
    const utils = render(<Backstage conversation={view} open={open} onToggle={onToggle} focus={focus} />);
    const again = (next: PassageFocus | null, nextOpen = open) =>
      utils.rerender(<Backstage conversation={view} open={nextOpen} onToggle={onToggle} focus={next} />);
    return { onToggle, again };
  }

  it("shows the passage's turn, opens its passages and moves the keyboard focus to it", () => {
    mockLayout();
    const { again } = mount(null);
    expect(screen.getByRole("button", { name: /Turno 2/ }).getAttribute("aria-expanded")).toBe("true");
    again(aim(1));
    expect(screen.getByRole("button", { name: /Turno 1/ }).getAttribute("aria-expanded")).toBe("true");
    expect(screen.getByRole("button", { name: "Esconder" }).getAttribute("aria-expanded")).toBe("true");
    expect(document.activeElement).toBe(passageBox());
    expect(passageBox().getAttribute("tabindex")).toBe("-1");
  });

  it("scrolls only the panel's own area, from the rectangles, and never the page", () => {
    mockLayout();
    // jsdom has no `scrollIntoView`; a spy tells whether the panel ever calls it.
    const scrollIntoView = vi.fn();
    Object.defineProperty(HTMLElement.prototype, "scrollIntoView", { value: scrollIntoView, configurable: true });
    const focusSpy = vi.spyOn(HTMLElement.prototype, "focus");
    const { again } = mount(null);
    const scroll = document.querySelector("[data-backstage-scroll]") as HTMLElement;
    expect(scroll.scrollTop).toBe(0);
    again(aim(1));
    // 400 - 100 minus the 12 px breathing room.
    expect(scroll.scrollTop).toBe(288);
    expect(scrollIntoView).not.toHaveBeenCalled();
    expect(focusSpy).toHaveBeenCalledWith({ preventScroll: true });
  });

  it("opens a closed panel once and scrolls only after the passage is visible", () => {
    mockLayout();
    const { onToggle, again } = mount(null, false);
    const scroll = document.querySelector("[data-backstage-scroll]") as HTMLElement;
    again(aim(1));
    expect(onToggle).toHaveBeenCalledOnce();
    // Still closed: nothing to scroll to yet.
    expect(scroll.scrollTop).toBe(0);
    again(aim(1), true);
    expect(scroll.scrollTop).toBe(288);
    expect(document.activeElement).toBe(passageBox());
    expect(onToggle).toHaveBeenCalledOnce();
  });

  it("does not toggle an open panel", () => {
    mockLayout();
    const { onToggle, again } = mount(null);
    again(aim(1));
    expect(onToggle).not.toHaveBeenCalled();
  });

  it("handles each request once, also when React runs effects twice", () => {
    mockLayout();
    const onToggle = vi.fn();
    const view = paused();
    const { rerender } = render(
      <StrictMode>
        <Backstage conversation={view} open={false} onToggle={onToggle} focus={null} />
      </StrictMode>,
    );
    rerender(
      <StrictMode>
        <Backstage conversation={view} open={false} onToggle={onToggle} focus={aim(1)} />
      </StrictMode>,
    );
    expect(onToggle).toHaveBeenCalledOnce();
  });

  it("opens the same passage again on a new request, even if the visitor closed it", () => {
    mockLayout();
    const { again, onToggle } = mount(null);
    again(aim(1));
    fireEvent.click(screen.getByRole("button", { name: "Esconder" }));
    expect(screen.getByRole("button", { name: "Ver os 2 trechos" }).getAttribute("aria-expanded")).toBe("false");

    // The same request again changes nothing.
    again(aim(1));
    expect(screen.getByRole("button", { name: "Ver os 2 trechos" }).getAttribute("aria-expanded")).toBe("false");

    again(aim(2));
    expect(screen.getByRole("button", { name: "Esconder" }).getAttribute("aria-expanded")).toBe("true");
    expect(onToggle).not.toHaveBeenCalled();
  });

  it("does nothing when the request points nowhere", () => {
    mockLayout();
    const { again, onToggle } = mount(null, false);
    again(aim(1, { turn: 9 }));
    again(aim(2, { step: 7 }));
    again(aim(3, { passage: 5 }));
    // Step 0 of turn 1 is a model call, not a search.
    again(aim(4, { step: 0 }));
    expect(onToggle).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: /Turno 2/, hidden: true }).getAttribute("aria-expanded")).toBe("true");
  });

  it("opens the full-screen panel on a phone, and gives the focus back to what had it when it closes", () => {
    phone();
    mockLayout();
    const view = paused();
    const tree = (focus: PassageFocus | null) => (
      <>
        <button type="button">art. 27</button>
        <Backstage conversation={view} open onToggle={() => {}} focus={focus} />
      </>
    );
    const { rerender } = render(tree(null));
    const label = screen.getByRole("button", { name: "art. 27" });
    label.focus();
    expect(screen.queryByRole("dialog")).toBeNull();

    rerender(tree(aim(1)));
    const dialog = screen.getByRole("dialog", { name: "Bastidores" });
    expect(within(dialog).getByRole("button", { name: /Turno 1/ }).getAttribute("aria-expanded")).toBe("true");
    expect(within(dialog).getByRole("button", { name: "Esconder" })).toBeTruthy();
    const scroll = dialog.querySelector("[data-backstage-scroll]") as HTMLElement;
    expect(scroll.scrollTop).toBe(288);

    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.activeElement).toBe(label);

    // The request was for that visit: opened again from the button, the passages are folded.
    fireEvent.click(screen.getByRole("button", { name: "Ver bastidores" }));
    expect(screen.getByRole("button", { name: "Ver os 2 trechos" }).getAttribute("aria-expanded")).toBe("false");
  });
});

describe("Backstage on a phone", () => {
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
    expect(within(dialog).getByText("Conferiu o direito e o valor")).toBeTruthy();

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
    fireEvent.click(within(dialog).getByText(SUBTITLE_AFTER));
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

  it("keeps the footer outside the scrolling area of the full-screen panel", () => {
    phone();
    show({ ...paused(), mode: "live" });
    fireEvent.click(screen.getByRole("button", { name: "Ver bastidores" }));
    const dialog = screen.getByRole("dialog", { name: "Bastidores" });
    const scroll = dialog.querySelector("[data-backstage-scroll]") as HTMLElement;
    const footer = within(dialog).getByText("custo da conversa");
    expect(scroll.contains(footer)).toBe(false);
    expect(scroll.contains(within(dialog).getByRole("heading", { name: "Bastidores" }))).toBe(true);
  });

  it("gives the focus back to the element that had it when the panel opened", () => {
    phone();
    render(
      <>
        <button type="button">Outro botão</button>
        <Backstage conversation={paused()} open onToggle={() => {}} />
      </>,
    );
    const other = screen.getByRole("button", { name: "Outro botão" });
    other.focus();
    // Opened by something else than the button (as the article label in the chat will).
    fireEvent.click(screen.getByRole("button", { name: "Ver bastidores" }));
    fireEvent.click(screen.getByRole("button", { name: "Voltar à conversa" }));
    expect(document.activeElement).toBe(other);
  });
});
