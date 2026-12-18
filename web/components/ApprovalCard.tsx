"use client";

import Link from "next/link";
import { useId, useState } from "react";
import type { ApprovalView } from "@/lib/api";
import { shortConversationCode } from "@/lib/approvals";
import { formatArticle, formatBRL, formatDayTime, formatDelay } from "@/lib/format";
import { ExternalIcon } from "./icons";
import { StatusPill } from "./StatusPill";

// Shades with no token in the design file (taken from the approved mockup): #F3F6F8 recommendation box,
// #F4F6F8 disabled input, #0E2438 primary hover, #B8C3CC disabled button, #E2B7B4 reject border,
// #8A97A3 disabled reject text. The focus ring is the global one in globals.css.

/** A refund request above the limit, with everything the approver needs to decide without opening the chat. */
export function ApprovalCard({
  request,
  deciding,
  onDecide,
}: {
  request: ApprovalView;
  /** This card's decision is in flight: both buttons wait. */
  deciding: boolean;
  onDecide: (decision: "approve" | "reject", note: string) => void;
}) {
  const [note, setNote] = useState("");
  const noteId = useId();

  return (
    <article
      data-request-id={request.id}
      data-conversation-id={request.conversation_id}
      className="rounded-cartao border border-l-[6px] border-borda border-l-espera bg-superficie shadow-cartao"
    >
      <div className="grid gap-x-6 gap-y-2 px-6 pt-[22px] pb-[18px] min-[640px]:grid-cols-[1fr_auto]">
        <div>
          <h3 className="text-[20px] leading-snug font-semibold">{request.passenger_name}</h3>
          <p className="mt-1 text-[14px] text-tinta-2">
            Reserva{" "}
            <b className="font-code font-bold tracking-[0.02em] text-tinta">
              {request.booking_code}
            </b>
            {" · Conversa "}
            <b className="font-code font-bold tracking-[0.02em] text-tinta">
              {shortConversationCode(request.conversation_id)}
            </b>
          </p>
        </div>
        <div className="min-[640px]:text-right">
          <b className="block text-[28px] leading-[1.1] font-bold tracking-[-0.01em]">
            {formatBRL(request.amount_cents)}
          </b>
          <span className="mt-2 inline-block">
            <StatusPill tone="espera">Em espera</StatusPill>
          </span>
        </div>
      </div>

      <dl className="grid grid-cols-2 gap-x-10 gap-y-2 border-t border-borda px-6 py-4 min-[640px]:flex min-[640px]:flex-wrap">
        <Fact term="Atraso" value={formatDelay(request.delay_minutes)} />
        <Fact term="Base" value={formatArticle(request.article)} />
        <Fact term="Pedido em" value={formatDayTime(request.created_at)} />
      </dl>

      <div className="mx-6 rounded-controle bg-[#F3F6F8] px-4 py-3.5 leading-[1.6]">
        <b className="mb-0.5 block text-[13px] font-semibold text-tinta-2">
          Recomendação do agente
        </b>
        {request.recommendation}
      </div>

      <div className="flex flex-wrap items-center gap-2.5 px-6 pt-[18px] pb-[22px]">
        <Link
          href={`/?c=${encodeURIComponent(request.conversation_id)}`}
          target="_blank"
          rel="noopener"
          className="mr-auto inline-flex items-center gap-1.5 text-[14px] font-semibold underline underline-offset-[3px]"
        >
          Ver conversa
          <ExternalIcon />
          <span className="sr-only">(abre em nova aba)</span>
        </Link>
        <label htmlFor={noteId} className="sr-only">
          Motivo para o passageiro (opcional)
        </label>
        <input
          id={noteId}
          type="text"
          value={note}
          maxLength={500} // the API refuses a longer one
          autoComplete="off"
          disabled={deciding}
          placeholder="Motivo para o passageiro (opcional)" // a refusal shows it in the chat
          onChange={(event) => setNote(event.target.value)}
          className="min-w-0 flex-[1_1_260px] rounded-controle border border-borda bg-superficie px-3.5 py-[11px] text-tinta placeholder:text-tinta-2 focus:border-tinta disabled:bg-[#F4F6F8]"
        />
        <button
          type="button"
          disabled={deciding}
          onClick={() => onDecide("reject", note)}
          className="cursor-pointer rounded-controle border-[1.5px] border-[#E2B7B4] bg-superficie px-[18px] py-[11px] font-semibold text-recusado hover:bg-recusado-fundo disabled:cursor-not-allowed disabled:border-[#B8C3CC] disabled:bg-superficie disabled:text-[#8A97A3]"
        >
          Recusar
        </button>
        <button
          type="button"
          disabled={deciding}
          onClick={() => onDecide("approve", note)}
          className="cursor-pointer rounded-controle border-[1.5px] border-tinta bg-tinta px-[18px] py-[11px] font-semibold text-white hover:bg-[#0E2438] disabled:cursor-not-allowed disabled:border-[#B8C3CC] disabled:bg-[#B8C3CC]"
        >
          Aprovar reembolso
        </button>
      </div>
    </article>
  );
}

function Fact({ term, value }: { term: string; value: string }) {
  return (
    <div>
      <dt className="text-[13px] text-tinta-2">{term}</dt>
      <dd className="mt-0.5 font-semibold">{value}</dd>
    </div>
  );
}
