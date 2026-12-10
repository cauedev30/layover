"use client";

import { useId, useState } from "react";
import type { Step } from "@/lib/api";
import {
  policyView,
  stepLabel,
  type ApprovalStep,
  type ModelStep,
  type RefundStep,
  type ToolStep,
} from "@/lib/backstage";
import {
  formatArticle,
  formatSeconds,
  formatTokens,
  formatUSD,
  formatWaited,
} from "@/lib/format";
import {
  CheckMark,
  ChevronIcon,
  CodeMark,
  CrossMark,
  ModelMark,
  PersonMark,
  SearchMark,
  ToolMark,
} from "./icons";
import { StatusPill } from "./StatusPill";

type Mode = "live" | "scripted";

const MARK_BASE = "grid size-[22px] shrink-0 place-items-center rounded-full border-[1.5px]";
const MARKS = {
  neutral: "border-borda bg-suave text-tinta-2",
  model: "border-borda bg-superficie text-tinta-2",
  policy: "border-tinta bg-tinta text-white",
  waiting: "border-espera bg-espera-fundo text-espera-texto",
  paid: "border-liberado bg-liberado-fundo text-liberado",
  rejected: "border-recusado bg-recusado-fundo text-recusado",
};

/**
 * One row of a turn's ordered list: a mark on the timeline, the title, and what the step did. Hovering or
 * focusing it tells the graph which node to outline.
 */
export function BackstageStep({
  step,
  mode,
  cited,
  afterPause,
  onPoint,
}: {
  step: Step;
  mode: Mode;
  /** Bare numbers of the articles the agent's reply cited, to highlight in a rule search. */
  cited: string[];
  /** The turn paused for a human before this step, so a resume could have repeated it. */
  afterPause: boolean;
  onPoint: (node: string | null) => void;
}) {
  const row = describe(step, mode, cited, afterPause);
  return (
    <Row
      node={step.node}
      mark={row.mark}
      title={stepLabel(step)}
      codeName={step.kind === "tool" ? step.tool : step.node}
      onPoint={onPoint}
    >
      {row.body}
    </Row>
  );
}

/** The last row of the last turn while the conversation waits for a human: not a step, so it has no record. */
export function PauseRow({ onPoint }: { onPoint: (node: string | null) => void }) {
  return (
    <Row
      node="human_approval"
      mark={
        <span aria-hidden="true" className={`${MARK_BASE} ${MARKS.waiting}`}>
          <PersonMark />
        </span>
      }
      title="Esperando um atendente"
      codeName="human_approval"
      onPoint={onPoint}
    >
      <Meta>
        <span>O grafo parou e guardou o estado no banco. Nada foi pago.</span>
      </Meta>
    </Row>
  );
}

function Row({
  node,
  mark,
  title,
  codeName,
  onPoint,
  children,
}: {
  node: string;
  mark: React.ReactNode;
  title: string;
  codeName: string;
  onPoint: (node: string | null) => void;
  children?: React.ReactNode;
}) {
  return (
    <li
      data-node={node}
      onMouseEnter={() => onPoint(node)}
      onMouseLeave={() => onPoint(null)}
      onFocus={() => onPoint(node)}
      onBlur={() => onPoint(null)}
      className="relative grid grid-cols-[22px_1fr] gap-2.5 pb-3.5 before:absolute before:top-[22px] before:bottom-0 before:left-2.5 before:border-l-[1.5px] before:border-borda last:pb-0 last:before:hidden"
    >
      {mark}
      <div className="min-w-0">
        <div className="pt-px text-[14.5px] leading-[1.4] font-semibold">
          {title}
          <span className="ml-1.5 text-[12.5px] font-normal text-tinta-2">{codeName}</span>
        </div>
        {children}
      </div>
    </li>
  );
}

function Meta({ children }: { children: React.ReactNode }) {
  return (
    <div className="mt-0.5 flex flex-wrap gap-x-3.5 gap-y-0.5 text-[13px] text-tinta-2">
      {children}
    </div>
  );
}

