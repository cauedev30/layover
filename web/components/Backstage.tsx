"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import type { ConversationView } from "@/lib/api";
import { conversationTotals, litPath, turnSummary, turnsOf, type Turn } from "@/lib/backstage";
import { formatTokens, formatUSD } from "@/lib/format";
import { useIsDesktop } from "@/lib/useIsDesktop";
import { AgentGraph } from "./AgentGraph";
import { BackstageStep, PauseRow } from "./BackstageStep";
import { BackIcon, ChevronIcon, HoldingPatternIcon, InfoIcon } from "./icons";

const SUBTITLE = "O que o agente fez em cada turno, passo a passo";

/**
 * The "Bastidores" panel: the agent's graph with the chosen turn's path lit, and each turn's steps. It reads the
 * conversation the page already polls. On a computer it is a card under the booking card that the visitor can
 * close (`open` and `onToggle`); on a phone it is a button that opens it full screen.
 */
export function Backstage({
  conversation,
  open,
  onToggle,
  working = false,
}: {
  conversation: ConversationView;
  open: boolean;
  onToggle: () => void;
  /** A message is being sent, so the server may not have recorded anything yet. */
  working?: boolean;
}) {
  const desktop = useIsDesktop();
  // The turn the visitor opened; null follows the last one as new turns arrive.
  const [chosen, setChosen] = useState<number | null>(null);
  const [pointed, setPointed] = useState<string | null>(null);

  const body = (
    <BackstageBody
      conversation={conversation}
      working={working}
      chosen={chosen}
      onChoose={setChosen}
      pointed={pointed}
      onPoint={setPointed}
    />
  );

  if (!desktop) return <PhoneBackstage>{body}</PhoneBackstage>;

  return (
    <section
      aria-labelledby="backstage-title"
      className="rounded-bloco border border-borda bg-superficie shadow-cartao"
    >
      <h2 className="text-[18px] font-semibold">
        <button
          type="button"
          aria-expanded={open}
          aria-controls="backstage-body"
          aria-labelledby="backstage-title"
          aria-describedby="backstage-subtitle"
          onClick={onToggle}
          className="grid w-full cursor-pointer grid-cols-[1fr_auto] items-center gap-x-3 rounded-bloco px-5 py-4 text-left"
        >
          <span id="backstage-title">Bastidores</span>
          <ChevronIcon
            size={20}
            className={`row-span-2 col-start-2 text-tinta-2 transition-transform ${open ? "" : "-rotate-90"}`}
          />
          <span id="backstage-subtitle" className="text-[14px] font-normal text-tinta-2">
            {SUBTITLE}
          </span>
        </button>
      </h2>
      <div id="backstage-body" hidden={!open} className="border-t border-borda px-5 pt-4 pb-5">
        {body}
      </div>
    </section>
  );
}

/** The phone: a button in the column, and the panel on top of the whole page once it is pressed. */
function PhoneBackstage({ children }: { children: React.ReactNode }) {
  const [shown, setShown] = useState(false);
  const trigger = useRef<HTMLButtonElement>(null);
  const wasShown = useRef(false);

  // Focus goes into the panel when it opens and back to the button when it closes.
  useEffect(() => {
    if (!shown && wasShown.current) trigger.current?.focus();
    wasShown.current = shown;
  }, [shown]);

  return (
    <>
      <button
        ref={trigger}
        type="button"
        aria-expanded={shown}
        aria-haspopup="dialog"
        onClick={() => setShown(true)}
        className="inline-flex w-full cursor-pointer items-center justify-center gap-2 rounded-controle border-[1.5px] border-borda bg-superficie px-[18px] py-[11px] text-[15px] font-semibold shadow-cartao"
      >
        <HoldingPatternIcon width={20} />
        Ver bastidores
      </button>
      {shown && <FullScreen onClose={() => setShown(false)}>{children}</FullScreen>}
    </>
  );
}

const FOCUSABLE = "a[href], button:not([disabled]), [tabindex]:not([tabindex='-1'])";

