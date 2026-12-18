"use client";

import { useId, useState } from "react";
import type { ModelStep, PolicyStep, StepRow, ToolStep } from "@/lib/backstage";
import type { components } from "@/lib/api-types";
import { formatArticle, formatBRL, formatSeconds, formatTokens, formatUSD } from "@/lib/format";
import type { PillTone } from "@/lib/tone";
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

type Mode = "live" | "scripted";
type Passage = components["schemas"]["Passage"];

const MARK_BASE = "grid size-[22px] shrink-0 place-items-center rounded-full border-[1.5px]";
const MARKS = {
  neutral: "border-borda bg-suave text-tinta-2",
  policy: "border-tinta bg-tinta text-white",
  waiting: "border-espera bg-espera-fundo text-espera-texto",
  paid: "border-liberado bg-liberado-fundo text-liberado",
  rejected: "border-recusado bg-recusado-fundo text-recusado",
};

/** The request to look at one passage of this row's rule search. `request` grows with every click on an article. */
export interface RowFocus {
  passage: number;
  request: number;
}

/**
 * One row of a turn's ordered list: a mark on the timeline, the title with its tag, the caption, and for the
 * rows that have a technical side a "Detalhes" button that opens it. Hovering or focusing the row tells the
 * graph which node to outline.
 */
export function BackstageStep({
  row,
  mode,
  cited,
  focus,
  onPoint,
}: {
  row: StepRow;
  mode: Mode;
  /** Bare numbers of the articles the agent's reply cited, to highlight in a rule search. */
  cited: string[];
  /** Set on the row of the search a visitor asked to look at. */
  focus: RowFocus | null;
  onPoint: (node: string | null) => void;
}) {
  return (
    <li
      data-node={row.node}
      onMouseEnter={() => onPoint(row.node)}
      onMouseLeave={() => onPoint(null)}
      onFocus={() => onPoint(row.node)}
      onBlur={() => onPoint(null)}
      className="relative grid grid-cols-[22px_minmax(0,1fr)] gap-2.5 pb-3.5 before:absolute before:top-[22px] before:bottom-0 before:left-2.5 before:border-l-[1.5px] before:border-borda last:pb-0 last:before:hidden"
    >
      <Mark row={row} />
      <div className="min-w-0">
        <div className="flex flex-wrap items-baseline justify-between gap-x-2.5 gap-y-0.5 text-[15px] leading-[1.45] font-semibold">
          <span>{row.title}</span>
          {row.tag && <Tag text={row.tag.text} tone={row.tag.tone} />}
        </div>
        {row.caption !== "" && <p className="mt-px text-[14px] leading-[1.5] text-tinta-2">{row.caption}</p>}
        <Details row={row} mode={mode} cited={cited} focus={focus} />
      </div>
    </li>
  );
}

function Tag({ text, tone }: { text: string; tone: PillTone }) {
  const colors = tone === "espera" ? "bg-espera-fundo text-espera-texto" : "bg-aprovado-fundo text-tinta";
  return (
    <span className={`rounded-etiqueta px-2 py-px text-[12px] font-semibold whitespace-nowrap ${colors}`}>
      {text}
    </span>
  );
}

function Mark({ row }: { row: StepRow }) {
  const { step } = row;
  let style = MARKS.neutral;
  let icon = <ModelMark />;
  switch (row.kind) {
    case "tool":
      icon = step?.kind === "tool" && step.tool === "search_rules" ? <SearchMark /> : <ToolMark />;
      break;
    case "policy":
      style = MARKS.policy;
      icon = <CodeMark />;
      break;
    case "approval":
      style = step?.kind === "approval" && step.approved ? MARKS.paid : MARKS.rejected;
      icon = <PersonMark />;
      break;
    case "refund": {
      const failed = step?.kind === "refund" && step.outcome === "failed";
      style = failed ? MARKS.rejected : MARKS.paid;
      icon = failed ? <CrossMark /> : <CheckMark />;
      break;
    }
    case "pause":
      style = MARKS.waiting;
      icon = <PersonMark />;
      break;
    case "answer":
    case "limited":
      break;
  }
  return (
    <span aria-hidden="true" className={`${MARK_BASE} ${style}`}>
      {icon}
    </span>
  );
}

