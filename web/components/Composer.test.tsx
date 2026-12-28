// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { Composer } from "./Composer";

afterEach(cleanup);

function setup(props: Partial<React.ComponentProps<typeof Composer>> = {}) {
  const onSend = vi.fn().mockResolvedValue(null);
  const all = { suggestion: null, waiting: false, sending: false, onSend, ...props };
  const view = render(<Composer {...all} />);
  return { onSend, view, all };
}

describe("Composer", () => {
  it("asks for a message by default, or with the placeholder it is given", () => {
    setup();
    expect(screen.getByPlaceholderText("Escreva sua mensagem")).toBeTruthy();
    cleanup();

    setup({ placeholder: "Ou escreva com as suas palavras" });
    expect(screen.getByPlaceholderText("Ou escreva com as suas palavras")).toBeTruthy();
  });

  it("says the agent is working while a message is in flight, and locks the field", () => {
    setup({ sending: true, placeholder: "Ou escreva com as suas palavras" });
    const input = screen.getByLabelText("Mensagem") as HTMLInputElement;

    expect(input.disabled).toBe(true);
    expect(input.placeholder).toBe("O agente está trabalhando");
  });

  it("says it waits for the visitor's decision while the refund is pending", () => {
    setup({ waiting: true });
    const input = screen.getByLabelText("Mensagem") as HTMLInputElement;

    expect(input.disabled).toBe(true);
    expect(input.placeholder).toBe("Esperando a sua decisão");
  });

  it("tells the visitor, next to the field, that the conversation is public", () => {
    setup();
    const notice = screen.getByText(
      "Demonstração pública: qualquer pessoa pode ler esta conversa. Não digite dados pessoais.",
    );

    // Tied to the field, so a screen reader says it too.
    expect(screen.getByLabelText("Mensagem").getAttribute("aria-describedby")).toBe(notice.id);
  });

  it("sends what was typed", () => {
    const { onSend } = setup();
    fireEvent.change(screen.getByLabelText("Mensagem"), { target: { value: "  Oi  " } });
    fireEvent.submit(screen.getByLabelText("Mensagem").closest("form")!);
    expect(onSend).toHaveBeenCalledExactlyOnceWith("Oi");
  });

  it("offers the suggestion as a shortcut only when there is one and nothing waits", () => {
    setup({ suggestion: "Outra fala." });
    expect(screen.getByRole("button", { name: "Outra fala." })).toBeTruthy();
    cleanup();

    setup({ suggestion: "Outra fala.", waiting: true });
    expect(screen.queryByRole("button", { name: "Outra fala." })).toBeNull();
  });

  it("hides the suggestion while the agent works, and offers it again when it is done", () => {
    const { view, all } = setup({ suggestion: "Outra fala.", sending: true });
    expect(screen.queryByRole("button", { name: "Outra fala." })).toBeNull();

    view.rerender(<Composer {...all} sending={false} />);
    expect(screen.getByRole("button", { name: "Outra fala." })).toBeTruthy();
  });

  it("puts the cursor back in the field once the answer arrives, through waiting and working", () => {
    const { view, all } = setup({ waiting: true });
    view.rerender(<Composer {...all} waiting={false} sending />);
    expect(document.activeElement).not.toBe(screen.getByLabelText("Mensagem"));

    view.rerender(<Composer {...all} waiting={false} sending={false} />);
    expect(document.activeElement).toBe(screen.getByLabelText("Mensagem"));
  });

  it("does not take the focus when it first shows", () => {
    setup();
    expect(document.activeElement).toBe(document.body);
  });

  it("leaves the focus alone while a dialog covers the page", () => {
    const dialog = document.createElement("div");
    dialog.setAttribute("role", "dialog");
    dialog.setAttribute("aria-modal", "true");
    document.body.append(dialog);
    try {
      const { view, all } = setup({ sending: true });
      view.rerender(<Composer {...all} sending={false} />);
      expect(screen.getByLabelText("Mensagem")).toBeTruthy();
      expect(document.activeElement).toBe(document.body);
    } finally {
      dialog.remove();
    }
  });
});
