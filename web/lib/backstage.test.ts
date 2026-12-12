import { describe, expect, it } from "vitest";
import type { MessageView, Step } from "./api";
import {
  conversationTotals,
  denialReason,
  litPath,
  policyView,
  stepLabel,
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
    expect(denialReason("WITHDRAWAL_WINDOW_EXPIRED")).toBe(
      "O prazo de 24 horas para desistir já passou.",
    );
    expect(denialReason("WITHDRAWAL_TOO_CLOSE_TO_DEPARTURE")).toBe(
      "A compra foi feita a menos de 7 dias do embarque.",
    );
    expect(denialReason("ALREADY_REFUNDED")).toBe("A reserva já foi reembolsada.");
    expect(denialReason("ALREADY_REBOOKED")).toBe("A reserva já foi reacomodada.");
    expect(denialReason(null)).toBe("Não há direito a reembolso neste caso.");
  });
});

describe("stepLabel", () => {
  it("says what the model did", () => {
    expect(stepLabel(model())).toBe("Modelo respondeu ao passageiro");
    expect(stepLabel(model({ tool_calls: ["get_booking"] }))).toBe(
      "Modelo pediu a ferramenta “Consultar a reserva”",
    );
    expect(stepLabel(model({ tool_calls: ["get_booking", "search_rules"] }))).toBe(
      "Modelo pediu a ferramenta “Consultar a reserva” +1",
    );
    expect(stepLabel(model({ limited: true }))).toBe(
      "Modelo parou: limite atingido (chamadas, tempo ou crédito)",
    );
  });

  it("names the tool", () => {
    expect(stepLabel(tool({ tool: "search_rules" }))).toBe("Buscar na Resolução 400");
    expect(stepLabel(tool({ tool: "teleport" }))).toBe("teleport");
  });

  it("names the policy check, the decision and the refund", () => {
    expect(stepLabel(policy())).toBe("Política de reembolso");
    expect(stepLabel(approval())).toBe("Um atendente aprovou");
    expect(stepLabel(approval({ approved: false }))).toBe("Um atendente recusou");
    expect(stepLabel(refund())).toBe("Reembolso de R$ 1.240,00 pago");
    expect(stepLabel(refund({ outcome: "replayed" }))).toBe("Reembolso de R$ 1.240,00 já estava pago");
    expect(stepLabel(refund({ outcome: "failed" }))).toBe("Reembolso não feito");
  });
});

describe("policyView", () => {
  it("shows the amount, the basis and the limit for a refund that waits for a human", () => {
    expect(policyView(policy())).toEqual({
      label: "Precisa de aprovação",
      tone: "espera",
      rows: [
        ["Valor", "R$ 1.240,00"],
        ["Base", "Resolução 400, art. 21, I"],
        ["Limite", "R$ 500,00 sem aprovação"],
      ],
    });
  });

  it("calls an automatic approval by its name, in the paid colours", () => {
    const view = policyView(policy({ outcome: "auto", amount_cents: 30_000 }));
    expect([view.label, view.tone]).toEqual(["Aprovado sem humano", "liberado"]);
    expect(view.rows[0]).toEqual(["Valor", "R$ 300,00"]);
  });

  it("gives the reason and the basis for a denial, and no amount", () => {
    const view = policyView(
      policy({ outcome: "denied", denial: "DELAY_NOT_OVER_4H", amount_cents: null }),
    );
    expect([view.label, view.tone]).toEqual(["Sem direito", "recusado"]);
    expect(view.rows).toEqual([
      ["Motivo", "O atraso não passa de 4 horas."],
      ["Base", "Resolução 400, art. 21, I"],
    ]);
  });

  it("has the fallback reason for a denial the code did not name", () => {
    const view = policyView(policy({ outcome: "denied", denial: null, article: null }));
    expect(view.rows).toEqual([["Motivo", "Não há direito a reembolso neste caso."]]);
  });

  it("gives a reason only for a denial, not for an already paid refund", () => {
    const view = policyView(policy({ outcome: "already_paid", denial: "ALREADY_REFUNDED" }));
    expect(view.rows.map(([label]) => label)).not.toContain("Motivo");
  });

  it("labels the two other outcomes", () => {
    expect(policyView(policy({ outcome: "already_paid", denial: "ALREADY_REFUNDED" }))).toMatchObject({
      label: "Já reembolsado",
      tone: "liberado",
    });
    expect(policyView(policy({ outcome: "invalid", amount_cents: null }))).toMatchObject({
      label: "Pedido inválido",
      tone: "recusado",
    });
  });

  it("leaves out what the code did not know", () => {
    const view = policyView(policy({ amount_cents: null, article: null }));
    expect(view.rows).toEqual([["Limite", "R$ 500,00 sem aprovação"]]);
  });
});

describe("turnSummary and conversationTotals", () => {
  const steps = [model({ cost_usd: 0.0002 }), tool(), model({ cost_usd: 0.0002 })];

  it("counts the steps in scripted mode", () => {
    expect(turnSummary(turn(steps), "active", "scripted")).toBe("3 passos");
    expect(turnSummary(turn([model()]), "active", "scripted")).toBe("1 passo");
  });

  it("adds the cost in live mode", () => {
    expect(turnSummary(turn(steps), "active", "live")).toBe("3 passos, US$ 0,0004");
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