/** The model call's figures: "1,9 s, 979 tokens, US$ 0,0001". Tokens are input plus output. */
function figures(call: ModelStep): string {
  return `${formatSeconds(call.duration_ms)}, ${formatTokens(call.input_tokens + call.output_tokens)} tokens, ${formatUSD(call.cost_usd)}`;
}

/** The line about the model call behind the row, or null when the row has none. */
function modelLine(row: StepRow, mode: Mode): string | null {
  if (row.kind === "answer") {
    if (mode === "scripted") return "Fala do roteiro, sem modelo e sem custo.";
    return row.step?.kind === "model" ? `${figures(row.step)}.` : null;
  }
  if (row.model === null) return null;
  if (mode === "scripted") return "Escolha do roteiro, sem modelo e sem custo.";
  const lead = row.kind === "policy" ? "O modelo pediu o reembolso" : "O modelo escolheu esta ferramenta";
  return `${lead}: ${figures(row.model)}.`;
}

function Details({
  row,
  mode,
  cited,
  focus,
}: {
  row: StepRow;
  mode: Mode;
  cited: string[];
  focus: RowFocus | null;
}) {
  const { step } = row;
  const line = modelLine(row, mode);
  if (step?.kind === "tool") {
    const passages = step.passages ?? [];
    if (step.tool === "search_rules" && passages.length > 0) {
      return <SearchDetails step={step} mode={mode} line={line} cited={cited} focus={focus} />;
    }
    return (
      <>
        <Disclosure label="Detalhes">
          <ToolDetails step={step} line={line} />
        </Disclosure>
        {/* The booking lookup carries the art. 21 passage the code attached; nobody searched for it. */}
        {step.tool === "get_booking" && <WrittenPassages passages={passages} cited={cited} focus={focus} />}
      </>
    );
  }
  if (step?.kind === "policy") {
    return (
      <>
        <Disclosure label="Detalhes">
          <PolicyDetails step={step} line={line} />
        </Disclosure>
        <WrittenPassages passages={step.passages ?? []} cited={cited} focus={focus} />
      </>
    );
  }
  if (step?.kind === "refund") {
    return <WrittenPassages passages={step.passages ?? []} cited={cited} focus={focus} />;
  }
  if (row.kind === "answer" && step?.kind === "model") {
    return (
      <>
        <Disclosure label="Detalhes">
          <Box code={step.node}>{line && <div>{line}</div>}</Box>
        </Disclosure>
        <WrittenPassages passages={step.passages ?? []} cited={cited} focus={focus} />
      </>
    );
  }
  return null;
}

/** The passages of the articles the code wrote into a sentence itself: nobody searched for them, the code looked them up by number. */
function WrittenPassages({ passages, cited, focus }: { passages: Passage[]; cited: string[]; focus: RowFocus | null }) {
  if (passages.length === 0) return null;
  return (
    <Disclosure label={passages.length === 1 ? "Ver o trecho" : `Ver os ${passages.length} trechos`} openRequest={focus?.request}>
      <div>O código escreveu o artigo; este é o texto dele.</div>
      <PassageCards passages={passages} cited={cited} focus={focus} />
    </Disclosure>
  );
}

