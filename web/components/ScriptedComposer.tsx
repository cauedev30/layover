"use client";

import Link from "next/link";
import { useEffect, useId, useRef } from "react";
import { SendIcon } from "./icons";

/**
 * What the passenger can do in a scripted conversation. The fake model does not read what is written, so there
 * is no text field: the one action is the next line of the script, as a button that sends it.
 */
export function ScriptedComposer({
  suggestion,
  waiting,
  sending,
  error,
  onSend,
}: {
  /** The next line of the script, or `null` when none is left. */
  suggestion: string | null;
  /** The conversation waits for a human (or a running request): nothing can be sent. */
  waiting: boolean;
  /** A message of ours is in flight. */
  sending: boolean;
  error: string | null;
  /** Resolves with `null` when sent, or with the text that did not go. */
  onSend: (text: string) => Promise<string | null>;
}) {
  const labelId = useId();
  // The one thing to act on: the line's button, or the link when the script is over.
  const action = useRef<HTMLButtonElement & HTMLAnchorElement>(null);
  const disabled = waiting || sending;

  // After an answer arrives (or the human decides) the next action is enabled: put the focus on it.
  const wasDisabled = useRef(disabled);
  useEffect(() => {
    if (wasDisabled.current && !disabled) action.current?.focus();
    wasDisabled.current = disabled;
  }, [disabled]);

  return (
    <div>
      {error && (
        <p role="alert" className="mb-2.5 text-[14px] font-medium text-recusado">
          {error}
        </p>
      )}
      {waiting ? (
        <div className="rounded-cartao border border-borda bg-[#F4F6F8] px-4 py-3.5 text-tinta-2">
          Aguardando a decisão do atendente
        </div>
      ) : suggestion === null ? (
        <div className="flex flex-wrap items-center gap-x-4 gap-y-1 rounded-cartao border border-borda bg-superficie px-4 py-3.5">
          <span className="font-medium">Fim do roteiro.</span>
          <Link
            ref={action}
            href="/"
            className="font-semibold underline underline-offset-4 hover:text-tinta-2"
          >
            Escolher outra situação
          </Link>
        </div>
      ) : (
        <div role="group" aria-labelledby={labelId}>
          <p id={labelId} className="mb-1.5 text-[13px] font-medium text-tinta-2">
            Próxima fala do roteiro
          </p>
          <button
            ref={action}
            type="button"
            disabled={disabled}
            onClick={() => void onSend(suggestion)}
            className="flex w-full cursor-pointer items-center gap-3 rounded-cartao border border-borda bg-superficie p-1.5 pl-4 text-left shadow-cartao hover:border-tinta focus-visible:border-tinta focus-visible:outline-3 focus-visible:outline-solid focus-visible:outline-[#4C8BD1] focus-visible:outline-offset-2 disabled:cursor-not-allowed disabled:opacity-60"
          >
            <span className="min-w-0 flex-1 py-1.5">{suggestion}</span>
            <span
              aria-hidden="true"
              className={`grid size-10 shrink-0 place-items-center rounded-controle border-[1.5px] text-white ${
                disabled ? "border-[#B8C3CC] bg-[#B8C3CC]" : "border-tinta bg-tinta"
              }`}
            >
              <SendIcon />
            </span>
          </button>
        </div>
      )}
    </div>
  );
}
