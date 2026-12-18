import { describe, expect, it } from "vitest";
import type { ApprovalView } from "./api";
import {
  DECIDED_LIMIT,
  decidedByHuman,
  decisionLabel,
  oldestFirst,
  shortConversationCode,
} from "./approvals";

function approval(overrides: Partial<ApprovalView> = {}): ApprovalView {
  return {
    id: "r1",
    conversation_id: "c1",
    tool_call_id: "t1",
    passenger_name: "Helena Duarte",
    booking_code: "LAY001",
    amount_cents: 124000,
    delay_minutes: 300,
    article: "Art. 21, I",
    basis: "DELAY",
    recommendation: "Aprovar.",
    status: "PENDING",
    created_at: "2026-12-07T17:20:00Z",
    decided_at: null,
    decision_note: null,
    executed_at: null,
    ...overrides,
  };
}

describe("decidedByHuman", () => {
  it("leaves out requests nobody decided (pending and automatic ones)", () => {
    const list = [
      approval({ id: "pending" }),
      approval({ id: "auto", status: "AUTO_APPROVED" }),
      approval({ id: "paid", status: "EXECUTED", decided_at: "2026-12-07T17:30:00Z" }),
    ];
    expect(decidedByHuman(list).map((r) => r.id)).toEqual(["paid"]);
  });

  it("puts the latest decision first", () => {
    const list = [
      approval({ id: "old", status: "REJECTED", decided_at: "2026-12-07T10:00:00Z" }),
      approval({ id: "new", status: "REJECTED", decided_at: "2026-12-07T12:00:00Z" }),
      approval({ id: "mid", status: "REJECTED", decided_at: "2026-12-07T11:00:00Z" }),
    ];
    expect(decidedByHuman(list).map((r) => r.id)).toEqual(["new", "mid", "old"]);
  });

  it("keeps only the latest 10", () => {
    const list = Array.from({ length: 13 }, (_, i) =>
      approval({
        id: `r${i}`,
        status: "REJECTED",
        decided_at: `2026-12-07T10:${String(i).padStart(2, "0")}:00Z`,
      }),
    );
    const shown = decidedByHuman(list);
    expect(shown).toHaveLength(DECIDED_LIMIT);
    expect(shown[0].id).toBe("r12");
    expect(shown[9].id).toBe("r3");
  });

  it("does not change the list it is given", () => {
    const list = [
      approval({ id: "a", status: "REJECTED", decided_at: "2026-12-07T10:00:00Z" }),
      approval({ id: "b", status: "REJECTED", decided_at: "2026-12-07T11:00:00Z" }),
    ];
    decidedByHuman(list);
    expect(list.map((r) => r.id)).toEqual(["a", "b"]);
  });
});

describe("oldestFirst", () => {
  it("orders by the time of the request", () => {
    const list = [
      approval({ id: "late", created_at: "2026-12-07T18:00:00Z" }),
      approval({ id: "early", created_at: "2026-12-07T17:00:00Z" }),
    ];
    expect(oldestFirst(list).map((r) => r.id)).toEqual(["early", "late"]);
  });
});

describe("decisionLabel", () => {
  const zone = "America/Sao_Paulo";

  it("says when an executed request was paid", () => {
    const request = approval({
      status: "EXECUTED",
      decided_at: "2026-12-07T17:31:00Z",
      executed_at: "2026-12-07T17:32:00Z",
    });
    expect(decisionLabel(request, zone)).toEqual({
      label: "Pago em 07/12 às 14:32",
      tone: "liberado",
    });
  });

  it("never reads APPROVED as paid", () => {
    const request = approval({ status: "APPROVED", decided_at: "2026-12-07T17:31:00Z" });
    expect(decisionLabel(request, zone)).toEqual({
      label: "Aprovado, pagamento em andamento",
      tone: "aprovado",
    });
  });

  it("says when a request was rejected", () => {
    const request = approval({ status: "REJECTED", decided_at: "2026-12-07T16:05:00Z" });
    expect(decisionLabel(request, zone)).toEqual({
      label: "Recusado em 07/12 às 13:05",
      tone: "recusado",
    });
  });

  it("falls back to the decision time when an executed request has no execution time", () => {
    const request = approval({ status: "EXECUTED", decided_at: "2026-12-07T17:31:00Z" });
    expect(decisionLabel(request, zone).label).toBe("Pago em 07/12 às 14:31");
  });
});

describe("shortConversationCode", () => {
  it("is the first 6 characters of the id, uppercase", () => {
    expect(shortConversationCode("3f9a1c2e-7b44-4d0a-9c11-0a1b2c3d4e5f")).toBe("3F9A1C");
  });

  it("returns a short id whole", () => {
    expect(shortConversationCode("c1")).toBe("C1");
  });
});
