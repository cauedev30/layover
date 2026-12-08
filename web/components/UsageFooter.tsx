import type { ConversationView } from "@/lib/api";
import { agentReplies } from "@/lib/conversation";
import { formatSeconds, formatTokens, formatUSD } from "@/lib/format";

export function UsageFooter({ conversation }: { conversation: ConversationView }) {
  const items =
    conversation.mode === "scripted"
      ? [
          "Modo demonstração, sem custo",
          `${agentReplies(conversation)} ${agentReplies(conversation) === 1 ? "resposta" : "respostas"}`,
        ]
      : [
          `${formatTokens(conversation.usage.input_tokens + conversation.usage.output_tokens)} tokens`,
          `Custo: ${formatUSD(conversation.usage.cost_usd)}`,
          `Tempo de resposta: ${formatSeconds(conversation.usage.model_ms)}`,
        ];

  return (
    <ul className="mt-3 flex flex-wrap gap-x-5 gap-y-1 text-[13px] text-tinta-2">
      {items.map((item) => (
        <li key={item}>{item}</li>
      ))}
    </ul>
  );
}
