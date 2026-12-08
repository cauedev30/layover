// Pure rules the chat screen applies to a `ConversationView`. No React, no network.

import type { ConversationView, MessageView } from "./api";
import { formatDelay } from "./format";

type Status = ConversationView["status"];

/** How the booking card colours its pill: yellow waits, green is settled, red is bad news. */
export type Tone = "espera" | "liberado" | "recusado";

/** Only a conversation that is waiting for something outside the passenger's control needs polling. */
export function shouldPoll(status: Status): boolean {
  return status === "awaiting_approval" || status === "running";
}

export function agentReplies(conversation: ConversationView): number {
  return conversation.messages.filter((message) => message.role === "agent").length;
}

/** The pill at the top of the booking card. A settled booking says so instead of the flight. */
export function bookingSituation(booking: ConversationView["booking"]): {
  label: string;
  tone: Tone;
} {
  if (booking.status === "REBOOKED") return { label: "Reacomodado", tone: "liberado" };
  if (booking.status === "REFUNDED") return { label: "Reembolsado", tone: "liberado" };

  switch (booking.flight.status) {
    case "DELAYED":
      return { label: `Atrasado ${formatDelay(booking.flight.delay_minutes)}`, tone: "espera" };
    case "CANCELLED":
      return { label: "Cancelado", tone: "recusado" };
    case "ON_TIME":
      return { label: "No horário", tone: "liberado" };
  }
}

/** The conversation as the passenger sees it the moment they press send, before the API answers. */
export function withOptimisticMessage(
  conversation: ConversationView,
  text: string,
): ConversationView {
  const message: MessageView = { role: "passenger", text, articles: [] };
  return { ...conversation, messages: [...conversation.messages, message] };
}

/**
 * The one suggested line to offer now: the first, in order, the passenger has not said yet. The lines
 * are the passenger's side of a scripted dialogue, so offering a later one first would break it.
 */
export function nextSuggestion(conversation: ConversationView): string | null {
  const said = new Set(
    conversation.messages
      .filter((message) => message.role === "passenger")
      .map((message) => message.text.trim()),
  );
  return conversation.suggested_messages.find((text) => !said.has(text.trim())) ?? null;
}