function Bold({ children }: { children: React.ReactNode }) {
  return <b className="font-semibold text-tinta">{children}</b>;
}

function describe(
  step: Step,
  mode: Mode,
  cited: string[],
  afterPause: boolean,
): { mark: React.ReactNode; body: React.ReactNode } {
  switch (step.kind) {
    case "model":
      return { mark: <ModelBadge />, body: <ModelBody step={step} mode={mode} /> };
    case "tool":
      return {
        mark: (
          <span aria-hidden="true" className={`${MARK_BASE} ${MARKS.neutral}`}>
            {step.tool === "search_rules" ? <SearchMark /> : <ToolMark />}
          </span>
        ),
        body: <ToolBody step={step} cited={cited} />,
      };
    case "policy":
      return {
        mark: (
          <span aria-hidden="true" className={`${MARK_BASE} ${MARKS.policy}`}>
            <CodeMark />
          </span>
        ),
        body: <PolicyBody step={step} />,
      };
    case "approval":
      return {
        mark: (
          <span
            aria-hidden="true"
            className={`${MARK_BASE} ${step.approved ? MARKS.paid : MARKS.rejected}`}
          >
            <PersonMark />
          </span>
        ),
        body: <ApprovalBody step={step} />,
      };
    case "refund":
      return {
        mark: (
          <span
            aria-hidden="true"
            className={`${MARK_BASE} ${step.outcome === "failed" ? MARKS.rejected : MARKS.paid}`}
          >
            {step.outcome === "failed" ? <CrossMark /> : <CheckMark />}
          </span>
        ),
        body: <RefundBody step={step} afterPause={afterPause} />,
      };
  }
}

function ModelBadge() {
  return (
    <span aria-hidden="true" className={`${MARK_BASE} ${MARKS.model}`}>
      <ModelMark />
    </span>
  );
}

function ModelBody({ step, mode }: { step: ModelStep; mode: Mode }) {
  if (mode === "scripted") {
    return (
      <Meta>
        <span>Fala do roteiro, sem modelo e sem custo</span>
      </Meta>
    );
  }
  return (
    <Meta>
      <span>
        <Bold>{formatTokens(step.input_tokens)}</Bold> tokens de entrada
      </span>
      <span>
        <Bold>{formatTokens(step.output_tokens)}</Bold> de saída
      </span>
      <span>{formatUSD(step.cost_usd)}</span>
      <span>{formatSeconds(step.duration_ms)}</span>
    </Meta>
  );
}