/** A button that shows or hides the block under it; it can be told to open (`openRequest`). */
function Disclosure({
  label,
  openRequest = 0,
  children,
}: {
  label: string;
  /** A number that grows each time something asks for the block to open, even if the visitor closed it. */
  openRequest?: number;
  children: React.ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const [seen, setSeen] = useState(0);
  const id = useId();
  // Each new request opens the block once; what the visitor does afterwards stands until the next request.
  if (openRequest !== seen) {
    setSeen(openRequest);
    if (openRequest > 0) setOpen(true);
  }
  return (
    <>
      <button
        type="button"
        aria-expanded={open}
        aria-controls={id}
        onClick={() => setOpen(!open)}
        className="mt-1 inline-flex cursor-pointer items-center gap-1 rounded-[4px] text-[13px] font-semibold underline decoration-borda underline-offset-[3px] hover:decoration-current"
      >
        {open ? "Esconder" : label}
        <ChevronIcon size={14} className={open ? "rotate-180" : undefined} />
      </button>
      <div id={id} hidden={!open} className="mt-2 grid gap-2 text-[13px] leading-[1.5] text-tinta-2">
        {children}
      </div>
    </>
  );
}

function Box({ code, children }: { code: string; children?: React.ReactNode }) {
  return (
    <div className="grid gap-1 rounded-controle bg-suave px-3 py-2.5 [overflow-wrap:anywhere]">
      <b className="font-semibold text-tinta">{code}</b>
      {children}
    </div>
  );
}

function ToolDetails({ step, line }: { step: ToolStep; line: string | null }) {
  const args = Object.entries(step.args);
  return (
    <Box code={step.tool}>
      {args.length > 0 && (
        <div className="flex flex-wrap gap-x-3">
          {args.map(([name, value]) => (
            <ToolArgument key={name} name={name} value={value} />
          ))}
        </div>
      )}
      <div>
        <div className="text-[12px] font-medium">(em inglês, como o modelo lê)</div>
        <div>{step.result}</div>
      </div>
      <div>{step.ok ? `Executada em ${step.duration_ms} ms` : "Recusada"}</div>
      {line && <div>{line}</div>}
    </Box>
  );
}

function ToolArgument({ name, value }: { name: string; value: unknown }) {
  const text = typeof value === "string" ? value : JSON.stringify(value);
  return (
    <span>
      {name}:{" "}
      {/* A booking code is a code like the ones on the booking strip. */}
      {name === "booking_code" ? (
        <span className="font-code font-bold tracking-[0.02em] text-tinta">{text}</span>
      ) : (
        <span className="text-tinta">“{text}”</span>
      )}
    </span>
  );
}

function PolicyDetails({ step, line }: { step: PolicyStep; line: string | null }) {
  return (
    <Box code={step.node}>
      {step.amount_cents !== null && <div>Valor: {formatBRL(step.amount_cents)}</div>}
      <div>O valor vem da reserva e o limite, da configuração. O modelo não escreve nenhum dos dois.</div>
      {line && <div>{line}</div>}
    </Box>
  );
}

function SearchDetails({
  step,
  mode,
  line,
  cited,
  focus,
}: {
  step: ToolStep;
  mode: Mode;
  line: string | null;
  cited: string[];
  focus: RowFocus | null;
}) {
  const passages = step.passages ?? [];
  const query = typeof step.args.query === "string" ? step.args.query : null;
  return (
    <Disclosure label={passages.length === 1 ? "Ver o trecho" : `Ver os ${passages.length} trechos`} openRequest={focus?.request}>
      <Box code={step.tool}>
        {query !== null && (
          <div>{`${mode === "scripted" ? "Busca do roteiro" : "Busca escrita pelo modelo"}: “${query}”`}</div>
        )}
      </Box>
      <PassageCards passages={passages} cited={cited} focus={focus} />
      {line && <div>{line}</div>}
    </Disclosure>
  );
}

/** One card per passage; the one a badge asked for is the focus target, and the ones the answer cited are marked. */
function PassageCards({ passages, cited, focus }: { passages: Passage[]; cited: string[]; focus: RowFocus | null }) {
  return passages.map((passage, index) => {
    const isCited = passage.article !== null && cited.includes(passage.article);
    const aimed = focus !== null && focus.passage === index;
    return (
      <div
        key={index}
        tabIndex={-1}
        data-passage-focus={aimed ? "" : undefined}
        className={`rounded-controle px-3 py-2.5 ${
          isCited ? "border border-l-4 border-borda border-l-tinta bg-superficie" : "bg-suave"
        }`}
      >
        <div className="mb-0.5 flex items-baseline justify-between gap-2 text-[13.5px] font-semibold text-tinta">
          {passage.article ? formatArticle(passage.article) : passage.heading}
          {isCited && <small className="text-[12px] font-medium text-tinta-2">citado na resposta</small>}
        </div>
        <span className="[overflow-wrap:anywhere]">{passage.text}</span>
      </div>
    );
  });
}
