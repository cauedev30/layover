// The rules behind the "Bastidores" panel: what a turn is, which part of the graph it lit, and the Portuguese
// words for each step. No React and no network, so every rule here has a plain unit test.

import type { ConversationStatus, MessageView, Step } from "./api";
import type { components } from "./api-types";
import { formatArticle, formatBRL, formatUSD } from "./format";
import { edgeKey } from "./graph-layout";
import type { PillTone } from "./tone";

type Denial = components["schemas"]["Denial"];
type StepOf<K extends Step["kind"]> = Extract<Step, { kind: K }>;
export type ModelStep = StepOf<"model">;
export type ToolStep = StepOf<"tool">;
export type PolicyStep = StepOf<"policy">;
export type ApprovalStep = StepOf<"approval">;
export type RefundStep = StepOf<"refund">;

/** The steps of one passenger message, with the passenger's line and the articles the agent cited after it. */
export interface Turn {
  number: number;
  steps: Step[];
  /** The passenger's message that started the turn; null when the conversation does not have it. */
  passenger: string | null;
  /** Bare article numbers ("21", "25-A") the agent's replies to this message cited. */
  cited: string[];
  last: boolean;
}

/**
 * Groups the steps by turn, in order. Turn N is the passenger's Nth message (the API counts the same way), so
 * it also takes that message's text and the articles the agent cited before the next passenger message.
 */
export function turnsOf(steps: Step[], messages: MessageView[] = []): Turn[] {
  const byTurn = new Map<number, Step[]>();
  for (const step of steps) byTurn.set(step.turn, [...(byTurn.get(step.turn) ?? []), step]);

  const passengerAt = messages.flatMap((message, index) => (message.role === "passenger" ? [index] : []));
  const numbers = [...byTurn.keys()];

  return numbers.map((number, position) => {
    const start = passengerAt[number - 1];
    const end = passengerAt[number] ?? messages.length;
    const cited = new Set<string>();
    if (start !== undefined) {
      for (const message of messages.slice(start + 1, end)) {
        if (message.role === "agent") message.articles.forEach((article) => cited.add(article));
      }
    }
    return {
      number,
      steps: byTurn.get(number) ?? [],
      passenger: start === undefined ? null : messages[start].text,
      cited: [...cited],
      last: position === numbers.length - 1,
    };
  });
}

export interface LitPath {
  nodes: string[];
  edges: [string, string][];
}

/**
 * The part of the graph a turn walked. It starts at `__start__` and ends at `__end__`, except for the last turn
 * while the conversation waits for a human or is still running: that one stops where it is.
 */
export function litPath(turn: Turn, status: ConversationStatus): LitPath {
  const edges: [string, string][] = [];
  const seen = new Set<string>();
  const light = (source: string, target: string) => {
    const key = edgeKey(source, target);
    if (seen.has(key)) return;
    seen.add(key);
    edges.push([source, target]);
  };

  light("__start__", "agent");
  for (const step of turn.steps) {
    switch (step.kind) {
      case "model":
        break;
      case "tool":
        if (step.node === "tools") {
          light("agent", "tools");
          light("tools", "agent");
        } else {
          light("agent", "agent");
        }
        break;
      case "policy":
        light("agent", "check_refund");
        if (step.outcome === "needs_approval") light("check_refund", "human_approval");
        else if (step.outcome === "auto") light("check_refund", "execute_refund");
        else light("check_refund", "agent");
        break;
      case "approval":
        light("human_approval", step.approved ? "execute_refund" : "agent");
        break;
      case "refund":
        light("execute_refund", "agent");
        break;
    }
  }
  if (!(turn.last && (status === "awaiting_approval" || status === "running"))) {
    light("agent", "__end__");
  }

  const nodes: string[] = [];
  for (const [source, target] of edges) {
    for (const id of [source, target]) if (!nodes.includes(id)) nodes.push(id);
  }
  return { nodes, edges };
}

const TOOL_NAMES: Record<string, string> = {
  get_booking: "Consultar a reserva",
  search_rules: "Buscar na Resolução 400",
  list_rebooking_options: "Listar voos alternativos",
  rebook: "Reacomodar em outro voo",
  request_refund: "Pedir reembolso",
};

/** The tool's name for the visitor; a tool the panel does not know shows its code name. */
export function toolName(tool: string): string {
  return TOOL_NAMES[tool] ?? tool;
}

