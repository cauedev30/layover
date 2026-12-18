// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ConversationView, MessageView, Step } from "@/lib/api";
import { ChatThread } from "./ChatThread";

beforeEach(() => {
  Element.prototype.scrollIntoView = vi.fn();
});
afterEach(cleanup);

const passenger = (text: string): MessageView => ({ role: "passenger", text, articles: [] });
const agent = (text: string, articles: string[] = []): MessageView => ({ role: "agent", text, articles });

function search(turn: number, ...articles: string[]): Step {
  return {
    kind: "tool",
    node: "tools",
    turn,
    duration_ms: 10,
    tool: "search_rules",
    args: {},
    ok: true,
    result: "",
    passages: articles.map((article) => ({ article, heading: `Art. ${article}`, text: "Texto." })),
  } as Step;
}

function policy(limit: number): Step {
  return {
    kind: "policy",
    node: "check_refund",
    turn: 1,
    duration_ms: 3,
    outcome: "needs_approval",
    amount_cents: 124000,
    approval_limit_cents: limit,
    article: "Art. 21, I",
    basis: "DELAY",
    booking_code: "LAY001",
    denial: null,
    eligible: true,
  } as Step;
}

function thread(props: Partial<React.ComponentProps<typeof ChatThread>> = {}) {
  const all = {
    messages: [] as MessageView[],
    steps: [] as Step[],
    pendingRefund: null as ConversationView["pending_refund"],
    doing: null as string | null,
    onOpenPassage: vi.fn(),
    onDecide: vi.fn(),
    ...props,
  };
  render(<ChatThread {...all} />);
  return all;
}

describe("ChatThread", () => {
  it("keeps its live region even with no message, so the first one is announced", () => {
    thread();
    expect(screen.getByRole("log", { name: "Conversa" })).toBeTruthy();
  });

  it("says what the agent is doing instead of 'está escrevendo'", () => {
    thread({ messages: [passenger("Oi")], doing: "Buscando na Resolução 400…" });

    expect(screen.getByText("Buscando na Resolução 400…")).toBeTruthy();
    expect(screen.queryByText(/está escrevendo/)).toBeNull();
  });

  it("opens the passage of an article cited in the turn of its answer", () => {
    const onOpenPassage = vi.fn();
    thread({
      messages: [passenger("Um"), agent("R1", ["21"]), passenger("Dois"), agent("R2", ["21"])],
      steps: [search(1, "21"), search(2, "28")],
      onOpenPassage,
    });

    const buttons = screen.getAllByRole("button", { name: /art\. 21/ });
    // The turn of the second answer has no passage for 21 itself, so the first search is the newest earlier one.
    expect(buttons).toHaveLength(2);
    fireEvent.click(buttons[1]);
    expect(onOpenPassage).toHaveBeenCalledExactlyOnceWith({ turn: 1, step: 0, passage: 0 });
  });

  it("opens the passage of an article the code wrote, on the policy step or the model step", () => {
    const written = { ...policy(50000), passages: [{ article: "21", heading: "Art. 21", text: "Texto." }] } as Step;
    const reply = {
      kind: "model",
      node: "agent",
      turn: 2,
      duration_ms: 10,
      input_tokens: 1,
      output_tokens: 1,
      cost_usd: 0,
      tool_calls: [],
      limited: false,
      passages: [{ article: "28", heading: "Art. 28", text: "Texto." }],
    } as Step;
    const onOpenPassage = vi.fn();
    thread({
      messages: [passenger("Um"), agent("R1", ["21"]), passenger("Dois"), agent("R2", ["28"])],
      steps: [written, reply],
      onOpenPassage,
    });

    fireEvent.click(screen.getByRole("button", { name: /art\. 21/ }));
    expect(onOpenPassage).toHaveBeenLastCalledWith({ turn: 1, step: 0, passage: 0 });
    fireEvent.click(screen.getByRole("button", { name: /art\. 28/ }));
    expect(onOpenPassage).toHaveBeenLastCalledWith({ turn: 2, step: 0, passage: 0 });
  });

  it("leaves an article as a label when only a later turn searched it", () => {
    thread({
      messages: [passenger("Um"), agent("Pelo Art. 21.", ["21"]), passenger("Dois"), agent("Certo.")],
      steps: [search(2, "21")],
    });
    expect(screen.getByText("Resolução 400, art. 21")).toBeTruthy();
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("leaves an article with no passage as a label", () => {
    thread({ messages: [passenger("Um"), agent("R1", ["21"])], steps: [search(1, "28")] });
    expect(screen.queryByRole("button", { name: /art\. 21/ })).toBeNull();
    expect(screen.getByText("Resolução 400, art. 21")).toBeTruthy();
  });

  it("shows the decision card with the limit of the latest policy check, and reports the choice", () => {
    const onDecide = vi.fn();
    thread({
      messages: [passenger("Um"), agent("R1")],
      steps: [policy(50000)],
      pendingRefund: { request_id: "r1", amount_cents: 124000 },
      onDecide,
    });

    expect(screen.getByText(/Acima de R\$ 500,00/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Aprovar R$ 1.240,00" }));
    expect(onDecide).toHaveBeenCalledExactlyOnceWith("approve");
  });

  it("does not show the decision card with no pending refund", () => {
    thread({ messages: [passenger("Um")] });
    expect(screen.queryByRole("group")).toBeNull();
  });
});
