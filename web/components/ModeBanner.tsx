import { InfoIcon } from "./icons";

/** Under the header while the conversation is scripted: the visitor knows to send the suggested line, not to write. */
export function ModeBanner() {
  return (
    <div className="bg-faixa">
      <div className="mx-auto flex max-w-[1120px] items-center gap-2 px-4 py-2 text-[14px] min-[900px]:px-6">
        <InfoIcon className="shrink-0" />
        Modo demonstração: esta conversa segue um roteiro, sem IA. Envie a fala sugerida para continuar.
      </div>
    </div>
  );
}
