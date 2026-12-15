"use client";

import { useId } from "react";
import { formatBRL } from "@/lib/format";
import { HoldingPattern } from "./HoldingPattern";

/**
 * The moment the agent stops: the refund is above the limit, so a person decides, and in this demonstration the
 * person is the visitor. It takes no focus when it shows (and none after a failed decision): Enter must not pay.
 */
export function DecisionCard({
  amountCents,
  limitCents,
  onDecide,
}: {
  amountCents: number;
  /** The approval limit the policy check reported; `null` when no check has run. */
  limitCents: number | null;
  onDecide: (decision: "approve" | "reject") => void;
}) {
  const titleId = useId();

  return (
    <div
      role="group"
      aria-labelledby={titleId}
      className="max-w-[600px] rounded-cartao border border-l-[6px] border-borda border-l-espera bg-superficie px-[22px] py-5 shadow-cartao"
    >
      <div className="grid grid-cols-[auto_1fr] items-center gap-4">
        <HoldingPattern />
        <div role="status">
          <strong id={titleId} className="block text-[17px] leading-[1.35] font-semibold">
            O agente parou. Agora a decisão é sua.
          </strong>
          <p className="mt-0.5 text-[15px] text-tinta-2">
            {limitCents !== null && `Acima de ${formatBRL(limitCents)} quem decide é um atendente. `}
            Nesta demonstração, é você.
          </p>
        </div>
      </div>
      <div className="mt-4 flex flex-wrap gap-2.5">
        <button
          type="button"
          onClick={() => onDecide("approve")}
          className="cursor-pointer rounded-controle border-[1.5px] border-tinta bg-tinta px-[18px] py-2.5 font-semibold text-white hover:bg-[#0E2438]"
        >
          Aprovar {formatBRL(amountCents)}
        </button>
        <button
          type="button"
          onClick={() => onDecide("reject")}
          className="cursor-pointer rounded-controle border-[1.5px] border-[#E2B7B4] bg-superficie px-[18px] py-2.5 font-semibold text-recusado hover:bg-recusado-fundo"
        >
          Recusar
        </button>
      </div>
    </div>
  );
}
