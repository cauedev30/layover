"use client";

import { ApprovalCard } from "@/components/ApprovalCard";
import { DecidedList } from "@/components/DecidedList";
import { WakingNotice } from "@/components/WakingNotice";
import { useApprovals } from "@/lib/useApprovals";

function count(n: number): string {
  return n === 1 ? "1 pedido" : `${n} pedidos`;
}

/** The human approver's screen: refunds above the limit wait here until someone decides. */
export default function ApprovalsPage() {
  const { pending, decided, loaded, waking, deciding, error, decide } = useApprovals();

  return (
    <main className="mx-auto max-w-[1120px] px-4 pt-10 pb-16 min-[900px]:px-6">
      <div className="max-w-[880px]">
        <h1 className="text-[26px] leading-[1.2] font-semibold tracking-[-0.015em] min-[640px]:text-[32px]">
          Aprovações de reembolso
        </h1>
        <p className="mt-2 max-w-[64ch] text-[17px] text-tinta-2">
          Acima do limite, o agente não paga sozinho: ele registra o pedido e espera um atendente
          decidir. Fila única da demo: pedidos de todos os visitantes, cada um na sua conversa.
        </p>

        {error && (
          <p role="alert" className="mt-6 text-[14px] font-medium text-recusado">
            {error}
          </p>
        )}
        {waking && (
          <div className="mt-6">
            <WakingNotice />
          </div>
        )}

        {!loaded && !error && (
          <p role="status" className="mt-10 text-tinta-2">
            Carregando os pedidos…
          </p>
        )}

        {loaded && (
          <>
            <h2 className="mt-10 mb-3.5 flex items-baseline gap-2.5 text-[18px] font-semibold">
              Em espera
              <small className="text-[14px] font-medium text-tinta-2">
                {count(pending.length)}
              </small>
            </h2>
            {pending.length === 0 ? (
              <p className="rounded-cartao border border-dashed border-borda px-6 py-8 text-tinta-2">
                Nenhum pedido esperando. Quando um passageiro pedir um reembolso acima do limite,
                ele aparece aqui.
              </p>
            ) : (
              <div className="grid gap-4">
                {pending.map((request) => (
                  <ApprovalCard
                    key={request.id}
                    request={request}
                    deciding={deciding.has(request.id)}
                    onDecide={(decision, note) => void decide(request.id, decision, note)}
                  />
                ))}
              </div>
            )}

            <h2 className="mt-10 mb-3.5 flex items-baseline gap-2.5 text-[18px] font-semibold">
              Decididos recentemente
              <small className="text-[14px] font-medium text-tinta-2">até 10</small>
            </h2>
            {decided.length === 0 ? (
              <p className="text-tinta-2">Nenhum pedido decidido ainda.</p>
            ) : (
              <DecidedList requests={decided} />
            )}
          </>
        )}
      </div>
    </main>
  );
}
