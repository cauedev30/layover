import { describe, expect, it } from "vitest";
import type { ConversationView } from "./api";
import {
  agentReplies,
  bookingSituation,
  nextSuggestion,
  shouldPoll,
  withOptimisticMessage,
} from "./conversation";

type Booking = ConversationView["booking"];

function booking(
  flightStatus: Booking["flight"]["status"],
  delayMinutes = 0,
  status: Booking["status"] = "CONFIRMED",
): Booking {
  return {
    code: "LAY001",
    fare_cents: 124000,
    passenger_name: "Helena Duarte",
    purchased_at: "2026-11-07T12:00:00Z",
    status,
    flight: {
      number: "VOO1001",
      origin: "GRU",
      destination: "REC",
      departure: "2026-12-07T09:00:00Z",
      delay_minutes: delayMinutes,
      status: flightStatus,
    },
  };
}

function conversation(overrides: Partial<ConversationView> = {}): ConversationView {
  return {
    id: "c1",
    scenario_id: "delay-5h",
    status: "active",
    mode: "scripted",
    booking: booking("DELAYED", 300),
    messages: [],
    pending_refund: null,
    suggested_messages: [],
    usage: { input_tokens: 0, output_tokens: 0, cost_usd: 0, model_ms: 0 },
    steps: [],
    ...overrides,
  };
}

describe("shouldPoll", () => {
  it("polls while a human decision or a running request is pending", () => {
    expect(shouldPoll("awaiting_approval")).toBe(true);
    expect(shouldPoll("running")).toBe(true);
  });

  it("does not poll an active conversation", () => {
    expect(shouldPoll("active")).toBe(false);
  });
});

describe("agentReplies", () => {
  it("counts the agent messages only", () => {
    const view = conversation({
      messages: [
        { role: "passenger", text: "oi", articles: [] },
        { role: "agent", text: "olá", articles: [] },
        { role: "passenger", text: "quero reembolso", articles: [] },
        { role: "agent", text: "registrei", articles: ["21"] },
      ],
    });
    expect(agentReplies(view)).toBe(2);
  });

  it("is zero for a conversation with no messages", () => {
    expect(agentReplies(conversation())).toBe(0);
  });
});

describe("bookingSituation", () => {
  it("shows a delayed flight with its delay, in the waiting tone", () => {
    expect(bookingSituation(booking("DELAYED", 300))).toEqual({
      label: "Atrasado 5 h",
      tone: "espera",
    });
    expect(bookingSituation(booking("DELAYED", 40))).toEqual({
      label: "Atrasado 40 min",
      tone: "espera",
    });
  });

  it("shows a cancelled flight in the rejected tone", () => {
    expect(bookingSituation(booking("CANCELLED"))).toEqual({
      label: "Cancelado",
      tone: "recusado",
    });
  });

  it("shows an on-time flight in the paid tone", () => {
    expect(bookingSituation(booking("ON_TIME"))).toEqual({
      label: "No horário",
      tone: "liberado",
    });
  });

  it("lets the booking outcome win over the flight situation", () => {
    expect(bookingSituation(booking("CANCELLED", 0, "REBOOKED"))).toEqual({
      label: "Reacomodado",
      tone: "liberado",
    });
    expect(bookingSituation(booking("DELAYED", 300, "REFUNDED"))).toEqual({
      label: "Reembolsado",
      tone: "liberado",
    });
  });
});

describe("withOptimisticMessage", () => {
  it("appends the passenger's text without touching the original", () => {
    const original = conversation({
      messages: [{ role: "agent", text: "olá", articles: [] }],
    });

    const next = withOptimisticMessage(original, "quero reembolso");

    expect(next.messages).toEqual([
      { role: "agent", text: "olá", articles: [] },
      { role: "passenger", text: "quero reembolso", articles: [] },
    ]);
    expect(original.messages).toHaveLength(1);
    expect(next.id).toBe(original.id);
  });
});

describe("nextSuggestion", () => {
  const lines = ["Meu voo atrasou.", "Prefiro o reembolso.", "Obrigado."];
  const said = (text: string) => ({ role: "passenger" as const, text, articles: [] });

  it("offers the first line while nothing was sent", () => {
    expect(nextSuggestion(conversation({ suggested_messages: lines }))).toBe("Meu voo atrasou.");
  });

  it("offers the next line, in order, once the earlier ones were sent", () => {
    const view = conversation({
      suggested_messages: lines,
      messages: [said("Meu voo atrasou."), said("Prefiro o reembolso.")],
    });
    expect(nextSuggestion(view)).toBe("Obrigado.");
  });

  it("does not skip ahead: a later line sent first leaves the earlier one on offer", () => {
    const view = conversation({ suggested_messages: lines, messages: [said("Prefiro o reembolso.")] });
    expect(nextSuggestion(view)).toBe("Meu voo atrasou.");
  });

  it("is null when every line was sent or there are none", () => {
    expect(nextSuggestion(conversation({ suggested_messages: ["A"], messages: [said("A")] }))).toBeNull();
    expect(nextSuggestion(conversation())).toBeNull();
  });
});
