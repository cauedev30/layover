"use client";

import { useEffect, useRef } from "react";
import type { ConversationView } from "@/lib/api";
import { AgentAvatar, MessageBubble } from "./MessageBubble";
import { PendingRefundCard } from "./PendingRefundCard";

export function ChatThread({
  messages,
  pendingRefund,
  typing,
}: {
  messages: ConversationView["messages"];
  pendingRefund: ConversationView["pending_refund"];
  typing: boolean;
}) {
  const end = useRef<HTMLDivElement>(null);
  const seen = useRef(messages.length);

  // Keep the newest line in view, but leave the page where it is when it first opens.
  useEffect(() => {
    if (messages.length !== seen.current || typing) {
      end.current?.scrollIntoView({ block: "nearest" });
    }
    seen.current = messages.length;
  }, [messages.length, typing, pendingRefund]);

  return (
    <div className="grid gap-5">
      <div role="log" aria-live="polite" aria-label="Conversa" className="grid gap-5">
        {messages.map((message, index) => (
          <MessageBubble key={index} message={message} />
        ))}
        {typing && (
          <div className="flex items-center gap-2 text-[14px] text-tinta-2">
            <AgentAvatar />
            Atendimento Layover está escrevendo…
          </div>
        )}
      </div>
      {pendingRefund && <PendingRefundCard amountCents={pendingRefund.amount_cents} />}
      <div ref={end} />
    </div>
  );
}
