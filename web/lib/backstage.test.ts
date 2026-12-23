import { describe, expect, it } from "vitest";
import type { MessageView, Step } from "./api";
import {
  approvalLimit,
  conversationTotals,
  currentNode,
  denialReason,
  findPassage,
  litPath,
  nowDoing,
  rowsOf,
  toolName,
  turnSummary,
  turnsOf,
  type Turn,
} from "./backstage";

type Of<K extends Step["kind"]> = Extract<Step, { kind: K }>;

function model(overrides: Partial<Of<"model">> = {}): Of<"model"> {
  return {
    kind: "model",
    node: "agent",
    turn: 1,
    duration_ms: 900,
    input_tokens: 780,
    output_tokens: 22,
    cost_usd: 0.0001,
    tool_calls: [],
    limited: false,
    ...overrides,
  };
}

function tool(overrides: Partial<Of<"tool">> = {}): Of<"tool"> {
  return {
    kind: "tool",
    node: "tools",
    turn: 1,
    duration_ms: 12,
    tool: "get_booking",
    args: { booking_code: "LAY001" },
    ok: true,
    result: "Booking LAY001",
    passages: null,
    ...overrides,
  };
}

function policy(overrides: Partial<Of<"policy">> = {}): Of<"policy"> {
  return {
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
    ...overrides,
  };
}

function approval(overrides: Partial<Of<"approval">> = {}): Of<"approval"> {
  return {
    kind: "approval",
    node: "human_approval",
    turn: 2,
    duration_ms: 3,
    approved: true,
    note: null,
    waited_seconds: 210,
    ...overrides,
  };
}

function refund(overrides: Partial<Of<"refund">> = {}): Of<"refund"> {
  return {
    kind: "refund",
    node: "execute_refund",
    turn: 2,
    duration_ms: 41,
    outcome: "executed",
    amount_cents: 124_000,
    ...overrides,
  };
}

function turn(steps: Step[], overrides: Partial<Turn> = {}): Turn {
  return { number: 1, steps, passenger: null, cited: [], last: true, ...overrides };
}

const passenger = (text: string): MessageView => ({ role: "passenger", text, articles: [] });
const agent = (text: string, articles: string[] = []): MessageView => ({
  role: "agent",
  text,
  articles,
});

describe("turnsOf", () => {
  it("is empty for a conversation recorded before the steps existed", () => {
    expect(turnsOf([], [passenger("Oi")])).toEqual([]);
  });

  it("groups the steps by turn, in order, and marks the last turn", () => {
    const steps = [model({ turn: 1 }), tool({ turn: 1 }), model({ turn: 2 }), policy({ turn: 2 })];
    const turns = turnsOf(steps);
    expect(turns.map((t) => [t.number, t.steps.length, t.last])).toEqual([
      [1, 2, false],
      [2, 2, true],
    ]);
  });

  it("gives turn N the passenger's Nth message", () => {
    const messages = [
      passenger("Meu voo atrasou."),
      agent("Sinto muito."),
      passenger("Prefiro o reembolso."),
      agent("Enviado."),
    ];
    const turns = turnsOf([model({ turn: 1 }), model({ turn: 2 })], messages);
    expect(turns.map((t) => t.passenger)).toEqual(["Meu voo atrasou.", "Prefiro o reembolso."]);
  });

  it("collects the articles the agent cited after that message and before the next one", () => {
    const messages = [
      passenger("Meu voo atrasou."),
      agent("Art. 21", ["21"]),
      passenger("Prefiro o reembolso."),
      agent("Pago", ["21", "25-A"]),
      agent("Mais um", ["21", "11"]),
    ];
    const turns = turnsOf([model({ turn: 1 }), model({ turn: 2 })], messages);
    expect(turns.map((t) => t.cited)).toEqual([["21"], ["21", "25-A", "11"]]);
  });

  it("has no passenger line and no citation for a turn whose message is not there", () => {
    const [only] = turnsOf([model({ turn: 3 })], [passenger("Oi")]);
    expect(only.passenger).toBeNull();
    expect(only.cited).toEqual([]);
  });
});

