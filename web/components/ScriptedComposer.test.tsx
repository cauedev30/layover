// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ScriptedComposer } from "./ScriptedComposer";

const LINE = "Meu voo atrasou 5 horas, quero meu dinheiro de volta.";

afterEach(cleanup);

function setup(props: Partial<React.ComponentProps<typeof ScriptedComposer>> = {}) {
  const onSend = vi.fn().mockResolvedValue(null);
  const all = { suggestion: LINE, waiting: false, sending: false, onSend, ...props };
  const view = render(<ScriptedComposer {...all} />);
  return { onSend, view, all };
}

describe("ScriptedComposer", () => {
  it("offers the next line as the only action, under its label, and has no free-text field", () => {
    setup();

    expect(screen.getByText("Próxima fala do roteiro")).toBeTruthy();
    const button = screen.getByRole("button", { name: LINE });
    expect((button as HTMLButtonElement).disabled).toBe(false);
    expect(screen.queryByRole("textbox")).toBeNull();
    expect(screen.queryByLabelText("Mensagem")).toBeNull();
    expect(screen.getAllByRole("button")).toHaveLength(1);
  });

  it("sends the line when the button is clicked", () => {
    const { onSend } = setup();
    fireEvent.click(screen.getByRole("button", { name: LINE }));
    expect(onSend).toHaveBeenCalledExactlyOnceWith(LINE);
  });

  it("hides the line while the agent works on a message, and says so", () => {
    const { onSend } = setup({ sending: true });

    expect(screen.getByText("O agente está trabalhando")).toBeTruthy();
    expect(screen.queryByRole("button", { name: LINE })).toBeNull();
    expect(screen.queryByText("Próxima fala do roteiro")).toBeNull();
    expect(screen.queryByText("Fim do roteiro.")).toBeNull();
    expect(onSend).not.toHaveBeenCalled();
  });

  it("shows the working state, not the end of the script, when no line is on offer and the agent works", () => {
    setup({ suggestion: null, sending: true });
    expect(screen.getByText("O agente está trabalhando")).toBeTruthy();
    expect(screen.queryByText("Fim do roteiro.")).toBeNull();
  });

  it("says it waits for the visitor's decision, with no line on offer, while the conversation is not active", () => {
    setup({ waiting: true });
    expect(screen.getByText("Esperando a sua decisão")).toBeTruthy();
    expect(screen.queryByRole("button")).toBeNull();
    expect(screen.queryByText("Próxima fala do roteiro")).toBeNull();
  });

  it("ends the script with a link to the picker when no line is left", () => {
    setup({ suggestion: null });
    expect(screen.getByText("Fim do roteiro.")).toBeTruthy();
    const link = screen.getByRole("link", { name: "Trocar de caso" });
    expect(link.getAttribute("href")).toBe("/");
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("does not say the script ended while the conversation waits", () => {
    setup({ suggestion: null, waiting: true });
    expect(screen.queryByText("Fim do roteiro.")).toBeNull();
  });

  it("says the agent is working, and not that the script ended, while the last line is answered", () => {
    setup({ suggestion: null, sending: true });
    expect(screen.getByText("O agente está trabalhando")).toBeTruthy();
    expect(screen.queryByText("Fim do roteiro.")).toBeNull();
    expect(screen.queryByRole("link")).toBeNull();
  });

  it("puts the focus on the next action once an answer arrives", () => {
    const { view, all } = setup({ sending: true });
    expect(screen.queryByRole("button")).toBeNull();

    view.rerender(<ScriptedComposer {...all} sending={false} suggestion="Ainda não caiu, pode pagar de novo?" />);
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Ainda não caiu, pode pagar de novo?" }));
  });

  it("puts the focus on the next action when the human's decision ends the wait", () => {
    const { view, all } = setup({ waiting: true });
    view.rerender(<ScriptedComposer {...all} waiting={false} />);
    expect(document.activeElement).toBe(screen.getByRole("button", { name: LINE }));
  });

  it("puts the focus on the link when the last answer ends the script", () => {
    const { view, all } = setup({ sending: true });
    view.rerender(<ScriptedComposer {...all} sending={false} suggestion={null} />);
    expect(document.activeElement).toBe(screen.getByRole("link", { name: "Trocar de caso" }));
  });

  it("does not steal the focus when it first shows", () => {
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
      view.rerender(<ScriptedComposer {...all} sending={false} />);
      expect(screen.getByRole("button", { name: LINE })).toBeTruthy();
      expect(document.activeElement).toBe(document.body);
    } finally {
      dialog.remove();
    }
  });
});
