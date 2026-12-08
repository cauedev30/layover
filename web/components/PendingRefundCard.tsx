import { formatBRL } from "@/lib/format";
import { HoldingPattern } from "./HoldingPattern";

/** The passenger's view of the wait: the same request the approver sees as "Em espera". */
export function PendingRefundCard({ amountCents }: { amountCents: number }) {
  return (
    <div
      role="status"
      className="grid max-w-[600px] grid-cols-[auto_1fr] items-center gap-4 rounded-cartao border border-l-[6px] border-borda border-l-espera bg-superficie px-5 py-[18px] shadow-cartao"
    >
      <HoldingPattern />
      <div>
        <strong className="block font-semibold">
          Seu pedido de reembolso de {formatBRL(amountCents)} está em análise
        </strong>
        <p className="mt-0.5 text-[15px] text-tinta-2">
          Um atendente vai aprovar ou recusar. Esta tela atualiza sozinha.
        </p>
      </div>
    </div>
  );
}