describe("litPath", () => {
  it("always starts at the start and the agent, and ends at the end for a plain answer", () => {
    expect(litPath(turn([model()]), "active")).toEqual({
      nodes: ["__start__", "agent", "__end__"],
      edges: [
        ["__start__", "agent"],
        ["agent", "__end__"],
      ],
    });
  });

  it("lights the trip to the tools and back", () => {
    const path = litPath(turn([model(), tool(), model()]), "active");
    expect(path.edges).toEqual([
      ["__start__", "agent"],
      ["agent", "tools"],
      ["tools", "agent"],
      ["agent", "__end__"],
    ]);
    expect(path.nodes).toEqual(["__start__", "agent", "tools", "__end__"]);
  });

  it("lights the agent's own loop for a call it answered itself (a broken one)", () => {
    const path = litPath(turn([model(), tool({ node: "agent", ok: false })]), "active");
    expect(path.edges).toContainEqual(["agent", "agent"]);
    expect(path.edges).not.toContainEqual(["agent", "tools"]);
  });

  it("stops at the human approval during the pause", () => {
    const path = litPath(turn([model(), policy()], { number: 2 }), "awaiting_approval");
    expect(path).toEqual({
      nodes: ["__start__", "agent", "check_refund", "human_approval"],
      edges: [
        ["__start__", "agent"],
        ["agent", "check_refund"],
        ["check_refund", "human_approval"],
      ],
    });
  });

  it("does not reach the end while the last turn is running", () => {
    const path = litPath(turn([model()]), "running");
    expect(path.edges).not.toContainEqual(["agent", "__end__"]);
    expect(path.nodes).not.toContain("__end__");
  });

  it("ends an earlier turn at the end even while a later one waits", () => {
    const path = litPath(turn([model()], { last: false }), "awaiting_approval");
    expect(path.edges).toContainEqual(["agent", "__end__"]);
  });

  it("sends an automatic approval straight to the refund, then back to the agent", () => {
    const path = litPath(turn([model(), policy({ outcome: "auto" }), refund()]), "active");
    expect(path.edges).toEqual([
      ["__start__", "agent"],
      ["agent", "check_refund"],
      ["check_refund", "execute_refund"],
      ["execute_refund", "agent"],
      ["agent", "__end__"],
    ]);
    expect(path.nodes).toEqual(["__start__", "agent", "check_refund", "execute_refund", "__end__"]);
  });

  it("sends a refusal back to the agent from the policy", () => {
    for (const outcome of ["denied", "already_paid", "invalid"] as const) {
      const path = litPath(turn([model(), policy({ outcome })]), "active");
      expect(path.edges, outcome).toEqual([
        ["__start__", "agent"],
        ["agent", "check_refund"],
        ["check_refund", "agent"],
        ["agent", "__end__"],
      ]);
    }
  });

  it("follows an approval to the refund and a rejection back to the agent", () => {
    const approved = litPath(
      turn([model(), policy(), approval(), refund(), model()], { number: 2 }),
      "active",
    );
    expect(approved.edges).toEqual([
      ["__start__", "agent"],
      ["agent", "check_refund"],
      ["check_refund", "human_approval"],
      ["human_approval", "execute_refund"],
      ["execute_refund", "agent"],
      ["agent", "__end__"],
    ]);
    expect(approved.nodes).toEqual([
      "__start__",
      "agent",
      "check_refund",
      "human_approval",
      "execute_refund",
      "__end__",
    ]);

    const rejected = litPath(turn([model(), policy(), approval({ approved: false })]), "active");
    expect(rejected.edges).toContainEqual(["human_approval", "agent"]);
    expect(rejected.edges).not.toContainEqual(["human_approval", "execute_refund"]);
  });

  it("is the denial path for the 40-minute delay scenario", () => {
    const steps = [
      model({ tool_calls: ["get_booking"] }),
      tool(),
      model({ tool_calls: ["request_refund"] }),
      policy({ outcome: "denied", denial: "DELAY_NOT_OVER_4H" }),
      model(),
    ];
    const path = litPath(turn(steps), "active");
    expect(path.nodes).toEqual(["__start__", "agent", "tools", "check_refund", "__end__"]);
  });

  it("lists each edge once", () => {
    const path = litPath(turn([model(), tool(), model(), tool(), model()]), "active");
    const keys = path.edges.map(([a, b]) => `${a}>${b}`);
    expect(new Set(keys).size).toBe(keys.length);
  });
});

