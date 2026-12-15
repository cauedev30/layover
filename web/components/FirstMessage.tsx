/** The empty conversation's invitation: the line to start with, and one button that sends it. */
export function FirstMessage({
  line,
  sending,
  onSend,
}: {
  line: string;
  /** A message of ours is in flight. */
  sending: boolean;
  onSend: (line: string) => void;
}) {
  return (
    <div className="rounded-cartao border border-borda bg-superficie px-[22px] py-5 shadow-cartao">
      <p className="text-[15px] text-tinta-2">Comece com esta mensagem:</p>
      <q className="mt-1.5 mb-4 block text-[19px] leading-[1.4] font-semibold [quotes:none]">{line}</q>
      <button
        type="button"
        disabled={sending}
        onClick={() => onSend(line)}
        className="inline-flex cursor-pointer items-center justify-center rounded-controle border-[1.5px] border-tinta bg-tinta px-[18px] py-2.5 font-semibold text-white hover:bg-[#0E2438] disabled:cursor-not-allowed disabled:border-[#B8C3CC] disabled:bg-[#B8C3CC]"
      >
        Enviar mensagem
      </button>
    </div>
  );
}
