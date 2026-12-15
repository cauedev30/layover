"use client";

import { useEffect, useRef } from "react";
import type { ConversationView } from "@/lib/api";
import { approvalLimit, findPassage, type PassageRef } from "@/lib/backstage";
import { DecisionCard } from "./DecisionCard";
import { AgentAvatar, MessageBubble } from "./MessageBubble";

export function ChatThread({
  messages,
  steps,
  pendingRefund,
  doing,
  onOpenPassage,
  onDecide,
}: {
  messages: ConversationView["messages"];
  steps: ConversationView["steps"];
  pendingRefund: ConversationView["pending_refund"];
  /** What the agent is doing right now, in words; `null` when it is not working. */
  doing: string | null;
  /** An article under an answer was clicked: the passage the panel should show. */
  onOpenPassage: (ref: PassageRef) => void;
  onDecide: (decision: "approve" | "reject") => void;
}) {
  const end = useRef<HTMLDivElement>(null);
  const seenCount = useRef(messages.length);
  const seenPending = useRef(pendingRefund !== null);
  const hasPending = pendingRefund !== null;

  // Scroll only when something is added: a message, or the decision card appearing. Not on the
  // first render, and not on every poll (that would drag back a passenger who scrolled up).
  useEffect(() => {
    const added = messages.length > seenCount.current || (hasPending && !seenPending.current);
    if (added) end.current?.scrollIntoView({ block: "nearest" });
    seenCount.current = messages.length;
    seenPending.current = hasPending;
  }, [messages.length, hasPending]);

  // The turn of an answer is the number of passenger messages before it (the API numbers its steps the same way).
  let turn = 0;
  const turns = messages.map((message) => (message.role === "passenger" ? ++turn : turn));

  return (
    <div>
      {/* The live region exists before the first message, so that one is announced too. */}
      <div role="log" aria-live="polite" aria-label="Conversa" className="grid gap-5">
        {messages.map((message, index) => (
          <MessageBubble
            key={index}
            message={message}
            canOpen={(article) => findPassage(steps, turns[index], article) !== null}
            onOpenArticle={(article) => {
              const ref = findPassage(steps, turns[index], article);
              if (ref !== null) onOpenPassage(ref);
            }}
          />
        ))}
        {doing !== null && (
          <div className="flex items-center gap-2.5 text-[15px] font-semibold">
            <AgentAvatar />
            {doing}
          </div>
        )}
      </div>
      {pendingRefund && (
        <div className="mt-5">
          <DecisionCard
            amountCents={pendingRefund.amount_cents}
            limitCents={approvalLimit(steps)}
            onDecide={onDecide}
          />
        </div>
      )}
      <div ref={end} />
    </div>
  );
}