describe("toolName and denialReason", () => {
  it("names each tool in Portuguese and shows an unknown one as it is", () => {
    expect(toolName("get_booking")).toBe("Consultar a reserva");
    expect(toolName("search_rules")).toBe("Buscar na Resolução 400");
    expect(toolName("list_rebooking_options")).toBe("Listar voos alternativos");
    expect(toolName("rebook")).toBe("Reacomodar em outro voo");
    expect(toolName("request_refund")).toBe("Pedir reembolso");
    expect(toolName("teleport")).toBe("teleport");
  });

  it("explains each denial code and has a fallback", () => {
    expect(denialReason("DELAY_NOT_OVER_4H")).toBe("O atraso não passa de 4 horas.");
    expect(denialReason("FLIGHT_NOT_DISRUPTED")).toBe("O voo está no horário.");
    expect(denialReason("BASIS_MISMATCH")).toBe("O voo teve problema, mas não o que foi alegado.");
    expect(denialReason("WITHDRAWAL_WINDOW_EXPIRED")).toBe("O prazo de 24 horas para desistir já passou.");
    expect(denialReason("WITHDRAWAL_TOO_CLOSE_TO_DEPARTURE")).toBe(
      "A compra foi feita a menos de 7 dias do embarque.",
    );
    expect(denialReason("ALREADY_REFUNDED")).toBe("A reserva já foi reembolsada.");
    expect(denialReason("ALREADY_REBOOKED")).toBe("A reserva já foi reacomodada.");
    expect(denialReason(null)).toBe("Não há direito a reembolso neste caso.");
  });
});

describe("turnSummary and conversationTotals", () => {
  const steps = [model({ cost_usd: 0.0002 }), tool(), model({ cost_usd: 0.0002 })];

  it("counts the rows the visitor sees in scripted mode", () => {
    expect(turnSummary(turn(steps), "active", "scripted")).toBe("3 passos");
    expect(turnSummary(turn([model()]), "active", "scripted")).toBe("1 passo");
  });

  it("counts a tool request and its tool as one row, not two", () => {
    const asked = [model({ tool_calls: ["get_booking"] }), tool(), model()];
    expect(turnSummary(turn(asked), "active", "scripted")).toBe("2 passos");
  });

  it("adds the cost of the model calls in live mode", () => {
    expect(turnSummary(turn(steps), "active", "live")).toBe("3 passos, US$ 0,0004");
    const asked = [model({ tool_calls: ["get_booking"] }), tool(), model()];
    expect(turnSummary(turn(asked), "active", "live")).toBe("2 passos, US$ 0,0002");
  });

  it("says the last turn is in progress while the agent runs, and only that one", () => {
    expect(turnSummary(turn(steps), "running", "live")).toBe("em andamento");
    expect(turnSummary(turn([], {}), "running", "scripted")).toBe("em andamento");
    expect(turnSummary(turn(steps, { last: false }), "running", "scripted")).toBe("3 passos");
  });

  it("says the last turn is stopped at the approval during the pause", () => {
    expect(turnSummary(turn(steps), "awaiting_approval", "live")).toBe("parado na aprovação");
    expect(turnSummary(turn(steps, { last: false }), "awaiting_approval", "live")).toBe(
      "3 passos, US$ 0,0004",
    );
  });

  it("totals the tokens, the cost and the model calls of the whole conversation", () => {
    const totals = conversationTotals([...steps, tool(), model({ input_tokens: 100, output_tokens: 10 })]);
    expect(totals.calls).toBe(3);
    expect(totals.tokens).toBe(780 + 22 + 780 + 22 + 100 + 10);
    expect(totals.costUsd).toBeCloseTo(0.0005, 10);
  });
});

describe("turnsOf with working", () => {
  const messages = [passenger("Oi"), agent("Olá"), passenger("Meu voo atrasou.")];

  it("creates the turn of the last message when it has no steps yet, and marks it last", () => {
    const turns = turnsOf([model({ turn: 1 })], messages, true);
    expect(turns.map((t) => [t.number, t.steps.length, t.last, t.passenger])).toEqual([
      [1, 1, false, "Oi"],
      [2, 0, true, "Meu voo atrasou."],
    ]);
  });

  it("creates the first turn of a conversation with no steps at all", () => {
    const [only] = turnsOf([], [passenger("Oi")], true);
    expect(only).toMatchObject({ number: 1, steps: [], passenger: "Oi", last: true });
  });

  it("adds nothing when the turn already has steps, when not working or with no passenger message", () => {
    expect(turnsOf([model({ turn: 1 }), model({ turn: 2 })], messages, true)).toHaveLength(2);
    expect(turnsOf([model({ turn: 1 })], messages)).toHaveLength(1);
    expect(turnsOf([], [], true)).toEqual([]);
    expect(turnsOf([], [agent("Olá")], true)).toEqual([]);
  });
});