function FullScreen({ onClose, children }: { onClose: () => void; children: React.ReactNode }) {
  const root = useRef<HTMLDivElement>(null);
  const back = useRef<HTMLButtonElement>(null);
  // The listener below is added once; it must always call the latest `onClose`.
  const close = useRef(onClose);
  useEffect(() => {
    close.current = onClose;
  });

  useEffect(() => {
    back.current?.focus();
    // The page behind must not scroll while the panel covers it.
    const previous = document.body.style.overflow;
    document.body.style.overflow = "hidden";

    // On `document`, not on the dialog: a tap on plain text moves focus to `body`, outside the dialog, and
    // Escape and Tab must still work from there.
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") {
        close.current();
        return;
      }
      if (event.key !== "Tab" || !root.current) return;
      // Keep Tab inside the panel: the page it covers is not reachable.
      // Skip what sits inside a `hidden` block (a closed turn, a closed "Ver o texto que o modelo recebeu").
      const items = [...root.current.querySelectorAll<HTMLElement>(FOCUSABLE)].filter(
        (item) => item.closest("[hidden]") === null,
      );
      const first = items[0];
      const last = items[items.length - 1];
      const inside = root.current.contains(document.activeElement);
      if (event.shiftKey && (document.activeElement === first || !inside)) {
        event.preventDefault();
        last?.focus();
      } else if (!event.shiftKey && (document.activeElement === last || !inside)) {
        event.preventDefault();
        first?.focus();
      }
    }
    document.addEventListener("keydown", onKeyDown);

    return () => {
      document.removeEventListener("keydown", onKeyDown);
      document.body.style.overflow = previous;
    };
  }, []);

  return (
    <div
      ref={root}
      role="dialog"
      aria-modal="true"
      aria-label="Bastidores"
      className="fixed inset-0 z-50 overflow-y-auto overscroll-contain bg-fundo"
    >
      <button
        ref={back}
        type="button"
        onClick={onClose}
        className="sticky top-0 z-10 flex w-full cursor-pointer items-center gap-2 bg-tinta px-4 py-3.5 text-[15px] font-semibold text-white"
      >
        <BackIcon />
        Voltar à conversa
      </button>
      <div className="bg-superficie">
        <div className="px-4 pt-4 pb-3">
          <h2 className="text-[20px] font-semibold">Bastidores</h2>
          <p className="text-[14px] text-tinta-2">{SUBTITLE}</p>
        </div>
        <div className="px-4 pb-6">{children}</div>
      </div>
    </div>
  );
}

/** Why there are no steps: the first turn is running, nobody has spoken yet, or the conversation is older than the panel. */
function emptyText(working: boolean, messageCount: number): string {
  if (working) return "O agente está trabalhando neste turno. Os passos aparecem aqui quando ele terminar.";
  if (messageCount === 0) return "Os passos do agente aparecem aqui assim que você mandar a primeira mensagem.";
  return "Esta conversa começou antes do painel existir, então não há passos gravados.";
}

