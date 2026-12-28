"use client";

import { useEffect, useId, useRef, useState } from "react";
import { coveredByDialog } from "@/lib/focus";
import { SendIcon } from "./icons";

const MAX_LENGTH = 1000;

export function Composer({
  suggestion,
  waiting,
  sending,
  placeholder = "Escreva sua mensagem",
  onSend,
}: {
  suggestion: string | null;
  /** The conversation waits for the human's decision: nothing can be typed. */
  waiting: boolean;
  /** A message of ours is in flight. */
  sending: boolean;
  /** What the empty field says while it can be typed in. */
  placeholder?: string;
  /** Resolves with `null` when sent, or with the text to put back in the input. */
  onSend: (text: string) => Promise<string | null>;
}) {
  const [text, setText] = useState("");
  const input = useRef<HTMLInputElement>(null);
  const inputId = useId();
  const noticeId = useId();
  const disabled = waiting || sending;

  // After an answer arrives the input is enabled again: put the cursor back in it.
  const wasDisabled = useRef(disabled);
  useEffect(() => {
    if (wasDisabled.current && !disabled && !coveredByDialog()) input.current?.focus();
    wasDisabled.current = disabled;
  }, [disabled]);

  // What the passenger typed is cleared on send and put back if the send fails.
  async function sendTyped() {
    const value = text.trim();
    if (value === "" || disabled) return;
    setText("");
    const back = await onSend(value);
    if (back !== null) setText(back);
  }

  // A suggestion is sent as it is and leaves a draft in the input alone.
  function sendSuggestion(line: string) {
    if (!disabled) void onSend(line);
  }

  return (
    <div>
      {/* The line shows only when it can be sent: not while a human decides, not while the agent works. */}
      {!disabled && suggestion !== null && (
        <div className="mb-2.5 flex flex-wrap gap-2">
          <button
            type="button"
            onClick={() => sendSuggestion(suggestion)}
            className="cursor-pointer rounded-full border border-borda bg-superficie px-3.5 py-[7px] text-left text-[14px] hover:border-tinta"
          >
            {suggestion}
          </button>
        </div>
      )}
      <form
        onSubmit={(event) => {
          event.preventDefault();
          void sendTyped();
        }}
        className={`flex gap-2 rounded-cartao border border-borda p-1.5 focus-within:border-tinta focus-within:outline-3 focus-within:outline-solid focus-within:outline-[#4C8BD1] focus-within:outline-offset-2 ${
          waiting ? "bg-[#F4F6F8]" : "bg-superficie shadow-cartao"
        }`}
      >
        <label htmlFor={inputId} className="sr-only">
          Mensagem
        </label>
        <input
          ref={input}
          id={inputId}
          type="text"
          value={text}
          maxLength={MAX_LENGTH}
          disabled={disabled}
          aria-describedby={noticeId}
          autoComplete="off"
          placeholder={waiting ? "Esperando a sua decisão" : sending ? "O agente está trabalhando" : placeholder}
          onChange={(event) => setText(event.target.value)}
          className="min-w-0 flex-1 bg-transparent px-3 py-2 text-tinta outline-none placeholder:text-tinta-2 disabled:cursor-not-allowed"
        />
        <button
          type="submit"
          aria-label="Enviar"
          disabled={disabled}
          className="grid size-10 shrink-0 cursor-pointer place-items-center rounded-controle border-[1.5px] border-tinta bg-tinta text-white hover:bg-[#0E2438] disabled:cursor-not-allowed disabled:border-[#B8C3CC] disabled:bg-[#B8C3CC]"
        >
          <SendIcon />
        </button>
      </form>
      {/* There is no login: the approvals page links to every conversation that asked for a refund. */}
      <p id={noticeId} className="mt-2 px-1 text-[13px] text-tinta-2">
        Demonstração pública: qualquer pessoa pode ler esta conversa. Não digite dados pessoais.
      </p>
    </div>
  );
}