describe("litPath while running", () => {
  it("lights the arrow to the tools when the model just asked for one", () => {
    const path = litPath(turn([model({ tool_calls: ["get_booking"] })]), "running");
    expect(path.edges).toEqual([
      ["__start__", "agent"],
      ["agent", "tools"],
    ]);
  });

  it("lights the arrow to the policy when the model asked only for the refund", () => {
    const path = litPath(turn([model({ tool_calls: ["request_refund"] })]), "running");
    expect(path.edges).toContainEqual(["agent", "check_refund"]);
  });

  it("does not light the rejection arrow before an approval step says so", () => {
    const path = litPath(turn([model(), policy()], { number: 2 }), "running");
    expect(path.edges).toContainEqual(["check_refund", "human_approval"]);
    expect(path.edges).not.toContainEqual(["human_approval", "agent"]);
    expect(path.edges).not.toContainEqual(["human_approval", "execute_refund"]);
  });

  it("adds no arrow when the last step is not a model call that asked for a tool", () => {
    const path = litPath(turn([model({ tool_calls: ["get_booking"] }), tool()]), "running");
    expect(path.edges).toEqual([
      ["__start__", "agent"],
      ["agent", "tools"],
      ["tools", "agent"],
    ]);
  });
});

describe("currentNode", () => {
  it("is null unless the last turn is running", () => {
    expect(currentNode(turn([]), "active")).toBeNull();
    expect(currentNode(turn([]), "awaiting_approval")).toBeNull();
    expect(currentNode(turn([], { last: false }), "running")).toBeNull();
  });

  it("is the agent with no steps", () => {
    expect(currentNode(turn([]), "running")).toBe("agent");
  });

  it("follows what the model asked for", () => {
    const running = (tool_calls: string[]) => currentNode(turn([model({ tool_calls })]), "running");
    expect(running(["get_booking"])).toBe("tools");
    expect(running(["request_refund"])).toBe("check_refund");
    // route_after_agent: with other calls the refund goes through `tools` too.
    expect(running(["request_refund", "get_booking"])).toBe("tools");
    expect(running(["get_booking", "request_refund"])).toBe("tools");
    expect(running([])).toBe("agent");
  });

  it("goes back to the agent after a tool", () => {
    expect(currentNode(turn([model(), tool()]), "running")).toBe("agent");
  });

  it("follows the policy outcome", () => {
    const after = (outcome: Of<"policy">["outcome"]) =>
      currentNode(turn([model(), policy({ outcome })]), "running");
    expect(after("needs_approval")).toBe("human_approval");
    expect(after("auto")).toBe("execute_refund");
    expect(after("denied")).toBe("agent");
    expect(after("already_paid")).toBe("agent");
    expect(after("invalid")).toBe("agent");
  });

  it("follows the person's decision, then the refund", () => {
    const base = [model(), policy()];
    expect(currentNode(turn([...base, approval()]), "running")).toBe("execute_refund");
    expect(currentNode(turn([...base, approval({ approved: false })]), "running")).toBe("agent");
    expect(currentNode(turn([...base, approval(), refund()]), "running")).toBe("agent");
  });
});

describe("nowDoing", () => {
  it("reads the message when there are no steps", () => {
    expect(nowDoing(turn([]))).toBe("Lendo a mensagem…");
  });

  it("says what the tool the model asked for is doing", () => {
    const asking = (...tool_calls: string[]) => nowDoing(turn([model({ tool_calls })]));
    expect(asking("get_booking")).toBe("Consultando a reserva…");
    expect(asking("search_rules")).toBe("Buscando na Resolução 400…");
    expect(asking("list_rebooking_options")).toBe("Procurando outros voos…");
    expect(asking("rebook")).toBe("Trocando a passagem…");
    expect(asking("request_refund")).toBe("Conferindo o direito e o valor…");
    expect(asking("get_booking", "search_rules")).toBe("Consultando a reserva…");
  });

  it("falls back to thinking for a tool without a phrase or a refund among other calls", () => {
    expect(nowDoing(turn([model({ tool_calls: ["teleport"] })]))).toBe("Pensando no próximo passo…");
    expect(nowDoing(turn([model({ tool_calls: ["request_refund", "get_booking"] })]))).toBe(
      "Pensando no próximo passo…",
    );
  });

  it("thinks about the next step after a tool", () => {
    expect(nowDoing(turn([model({ tool_calls: ["get_booking"] }), tool()]))).toBe(
      "Pensando no próximo passo…",
    );
  });

  it("follows the policy, the decision, the refund and a plain model call", () => {
    // Before the agent's notice is on screen nobody has decided yet; after it, the only way on is a decision.
    expect(nowDoing(turn([model(), policy()]))).toBe("Chamando uma pessoa para decidir…");
    expect(nowDoing(turn([model(), policy()]), true)).toBe("Registrando a decisão…");
    expect(nowDoing(turn([model(), policy({ outcome: "auto" })]))).toBe("Pagando o reembolso…");
    expect(nowDoing(turn([model(), policy({ outcome: "denied" })]))).toBe("Escrevendo a resposta…");
    expect(nowDoing(turn([model(), policy(), approval()]))).toBe("Pagando o reembolso…");
    expect(nowDoing(turn([model(), policy(), approval({ approved: false })]))).toBe("Escrevendo a resposta…");
    expect(nowDoing(turn([model(), policy(), approval(), refund()]))).toBe("Escrevendo a resposta…");
    expect(nowDoing(turn([model()]))).toBe("Escrevendo a resposta…");
  });
});

