export type PillTone = "espera" | "liberado" | "recusado" | "aprovado";

const TONES: Record<PillTone, string> = {
  espera: "bg-espera-fundo text-espera-texto",
  liberado: "bg-liberado-fundo text-liberado",
  recusado: "bg-recusado-fundo text-recusado",
  aprovado: "bg-aprovado-fundo text-tinta",
};

export function StatusPill({ tone, children }: { tone: PillTone; children: React.ReactNode }) {
  return (
    <span
      className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-full px-2.5 py-[3px] text-[13px] font-semibold ${TONES[tone]}`}
    >
      {children}
    </span>
  );
}
