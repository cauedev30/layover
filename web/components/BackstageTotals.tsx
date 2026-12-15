import type { Step } from "@/lib/api";
import { conversationTotals } from "@/lib/backstage";
import { formatTokens, formatUSD } from "@/lib/format";

const FOOTER = "flex-none border-t border-borda bg-superficie px-5 py-3 text-[13px] leading-[1.35] text-tinta-2";

/**
 * The footer of the Bastidores panel: what the conversation has cost so far, from its steps, so the figures grow
 * during a turn. It sits outside the scrolling area and shows even when the panel is closed. Nothing before the
 * first step; in scripted mode there is no model and so no figures.
 */
export function BackstageTotals({ steps, mode }: { steps: Step[]; mode: "live" | "scripted" }) {
  if (steps.length === 0) return null;
  if (mode === "scripted") return <div className={FOOTER}>Roteiro, sem modelo e sem custo</div>;

  const { tokens, costUsd, calls } = conversationTotals(steps);
  return (
    <div className={`${FOOTER} grid grid-cols-[repeat(3,auto)] justify-between gap-2`}>
      <Figure value={formatTokens(tokens)} label="tokens" />
      <Figure value={formatUSD(costUsd)} label="custo da conversa" />
      <Figure value={String(calls)} label={calls === 1 ? "chamada ao modelo" : "chamadas ao modelo"} />
    </div>
  );
}

function Figure({ value, label }: { value: string; label: string }) {
  return (
    <span>
      <b className="block text-[16px] font-semibold text-tinta tabular-nums">{value}</b>
      {label}
    </span>
  );
}
