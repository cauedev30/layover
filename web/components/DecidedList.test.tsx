// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import type { ApprovalView } from "@/lib/api";
import { DecidedList } from "./DecidedList";

afterEach(cleanup);

function decided(id: string, conversationId: string): ApprovalView {
  return {
    id,
    conversation_id: conversationId,
    tool_call_id: "t1",
    passenger_name: "Helena Duarte",
    booking_code: "LAY001",
    amount_cents: 124000,
    delay_minutes: 300,
    article: "Art. 21, I",
    basis: "DELAY",
    recommendation: "Aprovar.",
    status: "REJECTED",
    created_at: "2026-12-07T17:20:00Z",
    decided_at: "2026-12-07T17:40:00Z",
    decision_note: null,
    executed_at: null,
  };
}

describe("DecidedList", () => {
  it("tells equal booking codes apart by the short conversation code, after the booking code", () => {
    render(
      <DecidedList
        requests={[
          decided("r1", "3f9a1c2e-7b44-4d0a-9c11-0a1b2c3d4e5f"),
          decided("r2", "b81d00aa-1111-4222-8333-444455556666"),
        ]}
      />,
    );

    const first = screen.getByText("3F9A1C");
    const second = screen.getByText("B81D00");
    expect(first.className).toContain("font-code");
    expect(second.className).toContain("font-code");
    expect(first.closest("li")?.textContent).toMatch(/LAY001.*Conversa 3F9A1C/);
    expect(screen.getAllByText("LAY001")).toHaveLength(2);
  });
});
