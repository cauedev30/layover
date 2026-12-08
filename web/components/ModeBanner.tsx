import { InfoIcon } from "./icons";

/** Under the header while the conversation is scripted: the visitor knows nothing real is spent. */
export function ModeBanner() {
  return (
    <div className="bg-faixa">
      <div className="mx-auto flex max-w-[1120px] items-center gap-2 px-6 py-2 text-[14px]">
        <InfoIcon />
        Modo demonstração: as respostas são roteirizadas e nada é cobrado.
      </div>
    </div>
  );
}
