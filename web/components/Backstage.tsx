"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { ConversationView } from "@/lib/api";
import { currentNode, litPath, rowsOf, turnSummary, turnsOf, type PassageRef, type Turn } from "@/lib/backstage";
import { useIsDesktop } from "@/lib/useIsDesktop";
import { AgentGraph } from "./AgentGraph";
import { BackstageStep, type RowFocus } from "./BackstageStep";
import { BackstageTotals } from "./BackstageTotals";
import { BackIcon, ChevronIcon, HoldingPatternIcon, InfoIcon } from "./icons";

/** A request to show one passage of a rule search: where it is, and a number that grows with each click. */
export type PassageFocus = PassageRef & { request: number };

const SUBTITLE_BEFORE = "Este é o agente por dentro (LangGraph). Mande a mensagem e o caminho acende.";
const SUBTITLE_AFTER = "O caminho que o agente percorreu no grafo do LangGraph.";

/** What the panel says in place of the steps of a turn the agent is still working on. */
const WORKING = "O agente está trabalhando. Os passos aparecem aqui conforme ele avança.";

/** The room, in pixels, left above a passage when the panel scrolls to it. */
const SCROLL_MARGIN = 12;

/**
 * The "Bastidores" panel: the agent's graph with the chosen turn's path lit, each turn's steps as rows, and a
 * footer with what the conversation has cost. It reads the conversation the page already polls. On a computer it
 * is a card that the visitor can close (`open` and `onToggle`); on a phone it is a button that opens it full
 * screen. `focus` asks it to show one passage of a rule (a click on an article under an answer): one a search brought back, or one the code
 * fetched by number for a sentence it wrote.
 */
