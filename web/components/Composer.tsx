"use client";

import { useEffect, useId, useRef, useState } from "react";
import { SendIcon } from "./icons";

const MAX_LENGTH = 1000;

export function Composer({
  suggestions,
  waiting,
  sending,
  error,
  onSend,
}: {
  suggestions: string[];
  /** The conversation waits for a human (or a running request): nothing can be typed. */
  waiting: boolean;
  /** A message of ours is in flight. */
  sending: boolean;
  error: string | null;
  /** Resolves with `null` when sent, or with the text to put back in the input. */
  onSend: (text: string) => Promise<string | null>;
}) {
  const [text, setText] = useState("");
  const input = useRef<HTMLInputElement>(null);
  const inputId = useId();
  const disabled = waiting || sending;

  // After an answer arrives the input is enabled again: put the cursor back in it.
  const wasDisabled = useRef(disabled);
  useEffect(() => {
    if (wasDisabled.current && !disabled) input.current?.focus();
    wasDisabled.current = disabled;
  }, [disabled]);

  async function submit(raw: string) {
    const value = raw.trim();
    if (value === "" || disabled) return;
    setText("");
    const back = await onSend(value);
    if (back !== null) setText(back);
  }

  return (
    <div className="mt-7">
      {error && (
        <p role="alert" className="mb-2.5 text-[14px] font-medium text-recusado">
          {error}
        </p>
      )}
      {!waiting && suggestions.length > 0 && (
        <div className="mb-2.5 flex flex-wrap gap-2">
          {suggestions.map((suggestion) => (
            <button
              key={suggestion}
              type="button"
              disabled={disabled}
              onClick={() => void submit(suggestion)}
              className="cursor-pointer rounded-full border border-borda bg-superficie px-3.5 py-[7px] text-left text-[14px] hover:border-tinta disabled:cursor-not-allowed disabled:opacity-60"
            >
              {suggestion}
            </button>
          ))}
        </div>
      )}
      <form
        onSubmit={(event) => {
          event.preventDefault();
          void submit(text);
        }}
        className={`flex gap-2 rounded-cartao border border-borda p-1.5 focus-within:border-tinta ${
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
          autoComplete="off"
          placeholder={waiting ? "Aguardando a decisão do atendente" : "Escreva sua mensagem"}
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
    </div>
  );
}
