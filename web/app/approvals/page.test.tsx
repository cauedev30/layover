// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import ApprovalsPage from "./page";

vi.mock("@/lib/useApprovals", () => ({
  useApprovals: () => ({
    pending: [],
    decided: [],
    loaded: true,
    waking: false,
    deciding: new Set<string>(),
    error: null,
    decide: vi.fn(),
  }),
}));

afterEach(cleanup);

describe("ApprovalsPage", () => {
  it("says it is one shared demo queue, in the same paragraph as the agent's rule", () => {
    render(<ApprovalsPage />);

    const paragraph = screen.getByText(/Acima do limite, o agente não paga sozinho/);
    expect(paragraph.textContent).toContain(
      "Fila única da demo: pedidos de todos os visitantes, cada um na sua conversa.",
    );
  });

  it("says the decided list holds up to 10, not the last 10", () => {
    render(<ApprovalsPage />);

    expect(screen.getByText("até 10")).toBeTruthy();
    expect(screen.queryByText("os últimos 10")).toBeNull();
  });
});