export function Backstage({
  conversation,
  open,
  onToggle,
  working = false,
  focus = null,
}: {
  conversation: ConversationView;
  open: boolean;
  onToggle: () => void;
  /** A message or a decision is being sent, so the server may not have recorded anything yet. */
  working?: boolean;
  focus?: PassageFocus | null;
}) {
  const { steps, messages, mode, status } = conversation;
  const desktop = useIsDesktop();
  const { shown, show, hide, trigger } = usePhoneDialog();
  const busy = working || status === "running";
  // While a message or a decision is being sent the server's status has not changed yet (the live poll brings
  // only the steps), so the panel treats the agent as running.
  const live = working ? "running" : status;
  const turns = useMemo(() => turnsOf(steps, messages, busy), [steps, messages, busy]);

  // The turn the visitor opened; null follows the last one as new turns arrive.
  const [chosen, setChosen] = useState<number | null>(null);
  const [pointed, setPointed] = useState<string | null>(null);
  // The passage the panel was asked to show, for the row that holds it.
  const [target, setTarget] = useState<PassageFocus | null>(null);

  // When the agent starts working the panel follows the new work. A turn the visitor opens after that stays.
  const [wasBusy, setWasBusy] = useState(busy);
  if (busy !== wasBusy) {
    setWasBusy(busy);
    if (busy) setChosen(null);
  }

  // Each new request is taken once, here in the render.
  const [seenRequest, setSeenRequest] = useState(0);
  if (focus !== null && focus.request !== seenRequest) {
    setSeenRequest(focus.request);
    if (locate(turns, focus)) {
      setChosen(focus.turn);
      setTarget(focus);
    }
  }

  // Opening the panel is the page's or the dialog's business, so it is done after the render, also once.
  const opened = useRef(0);
  useEffect(() => {
    if (target === null || target.request === opened.current) return;
    opened.current = target.request;
    if (desktop) {
      if (!open) onToggle();
    } else if (!shown) {
      show();
    }
  }, [target, desktop, open, onToggle, shown, show]);

  // Scroll to the passage once it can be seen: the panel open, its turn shown, its passages unfolded.
  const scrolled = useRef(0);
  useEffect(() => {
    if (target === null || target.request === scrolled.current) return;
    const passage = document.querySelector<HTMLElement>("[data-passage-focus]");
    const scroller = passage?.closest<HTMLElement>("[data-backstage-scroll]");
    if (!passage || !scroller || passage.closest("[hidden]") !== null) return;
    scrolled.current = target.request;
    // Only the panel's own area moves; `scrollIntoView` would move the page too.
    scroller.scrollTop += passage.getBoundingClientRect().top - scroller.getBoundingClientRect().top - SCROLL_MARGIN;
    passage.focus({ preventScroll: true });
  });

  const current: Turn | undefined = turns.find((turn) => turn.number === chosen) ?? turns.at(-1);
  const path = current ? litPath(current, live) : { nodes: [], edges: [] };
  const waiting = current !== undefined && current.last && live === "awaiting_approval";
  const here = current ? currentNode(current, live) : null;
  const started = messages.length > 0 || steps.length > 0 || busy;
  const subtitle = started ? SUBTITLE_AFTER : SUBTITLE_BEFORE;

  const body = (
    <div className="grid gap-[18px]">
      <figure>
        <AgentGraph lit={path} waiting={waiting} current={here} pointed={pointed} />
      </figure>

      {turns.length === 0 ? (
        <p className="text-[14px] text-tinta-2">{emptyText(busy, messages.length)}</p>
      ) : (
        <div className="grid gap-2.5">
          {turns.map((turn) => (
            <TurnCard
              key={turn.number}
              turn={turn}
              isOpen={turn === current}
              conversation={conversation}
              status={live}
              busy={busy}
              focus={target}
              onChoose={() => setChosen(turn.number)}
              onPoint={setPointed}
            />
          ))}
        </div>
      )}

      {mode === "scripted" && (
        <div className="grid grid-cols-[auto_1fr] gap-2.5 rounded-controle bg-faixa px-3 py-2.5 text-[14px] leading-[1.45]">
          <InfoIcon className="mt-0.5" />
          <span>
            No modo demonstração, as falas do agente vêm de um roteiro. As ferramentas, a busca na
            Resolução 400, a política e a pausa para aprovação são reais.
          </span>
        </div>
      )}
    </div>
  );
  const footer = <BackstageTotals steps={steps} mode={mode} />;

  if (!desktop) {
    return (
      <PhoneBackstage
        shown={shown}
        onShow={show}
        triggerRef={trigger}
        subtitle={subtitle}
        footer={footer}
        onClose={() => {
          hide();
          setTarget(null);
        }}
      >
        {body}
      </PhoneBackstage>
    );
  }

  return (
    <section
      aria-labelledby="backstage-title"
      className="flex max-h-[calc(100vh-212px)] flex-col overflow-hidden rounded-bloco border border-borda bg-superficie shadow-cartao"
    >
      <div data-backstage-scroll className="min-h-0 flex-1 overflow-y-auto">
        <h2 className="text-[18px] font-semibold">
          <button
            type="button"
            aria-expanded={open}
            aria-controls="backstage-body"
            aria-labelledby="backstage-title"
            aria-describedby="backstage-subtitle"
            onClick={onToggle}
            // The panel clips its children, so the focus ring goes inside the button.
            className="grid w-full cursor-pointer grid-cols-[1fr_auto] items-center gap-x-3 px-5 py-4 text-left focus-visible:outline-offset-[-3px]"
          >
            <span id="backstage-title">Bastidores</span>
            <ChevronIcon
              size={20}
              className={`row-span-2 col-start-2 text-tinta-2 transition-transform ${open ? "" : "-rotate-90"}`}
            />
            <span id="backstage-subtitle" className="text-[14px] font-normal text-tinta-2">
              {subtitle}
            </span>
          </button>
        </h2>
        <div id="backstage-body" hidden={!open} className="border-t border-borda px-5 pt-4 pb-5">
          {body}
        </div>
      </div>
      {footer}
    </section>
  );
}

/** The passage a request points at: the turn's step has to carry that many passages (a search, or one the code wrote). */
function locate(turns: Turn[], focus: PassageFocus): boolean {
  const step = turns.find((turn) => turn.number === focus.turn)?.steps[focus.step];
  return step !== undefined && "passages" in step && (step.passages?.[focus.passage] ?? null) !== null;
}

/** The phone's full-screen panel: whether it is shown, and where the focus goes back to when it closes. */
function usePhoneDialog() {
  const [shown, setShown] = useState(false);
  const trigger = useRef<HTMLButtonElement>(null);
  const opener = useRef<HTMLElement | null>(null);
  const wasShown = useRef(false);

  // Focus goes back to whatever had it when the panel opened, or else to the button.
  useEffect(() => {
    if (!shown && wasShown.current) {
      const back = opener.current?.isConnected ? opener.current : trigger.current;
      back?.focus();
      opener.current = null;
    }
    wasShown.current = shown;
  }, [shown]);

  const show = useCallback(() => {
    const active = document.activeElement;
    opener.current = active instanceof HTMLElement && active !== document.body ? active : null;
    setShown(true);
  }, []);
  const hide = useCallback(() => setShown(false), []);
  return { shown, show, hide, trigger };
}

