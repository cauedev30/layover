// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { DecisionCard } from "./DecisionCard";

afterEach(cleanup);

function card(limitCents: number | null = 50000) {
  const onDecide = vi.fn();
  render(<DecisionCard amountCents={124000} limitCents={limitCents} onDecide={onDecide} />);
  return { onDecide, group: screen.getByRole("group", { name: "O agente parou. Agora a decisão é sua." }) };
}

describe("DecisionCard", () => {
  it("says the agent stopped and the visitor decides, with the limit from the API", () => {
    const { group } = card(50000);
    const status = within(group).getByRole("status");

    expect(status.textContent).toContain("O agente parou. Agora a decisão é sua.");
    expect(status.textContent).toContain("Acima de R$ 500,00 quem decide é um atendente. Nesta demonstração, é você.");
  });

  it("does not name a limit it does not know", () => {
    const { group } = card(null);
    const status = within(group).getByRole("status");

    expect(status.textContent).toContain("Nesta demonstração, é você.");
    expect(status.textContent).not.toContain("Acima de");
  });

  it("offers the two decisions outside the status text, the approval with its amount", () => {
    const { group } = card();
    const status = within(group).getByRole("status");

    expect(within(status).queryByRole("button")).toBeNull();
    expect(within(group).getByRole("button", { name: "Aprovar R$ 1.240,00" })).toBeTruthy();
    expect(within(group).getByRole("button", { name: "Recusar" })).toBeTruthy();
  });

  it("reports the choice, once per click", () => {
    const { onDecide } = card();

    fireEvent.click(screen.getByRole("button", { name: "Aprovar R$ 1.240,00" }));
    expect(onDecide).toHaveBeenCalledExactlyOnceWith("approve");

    fireEvent.click(screen.getByRole("button", { name: "Recusar" }));
    expect(onDecide).toHaveBeenLastCalledWith("reject");
    expect(onDecide).toHaveBeenCalledTimes(2);
  });

  it("puts the focus nowhere when it shows: a stray Enter must not pay", () => {
    card();
    expect(document.activeElement).toBe(document.body);
  });
});
