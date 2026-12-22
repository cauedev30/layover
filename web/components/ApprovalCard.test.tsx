// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import type { ApprovalView } from "@/lib/api";
import { formatDayTime } from "@/lib/format";
import { ApprovalCard } from "./ApprovalCard";

afterEach(cleanup);

const request: ApprovalView = {
  id: "r1",
  conversation_id: "3f9a1c2e-7b44-4d0a-9c11-0a1b2c3d4e5f",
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
};

describe("ApprovalCard", () => {
  it("says when the request was made with the date and the time, not the time alone", () => {
    const { container } = render(<ApprovalCard request={request} deciding={false} onDecide={() => {}} />);

    const term = screen.getByText("Pedido em");
    expect(term.nextElementSibling?.textContent).toBe(formatDayTime(request.created_at));
    expect(term.nextElementSibling?.textContent).toMatch(/^\d{2}\/\d{2} às \d{2}:\d{2}$/);
    expect(container.textContent).not.toContain("Pedido às");
  });

  it("names the reason field without saying who the passenger is, and says it shows in the chat", () => {
    render(<ApprovalCard request={request} deciding={false} onDecide={() => {}} />);

    const field = screen.getByLabelText("Motivo exibido no chat (opcional)");
    expect(field.getAttribute("placeholder")).toBe("Motivo exibido no chat (opcional)");
  });

  it("shows the short conversation code next to the booking code, in the code font", () => {
    render(<ApprovalCard request={request} deciding={false} onDecide={() => {}} />);

    const code = screen.getByText("3F9A1C");
    expect(code.className).toContain("font-code");
    expect(code.parentElement?.textContent).toContain("Reserva LAY001");
    expect(code.parentElement?.textContent).toContain("Conversa 3F9A1C");
  });
});