const passage = (article: string | null, text = "Texto") => ({ article, heading: "Título", text });

describe("rowsOf", () => {
  it("makes one row per tool, with the model call that asked for it as the detail", () => {
    const asked = model({ tool_calls: ["get_booking"] });
    const t = tool();
    const [row] = rowsOf(turn([asked, t]), "active");
    expect(row).toEqual({
      kind: "tool",
      node: "tools",
      title: "Consultou a reserva",
      caption: "Leu o voo, o preço e a data da compra.",
      tag: null,
      step: t,
      model: asked,
    });
  });

  it("puts the model call on the first row only when it asked for two tools", () => {
    const asked = model({ tool_calls: ["get_booking", "search_rules"] });
    const rows = rowsOf(
      turn([asked, tool(), tool({ tool: "search_rules", passages: [passage("21")] })]),
      "active",
    );
    expect(rows.map((r) => r.model)).toEqual([asked, null]);
  });

  it("gives no row to a model call whose tool has not finished", () => {
    expect(rowsOf(turn([model({ tool_calls: ["get_booking"] })]), "running")).toEqual([]);
    expect(rowsOf(turn([]), "running")).toEqual([]);
  });

  it("counts each model call once across the rows", () => {
    const steps = [
      model({ tool_calls: ["get_booking", "search_rules"], cost_usd: 1 }),
      tool(),
      tool({ tool: "search_rules", passages: [passage("21")] }),
      model({ tool_calls: ["request_refund"], cost_usd: 2 }),
      policy({ outcome: "needs_approval" }),
      model({ cost_usd: 4 }),
    ];
    const rows = rowsOf(turn(steps), "active");
    const calls = rows.flatMap((r) => (r.model ? [r.model] : r.step?.kind === "model" ? [r.step] : []));
    expect(calls.map((c) => c.cost_usd)).toEqual([1, 2, 4]);
  });

  describe("tool rows", () => {
    const only = (step: Of<"tool">) => {
      const [row] = rowsOf(turn([step]), "active");
      return [row.title, row.caption, row.tag];
    };
    const rag = { text: "RAG", tone: "aprovado" };

    const LONG = "Leu o voo, o preço, a data da compra e o que o Art. 21 diz sobre este voo.";
    const PLAIN = "Leu o voo, o preço e a data da compra.";
    const STATES_CHOICE =
      "Booking LAY001, status CONFIRMED. Under Art. 21, I of Resolution 400 the passenger chooses between rebooking, a refund and another means of transport. Fare R$ 1.240,00.";
    const SHORT_DELAY =
      "Booking LAY004, status CONFIRMED. A delay of up to 4 hours gives no choice under Art. 21, I (it requires more than 4 hours). Fare R$ 640,00.";

    it("adds the art. 21 read to the booking lookup's caption when the result states it", () => {
      for (const result of [STATES_CHOICE, SHORT_DELAY]) {
        expect(only(tool({ result, passages: [passage("21")] }))[1]).toBe(LONG);
      }
      // A booking that was not found has no passage and says so.
      expect(only(tool({ result: "Booking not found: LAY999", passages: [passage("21")] }))[1]).toBe(
        "Não achou reserva com esse código.",
      );
    });

    it("keeps the plain caption when the result states no art. 21 choice, whatever the passages", () => {
      for (const passages of [null, [], undefined, [passage("21")]]) {
        expect(only(tool({ passages }))[1]).toBe(PLAIN);
      }
    });

    it("keeps the art. 21 caption for a later lookup that has no passage but states art. 21", () => {
      // The code attaches a passage once per conversation; the sentence is in every lookup.
      for (const passages of [null, []]) {
        expect(only(tool({ turn: 2, result: STATES_CHOICE, passages }))[1]).toBe(LONG);
      }
    });

    it("describes each tool", () => {
      expect(only(tool())).toEqual(["Consultou a reserva", "Leu o voo, o preço e a data da compra.", null]);
      expect(
        only(tool({ tool: "list_rebooking_options", result: "Alternative flights for LAY001" })),
      ).toEqual(["Procurou outros voos", "Listou os voos com lugar na mesma rota.", null]);
      expect(only(tool({ tool: "rebook", result: "REBOOKED LAY001 to LAY009" }))).toEqual([
        "Trocou a passagem",
        "Passou a reserva para o voo escolhido.",
        null,
      ]);
    });

    it("says how many passages the search read", () => {
      const search = (passages: Of<"tool">["passages"]) => tool({ tool: "search_rules", passages });
      expect(only(search([passage("21"), passage("28"), passage("11")]))).toEqual([
        "Buscou na Resolução 400",
        "Procurou na norma e leu os 3 trechos mais próximos da pergunta.",
        rag,
      ]);
      expect(only(search([passage("21")]))[1]).toBe(
        "Procurou na norma e leu o trecho mais próximo da pergunta.",
      );
    });

    it("has its own text for a search with no passages", () => {
      for (const passages of [null, [], undefined]) {
        expect(only(tool({ tool: "search_rules", passages }))).toEqual([
          "Buscou na Resolução 400",
          "Procurou na norma, mas nenhum trecho voltou.",
          rag,
        ]);
      }
    });

    it("has its own text for a tool that ran and did not manage (the API says ok anyway)", () => {
      expect(only(tool({ result: "Booking not found: LAY999" }))).toEqual([
        "Consultou a reserva",
        "Não achou reserva com esse código.",
        null,
      ]);
      expect(only(tool({ tool: "list_rebooking_options", result: "No alternative flights" }))).toEqual([
        "Procurou outros voos",
        "Nenhum voo foi oferecido para esta reserva.",
        null,
      ]);
      expect(only(tool({ tool: "rebook", result: "Cannot rebook this booking" }))).toEqual([
        "Não trocou a passagem",
        "O código não permitiu esta troca. A reserva continua como estava.",
        null,
      ]);
    });

    it("names the tool and says the code refused when ok is false, whatever the tool", () => {
      expect(only(tool({ ok: false, tool: "rebook", result: "REBOOKED" }))).toEqual([
        "Reacomodar em outro voo",
        "O código recusou este pedido do modelo.",
        null,
      ]);
      expect(only(tool({ ok: false, tool: "search_rules", passages: [passage("21")] }))[2]).toBeNull();
    });

    it("shows an unknown tool by its name with an empty caption", () => {
      expect(only(tool({ tool: "teleport" }))).toEqual(["teleport", "", null]);
    });
  });

  describe("policy rows", () => {
    const code = { text: "Código, não IA", tone: "aprovado" };
    const only = (step: Of<"policy">) => {
      const [row] = rowsOf(turn([model({ tool_calls: ["request_refund"] }), step]), "active");
      return row;
    };

    it("says a person is needed, with the article and the limit from the API", () => {
      const step = policy();
      expect(only(step)).toEqual({
        kind: "policy",
        node: "check_refund",
        title: "Conferiu o direito e o valor",
        caption: "Há direito (Art. 21, I), mas o valor passa de R$ 500,00. Precisa de uma pessoa.",
        tag: code,
        step,
        model: expect.objectContaining({ kind: "model" }),
      });
    });

    it("says the amount fits the limit", () => {
      expect(only(policy({ outcome: "auto", approval_limit_cents: 80_000 })).caption).toBe(
        "Há direito (Art. 21, I) e o valor cabe no limite de R$ 800,00.",
      );
    });

    it("drops the parentheses when there is no article", () => {
      expect(only(policy({ article: null })).caption).toBe(
        "Há direito, mas o valor passa de R$ 500,00. Precisa de uma pessoa.",
      );
      expect(only(policy({ outcome: "auto", article: null })).caption).toBe(
        "Há direito e o valor cabe no limite de R$ 500,00.",
      );
    });

    it("gives the denial reason, and the fixed texts for already paid and invalid", () => {
      expect(only(policy({ outcome: "denied", denial: "DELAY_NOT_OVER_4H" })).caption).toBe(
        "O atraso não passa de 4 horas.",
      );
      expect(only(policy({ outcome: "already_paid" })).caption).toBe("A reserva já foi reembolsada.");
      expect(only(policy({ outcome: "invalid" })).caption).toBe("O pedido veio incompleto.");
      expect(only(policy({ outcome: "invalid" })).tag).toEqual(code);
    });
  });

  describe("decision rows", () => {
    const hitl = { text: "Human-in-the-loop", tone: "aprovado" };
    const base = [model({ tool_calls: ["request_refund"] }), policy()];

    it("says a person approved, and for how long the graph waited", () => {
      const step = approval({ waited_seconds: 210 });
      const row = rowsOf(turn([...base, step]), "active").at(-1);
      expect(row).toEqual({
        kind: "approval",
        node: "human_approval",
        title: "Uma pessoa aprovou",
        caption: "O grafo ficou parado (3 min 30 s) e continuou de onde estava.",
        tag: hitl,
        step,
        model: null,
      });
    });

    it("drops the parentheses when the wait is unknown", () => {
      const row = rowsOf(turn([...base, approval({ waited_seconds: null })]), "active").at(-1);
      expect(row?.caption).toBe("O grafo ficou parado e continuou de onde estava.");
    });

    it("says a person refused, with the reason when there is one", () => {
      const refused = (note: string | null) =>
        rowsOf(turn([...base, approval({ approved: false, note })]), "active").at(-1);
      expect(refused("Fora do prazo")).toMatchObject({
        title: "Uma pessoa recusou",
        caption: "O grafo ficou parado (3 min 30 s) e continuou de onde estava. Motivo: “Fora do prazo”.",
      });
      expect(refused(null)?.caption).toBe("O grafo ficou parado (3 min 30 s) e continuou de onde estava.");
    });
  });

  describe("refund rows", () => {
    it("says it paid once, and after an approval, even if the approval arrives repeated", () => {
      const direct = rowsOf(turn([model(), policy({ outcome: "auto" }), refund()]), "active").at(-1);
      expect(direct).toMatchObject({
        kind: "refund",
        node: "execute_refund",
        title: "Pagou R$ 1.240,00",
        caption: "Pago uma vez só: a trava impede pagar de novo.",
        tag: null,
        model: null,
      });
      const approved = rowsOf(turn([model(), policy(), approval(), refund()]), "active").at(-1);
      expect(approved?.caption).toBe(
        "Pago uma vez só: a trava impede pagar de novo, mesmo que a aprovação chegue repetida.",
      );
    });

    it("has its own texts for a refund already paid and one that failed", () => {
      const row = (outcome: Of<"refund">["outcome"]) =>
        rowsOf(turn([model(), refund({ outcome })]), "active").at(-1);
      expect(row("replayed")).toMatchObject({
        title: "R$ 1.240,00 já estava pago",
        caption: "Nada foi pago de novo.",
        tag: null,
      });
      expect(row("failed")).toMatchObject({ title: "Reembolso não feito", caption: "Nada foi pago." });
    });
  });

  describe("answer and limit rows", () => {
    it("does not call an answer the message the code dropped before asking the model again", () => {
      const dropped = model();
      const rows = rowsOf(turn([dropped, model({ tool_calls: ["request_refund"] }), policy()]), "active");
      expect(rows.map((row) => row.kind)).toEqual(["answer", "policy"]);
      expect(rows[0]).toMatchObject({
        title: "Prometeu o pedido sem fazê-lo",
        tag: { text: "Código, não IA" },
        step: dropped,
      });
    });

    it("makes a row from the model call that answered, with no extra model", () => {
      const answer = model();
      const [row] = rowsOf(turn([answer]), "active");
      expect(row).toEqual({
        kind: "answer",
        node: "agent",
        title: "Respondeu ao passageiro",
        caption: "Escreveu a resposta sem consultar ferramentas.",
        tag: null,
        step: answer,
        model: null,
      });
    });

    it("says the answer had the result in hand only when a tool or a decision came before it in the turn", () => {
      const answerCaption = (steps: Step[]) => rowsOf(turn(steps), "active").at(-1)?.caption;
      const inHand = "Escreveu a resposta com o resultado em mãos.";
      const without = "Escreveu a resposta sem consultar ferramentas.";
      expect(answerCaption([model()])).toBe(without);
      expect(answerCaption([model({ tool_calls: ["get_booking"] }), tool(), model()])).toBe(inHand);
      expect(answerCaption([model({ tool_calls: ["request_refund"] }), policy({ outcome: "denied" }), model()])).toBe(
        inHand,
      );
      expect(answerCaption([model({ tool_calls: ["request_refund"] }), policy(), approval(), model()])).toBe(inHand);
      expect(answerCaption([model({ tool_calls: ["request_refund"] }), policy(), approval({ approved: false }), model()])).toBe(
        inHand,
      );
    });

    it("judges each turn on its own: an answer with no tool in its turn is not helped by an earlier turn", () => {
      const second = turn([model({ turn: 2 })], { number: 2 });
      expect(rowsOf(second, "active")[0].caption).toBe("Escreveu a resposta sem consultar ferramentas.");
    });

    it("makes a row for a model call stopped by a limit", () => {
      const stopped = model({ limited: true });
      const [row] = rowsOf(turn([stopped]), "active");
      expect(row).toEqual({
        kind: "limited",
        node: "agent",
        title: "Parou no limite",
        caption: "Chegou ao limite de chamadas, tempo ou crédito.",
        tag: null,
        step: stopped,
        model: null,
      });
    });
  });

  describe("pause row", () => {
    const steps = [model({ tool_calls: ["request_refund"] }), policy()];

    it("is the last row of the last turn while it waits for a person", () => {
      const rows = rowsOf(turn(steps), "awaiting_approval");
      expect(rows.map((r) => r.kind)).toEqual(["policy", "pause"]);
      expect(rows.at(-1)).toEqual({
        kind: "pause",
        node: "human_approval",
        title: "Parou e espera a sua decisão",
        caption: "O estado ficou guardado no banco. Nada foi pago.",
        tag: { text: "Human-in-the-loop", tone: "espera" },
        step: null,
        model: null,
      });
    });

    it("does not exist for an earlier turn or another status", () => {
      expect(rowsOf(turn(steps, { last: false }), "awaiting_approval").map((r) => r.kind)).toEqual([
        "policy",
      ]);
      expect(rowsOf(turn(steps), "active").map((r) => r.kind)).toEqual(["policy"]);
    });
  });
});