function BackstageBody({
  conversation,
  working,
  chosen,
  onChoose,
  pointed,
  onPoint,
}: {
  conversation: ConversationView;
  working: boolean;
  chosen: number | null;
  onChoose: (turn: number) => void;
  pointed: string | null;
  onPoint: (node: string | null) => void;
}) {
  const { steps, messages, mode, status } = conversation;
  const turns = useMemo(() => turnsOf(steps, messages), [steps, messages]);
  const current: Turn | undefined = turns.find((turn) => turn.number === chosen) ?? turns.at(-1);
  const path = current ? litPath(current, status) : { nodes: [], edges: [] };
  const waiting = current !== undefined && current.last && status === "awaiting_approval";
  const totals = conversationTotals(steps);

  return (
    <div className="grid gap-[18px]">
      {mode === "scripted" && (
        <div className="grid grid-cols-[auto_1fr] gap-2.5 rounded-controle bg-faixa px-3 py-2.5 text-[14px] leading-[1.45]">
          <InfoIcon className="mt-0.5" />
          <span>
            No modo demonstração, as falas do agente vêm de um roteiro. As ferramentas, a busca na
            Resolução 400, a política e a pausa para aprovação são reais.
          </span>
        </div>
      )}

      <figure>
        <AgentGraph lit={path} waiting={waiting} pointed={pointed} />
        <figcaption className="mt-1.5 text-[13px] text-tinta-2">
          Desenho gerado do grafo compilado (LangGraph).{" "}
          {current
            ? `Em azul-marinho, o caminho do turno ${current.number}; tracejado, os caminhos que não rodaram.`
            : "Tracejado, os caminhos que não rodaram."}
        </figcaption>
      </figure>

      {turns.length === 0 ? (
        <p className="text-[14px] text-tinta-2">{emptyText(working || status === "running", messages.length)}</p>
      ) : (
        <div className="grid gap-2.5">
          {turns.map((turn) => (
            <TurnCard
              key={turn.number}
              turn={turn}
              isOpen={turn === current}
              conversation={conversation}
              onChoose={() => onChoose(turn.number)}
              onPoint={onPoint}
            />
          ))}
        </div>
      )}

      {mode === "live" && totals.calls > 0 && (
        <div className="flex flex-wrap gap-x-4 gap-y-1 pt-1 text-[13px] text-tinta-2">
          <span>Conversa até aqui:</span>
          <span>
            <b className="font-semibold text-tinta">{formatTokens(totals.tokens)}</b> tokens
          </span>
          <span>
            <b className="font-semibold text-tinta">{formatUSD(totals.costUsd)}</b>
          </span>
          <span>
            <b className="font-semibold text-tinta">{totals.calls}</b>{" "}
            {totals.calls === 1 ? "chamada ao modelo" : "chamadas ao modelo"}
          </span>
        </div>
      )}
    </div>
  );
}

function TurnCard({
  turn,
  isOpen,
  conversation,
  onChoose,
  onPoint,
}: {
  turn: Turn;
  isOpen: boolean;
  conversation: ConversationView;
  onChoose: () => void;
  onPoint: (node: string | null) => void;
}) {
  const listId = `backstage-turn-${turn.number}`;
  const { mode, status } = conversation;
  const paused = turn.last && status === "awaiting_approval";

  return (
    <div className={`rounded-cartao border ${isOpen ? "border-[#b9c6d2]" : "border-borda"}`}>
      <button
        type="button"
        aria-expanded={isOpen}
        aria-controls={listId}
        // An accordion with one panel always open: the open turn cannot be closed, only another one opened.
        aria-disabled={isOpen || undefined}
        onClick={onChoose}
        className="grid w-full cursor-pointer grid-cols-[minmax(0,1fr)_auto] gap-x-2.5 gap-y-0.5 rounded-cartao px-3.5 py-3 text-left"
      >
        <strong className="text-[15px] font-semibold">Turno {turn.number}</strong>
        <span className="col-start-2 text-right text-[13px] text-tinta-2">
          {turnSummary(turn, status, mode)}
        </span>
        {turn.passenger !== null && (
          <span className="col-start-1 row-start-2 truncate text-[13px] text-tinta-2">
            Você: “{turn.passenger}”
          </span>
        )}
        <ChevronIcon
          className={`col-start-2 row-start-2 justify-self-end text-tinta-2 transition-transform ${isOpen ? "" : "-rotate-90"}`}
        />
      </button>
      <ol
        id={listId}
        hidden={!isOpen}
        aria-label={`Passos do turno ${turn.number}`}
        className="grid list-none px-3.5 pt-0.5 pb-3.5"
      >
        {turn.steps.map((step, index) => (
          <BackstageStep
            key={index}
            step={step}
            mode={mode}
            cited={turn.cited}
            afterPause={turn.steps.slice(0, index).some((earlier) => earlier.kind === "approval")}
            onPoint={onPoint}
          />
        ))}
        {paused && <PauseRow onPoint={onPoint} />}
      </ol>
    </div>
  );
}
