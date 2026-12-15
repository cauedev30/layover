"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useRef, useState } from "react";
import { nowDoing, turnsOf, type PassageRef } from "@/lib/backstage";
import { nextSuggestion } from "@/lib/conversation";
import { useBackstageOpen } from "@/lib/useBackstageOpen";
import { useConversation } from "@/lib/useConversation";
import { Backstage, type PassageFocus } from "./Backstage";
import { BookingStrip } from "./BookingStrip";
import { ChatThread } from "./ChatThread";
import { Composer } from "./Composer";
import { FirstMessage } from "./FirstMessage";
import { BackIcon } from "./icons";
import { ModeBanner } from "./ModeBanner";
import { ScenarioPicker } from "./ScenarioPicker";
import { ScriptedComposer } from "./ScriptedComposer";
import { WakingNotice } from "./WakingNotice";

/** The words the thread shows before the first step of the newest message exists. */
const READING = "Lendo a mensagem…";

/** A click on an article, kept with the conversation it was made in: it means nothing in another one. */
type OpenedPassage = { conversationId: string; ref: PassageRef; request: number };

/** The chat screen. The conversation id lives in the URL (`/?c=<id>`), so a reload continues it. */
export function ChatScreen() {
  const router = useRouter();
  // `/?c=` (empty) is the same as no id: show the picker.
  const conversationId = useSearchParams().get("c") || null;
  const { conversation, working, waking, error, start, send, decide } = useConversation(conversationId);
  const [starting, setStarting] = useState<string | null>(null);
  const [backstageOpen, toggleBackstage] = useBackstageOpen();
  const [opened, setOpened] = useState<OpenedPassage | null>(null);
  // Grows on each click, never resets: the panel takes each new number once, also across two conversations.
  const requests = useRef(0);

  // The screen stays mounted when the URL goes from `/` to `/?c=<id>` and back. `starting` ends once the
  // URL carries the id (not before: a second click on a card would start a second conversation), so a
  // return to the picker finds it ready again.
  if (conversationId !== null && starting !== null) setStarting(null);
  // Leaving the conversation drops the request, so coming back to it does not open the panel by itself.
  if (opened !== null && opened.conversationId !== conversationId) setOpened(null);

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
      <main className="mx-auto grid max-w-[1120px] gap-4 px-4 pt-10 pb-16 min-[900px]:px-6">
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
  const line = nextSuggestion(conversation);
  const empty = conversation.messages.length === 0;
  // The card with the first line replaces the script's button and the chip; the live field stays under it.
  const firstMessage = empty && line !== null;
  const lastTurn = turnsOf(conversation.steps, conversation.messages, true).at(-1);
  const answered = conversation.messages.at(-1)?.role === "agent";
  const doing = working ? (lastTurn ? nowDoing(lastTurn, answered) : READING) : null;
  const focus: PassageFocus | null =
    opened === null ? null : { ...opened.ref, request: opened.request };

  function openPassage(ref: PassageRef) {
    if (conversationId === null) return;
    requests.current += 1;
    setOpened({ conversationId, ref, request: requests.current });
  }

  return (
    <>
      {conversation.mode === "scripted" && <ModeBanner />}
      <main
        className={`mx-auto grid max-w-[1120px] items-start gap-x-7 px-4 pt-5 pb-16 min-[900px]:grid-rows-[auto_auto_1fr] min-[900px]:px-6 min-[900px]:pt-7 ${
          backstageOpen
            ? "min-[900px]:grid-cols-[minmax(0,1fr)_430px]"
            : "min-[900px]:grid-cols-[minmax(0,1fr)_340px]"
        }`}
      >
        <Link
          href="/"
          className="order-1 mb-3.5 inline-flex items-center gap-1.5 justify-self-start text-[15px] font-semibold underline-offset-4 hover:underline min-[900px]:col-span-2 min-[900px]:mb-4"
        >
          <BackIcon size={16} />
          Trocar de caso
        </Link>
        <div className="order-2 mb-3 min-[900px]:col-start-1 min-[900px]:row-start-2 min-[900px]:mb-6">
          <BookingStrip booking={conversation.booking} scenarioId={conversation.scenario_id} />
        </div>
        {/* Below 900 px the panel is a button, between the strip and the chat; from 900 px it is a column that
            stays in view while the chat scrolls (the panel limits its own height). */}
        <aside className="order-3 mb-5 min-[900px]:sticky min-[900px]:top-4 min-[900px]:col-start-2 min-[900px]:row-span-2 min-[900px]:row-start-2 min-[900px]:mb-0">
          <Backstage
            conversation={conversation}
            working={working}
            open={backstageOpen}
            onToggle={toggleBackstage}
            focus={focus}
          />
        </aside>
        <div className="order-4 min-w-0 min-[900px]:col-start-1 min-[900px]:row-start-3">
          <ChatThread
            messages={conversation.messages}
            steps={conversation.steps}
            pendingRefund={conversation.pending_refund}
            doing={doing}
            onOpenPassage={openPassage}
            onDecide={(decision) => void decide(decision)}
          />
          <div className={`grid gap-5 ${empty ? "" : "mt-7"}`}>
            {waking && <WakingNotice />}
            {firstMessage && <FirstMessage line={line} sending={working} onSend={(text) => void send(text)} />}
            {/* The one place an error shows, in every state: a failed send, a failed decision, a failed load. */}
            {error && (
              <p role="alert" className="text-[14px] font-medium text-recusado">
                {error}
              </p>
            )}
            {/* The fake model does not read what the passenger writes: a scripted conversation takes only the line. */}
            {conversation.mode === "scripted" ? (
              !firstMessage && (
                <ScriptedComposer suggestion={line} waiting={waiting} sending={working} onSend={send} />
              )
            ) : (
              <Composer
                suggestion={firstMessage ? null : line}
                waiting={waiting}
                sending={working}
                placeholder={firstMessage ? "Ou escreva com as suas palavras" : undefined}
                onSend={send}
              />
            )}
          </div>
        </div>
      </main>
    </>
  );
}
