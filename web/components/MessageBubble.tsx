import type { MessageView } from "@/lib/api";
import { formatArticle } from "@/lib/format";
import { DocumentIcon, HoldingPatternIcon } from "./icons";

const ARTICLE =
  "inline-flex items-center gap-1.5 rounded-etiqueta bg-fundo px-2.5 py-1 text-[13px] font-semibold text-tinta";

/** The agent's mark: a navy circle holding the holding-pattern logo. */
export function AgentAvatar() {
  return (
    <span className="grid size-7 shrink-0 place-items-center rounded-full bg-tinta text-white">
      <HoldingPatternIcon width={18} />
    </span>
  );
}

/** One message. An article the Bastidores panel can show (`canOpen`) is a button that asks for it (`onOpenArticle`). */
export function MessageBubble({
  message,
  canOpen,
  onOpenArticle,
}: {
  message: MessageView;
  canOpen: (article: string) => boolean;
  onOpenArticle: (article: string) => void;
}) {
  if (message.role === "passenger") {
    return (
      <div className="grid max-w-[600px] min-w-0 gap-1.5 justify-self-end justify-items-end">
        <div className="text-[13px] text-tinta-2">Você</div>
        <div className="rounded-cartao rounded-tr-[4px] bg-tinta px-[18px] py-3.5 leading-[1.6] whitespace-pre-line text-white [overflow-wrap:anywhere]">
          {message.text}
        </div>
      </div>
    );
  }

  return (
    <div className="grid max-w-[600px] min-w-0 gap-1.5">
      <div className="flex items-center gap-2 text-[13px] text-tinta-2">
        <AgentAvatar />
        Atendimento Layover
      </div>
      <div className="rounded-cartao rounded-tl-[4px] border border-borda bg-superficie px-[18px] py-3.5 leading-[1.6] shadow-cartao [overflow-wrap:anywhere]">
        <p className="whitespace-pre-line">{message.text}</p>
        {message.articles.length > 0 && (
          <div className="mt-3 flex flex-wrap gap-2">
            {message.articles.map((article) =>
              canOpen(article) ? (
                <button
                  key={article}
                  type="button"
                  onClick={() => onOpenArticle(article)}
                  className={`${ARTICLE} cursor-pointer hover:bg-aprovado-fundo`}
                >
                  <DocumentIcon />
                  {formatArticle(article)}
                  <span className="sr-only">, ver o trecho nos Bastidores</span>
                </button>
              ) : (
                <span key={article} className={ARTICLE}>
                  <DocumentIcon />
                  {formatArticle(article)}
                </span>
              ),
            )}
          </div>
        )}
      </div>
    </div>
  );
}
