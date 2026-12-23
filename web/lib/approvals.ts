// Pure rules the approvals screen applies to the list the API returns. No React, no network.

import type { ApprovalView } from "./api";
import { formatDayTime } from "./format";
import type { PillTone } from "./tone";

/** How many decided requests the "Decididos recentemente" list shows. */
export const DECIDED_LIMIT = 10;

/** The first 6 characters of a conversation id, uppercase: enough to tell two conversations apart on screen. */
export function shortConversationCode(id: string): string {
  return id.slice(0, 6).toUpperCase();
}

function byTime(a: string, b: string): number {
  return new Date(a).getTime() - new Date(b).getTime();
}

/** Waiting requests, the latest first: a visitor of the demo finds the request they just made on top. */
export function newestFirst(requests: readonly ApprovalView[]): ApprovalView[] {
  return [...requests].sort((a, b) => byTime(b.created_at, a.created_at));
}

/**
 * The requests a person decided, latest decision first, at most {@link DECIDED_LIMIT}. A request the
 * agent settled alone (below the limit) has no `decided_at`, so it is not here.
 */
export function decidedByHuman(requests: readonly ApprovalView[]): ApprovalView[] {
  return requests
    .filter((request) => request.decided_at !== null)
    .sort((a, b) => byTime(b.decided_at as string, a.decided_at as string))
    .slice(0, DECIDED_LIMIT);
}

/**
 * What a decided request says in its pill. `APPROVED` is not `EXECUTED`: the API answers `APPROVED`
 * when the conversation was busy, and the chat's next poll is what pays, so it never reads as paid.
 */
export function decisionLabel(
  request: ApprovalView,
  timeZone?: string,
): { label: string; tone: PillTone } {
  switch (request.status) {
    case "EXECUTED":
      return {
        label: `Pago em ${formatDayTime(request.executed_at ?? request.decided_at ?? request.created_at, timeZone)}`,
        tone: "liberado",
      };
    case "APPROVED":
      return { label: "Aprovado, pagamento em andamento", tone: "aprovado" };
    case "REJECTED":
      return {
        label: `Recusado em ${formatDayTime(request.decided_at ?? request.created_at, timeZone)}`,
        tone: "recusado",
      };
    // The two cases below cannot reach the "Decididos recentemente" list (`decidedByHuman` needs
    // `decided_at`); they exist so the switch covers every status. Neither claims the money left.
    case "AUTO_APPROVED":
      return { label: "Aprovado automaticamente", tone: "aprovado" };
    case "PENDING":
      return { label: "Em espera", tone: "espera" };
  }
}