/** The phone: a button in the column, and the panel on top of the whole page once it is pressed. */
function PhoneBackstage({
  shown,
  onShow,
  triggerRef,
  subtitle,
  footer,
  onClose,
  children,
}: {
  shown: boolean;
  onShow: () => void;
  triggerRef: React.RefObject<HTMLButtonElement | null>;
  subtitle: string;
  footer: React.ReactNode;
  onClose: () => void;
  children: React.ReactNode;
}) {
  return (
    <>
      <button
        ref={triggerRef}
        type="button"
        aria-expanded={shown}
        aria-haspopup="dialog"
        onClick={onShow}
        className="inline-flex w-full cursor-pointer items-center justify-center gap-2 rounded-controle border-[1.5px] border-borda bg-superficie px-[18px] py-[11px] text-[15px] font-semibold shadow-cartao"
      >
        <HoldingPatternIcon width={20} />
        Ver bastidores
      </button>
      {shown && (
        <FullScreen onClose={onClose} subtitle={subtitle} footer={footer}>
          {children}
        </FullScreen>
      )}
    </>
  );
}

const FOCUSABLE = "a[href], button:not([disabled]), [tabindex]:not([tabindex='-1'])";

function FullScreen({
  onClose,
  subtitle,
  footer,
  children,
}: {
  onClose: () => void;
  subtitle: string;
  footer: React.ReactNode;
  children: React.ReactNode;
}) {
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
      // Skip what sits inside a `hidden` block (a closed turn, closed details).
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
      className="fixed inset-0 z-50 flex flex-col bg-fundo"
    >
      <button
        ref={back}
        type="button"
        onClick={onClose}
        className="flex w-full flex-none cursor-pointer items-center gap-2 bg-tinta px-4 py-3.5 text-[15px] font-semibold text-white focus-visible:outline-offset-[-3px]"
      >
        <BackIcon />
        Voltar à conversa
      </button>
      <div data-backstage-scroll className="min-h-0 flex-1 overflow-y-auto overscroll-contain bg-superficie">
        <div className="px-4 pt-4 pb-3">
          <h2 className="text-[20px] font-semibold">Bastidores</h2>
          <p className="text-[14px] text-tinta-2">{subtitle}</p>
        </div>
        <div className="px-4 pb-6">{children}</div>
      </div>
      {footer}
    </div>
  );
}

/** Why there are no steps: the first turn is running, nobody has spoken yet, or the conversation is older than the panel. */
function emptyText(busy: boolean, messageCount: number): string {
  if (busy) return WORKING;
  if (messageCount === 0) return "Os passos do agente aparecem aqui assim que você mandar a primeira mensagem.";
  return "Esta conversa começou antes do painel existir, então não há passos gravados.";
}

function TurnCard({
  turn,
  isOpen,
  conversation,
  status,
  busy,
  focus,
  onChoose,
  onPoint,
}: {
  turn: Turn;
  isOpen: boolean;
  conversation: ConversationView;
  /** The conversation's status, or "running" while a message or a decision is being sent. */
  status: ConversationView["status"];
  busy: boolean;
  focus: PassageFocus | null;
  onChoose: () => void;
  onPoint: (node: string | null) => void;
}) {
  const listId = `backstage-turn-${turn.number}`;
  const { mode } = conversation;
  const rows = rowsOf(turn, status);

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
      <div id={listId} hidden={!isOpen} className="px-3.5 pt-0.5 pb-3.5">
        {rows.length === 0 && turn.last && busy ? (
          <p className="text-[14px] text-tinta-2">{WORKING}</p>
        ) : (
          <ol aria-label={`Passos do turno ${turn.number}`} className="grid list-none">
            {rows.map((row, index) => (
              <BackstageStep
                key={index}
                row={row}
                mode={mode}
                cited={turn.cited}
                focus={rowFocus(turn, row.step, focus)}
                onPoint={onPoint}
              />
            ))}
          </ol>
        )}
      </div>
    </div>
  );
}

/** The request for this row's search, when it is the one the request points at. */
function rowFocus(turn: Turn, step: unknown, focus: PassageFocus | null): RowFocus | null {
  if (focus === null || focus.turn !== turn.number || step !== turn.steps[focus.step]) return null;
  return { passage: focus.passage, request: focus.request };
}
