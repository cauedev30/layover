"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useState } from "react";
import { nextSuggestion } from "@/lib/conversation";
import { useBackstageOpen } from "@/lib/useBackstageOpen";
import { useConversation } from "@/lib/useConversation";
import { Backstage } from "./Backstage";
import { BookingCard } from "./BookingCard";
import { ChatThread } from "./ChatThread";
import { Composer } from "./Composer";
import { ModeBanner } from "./ModeBanner";
import { ScenarioPicker } from "./ScenarioPicker";
import { ScriptedComposer } from "./ScriptedComposer";
import { UsageFooter } from "./UsageFooter";
import { WakingNotice } from "./WakingNotice";

/** The chat screen. The conversation id lives in the URL (`/?c=<id>`), so a reload continues it. */
export function ChatScreen() {
  const router = useRouter();
  // `/?c=` (empty) is the same as no id: show the picker.
  const conversationId = useSearchParams().get("c") || null;
  const { conversation, working, waking, error, start, send } = useConversation(conversationId);
  const [starting, setStarting] = useState<string | null>(null);
  const [backstageOpen, toggleBackstage] = useBackstageOpen();

  // The screen stays mounted when the URL goes from `/` to `/?c=<id>` and back. `starting` ends once the
  // URL carries the id (not before: a second click on a card would start a second conversation), so a
  // return to the picker finds it ready again.
  if (conversationId !== null && starting !== null) setStarting(null);

  async function begin(scenarioId: string) {
    setStarting(scenarioId);
    try {
      const id = await start(scenarioId);
      router.replace(`/?c=${encodeURIComponent(id)}`);
    } catch {
      // `start` already put the Portuguese message in `error`.
      setStarting(null);
    }
  }

  if (conversationId === null) {
    return (
      <ScenarioPicker
        starting={starting}
        waking={waking}
        error={error}
        onStart={(id) => void begin(id)}
      />
    );
  }

  if (conversation === null) {
    return (
      <main className="mx-auto grid max-w-[1120px] gap-4 px-6 pt-10 pb-16">
        {error ? (
          <>
            <p role="alert" className="font-medium text-recusado">
              {error}
            </p>
            <Link href="/" className="font-semibold underline underline-offset-4">
              Escolher uma situação
            </Link>
          </>
        ) : (
          <p role="status" className="text-tinta-2">
            Carregando a conversa…
          </p>
        )}
        {waking && <WakingNotice />}
      </main>
    );
  }

  // Only a human's decision is "waiting"; while the agent works (ours or not) the composer is simply locked.
  const waiting = conversation.status === "awaiting_approval";
  const typing = working;

  return (
    <>
      {conversation.mode === "scripted" && <ModeBanner />}
      <main
        className={`mx-auto grid max-w-[1120px] items-start gap-8 px-6 pt-10 pb-16 ${
          backstageOpen
            ? "min-[900px]:grid-cols-[minmax(0,1fr)_420px]"
            : "min-[900px]:grid-cols-[minmax(0,1fr)_340px]"
        }`}
      >
        <div>
          <ChatThread
            messages={conversation.messages}
            pendingRefund={conversation.pending_refund}
            typing={typing}
          />
          {waking && (
            <div className="mt-5">
              <WakingNotice />
            </div>
          )}
          <div className={conversation.messages.length > 0 ? "mt-7" : undefined}>
            {/* The fake model does not read what the passenger writes: a scripted conversation takes only the line. */}
            {conversation.mode === "scripted" ? (
              <ScriptedComposer
                suggestion={nextSuggestion(conversation)}
                waiting={waiting}
                sending={working}
                error={error}
                onSend={send}
              />
            ) : (
              <Composer
                suggestion={nextSuggestion(conversation)}
                waiting={waiting}
                sending={working}
                error={error}
                onSend={send}
              />
            )}
          </div>
          <UsageFooter conversation={conversation} />
        </div>
        {/* The column stays in view while the chat scrolls; with the Bastidores panel open it can be taller
            than the window, so it scrolls inside itself. The 16 px padding (undone by the negative margin, and by `top-2`
            standing in for the old 24 px) keeps the cards' shadows from being cut. */}
        <aside className="order-first grid gap-3 min-[900px]:sticky min-[900px]:top-2 min-[900px]:order-none min-[900px]:-m-4 min-[900px]:max-h-[calc(100vh-1rem)] min-[900px]:overflow-y-auto min-[900px]:p-4">
          <BookingCard booking={conversation.booking} />
          <Backstage
            conversation={conversation}
            working={typing}
            open={backstageOpen}
            onToggle={toggleBackstage}
          />
          <Link
            href="/"
            className="justify-self-start text-[14px] text-tinta-2 underline underline-offset-4 hover:text-tinta"
          >
            Escolher outra situação
          </Link>
        </aside>
      </main>
    </>
  );
}