const DENIAL_REASONS: Record<Denial, string> = {
  DELAY_NOT_OVER_4H: "O atraso não passa de 4 horas.",
  FLIGHT_NOT_DISRUPTED: "O voo está no horário.",
  BASIS_MISMATCH: "O voo teve problema, mas não o que foi alegado.",
  WITHDRAWAL_WINDOW_EXPIRED: "O prazo de 24 horas para desistir já passou.",
  WITHDRAWAL_TOO_CLOSE_TO_DEPARTURE: "A compra foi feita a menos de 7 dias do embarque.",
  ALREADY_REFUNDED: "A reserva já foi reembolsada.",
  ALREADY_REBOOKED: "A reserva já foi reacomodada.",
};

/** Why the code refused, from the `Denial` code. */
export function denialReason(denial: Denial | null): string {
  return (denial && DENIAL_REASONS[denial]) || "Não há direito a reembolso neste caso.";
}

/** The step's one-line title, in Portuguese. */
export function stepLabel(step: Step): string {
  switch (step.kind) {
    case "model": {
      if (step.limited) return "Modelo parou: limite atingido (chamadas, tempo ou crédito)";
      if (step.tool_calls.length === 0) return "Modelo respondeu ao passageiro";
      const more = step.tool_calls.length > 1 ? ` +${step.tool_calls.length - 1}` : "";
      return `Modelo pediu a ferramenta “${toolName(step.tool_calls[0])}”${more}`;
    }
    case "tool":
      return toolName(step.tool);
    case "policy":
      return "Política de reembolso";
    case "approval":
      return step.approved ? "Um atendente aprovou" : "Um atendente recusou";
    case "refund": {
      if (step.outcome === "failed") return "Reembolso não feito";
      const amount = formatBRL(step.amount_cents);
      return step.outcome === "executed"
        ? `Reembolso de ${amount} pago`
        : `Reembolso de ${amount} já estava pago`;
    }
  }
}

const POLICY_OUTCOMES: Record<PolicyStep["outcome"], { label: string; tone: PillTone }> = {
  needs_approval: { label: "Precisa de aprovação", tone: "espera" },
  auto: { label: "Aprovado sem humano", tone: "liberado" },
  denied: { label: "Sem direito", tone: "recusado" },
  already_paid: { label: "Já reembolsado", tone: "liberado" },
  invalid: { label: "Pedido inválido", tone: "recusado" },
};

/** What the policy decision card shows: the verdict pill and the facts behind it. */
export function policyView(step: PolicyStep): {
  label: string;
  tone: PillTone;
  rows: [string, string][];
} {
  const { label, tone } = POLICY_OUTCOMES[step.outcome];
  const pays = step.outcome === "needs_approval" || step.outcome === "auto";
  const rows: [string, string][] = [];
  if (step.outcome === "denied") rows.push(["Motivo", denialReason(step.denial)]);
  if (pays && step.amount_cents !== null) rows.push(["Valor", formatBRL(step.amount_cents)]);
  if (step.article) rows.push(["Base", formatArticle(step.article)]);
  if (pays) rows.push(["Limite", `${formatBRL(step.approval_limit_cents)} sem aprovação`]);
  return { label, tone, rows };
}

function modelSteps(steps: Step[]): ModelStep[] {
  return steps.filter((step): step is ModelStep => step.kind === "model");
}

/** The right-hand line of a turn's header: "3 passos", "3 passos, US$ 0,0004" (live) or the pause. */
export function turnSummary(turn: Turn, status: ConversationStatus, mode: "live" | "scripted"): string {
  if (turn.last && status === "awaiting_approval") return "parado na aprovação";
  const count = turn.steps.length;
  const steps = `${count} ${count === 1 ? "passo" : "passos"}`;
  if (mode === "scripted") return steps;
  const cost = modelSteps(turn.steps).reduce((sum, step) => sum + step.cost_usd, 0);
  return `${steps}, ${formatUSD(cost)}`;
}

/** The whole conversation's model usage, from its steps. */
export function conversationTotals(steps: Step[]): { tokens: number; costUsd: number; calls: number } {
  const calls = modelSteps(steps);
  return {
    tokens: calls.reduce((sum, step) => sum + step.input_tokens + step.output_tokens, 0),
    costUsd: calls.reduce((sum, step) => sum + step.cost_usd, 0),
    calls: calls.length,
  };
}