describe("findPassage", () => {
  const searching = (turnNumber: number, ...passages: (string | null)[]) =>
    tool({ turn: turnNumber, tool: "search_rules", passages: passages.map((a) => passage(a)) });

  it("finds the article in the turn of the message", () => {
    const steps = [model({ turn: 1 }), searching(1, "11", "21")];
    expect(findPassage(steps, 1, "21")).toEqual({ turn: 1, step: 1, passage: 1 });
  });

  it("looks in the earlier turns when the turn has no such article", () => {
    const steps = [model({ turn: 1 }), searching(1, "21"), model({ turn: 2 }), searching(2, "11")];
    expect(findPassage(steps, 2, "21")).toEqual({ turn: 1, step: 1, passage: 0 });
  });

  it("prefers the latest search, also inside a turn", () => {
    const steps = [searching(1, "21"), model({ turn: 1 }), searching(1, "28", "21")];
    expect(findPassage(steps, 1, "21")).toEqual({ turn: 1, step: 2, passage: 1 });
  });

  it("never looks at a later turn", () => {
    const steps = [model({ turn: 1 }), model({ turn: 2 }), searching(2, "21")];
    expect(findPassage(steps, 1, "21")).toBeNull();
  });

  it("finds a passage the code attached to a model step", () => {
    const written = model({ turn: 1, passages: [passage("21"), passage("28")] });
    const steps = [model({ turn: 1, tool_calls: ["list_rebooking_options"] }), tool({ turn: 1 }), written];
    expect(findPassage(steps, 1, "28")).toEqual({ turn: 1, step: 2, passage: 1 });
  });

  it("finds a passage the code attached to a policy step", () => {
    const steps = [model({ turn: 1 }), policy({ turn: 1, passages: [passage("21")] })];
    expect(findPassage(steps, 1, "21")).toEqual({ turn: 1, step: 1, passage: 0 });
  });

  it("finds a passage the code attached to a refund step", () => {
    const steps = [model({ turn: 1 }), refund({ turn: 1, passages: [passage("29")] })];
    expect(findPassage(steps, 1, "29")).toEqual({ turn: 1, step: 1, passage: 0 });
  });

  it("keeps the order rules across kinds: the message's turn first, then the newest earlier one", () => {
    const steps = [
      policy({ turn: 1, passages: [passage("21")] }),
      model({ turn: 2, passages: [passage("21")] }),
      model({ turn: 3, passages: [passage("21")] }),
    ];
    expect(findPassage(steps, 2, "21")).toEqual({ turn: 2, step: 0, passage: 0 });
    expect(findPassage(steps, 1, "21")).toEqual({ turn: 1, step: 0, passage: 0 });
  });

  it("returns null when no search brought the article, matching it exactly", () => {
    const steps = [searching(1, "21", null, "25-A"), tool({ turn: 1 })];
    expect(findPassage(steps, 1, "28")).toBeNull();
    expect(findPassage(steps, 1, "25")).toBeNull();
    expect(findPassage(steps, 1, "25-A")).toEqual({ turn: 1, step: 0, passage: 2 });
    expect(findPassage([], 1, "21")).toBeNull();
  });
});

describe("approvalLimit", () => {
  it("is null with no policy step", () => {
    expect(approvalLimit([model(), tool()])).toBeNull();
    expect(approvalLimit([])).toBeNull();
  });

  it("is the limit of the last policy step", () => {
    const steps = [
      policy({ turn: 1, approval_limit_cents: 30_000 }),
      model({ turn: 2 }),
      policy({ turn: 2, approval_limit_cents: 50_000 }),
      model({ turn: 2 }),
    ];
    expect(approvalLimit(steps)).toBe(50_000);
  });
});
