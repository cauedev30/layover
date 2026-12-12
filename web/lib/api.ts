// The only module that calls `fetch`. The API address is public by design: the browser sees it.

import type { components } from "./api-types";

// `||`, not `??`: an empty variable (a blank line in a CI setting) counts as unset. Next inlines
// `process.env.NEXT_PUBLIC_*` at build time, so the name must stay spelled out in full here.
export const API_URL = (process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000").replace(/\/+$/, "");

type Schemas = components["schemas"];

export type Scenario = Schemas["Scenario"];
export type ConversationView = Schemas["ConversationView"];
export type MessageView = Schemas["MessageView"];
export type ConversationStatus = ConversationView["status"];
/** One thing the agent did in a turn: a model call, a tool, the policy check, the human's decision or the refund. */
export type Step = ConversationView["steps"][number];
export type ApprovalView = Schemas["ApprovalView"];
export type ErrorCode = Schemas["ErrorDetail"]["code"];
/** The values `GET /api/approvals?status=` accepts (lowercase; the answers use uppercase). */
export type RefundStatusName = "pending" | "approved" | "auto_approved" | "rejected" | "executed";

export class ApiError extends Error {
  constructor(
    readonly code: ErrorCode | "network_error",
    message: string,
    readonly status: number,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

function isErrorBody(body: unknown): body is { error: { code: ErrorCode; message: string } } {
  if (typeof body !== "object" || body === null || !("error" in body)) return false;
  const error = (body as { error: unknown }).error;
  return (
    typeof error === "object" &&
    error !== null &&
    typeof (error as { code?: unknown }).code === "string" &&
    typeof (error as { message?: unknown }).message === "string"
  );
}

async function request<T>(path: string, init?: { method: "POST"; body: unknown }): Promise<T> {
  let response: Response;
  try {
    response = await fetch(
      `${API_URL}${path}`,
      init
        ? {
            method: init.method,
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(init.body),
          }
        : undefined,
    );
  } catch {
    throw new ApiError("network_error", "The API did not answer.", 0);
  }

  let body: unknown;
  try {
    body = await response.json();
  } catch {
    body = undefined;
  }

  if (!response.ok) {
    if (isErrorBody(body)) {
      throw new ApiError(body.error.code, body.error.message, response.status);
    }
    throw new ApiError("http_error", `The API answered ${response.status}.`, response.status);
  }
  if (body === undefined) {
    throw new ApiError("http_error", "The API answer was not JSON.", response.status);
  }
  return body as T;
}

export function listScenarios(): Promise<Scenario[]> {
  return request("/api/scenarios");
}

export function startConversation(scenarioId: string): Promise<ConversationView> {
  return request("/api/conversations", { method: "POST", body: { scenario_id: scenarioId } });
}

export function getConversation(id: string): Promise<ConversationView> {
  return request(`/api/conversations/${encodeURIComponent(id)}`);
}

export function sendMessage(id: string, text: string): Promise<ConversationView> {
  return request(`/api/conversations/${encodeURIComponent(id)}/messages`, {
    method: "POST",
    body: { text },
  });
}

export function listApprovals(status?: RefundStatusName): Promise<ApprovalView[]> {
  return request(status ? `/api/approvals?status=${status}` : "/api/approvals");
}

export function decide(
  requestId: string,
  decision: "approve" | "reject",
  note: string | null,
): Promise<ApprovalView> {
  return request(`/api/approvals/${encodeURIComponent(requestId)}/decision`, {
    method: "POST",
    body: { decision, note },
  });
}

const MESSAGES: Partial<Record<ApiError["code"], string>> = {
  network_error:
    "Não foi possível falar com o atendimento. Confira se a API está no ar e tente de novo.",
  service_unavailable:
    "O atendimento está sem banco de dados no momento. Tente de novo em instantes.",
  conversation_busy: "Aguarde: sua mensagem anterior ainda está sendo processada.",
  awaiting_approval: "Aguarde a decisão do atendente para continuar.",
  conversation_not_found:
    "Esta conversa não existe mais. Escolha uma situação para começar de novo.",
  approval_not_found: "Este pedido não existe mais.",
  scenario_not_found: "Esta situação não existe.",
  turn_limit_reached:
    "Esta conversa chegou ao limite de mensagens da demonstração. Escolha outra situação para começar uma nova.",
  invalid_request: "A mensagem precisa ter entre 1 e 1.000 caracteres.",
  mode_unavailable:
    "Esta conversa foi feita com o modelo real, que não está ligado agora. Escolha uma situação para começar de novo.",
};

const FALLBACK = "Algo deu errado do nosso lado. Tente de novo.";

/** The Portuguese line a screen shows for a failed call. */
export function describeError(error: unknown): string {
  if (error instanceof ApiError) return MESSAGES[error.code] ?? FALLBACK;
  return FALLBACK;
}
