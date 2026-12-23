// The rules behind the "Bastidores" panel: what a turn is, which part of the graph it lit, and the Portuguese
// words for each step. No React and no network, so every rule here has a plain unit test.

import type { ConversationStatus, MessageView, Step } from "./api";
import type { components } from "./api-types";
import { formatBRL, formatUSD, formatWaited } from "./format";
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
 * With `working`, the newest message gets its turn even before any step of it exists.
 */
export function turnsOf(steps: Step[], messages: MessageView[] = [], working = false): Turn[] {
  const byTurn = new Map<number, Step[]>();
  for (const step of steps) byTurn.set(step.turn, [...(byTurn.get(step.turn) ?? []), step]);

  const passengerAt = messages.flatMap((message, index) => (message.role === "passenger" ? [index] : []));
  const numbers = [...byTurn.keys()];
  // While the agent works on the newest message its first step may not be recorded yet: the turn still exists.
  if (working && passengerAt.length > 0 && !byTurn.has(passengerAt.length)) numbers.push(passengerAt.length);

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
 * while the conversation waits for a human or is still running: that one stops where it is (running, it also
 * lights the arrow to the node the model just sent it to).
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
  // Running: the model has just asked for something, so the arrow to where it goes lights before that node answers.
  const now = currentNode(turn, status);
  if (now !== null && askedForTools(turn.steps.at(-1))) light("agent", now);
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

function modelSteps(steps: Step[]): ModelStep[] {
  return steps.filter((step): step is ModelStep => step.kind === "model");
}

/**
 * The right-hand line of a turn's header: "3 passos" or "3 passos, US$ 0,0004" (live), counting the rows the panel
 * shows; "em andamento" for the last turn while the agent runs; "parado na aprovação" at the pause.
 */
export function turnSummary(turn: Turn, status: ConversationStatus, mode: "live" | "scripted"): string {
  if (turn.last && status === "awaiting_approval") return "parado na aprovação";
  if (turn.last && status === "running") return "em andamento";
  const count = rowsOf(turn, status).filter((row) => row.kind !== "pause").length;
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

/** A model call that stopped at a tool request, not at an answer or a limit. */
function askedForTools(step: Step | undefined): step is ModelStep {
  return step?.kind === "model" && !step.limited && step.tool_calls.length > 0;
}

/** A lone `request_refund` goes to the policy check; any other request goes to `tools` (`route_after_agent`). */
function isLoneRefund(step: ModelStep): boolean {
  return step.tool_calls.length === 1 && step.tool_calls[0] === "request_refund";
}

/**
 * The graph node the turn is at right now, or null when it is not running. Between two recorded steps it is the
 * node the last step sent the graph to.
 */
export function currentNode(turn: Turn, status: ConversationStatus): string | null {
  if (!(turn.last && status === "running")) return null;
  const last = turn.steps.at(-1);
  if (last === undefined) return "agent";
  switch (last.kind) {
    case "model":
      if (!askedForTools(last)) return "agent";
      return isLoneRefund(last) ? "check_refund" : "tools";
    case "policy":
      if (last.outcome === "needs_approval") return "human_approval";
      return last.outcome === "auto" ? "execute_refund" : "agent";
    case "approval":
      return last.approved ? "execute_refund" : "agent";
    case "tool":
    case "refund":
      return "agent";
  }
}

const TOOL_DOING: Record<string, string> = {
  get_booking: "Consultando a reserva…",
  search_rules: "Buscando na Resolução 400…",
  list_rebooking_options: "Procurando outros voos…",
  rebook: "Trocando a passagem…",
};

const THINKING = "Pensando no próximo passo…";
const WRITING = "Escrevendo a resposta…";
const PAYING = "Pagando o reembolso…";

/**
 * The one-line "what is happening now" of a running turn, from its last step. `answered` says the agent's words for
 * this turn are already on screen: after a check that needs a person, that tells the recording of a decision from the
 * moment before the pause, when nobody has decided anything.
 */
export function nowDoing(turn: Turn, answered = false): string {
  const last = turn.steps.at(-1);
  if (last === undefined) return "Lendo a mensagem…";
  switch (last.kind) {
    case "model": {
      if (!askedForTools(last)) return WRITING;
      if (isLoneRefund(last)) return "Conferindo o direito e o valor…";
      return TOOL_DOING[last.tool_calls[0]] ?? THINKING;
    }
    case "tool":
      return THINKING;
    case "policy":
      if (last.outcome === "needs_approval") return answered ? "Registrando a decisão…" : "Chamando uma pessoa para decidir…";
      return last.outcome === "auto" ? PAYING : WRITING;
    case "approval":
      return last.approved ? PAYING : WRITING;
    case "refund":
      return WRITING;
  }
}

export interface RowTag {
  text: string;
  tone: PillTone;
}

/** One line of the panel: what happened, in words, plus the step behind it for the details. */
export interface StepRow {
  kind: "tool" | "policy" | "approval" | "refund" | "answer" | "limited" | "pause";
  /** The graph node it belongs to. */
  node: string;
  title: string;
  caption: string;
  tag: RowTag | null;
  /** The step the row shows; null on the pause, which is not a step. */
  step: Step | null;
  /**
   * The model call that asked for this step, only on the first row of that call (so its cost is counted once).
   * On `answer` and `limited` rows the model call is `step` itself and this is null.
   */
  model: ModelStep | null;
}

const RAG: RowTag = { text: "RAG", tone: "aprovado" };
const CODE: RowTag = { text: "Código, não IA", tone: "aprovado" };
const HUMAN: RowTag = { text: "Human-in-the-loop", tone: "aprovado" };

/** The booking lookup's own sentences about art. 21 (`_choice_sentence` in the API's tools). */
function statesArt21(result: string): boolean {
  return result.includes("Under Art. 21") || result.includes("A delay of up to");
}

function toolRow(step: ToolStep): Pick<StepRow, "title" | "caption" | "tag"> {
  if (!step.ok) {
    return { title: toolName(step.tool), caption: "O código recusou este pedido do modelo.", tag: null };
  }
  switch (step.tool) {
    case "get_booking":
      return step.result.startsWith("Booking not found")
        ? { title: "Consultou a reserva", caption: "Não achou reserva com esse código.", tag: null }
        : {
            title: "Consultou a reserva",
            // The code states the art. 21 choice in the lookup, or that a short delay has none. The
            // result says so on every lookup; the passage travels only with the first one.
            caption: statesArt21(step.result)
              ? "Leu o voo, o preço, a data da compra e o que o Art. 21 diz sobre este voo."
              : "Leu o voo, o preço e a data da compra.",
            tag: null,
          };
    case "search_rules": {
      const count = step.passages?.length ?? 0;
      const caption =
        count === 0
          ? "Procurou na norma, mas nenhum trecho voltou."
          : count === 1
            ? "Procurou na norma e leu o trecho mais próximo da pergunta."
            : `Procurou na norma e leu os ${count} trechos mais próximos da pergunta.`;
      return { title: "Buscou na Resolução 400", caption, tag: RAG };
    }
    case "list_rebooking_options":
      return step.result.startsWith("Alternative flights")
        ? { title: "Procurou outros voos", caption: "Listou os voos com lugar na mesma rota.", tag: null }
        : {
            title: "Procurou outros voos",
            caption: "Nenhum voo foi oferecido para esta reserva.",
            tag: null,
          };
    case "rebook":
      return step.result.startsWith("REBOOKED")
        ? { title: "Trocou a passagem", caption: "Passou a reserva para o voo escolhido.", tag: null }
        : {
            title: "Não trocou a passagem",
            caption: "O código não permitiu esta troca. A reserva continua como estava.",
            tag: null,
          };
    default:
      return { title: toolName(step.tool), caption: "", tag: null };
  }
}

function policyCaption(step: PolicyStep): string {
  const right = step.article ? `Há direito (${step.article})` : "Há direito";
  switch (step.outcome) {
    case "needs_approval":
      return `${right}, mas o valor passa de ${formatBRL(step.approval_limit_cents)}. Precisa de uma pessoa.`;
    case "auto":
      return `${right} e o valor cabe no limite de ${formatBRL(step.approval_limit_cents)}.`;
    case "denied":
      return denialReason(step.denial);
    case "already_paid":
      return "A reserva já foi reembolsada.";
    case "invalid":
      return "O pedido veio incompleto.";
  }
}

function approvalCaption(step: ApprovalStep): string {
  const waited = step.waited_seconds === null ? "" : ` (${formatWaited(step.waited_seconds)})`;
  const base = `O grafo ficou parado${waited} e continuou de onde estava.`;
  return !step.approved && step.note ? `${base} Motivo: “${step.note}”.` : base;
}

function refundRow(step: RefundStep, afterApproval: boolean): Pick<StepRow, "title" | "caption"> {
  const amount = formatBRL(step.amount_cents);
  switch (step.outcome) {
    case "executed":
      return {
        title: `Pagou ${amount}`,
        caption: afterApproval
          ? "Pago uma vez só: a trava impede pagar de novo, mesmo que a aprovação chegue repetida."
          : "Pago uma vez só: a trava impede pagar de novo.",
      };
    case "replayed":
      return { title: `${amount} já estava pago`, caption: "Nada foi pago de novo." };
    case "failed":
      return { title: "Reembolso não feito", caption: "Nada foi pago." };
  }
}

/**
 * The turn as the panel's lines, one per step. The model call that asked for a tool is the detail of that tool's
 * row (only the first row of the call carries it); a call still waiting for its tool has no row of its own.
 */
export function rowsOf(turn: Turn, status: ConversationStatus): StepRow[] {
  const rows: StepRow[] = [];
  let asked: ModelStep | null = null;
  let approved = false;
  // A tool ran or a decision was made earlier in this turn: the answer has a result to write from.
  let hasResult = false;
  // The model call that asked for the step goes on the first row of that call only.
  const takeAsked = (): ModelStep | null => {
    const call = asked;
    asked = null;
    return call;
  };

  for (const [position, step] of turn.steps.entries()) {
    switch (step.kind) {
      case "model":
        if (step.limited) {
          rows.push({
            kind: "limited",
            node: step.node,
            title: "Parou no limite",
            caption: "Chegou ao limite de chamadas, tempo ou crédito.",
            tag: null,
            step,
            model: null,
          });
        } else if (step.tool_calls.length === 0 && turn.steps[position + 1]?.kind === "model") {
          // Only a message that announced the refund without asking for it is followed by another model call:
          // the API dropped it (`_promise_to_keep`) and the passenger never read it.
          rows.push({
            kind: "answer",
            node: step.node,
            title: "Prometeu o pedido sem fazê-lo",
            caption: "O código descartou a mensagem e chamou o modelo de novo, para ele agir ou perguntar.",
            tag: CODE,
            step,
            model: null,
          });
        } else if (step.tool_calls.length === 0) {
          rows.push({
            kind: "answer",
            node: step.node,
            title: "Respondeu ao passageiro",
            caption: hasResult
              ? "Escreveu a resposta com o resultado em mãos."
              : "Escreveu a resposta sem consultar ferramentas.",
            tag: null,
            step,
            model: null,
          });
        } else {
          asked = step;
        }
        break;
      case "tool":
        hasResult = true;
        rows.push({ kind: "tool", node: step.node, ...toolRow(step), step, model: takeAsked() });
        break;
      case "policy":
        hasResult = true;
        rows.push({
          kind: "policy",
          node: step.node,
          title: "Conferiu o direito e o valor",
          caption: policyCaption(step),
          tag: CODE,
          step,
          model: takeAsked(),
        });
        break;
      case "approval":
        approved = true;
        hasResult = true;
        rows.push({
          kind: "approval",
          node: step.node,
          title: step.approved ? "Uma pessoa aprovou" : "Uma pessoa recusou",
          caption: approvalCaption(step),
          tag: HUMAN,
          step,
          model: null,
        });
        break;
      case "refund":
        hasResult = true;
        rows.push({
          kind: "refund",
          node: step.node,
          ...refundRow(step, approved),
          tag: null,
          step,
          model: null,
        });
        break;
    }
  }

  if (turn.last && status === "awaiting_approval") {
    rows.push({
      kind: "pause",
      node: "human_approval",
      title: "Parou e espera a sua decisão",
      caption: "O estado ficou guardado no banco. Nada foi pago.",
      tag: { text: "Human-in-the-loop", tone: "espera" },
      step: null,
      model: null,
    });
  }
  return rows;
}

/** Where a cited article sits: the turn, the step's position inside that turn and the passage's position in the step. */
export interface PassageRef {
  turn: number;
  step: number;
  passage: number;
}

/**
 * The passage of `article` (a bare number, as in `Passage.article`) the agent read for a message: it looks in that
 * message's turn, then in the earlier ones, newest step first. Never a later turn; null when no step brought it.
 * A step brings passages when it searched the rules (a tool step) or when the code fetched the article it wrote
 * into the reply (a model step) or into the approval notice (a policy step).
 */
export function findPassage(steps: Step[], turn: number, article: string): PassageRef | null {
  const positions = new Map<number, number>();
  const placed = steps.map((step) => {
    const position = positions.get(step.turn) ?? 0;
    positions.set(step.turn, position + 1);
    return { step, position };
  });
  for (const { step, position } of placed.reverse()) {
    if (step.turn > turn || !("passages" in step)) continue;
    const passage = step.passages?.findIndex((candidate) => candidate.article === article) ?? -1;
    if (passage >= 0) return { turn: step.turn, step: position, passage };
  }
  return null;
}

/** The approval limit in cents, from the latest policy check; null before any. */
export function approvalLimit(steps: Step[]): number | null {
  const policy = steps.findLast((step): step is PolicyStep => step.kind === "policy");
  return policy ? policy.approval_limit_cents : null;
}