/** A button that shows or hides a block under it. */
function Disclosure({
  closedLabel,
  children,
}: {
  closedLabel: string;
  children: React.ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const id = useId();
  return (
    <>
      <button
        type="button"
        aria-expanded={open}
        aria-controls={id}
        onClick={() => setOpen(!open)}
        className="mt-1.5 inline-flex cursor-pointer items-center gap-1 rounded-[4px] text-[13px] font-semibold"
      >
        {open ? "Esconder" : closedLabel}
        <ChevronIcon size={14} className={open ? "rotate-180" : undefined} />
      </button>
      <div id={id} hidden={!open}>
        {children}
      </div>
    </>
  );
}

function ToolBody({ step, cited }: { step: ToolStep; cited: string[] }) {
  const passages = step.passages ?? [];
  return (
    <>
      <Meta>
        <span>{step.ok ? `Executada em ${step.duration_ms} ms` : "Recusada"}</span>
      </Meta>
      <div className="mt-1.5 flex flex-wrap gap-x-2 text-[13px] text-tinta-2">
        {Object.entries(step.args).map(([name, value]) => (
          <ToolArgument key={name} name={name} value={value} />
        ))}
      </div>
      {passages.length > 0 ? (
        <>
          <div className="mt-2 flex flex-wrap gap-1.5">
            {passages.map((passage, index) => (
              <span
                key={index}
                className={`rounded-etiqueta px-2 py-0.5 text-[12.5px] font-semibold ${
                  isCited(passage.article, cited)
                    ? "bg-aprovado-fundo text-tinta"
                    : "bg-suave text-tinta-2"
                }`}
              >
                {passage.article ? `art. ${passage.article}` : passage.heading}
              </span>
            ))}
          </div>
          <Disclosure closedLabel={`Ver os ${passages.length} trechos`}>
            <div className="mt-2 grid gap-2">
              {passages.map((passage, index) => {
                const isOne = isCited(passage.article, cited);
                return (
                  <div
                    key={index}
                    className={`rounded-controle p-[10px_12px] text-[13px] leading-[1.5] text-tinta-2 ${
                      isOne ? "border border-l-4 border-borda border-l-tinta bg-superficie" : "bg-suave"
                    }`}
                  >
                    <div className="mb-0.5 flex items-baseline justify-between gap-2 text-[13.5px] font-semibold text-tinta">
                      {passage.article ? formatArticle(passage.article) : passage.heading}
                      {isOne && <small className="text-[12px] font-medium text-tinta-2">citado na resposta</small>}
                    </div>
                    <span className="[overflow-wrap:anywhere]">{passage.text}</span>
                  </div>
                );
              })}
            </div>
          </Disclosure>
        </>
      ) : (
        <Disclosure closedLabel="Ver o texto que o modelo recebeu">
          <div className="mt-2 rounded-controle bg-suave p-[10px_12px] text-[13px] leading-[1.5] text-tinta-2 [overflow-wrap:anywhere]">
            <div className="mb-1 text-[12px] font-medium">(em inglês, como o modelo lê)</div>
            {step.result}
          </div>
        </Disclosure>
      )}
    </>
  );
}

function isCited(article: string | null, cited: string[]): boolean {
  return article !== null && cited.includes(article);
}

function ToolArgument({ name, value }: { name: string; value: unknown }) {
  const text = typeof value === "string" ? value : JSON.stringify(value);
  // A booking code is a code like the ones on the booking card.
  if (name === "booking_code") {
    return <span className="font-code font-bold tracking-[0.02em] text-tinta">{text}</span>;
  }
  return <span className="text-tinta">“{text}”</span>;
}

function PolicyBody({ step }: { step: Extract<Step, { kind: "policy" }> }) {
  const view = policyView(step);
  return (
    <div className="mt-2 overflow-hidden rounded-controle border border-borda">
      <div className="flex flex-wrap items-center justify-between gap-2 bg-suave px-3 py-2">
        <span className="inline-flex items-center gap-1.5 text-[12.5px] font-semibold text-tinta">
          <CodeMark size={14} />
          Decidido pelo código, não pelo modelo
        </span>
        <StatusPill tone={view.tone}>{view.label}</StatusPill>
      </div>
      {view.rows.length > 0 && (
        <dl className="grid grid-cols-[auto_1fr] gap-x-3.5 gap-y-1 px-3 py-2.5 text-[13px]">
          {view.rows.map(([label, value]) => (
            <div key={label} className="contents">
              <dt className="text-tinta-2">{label}</dt>
              <dd className="font-semibold">{value}</dd>
            </div>
          ))}
        </dl>
      )}
    </div>
  );
}

function ApprovalBody({ step }: { step: ApprovalStep }) {
  return (
    <>
      {step.waited_seconds !== null && (
        <Meta>
          <span>
            O grafo ficou parado <Bold>{formatWaited(step.waited_seconds)}</Bold> e continuou de
            onde parou
          </span>
        </Meta>
      )}
      {step.note && (
        <div className="mt-1.5 text-[13px] text-tinta-2">
          Motivo: <span className="text-tinta">“{step.note}”</span>
        </div>
      )}
    </>
  );
}

function RefundBody({ step, afterPause }: { step: RefundStep; afterPause: boolean }) {
  if (step.outcome !== "executed") return null;
  return (
    <Meta>
      <span>
        Registrado uma vez só no livro de reembolsos
        {afterPause && ", mesmo se a retomada se repetir"}
      </span>
    </Meta>
  );
}
