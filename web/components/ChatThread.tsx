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
  const seenCount = useRef(messages.length);
  const seenPending = useRef(pendingRefund !== null);
  const hasPending = pendingRefund !== null;

  // Scroll only when something is added: a message, or the pending card appearing. Not on the
  // first render, and not on every poll (that would drag back a passenger who scrolled up).
  useEffect(() => {
    const added = messages.length > seenCount.current || (hasPending && !seenPending.current);
    if (added) end.current?.scrollIntoView({ block: "nearest" });
    seenCount.current = messages.length;
    seenPending.current = hasPending;
  }, [messages.length, hasPending]);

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
