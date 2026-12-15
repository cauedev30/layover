// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { FirstMessage } from "./FirstMessage";

afterEach(cleanup);

const LINE = "Meu voo atrasou 5 horas, quero meu dinheiro de volta.";

describe("FirstMessage", () => {
  it("invites the visitor to start with the suggested line", () => {
    render(<FirstMessage line={LINE} sending={false} onSend={vi.fn()} />);

    expect(screen.getByText("Comece com esta mensagem:")).toBeTruthy();
    expect(screen.getByText(LINE)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Enviar mensagem" })).toBeTruthy();
  });

  it("sends the line when the button is clicked", () => {
    const onSend = vi.fn();
    render(<FirstMessage line={LINE} sending={false} onSend={onSend} />);

    fireEvent.click(screen.getByRole("button", { name: "Enviar mensagem" }));
    expect(onSend).toHaveBeenCalledExactlyOnceWith(LINE);
  });

  it("disables the button while a message is in flight", () => {
    const onSend = vi.fn();
    render(<FirstMessage line={LINE} sending onSend={onSend} />);

    const button = screen.getByRole("button", { name: "Enviar mensagem" }) as HTMLButtonElement;
    expect(button.disabled).toBe(true);
    fireEvent.click(button);
    expect(onSend).not.toHaveBeenCalled();
  });
});
