import type { ApprovalView } from "@/lib/api";
import { decisionLabel, shortConversationCode } from "@/lib/approvals";
import { formatBRL, formatDelay } from "@/lib/format";
import { StatusPill } from "./StatusPill";

/** The latest human decisions, one container with rows (not separate cards). */
export function DecidedList({ requests }: { requests: ApprovalView[] }) {
  return (
    <div className="rounded-cartao border border-borda bg-superficie shadow-cartao">
      <ul>
        {requests.map((request) => {
          const { label, tone } = decisionLabel(request);
          return (
            <li
              key={request.id}
              data-request-id={request.id}
              data-conversation-id={request.conversation_id}
              className="grid grid-cols-[1fr_auto] items-center gap-4 border-t border-borda px-5 py-3.5 text-[15px] first:border-t-0 min-[640px]:grid-cols-[1.4fr_0.8fr_0.6fr_1.5fr]"
            >
              <span>
                {request.passenger_name}{" "}
                <span className="font-code text-[13px] font-bold tracking-[0.02em] text-tinta-2">
                  {request.booking_code}
                </span>{" "}
                <span className="text-[13px] text-tinta-2">
                  Conversa{" "}
                  <span className="font-code font-bold tracking-[0.02em]">
                    {shortConversationCode(request.conversation_id)}
                  </span>
                </span>
              </span>
              <span className="col-start-1 min-[640px]:col-auto">
                {formatBRL(request.amount_cents)}
              </span>
              <span className="hidden text-[14px] text-tinta-2 min-[640px]:inline">
                {formatDelay(request.delay_minutes)}
              </span>
              <span className="col-start-2 row-span-2 row-start-1 justify-self-end min-[640px]:col-auto min-[640px]:row-auto min-[640px]:row-span-1 min-[640px]:justify-self-start">
                <StatusPill tone={tone}>{label}</StatusPill>
              </span>
            </li>
          );
        })}
      </ul>
    </div>
  );
}
